"""Web manager: add Hikvision switches, run their UniFi emulators, watch adoption status.

Layout under the data directory (default /data):
  devices.json        controller inform URL and device list (no secrets)
  secrets/<id>        switch password, mode 0600, write-only from the UI
  state/<id>/         emulator identity + telemetry (managed by the emulator)
  web-password        UI login password (generated on first start if absent)

Each enabled device runs as its own `switchbridge run` child process with its own state,
exactly like the CLI/fleet mode. The UI never returns stored passwords or adoption keys.
"""

import asyncio
import collections
import hashlib
import hmac
import ipaddress
import json
import logging
import os
import re
import secrets
import sys
import tempfile
import time
from pathlib import Path

from aiohttp import web
from pydantic import BaseModel, Field, ValidationError, field_validator

from switchbridge import __version__
from switchbridge.core.config import Settings
from switchbridge.core.fleet import Device, launch, stop_process
from switchbridge.core.profiles import HIKVISION_MODELS, PROFILES, recommend
from switchbridge.core.storage import Store
from switchbridge.vendors.hikvision.api import HikvisionAPI, HikvisionError

log = logging.getLogger("switchbridge.web.app")
STATIC = Path(__file__).with_name("static")
SESSION_TTL = 12 * 3600
# UniFi sets the check-in interval (about 60-80 s once adopted): allow two missed check-ins.
CHECKIN_FRESH = 180


class Auth:
    def __init__(self, password: str):
        self.password = password
        self.sessions: dict[str, float] = {}
        self.failures = 0
        self.blocked_until = 0.0


AUTH = web.AppKey("auth", Auth)
MANAGER = web.AppKey("manager", "Manager")


class ControllerConfig(BaseModel):
    inform_url: str = ""

    @field_validator("inform_url")
    @classmethod
    def check(cls, value):
        if value:
            Settings(inform_url=value)
        return value


class DeviceConfig(BaseModel):
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,31}$")
    name: str = Field(min_length=1, max_length=63)
    host: str
    user: str = Field(default="admin", min_length=1, max_length=64)
    https: bool = False
    profile: str = "usw-pro24-experimental"
    uplink_ports: str = Field(default="", max_length=64, pattern=r"^[0-9, ]*$")
    device_ip: str | None = None
    enabled: bool = True
    hik_model: str | None = None
    control: str = Field(default="observe", pattern=r"^(off|observe|apply)$")
    firmware: str | None = Field(default=None, pattern=r"^[0-9]{1,3}(\.[0-9]{1,6}){2,4}$")

    @field_validator("host")
    @classmethod
    def check_host(cls, value):
        return Settings(hik_host=value).hik_host

    @field_validator("profile")
    @classmethod
    def check_profile(cls, value):
        if value not in PROFILES or PROFILES[value].kind != "switch":
            raise ValueError("Unknown switch profile")
        return value

    @field_validator("device_ip")
    @classmethod
    def check_ip(cls, value):
        return str(ipaddress.IPv4Address(value)) if value else None


class Config(BaseModel):
    controller: ControllerConfig = ControllerConfig()
    devices: list[DeviceConfig] = []


def hostname_for(name: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9-]+", "-", name).strip("-")[:63]
    return slug or "hikvision-switch"


def shown_ip(device: DeviceConfig) -> str:
    """IPv4 address reported to UniFi for the emulated switch.

    UniFi also sees the physical switch as a client on its real address. Reporting that
    address for the emulated MAC too raises "Multiple devices are using the same IP address",
    so the default is a stable per-device address from 198.18.0.0/15 (RFC 2544, never on a LAN).
    """
    if device.device_ip and device.device_ip != device.host:
        return device.device_ip
    digest = int.from_bytes(hashlib.sha256(device.id.encode()).digest()[:4])
    return str(ipaddress.IPv4Address("198.18.0.0") + 1 + digest % (2**17 - 2))


class Worker:
    """One supervised emulator process with a bounded in-memory event log."""

    def __init__(self, device: Device):
        self.device = device
        self.events: collections.deque = collections.deque(maxlen=200)
        self.stop = asyncio.Event()
        self.task: asyncio.Task | None = None
        self.pid: int | None = None
        self.started_at: float | None = None

    def start(self):
        self.task = asyncio.create_task(self._run())

    async def shutdown(self):
        self.stop.set()
        if self.task:
            await self.task

    def note(self, name: str, **fields):
        self.events.append({"time": time.time(), "event": name, **fields})

    async def _pipe(self, stream):
        while line := await stream.readline():
            try:
                record = json.loads(line)
                if isinstance(record, dict) and isinstance(record.get("event"), str):
                    self.events.append({"time": time.time(), **record})
            except (ValueError, UnicodeError):
                pass  # Never surface arbitrary child output (it may contain data).

    async def _run(self):
        failures = 0
        while not self.stop.is_set():
            began = time.monotonic()
            process = None
            try:
                process = await launch(self.device, "run")
                self.pid, self.started_at = process.pid, time.time()
                self.note("worker_started")
                pipes = [
                    asyncio.create_task(self._pipe(s)) for s in (process.stdout, process.stderr)
                ]
                waiter = asyncio.create_task(process.wait())
                stopper = asyncio.create_task(self.stop.wait())
                await asyncio.wait((waiter, stopper), return_when=asyncio.FIRST_COMPLETED)
                stopper.cancel()
                if not self.stop.is_set():
                    self.note("worker_exited", exit_code=process.returncode)
                for task in pipes:
                    task.cancel()
            except (OSError, ValueError):
                self.note("worker_failed")
            finally:
                if process is not None:
                    await stop_process(process)
                self.pid = None
            if self.stop.is_set():
                break
            failures = 1 if time.monotonic() - began > 60 else min(4, failures + 1)
            try:
                await asyncio.wait_for(self.stop.wait(), min(30, 5 * 2 ** (failures - 1)))
            except TimeoutError:
                pass
        self.note("worker_stopped")


class Manager:
    def __init__(self, data: Path):
        self.data = data
        self.config_path = data / "devices.json"
        self.secrets = data / "secrets"
        self.states = data / "state"
        for directory in (data, self.secrets, self.states):
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.config = self.load()
        self.workers: dict[str, Worker] = {}
        self.lock = asyncio.Lock()
        self.discovering = asyncio.Lock()

    def load(self) -> Config:
        if not self.config_path.exists():
            return Config()
        return Config.model_validate_json(self.config_path.read_bytes())

    def save(self):
        write_private(self.config_path, self.config.model_dump_json(indent=2))

    def find(self, device_id: str) -> DeviceConfig:
        for device in self.config.devices:
            if device.id == device_id:
                return device
        raise web.HTTPNotFound(text="Unknown device")

    def settings(self, device: DeviceConfig) -> Settings:
        return Settings(
            inform_url=self.config.controller.inform_url,
            state_dir=self.states / device.id,
            device_ip=shown_ip(device),
            hostname=hostname_for(device.name),
            profile=device.profile,
            telemetry_source="hikvision",
            hik_host=device.host,
            hik_https=device.https,
            hik_user=device.user,
            hik_password_file=self.secrets / device.id,
            hik_uplink_ports=device.uplink_ports,
            hik_control=device.control,
            firmware_version=device.firmware,
        )

    async def start(self, device: DeviceConfig):
        await self.stop(device.id)
        if not (device.enabled and self.config.controller.inform_url):
            return
        if not (self.secrets / device.id).exists():
            return
        worker = Worker(Device(id=device.id, settings=self.settings(device)))
        self.workers[device.id] = worker
        worker.start()

    async def stop(self, device_id: str):
        worker = self.workers.pop(device_id, None)
        if worker:
            await worker.shutdown()

    async def start_all(self):
        for device in self.config.devices:
            await self.start(device)

    async def stop_all(self):
        await asyncio.gather(*(self.stop(d) for d in list(self.workers)))

    def status(self, device: DeviceConfig, detail=False) -> dict:
        store = Store(self.states / device.id)
        state = telemetry = None
        try:
            state = store.load() if store.path.exists() else None
        except (OSError, ValueError):
            pass
        try:
            telemetry = store.load_telemetry()
        except (OSError, ValueError):
            pass
        worker = self.workers.get(device.id)
        now = time.time()
        age = now - state.last_inform if state and state.last_inform else None
        obs = (telemetry or {}).get("observations") or {}
        ports = obs.get("ports") or []
        adoption = adoption_status(
            running=worker is not None and worker.pid is not None,
            configured=bool(self.config.controller.inform_url),
            has_password=(self.secrets / device.id).exists(),
            enabled=device.enabled,
            phase=state.phase if state else None,
            age=age,
            error=state.last_error if state else None,
            source_error=(telemetry or {}).get("source_error"),
        )
        result = device.model_dump() | {
            "profile_info": profile_info(device.profile),
            "shown_ip": shown_ip(device),
            "has_password": (self.secrets / device.id).exists(),
            "adoption": adoption,
            "emulated_mac": state.mac if state else None,
            "phase": state.phase if state else None,
            "last_inform_age": round(age, 1) if age is not None else None,
            "last_error": state.last_error if state else None,
            "source_status": (telemetry or {}).get("status"),
            "source_error": (telemetry or {}).get("source_error_details"),
            "ports_total": len(ports),
            "ports_up": sum(1 for p in ports if p.get("up")),
            "clients": (telemetry or {}).get("active_clients"),
            "neighbors": (telemetry or {}).get("neighbors"),
            "poe_power_w": (telemetry or {}).get("poe_power_w"),
            "switch": {
                "name": (obs.get("health") or {}).get("identity"),
                "model": (obs.get("health") or {}).get("board"),
                "firmware": (obs.get("health") or {}).get("version"),
                "uptime": (obs.get("health") or {}).get("uptime_seconds"),
            },
            "warnings": obs.get("warnings") or [],
            "control_last": (telemetry or {}).get("control"),
        }
        if detail:
            wired = (obs.get("wired") or {}).get("clients") or []
            neighbors = (obs.get("neighbors") or {}).get("observations") or []
            result |= {
                "ports": ports,
                "client_list": [c for c in wired if c.get("attachment") == "physical"],
                "neighbor_list": neighbors,
                "events": list(worker.events)[-80:] if worker else [],
                "observed_at": (telemetry or {}).get("observed_at"),
            }
        return result


def adoption_status(
    *, running, configured, has_password, enabled, phase, age, error, source_error
) -> dict:
    def s(key, label, tone, hint=""):
        return {"key": key, "label": label, "tone": tone, "hint": hint}

    if not configured:
        return s("setup", "Controller not set", "muted", "Set the UniFi inform URL in Settings.")
    if not has_password:
        return s("setup", "Password missing", "warn", "Edit the device and enter its password.")
    if not enabled:
        return s("stopped", "Disabled", "muted")
    if not running:
        return s("starting", "Starting…", "muted")
    if source_error:
        return s(
            "switch-error",
            "Can't read switch",
            "bad",
            "Check the switch address, password and management access list.",
        )
    if error and age is None:
        return s(
            "controller-error",
            "Can't reach controller",
            "bad",
            "Check the inform URL and that port 8080 is reachable.",
        )
    fresh = age is not None and age < CHECKIN_FRESH
    if phase == "factory":
        if fresh:
            return s(
                "pending",
                "Ready to adopt",
                "info",
                "Open UniFi Network → UniFi Devices and click Adopt on this switch.",
            )
        return s("starting", "Contacting controller…", "muted")
    if phase == "key-received":
        return s("adopting", "Adopting…", "info")
    if phase == "exchanging":
        if fresh:
            return s("connected", "Adopted · Online", "good")
        return s("offline", "Adopted · Offline", "bad", "No recent check-in with the controller.")
    return s("unknown", "Unknown", "muted")


def profile_info(name: str) -> dict:
    p = PROFILES[name]
    return {
        "name": p.name,
        "model": p.model,
        "display": p.display,
        "ports": p.port_count,
        "poe_ports": len(p.poe_ports),
        "validated": p.validated,
    }


def write_private(path: Path, text: str):
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    try:
        with os.fdopen(fd, "w") as handle:
            handle.write(text)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


# ---------------------------------------------------------------- HTTP layer


def json_error(status: int, message: str):
    return web.json_response({"error": message}, status=status)


@web.middleware
async def guard(request: web.Request, handler):
    app = request.app
    path = request.path
    if path.startswith("/api/") and path not in ("/api/login",):
        token = request.cookies.get("switchbridge_session", "")
        expires = app[AUTH].sessions.get(token)
        if not expires or expires < time.time():
            return json_error(401, "Login required")
        if request.method not in ("GET", "HEAD") and (
            request.headers.get("X-Requested-With") != "switchbridge"
        ):
            return json_error(403, "Missing request header")
    try:
        response = await handler(request)
    except ValidationError as exc:
        return json_error(
            400,
            "; ".join(f"{'.'.join(str(x) for x in e['loc'])}: {e['msg']}" for e in exc.errors()),
        )
    except (ValueError, json.JSONDecodeError) as exc:
        return json_error(400, str(exc) or "Invalid request")
    response.headers.setdefault("Cache-Control", "no-store")
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


async def index(request):
    return web.FileResponse(STATIC / "index.html")


async def login(request):
    body = await request.json()
    password = str(body.get("password", ""))
    auth = request.app[AUTH]
    now = time.time()
    if auth.blocked_until > now:
        return json_error(429, "Too many attempts; wait a minute")
    if not hmac.compare_digest(password.encode(), auth.password.encode()):
        auth.failures += 1
        if auth.failures >= 5:
            auth.blocked_until, auth.failures = now + 60, 0
        await asyncio.sleep(1)
        return json_error(401, "Wrong password")
    auth.failures = 0
    token = secrets.token_urlsafe(32)
    auth.sessions = {t: e for t, e in auth.sessions.items() if e > now}
    auth.sessions[token] = now + SESSION_TTL
    response = web.json_response({"ok": True})
    response.set_cookie(
        "switchbridge_session",
        token,
        httponly=True,
        samesite="Strict",
        max_age=SESSION_TTL,
        secure=request.secure,
    )
    return response


async def logout(request):
    request.app[AUTH].sessions.pop(request.cookies.get("switchbridge_session", ""), None)
    response = web.json_response({"ok": True})
    response.del_cookie("switchbridge_session")
    return response


async def overview(request):
    m: Manager = request.app[MANAGER]
    return web.json_response(
        {
            "version": __version__,
            "controller": m.config.controller.model_dump(),
            "devices": [m.status(d) for d in m.config.devices],
            "profiles": [profile_info(n) for n, p in PROFILES.items() if p.kind == "switch"],
            "hikvision_models": {
                k: {"recommended": v[0], "fallback": v[1]} for k, v in HIKVISION_MODELS.items()
            },
        }
    )


async def device_detail(request):
    m: Manager = request.app[MANAGER]
    return web.json_response(m.status(m.find(request.match_info["id"]), detail=True))


async def set_controller(request):
    m: Manager = request.app[MANAGER]
    body = await request.json()
    async with m.lock:
        old = m.config.controller.inform_url
        new = ControllerConfig(inform_url=str(body.get("inform_url", "")).strip())
        if (
            old
            and new.inform_url != old
            and any((m.states / d.id / "identity.json").exists() for d in m.config.devices)
        ):
            # An adopted identity is bound to its controller; moving needs explicit reset.
            if not body.get("confirm_reset"):
                return json_error(
                    409,
                    "Devices are bound to the current controller. "
                    "Confirm to reset their adoption and move them.",
                )
            await m.stop_all()
            for d in m.config.devices:
                store = Store(m.states / d.id)
                if store.path.exists():
                    state = store.load()
                    state.reset_adoption()
                    state.controller_url = None
                    store.save(state)
        m.config.controller = new
        m.save()
        await m.start_all()
    return web.json_response({"ok": True})


def store_password(m: Manager, device_id: str, password: str | None):
    if password:
        if len(password) > 256 or "\n" in password:
            raise ValueError("Invalid password")
        write_private(m.secrets / device_id, password)


async def save_device(request):
    m: Manager = request.app[MANAGER]
    body = await request.json()
    device_id = request.match_info.get("id")
    password = body.pop("password", None)
    async with m.lock:
        if device_id is None:
            base = re.sub(r"[^a-z0-9-]+", "-", str(body.get("name", "switch")).lower()).strip("-")
            base = (base or "switch")[:24]
            candidate, n = base, 2
            while any(d.id == candidate for d in m.config.devices):
                candidate, n = f"{base}-{n}", n + 1
            body["id"] = candidate
            device = DeviceConfig(**body)
            if any(d.host == device.host for d in m.config.devices):
                return json_error(409, "This switch is already added")
            if not password:
                return json_error(400, "Password is required")
            m.config.devices.append(device)
        else:
            current = m.find(device_id)
            device = DeviceConfig(**(current.model_dump() | body | {"id": device_id}))
            if (m.states / device_id / "identity.json").exists() and (
                device.host != current.host or device.profile != current.profile
            ):
                return json_error(
                    409,
                    "Address or model can't change on an adopted device. "
                    "Delete it in UniFi and here, then add it again.",
                )
            m.config.devices[m.config.devices.index(current)] = device
        store_password(m, device.id, password)
        m.save()
        await m.start(device)
    return web.json_response(m.status(device))


async def delete_device(request):
    m: Manager = request.app[MANAGER]
    device = m.find(request.match_info["id"])
    async with m.lock:
        await m.stop(device.id)
        m.config.devices.remove(device)
        m.save()
        for path in (m.secrets / device.id,):
            path.unlink(missing_ok=True)
        state = m.states / device.id
        if state.exists():
            # Keep the identity aside so an accidental delete can be undone by hand.
            state.rename(m.states / f".deleted-{device.id}-{int(time.time())}")
    return web.json_response({"ok": True})


async def device_action(request):
    m: Manager = request.app[MANAGER]
    device = m.find(request.match_info["id"])
    action = request.match_info["action"]
    async with m.lock:
        if action == "restart":
            await m.start(device)
        elif action in ("enable", "disable"):
            device.enabled = action == "enable"
            m.save()
            await (m.start(device) if device.enabled else m.stop(device.id))
        elif action == "reset-adoption":
            await m.stop(device.id)
            store = Store(m.states / device.id)
            if store.path.exists():
                state = store.load()
                state.reset_adoption()
                store.save(state)
            await m.start(device)
        else:
            raise web.HTTPNotFound()
    return web.json_response(m.status(device))


async def port_action(request):
    """Operator PoE/VLAN changes from the web UI, through the same write allowlist."""
    m: Manager = request.app[MANAGER]
    device = m.find(request.match_info["id"])
    port = int(request.match_info["port"])
    action = request.match_info["action"]
    body = await request.json() if request.can_read_body else {}
    if not 1 <= port <= PROFILES[device.profile].port_count:
        return json_error(400, "Unknown port")
    if action == "vlan" and port in m.settings(device).uplink_ports:
        return json_error(409, "This is an uplink port; changing its VLAN could cut off access")
    secret = m.secrets / device.id
    if not secret.exists():
        return json_error(400, "Password missing")
    api = HikvisionAPI(device.host, device.user, secret, https=device.https, timeout=15)
    try:
        if action == "power-cycle":
            await api.power_cycle(port)
        elif action == "poe":
            await api.set_poe(port, bool(body.get("enabled")))
        elif action == "vlan":
            mode = body.get("mode")
            pvid = int(body.get("pvid", 0))
            vlans = [int(v) for v in body.get("vlans", []) if str(v).isdigit()]
            if mode not in ("access", "trunk"):
                return json_error(400, "Mode must be access or trunk")
            await api.set_port_vlan(port, mode, pvid, vlans)
        else:
            raise web.HTTPNotFound()
    except HikvisionError as exc:
        return json_error(
            502,
            f"Switch refused: {exc.public()['hint']} ({exc.code}"
            f"{', ' + exc.switch_code if exc.switch_code else ''})",
        )
    finally:
        await api.close()
    worker = m.workers.get(device.id)
    if worker:
        worker.note("operator_port_action", action=action, port=port)
    return web.json_response({"ok": True})


async def port_vlans(request):
    m: Manager = request.app[MANAGER]
    device = m.find(request.match_info["id"])
    api = HikvisionAPI(device.host, device.user, m.secrets / device.id, https=device.https)
    try:
        rows = await api.read("PortVLAN", page_size=500)
        vlans = sorted({r.get("VLANID") for r in await api.read("VLANs", page_size=500)} - {None})
    except HikvisionError as exc:
        return json_error(502, exc.public()["hint"])
    finally:
        await api.close()
    return web.json_response({"ports": rows, "vlans": vlans})


async def discover_lan(request):
    from switchbridge.web.discovery import discover

    m: Manager = request.app[MANAGER]
    body = await request.json() if request.can_read_body else {}
    network = body.get("network") or None
    if network:
        network = str(ipaddress.IPv4Network(str(network), strict=False))
        if ipaddress.IPv4Network(network).num_addresses > 1024:
            return json_error(400, "Scan at most a /22 network")
    if m.discovering.locked():
        return json_error(409, "A discovery is already running")
    async with m.discovering:
        result = await discover(network, scan=bool(body.get("scan", True)))
    added = {d.host: d.id for d in m.config.devices}
    for item in result["hikvision"]:
        item["added_as"] = added.get(item["ip"])
        if item.get("supported"):
            item |= recommend(item.get("model"))
    current = m.config.controller.inform_url
    for item in result["controllers"]:
        item["current"] = item["inform_url"] == current
    return web.json_response(result)


async def test_switch(request):
    """Log in with a typed or stored password and read the switch summary (read-only)."""
    m: Manager = request.app[MANAGER]
    body = await request.json()
    host = Settings(hik_host=str(body.get("host", ""))).hik_host
    user = str(body.get("user") or "admin")[:64]
    password = body.get("password")
    stored = m.secrets / str(body.get("id", "")) if body.get("id") else None
    with tempfile.TemporaryDirectory(dir=m.secrets) as tmp:
        secret = Path(tmp) / "pw"
        if password:
            write_private(secret, str(password)[:256])
        elif stored and stored.exists():
            secret = stored
        else:
            return json_error(400, "Enter the switch password")
        api = HikvisionAPI(host, user, secret, https=bool(body.get("https")), timeout=10)
        try:
            summary = await api.read("SumInfo") or {}
            ports = await api.read("PortStatus", page_size=1000)
        except HikvisionError as exc:
            return web.json_response({"ok": False, **exc.public()})
        finally:
            await api.close()
    model = summary.get("model")
    return web.json_response(
        {
            "ok": True,
            "name": summary.get("deviceName"),
            "model": model,
            "firmware": summary.get("softwareVersion"),
            "serial": summary.get("serialNumber"),
            "ports": len(ports or []),
            "poe_budget_w": summary.get("maxPower"),
            **recommend(model, len(ports or [])),
        }
    )


def web_password(data: Path) -> str:
    configured = os.environ.get("SWITCHBRIDGE_WEB_PASSWORD_FILE")
    path = Path(configured) if configured else data / "web-password"
    if not path.exists():
        write_private(path, secrets.token_urlsafe(12))
        print(
            json.dumps(
                {
                    "event": "web_password_created",
                    "path": str(path),
                    "hint": "Read it with: cat " + str(path),
                }
            ),
            file=sys.stderr,
            flush=True,
        )
    return path.read_text().strip()


def build_app(data: Path) -> web.Application:
    app = web.Application(middlewares=[guard], client_max_size=64 * 1024)
    app[MANAGER] = Manager(data)
    app[AUTH] = Auth(web_password(data))
    app.router.add_get("/", index)
    app.router.add_static("/static", STATIC)
    app.router.add_post("/api/login", login)
    app.router.add_post("/api/logout", logout)
    app.router.add_get("/api/overview", overview)
    app.router.add_put("/api/controller", set_controller)
    app.router.add_post("/api/test", test_switch)
    app.router.add_post("/api/discover", discover_lan)
    app.router.add_post("/api/devices", save_device)
    app.router.add_get("/api/devices/{id}", device_detail)
    app.router.add_put("/api/devices/{id}", save_device)
    app.router.add_delete("/api/devices/{id}", delete_device)
    app.router.add_post("/api/devices/{id}/{action}", device_action)
    app.router.add_get("/api/devices/{id}/vlans", port_vlans)
    app.router.add_post("/api/devices/{id}/ports/{port:\\d+}/{action}", port_action)

    async def on_start(app):
        await app[MANAGER].start_all()

    async def on_stop(app):
        await app[MANAGER].stop_all()

    app.on_startup.append(on_start)
    app.on_cleanup.append(on_stop)
    return app


def serve():
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr)
    data = Path(os.environ.get("SWITCHBRIDGE_WEB_DATA", "/data"))
    host = os.environ.get("SWITCHBRIDGE_WEB_HOST", "0.0.0.0")
    port = int(os.environ.get("SWITCHBRIDGE_WEB_PORT", "8099"))
    print(json.dumps({"event": "web_started", "port": port}), file=sys.stderr, flush=True)
    web.run_app(build_app(data), host=host, port=port, print=None, access_log=None)
