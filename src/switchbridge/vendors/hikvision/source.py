"""Hikvision smart-switch telemetry source: ports, counters, PoE, MAC table and LLDP.

Field names follow the switch web UI (DS-3E1526P-EI, firmware V3.0.5). Formats that
vary between firmware builds (speed, duplex, PoE units, MAC notation) are parsed
defensively; unknown values are omitted rather than guessed.
"""

import asyncio
import json
import logging
import os
import re
import tempfile
import time
from dataclasses import replace

from switchbridge.core.clients import ClientTracker, mac_address
from switchbridge.core.config import Settings
from switchbridge.core.profiles import profile
from switchbridge.core.snapshot import (
    ClientInventory,
    DeviceHealth,
    DeviceSnapshot,
    NeighborInventory,
    NeighborObservation,
    PhysicalPort,
    WiredClient,
    unifi_snapshot,
)
from switchbridge.vendors.hikvision.api import HikvisionAPI, HikvisionError

logger = logging.getLogger("switchbridge.core.emulator")


def event(name: str, **fields):
    logger.info(json.dumps({"event": name, **fields}, separators=(",", ":")))


def to_int(value) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value >= 0 else None
    if isinstance(value, float):
        return int(value) if value >= 0 else None
    if isinstance(value, str) and re.fullmatch(r"\s*\d+\s*", value):
        return int(value)
    return None


def to_float(value) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number >= 0 else None


def flag(value) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, int | float):
        return bool(value)
    if isinstance(value, str):
        v = value.strip().lower()
        if v in ("1", "true", "on", "enable", "enabled", "up", "linkup", "link up", "full"):
            return True
        if v in ("0", "false", "off", "disable", "disabled", "down", "linkdown", "half"):
            return False
    return None


# Port rate codes used by the EI web API (from the switch UI): 0 auto, 1 10M, 3 100M, 4 1000M.
RATE_CODES = {1: 10, 3: 100, 4: 1000, 5: 10000}


def speed_mbps(value) -> int | None:
    """Accepts rate codes (3, "4"), 1000, "1000M", "1G", "1000Mbps", "speed1000M", "10G"."""
    if isinstance(value, str) and value.strip().isdigit():
        value = int(value.strip())
    if isinstance(value, int | float) and not isinstance(value, bool):
        number = int(value)
        if 0 <= number < 10:
            return RATE_CODES.get(number)
        return number // 1_000_000 if number >= 1_000_000 else number or None
    if not isinstance(value, str):
        return None
    match = re.search(r"(\d+(?:\.\d+)?)\s*([GgMm])?", value)
    if not match:
        return None
    number = float(match.group(1))
    if match.group(2) and match.group(2).lower() == "g":
        number *= 1000
    return int(number) or None


def duplex(value) -> bool | None:
    if isinstance(value, str) and "half" in value.lower():
        return False
    if isinstance(value, str) and "full" in value.lower():
        return True
    return flag(value)


def normalize_mac(value) -> str | None:
    if not isinstance(value, str):
        return None
    raw = re.sub(r"[^0-9a-fA-F]", "", value)
    if len(raw) != 12:
        return None
    return mac_address(":".join(raw[i : i + 2] for i in range(0, 12, 2)).lower())


def port_id(row: dict, names: dict[str, int]) -> int | None:
    for key in ("ID", "portID", "portId", "pID", "port"):
        number = to_int(row.get(key))
        if number:
            return number
    for key in ("portName", "name", "portAddress", "interface"):
        name = row.get(key)
        if isinstance(name, str) and name in names:
            return names[name]
        if isinstance(name, str) and (m := re.search(r"(\d+)\s*$", name)):
            return int(m.group(1))
    return None


def poe_watts(value) -> float | None:
    power = to_float(value)
    if power is None:
        return None
    return power / 1000 if power > 1000 else power  # Some builds report milliwatts.


async def collect_switch(api: HikvisionAPI, settings: Settings) -> DeviceSnapshot:
    slots = profile(settings.profile).port_count
    warnings: list[str] = []
    summary = await api.read("SumInfo") or {}
    status_rows = await api.read("PortStatus", page_size=1000)
    names = {
        r["name"]: pid
        for r in status_rows
        if isinstance(r.get("name"), str)
        if (pid := port_id(r, {}))
    }

    async def optional(name, **kwargs):
        try:
            return await api.read(name, **kwargs)
        except HikvisionError as exc:
            if exc.code in ("authentication-failed", "account-locked", "timeout"):
                raise
            warnings.append(f"{name}:{exc.code}")
            return None

    stats = {port_id(r, names): r for r in await optional("PortStatistics", page_size=100) or []}
    poe_rows = await optional("PortPoe", page_size=1000)
    poe = {port_id(r, names): r for r in poe_rows or []}
    uplinks = settings.uplink_ports
    ports = []
    for row in status_rows:
        pid = port_id(row, names)
        if pid is None or pid > slots:
            warnings.append("port:unmapped")
            continue
        counters = stats.get(pid, {})
        up = to_int(row.get("lnkSta")) == 1 or flag(row.get("lnkSta")) is True
        enabled = flag(row.get("en"))
        poe_row = poe.get(pid)
        poe_enabled = flag(poe_row.get("enabled")) if poe_row else None
        if poe_rows is not None and poe_row is None:
            poe_enabled = None  # Non-PoE port (e.g. SFP uplink).
        power = poe_watts(
            (poe_row or {}).get("power", (poe_row or {}).get("poePow", row.get("poePow")))
        )
        ports.append(
            PhysicalPort(
                port_idx=pid,
                name=str(row.get("name") or f"Port {pid}")[:64],
                default_name=None,
                mac=None,
                enabled=enabled if enabled is not None else True,
                up=bool(up and enabled is not False),
                speed_mbps=speed_mbps(row.get("rate")) if up else None,
                full_duplex=duplex(row.get("dx")) if up else None,
                autoneg=None,
                rx_bytes=to_int(counters.get("recvBytes")) or 0,
                tx_bytes=to_int(counters.get("sendBytes")) or 0,
                is_uplink=pid in uplinks,
                rx_packets=to_int(counters.get("recvPackets")),
                tx_packets=to_int(counters.get("sendPackets")),
                poe_enabled=poe_enabled,
                poe_power_w=power,
            )
        )
    if not ports:
        raise HikvisionError("unexpected-response", stage="PortStatus")
    if not stats:
        warnings.append("PortStatistics:missing")
    health = DeviceHealth(
        version=str(summary.get("softwareVersion") or "unknown")[:64],
        uptime_seconds=to_int(summary.get("deviceUpTime")) or 0,
        identity=str(summary.get("deviceName"))[:64] if summary.get("deviceName") else None,
        board=str(summary.get("model"))[:64] if summary.get("model") else None,
    )
    snapshot = DeviceSnapshot(health, tuple(sorted(ports, key=lambda p: p.port_idx)))
    own = {normalize_mac(summary.get("macAddress"))} - {None}
    by_slot = {p.port_idx: p for p in snapshot.ports}

    mac_rows = await optional("MacTable", page_size=512, limit=4096)
    clients = None
    if mac_rows is not None:
        clients, seen = [], set()
        for row in mac_rows:
            mac = normalize_mac(row.get("macAddress") or row.get("MACAddress") or row.get("mac"))
            pid = port_id(row, names)
            vlan = to_int(row.get("VLANID", row.get("vlanID", row.get("vlanId"))))
            if mac is None or mac in own or pid is None or (mac, vlan) in seen:
                continue
            seen.add((mac, vlan))
            port = by_slot.get(pid)
            kind = str(row.get("type", row.get("macType", "dynamic"))).lower()
            clients.append(
                WiredClient(
                    mac=mac,
                    bridge="switch",
                    interface=port.name if port else None,
                    vlan=vlan,
                    port_idx=pid if port else None,
                    # Uplink ports carry every upstream MAC: never report those as local clients.
                    attachment="uplink" if pid in uplinks else "physical" if port else "unmapped",
                    dynamic="static" not in kind,
                    external=None,
                )
            )
    wired = ClientInventory(
        tuple(clients) if clients is not None else None,
        {"fdb": "observed" if clients is not None else "unavailable"},
        fdb_rows=len(mac_rows or ()),
    )
    lldp_rows = await optional("LLDPNeighbors", page_size=500)
    neighbors = None
    if lldp_rows is not None:
        neighbors = []
        for row in lldp_rows:
            pid = (
                port_id({"portName": row.get("portAddress")}, names)
                if row.get("portAddress")
                else port_id(row, names)
            )
            mac = normalize_mac(row.get("chassisID"))
            remote = row.get("neighborhoodPortID") or row.get("portID")
            neighbors.append(
                NeighborObservation(
                    interfaces=(str(row.get("portAddress") or ""),),
                    protocols=("lldp",),
                    mac=mac,
                    identity=str(row.get("systemName") or row.get("sysName") or "")[:64] or None,
                    remote_port=str(remote)[:64] if remote else None,
                    system_description=None,
                    age_seconds=None,
                    port_idx=pid if pid in by_slot else None,
                    export_reason="eligible" if mac and remote and pid in by_slot else "incomplete",
                    evidence="hikvision-lldp",
                )
            )
    return replace(
        snapshot,
        wired=wired,
        neighbors=NeighborInventory(
            tuple(neighbors) if neighbors is not None else None,
            source="LLDPMange/SearchLLDPNeighbor",
        ),
        warnings=tuple(sorted(set(warnings))),
    )


class HikvisionSource:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.api = HikvisionAPI(
            settings.hik_host,
            settings.hik_user,
            settings.hik_password_file,
            https=settings.hik_https,
            timeout=settings.hik_timeout,
        )
        self.status = "unavailable"
        self.last_summary = None
        self._snapshot: DeviceSnapshot | None = None
        self._next_poll = 0.0
        self._observed_at: float | None = None
        self._observed_mono = 0.0
        self._failures = 0
        self._error: HikvisionError | None = None
        self._clients = ClientTracker()
        self.bridge = ControllerBridge(self)

    async def handle_controller(self, body: dict):
        await self.bridge.handle(body)

    async def collect(self, now: float, device_mac: str) -> dict:
        if now >= self._next_poll:
            try:
                async with asyncio.timeout(self.settings.hik_timeout * 6):
                    snapshot = await collect_switch(self.api, self.settings)
                previous = self._snapshot
                if previous is not None and (
                    snapshot.health.uptime_seconds < previous.health.uptime_seconds
                    or any(
                        p.rx_bytes < o.rx_bytes or p.tx_bytes < o.tx_bytes
                        for p, o in zip(snapshot.ports, previous.ports, strict=False)
                    )
                ):
                    snapshot = replace(snapshot, warnings=(*snapshot.warnings, "counters:reset"))
                    self._clients.clear()
                snapshot = self._clients.observe(snapshot, now)
                self._snapshot, self._observed_at, self._observed_mono = snapshot, time.time(), now
                self.status = "degraded" if snapshot.warnings else "active"
                self._error, self._failures = None, 0
                self._next_poll = now + self.settings.hik_poll_interval
            except (HikvisionError, TimeoutError, OSError) as exc:
                self._error = (
                    exc
                    if isinstance(exc, HikvisionError)
                    else HikvisionError("timeout", stage=self.api.stage)
                )
                self._failures = min(5, self._failures + 1)
                self._next_poll = now + min(
                    300, self.settings.hik_poll_interval * 2 ** (self._failures - 1)
                )
                self.status = "unavailable"
                self._clients.clear()
        snapshot = self._snapshot
        body = None
        if snapshot is not None and self._error is None:
            body = unifi_snapshot(
                snapshot,
                age_seconds=max(0, int(now - self._observed_mono)),
                port_count=profile(self.settings.profile).port_count,
            )
        clients = snapshot.wired.clients if snapshot and snapshot.wired else None
        self.last_summary = {
            "source": "hikvision",
            "target": {"host": self.settings.hik_host, "https": self.settings.hik_https},
            "status": self.status,
            "observed_at": self._observed_at,
            "age_seconds": max(0, time.time() - self._observed_at) if self._observed_at else None,
            "active_clients": sum(len(p.get("mac_table", [])) for p in body["port_table"])
            if body is not None and clients is not None
            else None,
            "clients_status": "unavailable" if clients is None or body is None else "observed",
            "neighbors": len(body["lldp_table"]) if body and "lldp_table" in body else None,
            "poe_power_w": round(sum(p.poe_power_w or 0 for p in snapshot.ports), 1)
            if snapshot
            else None,
            "source_error": self._error.code if self._error else None,
            "source_error_details": self._error.public() if self._error else None,
            "control": self.bridge.last,
            "observations": snapshot.public() if snapshot else None,
        }
        if self._error is not None:
            raise self._error
        return body


# ------------------------------------------------------------ controller -> switch

PORT_LINE = re.compile(r"^switch\.port\.(\d{1,3})\.([A-Za-z0-9_.-]{1,48})=(.{0,512})$")
PVID_KEYS = ("pvid", "native_vlan", "native-vlan", "nativevlan", "vlan")
TAGGED_KEYS = ("tagged", "tagged_vlans", "tagged-vlans", "vlans", "allowed_vlans", "trunk_vlans")
POE_KEYS = ("poe", "poe_mode", "poe-mode", "poemode")
CYCLE_WORDS = ("power-cycle", "powercycle", "power_cycle", "poe-cycle", "cycle")


def vlan_list(value: str) -> tuple[int, ...]:
    result = set()
    for part in re.split(r"[\s,]+", value.strip()):
        if re.fullmatch(r"\d{1,4}-\d{1,4}", part):
            a, b = map(int, part.split("-"))
            if 1 <= a <= b <= 4094 and b - a < 4094:
                result.update(range(a, b + 1))
        elif re.fullmatch(r"\d{1,4}", part) and 1 <= int(part) <= 4094:
            result.add(int(part))
    return tuple(sorted(result))


def parse_port_config(system_cfg: str) -> tuple[dict[int, dict], list[str]]:
    """Desired per-port VLAN/PoE from UniFi switch config lines; unknown keys are listed."""
    ports: dict[int, dict] = {}
    unknown = set()
    for line in system_cfg.splitlines():
        match = PORT_LINE.match(line.strip())
        if not match:
            continue
        idx, key, value = int(match.group(1)), match.group(2).lower(), match.group(3).strip()
        port = ports.setdefault(idx, {})
        if key in PVID_KEYS and value.isdigit() and 1 <= int(value) <= 4094:
            port["pvid"] = int(value)
        elif key in TAGGED_KEYS:
            port["tagged"] = vlan_list(value)
        elif key in POE_KEYS:
            port["poe"] = value.lower() not in ("off", "disabled", "0", "false")
        else:
            unknown.add(key)
    return ports, sorted(unknown)


def command_port(body: dict) -> int | None:
    for key in ("port_idx", "port", "portIdx", "port_index", "portid"):
        value = body.get(key)
        if isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= 64:
            return value
        if isinstance(value, str) and value.isdigit():
            return int(value)
    return None


def switch_lines(system_cfg: str) -> list[str]:
    """switch.* config lines (ports, VLANs) for the sample; anything secret-looking is dropped."""
    return [
        line.strip()
        for line in system_cfg.splitlines()
        if line.strip().startswith("switch.")
        and not re.search(r"pass|secret|key|token|x_", line, re.I)
    ][:600]


def write_private(path, data: dict):
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".ctl-")
    try:
        with os.fdopen(fd, "w") as handle:
            json.dump(data, handle, indent=1)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


class ControllerBridge:
    """Turns UniFi PoE power-cycle commands and port VLAN/PoE changes into switch writes.

    Port config is applied only when it *changes* between two controller pushes: the
    first push after adoption is UniFi's default profile and is only recorded, so
    existing switch VLANs are never overwritten by adoption itself. Uplink ports are
    never reconfigured (that could cut off management access).
    """

    def __init__(self, source: "HikvisionSource"):
        self.source = source
        self.baseline: dict[int, dict] | None = None
        self.last: dict | None = None
        self.tasks: set[asyncio.Task] = set()

    @property
    def mode(self) -> str:
        return self.source.settings.hik_control

    def record(self, **fields):
        self.last = {"time": time.time(), "mode": self.mode, **fields}
        event("controller_control", **fields, mode=self.mode)

    async def handle(self, body: dict):
        if self.mode == "off":
            return
        if body.get("_type") == "cmd":
            await self.command(body)
        elif isinstance(body.get("system_cfg"), str):
            await self.port_config(body["system_cfg"])

    async def command(self, body: dict):
        name = body.get("cmd") if isinstance(body.get("cmd"), str) else ""
        port = command_port(body)
        # Keys and simple scalar values only: enough to learn the exact controller format.
        shape = {
            k: (
                v
                if isinstance(v, int | bool) or (isinstance(v, str) and len(v) < 40)
                else type(v).__name__
            )
            for k, v in list(body.items())[:20]
        }
        self.save_sample("command", shape)
        is_cycle = any(word in name.lower() for word in CYCLE_WORDS)
        if not is_cycle or port is None:
            self.record(action="command-ignored", command=name[:40], port=port)
            return
        if not self.poe_port(port):
            self.record(action="power-cycle-refused", port=port, reason="not a PoE port")
            return
        if self.mode != "apply":
            self.record(action="power-cycle-observed", port=port)
            return
        self.record(action="power-cycle", port=port)
        task = asyncio.create_task(self.source.api.power_cycle(port))
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    def poe_port(self, port: int) -> bool:
        snap = self.source._snapshot
        return bool(snap) and any(
            p.port_idx == port and p.poe_enabled is not None for p in snap.ports
        )

    async def port_config(self, system_cfg: str):
        desired, unknown = parse_port_config(system_cfg)
        if not desired and not unknown:
            return
        self.save_sample(
            "port_config",
            {"ports": len(desired), "unknown_keys": unknown, "lines": switch_lines(system_cfg)},
        )
        previous, self.baseline = self.baseline, desired
        if previous is None:
            self.record(action="port-config-baseline", ports=len(desired), unknown_keys=unknown)
            return
        changes = {i: c for i, c in desired.items() if c != previous.get(i)}
        uplinks = self.source.settings.uplink_ports
        for idx, config in sorted(changes.items()):
            before = previous.get(idx, {})
            if idx in uplinks:
                self.record(action="port-change-refused", port=idx, reason="uplink port")
                continue
            vlan_changed = (config.get("pvid"), config.get("tagged")) != (
                before.get("pvid"),
                before.get("tagged"),
            )
            poe_changed = "poe" in config and config.get("poe") != before.get("poe")
            summary = {
                "port": idx,
                "pvid": config.get("pvid"),
                "tagged": list(config.get("tagged") or ()),
                "poe": config.get("poe"),
            }
            if self.mode != "apply":
                self.record(action="port-change-observed", **summary)
                continue
            try:
                if vlan_changed and config.get("pvid"):
                    tagged = [v for v in config.get("tagged") or () if v != config["pvid"]]
                    await self.source.api.set_port_vlan(
                        idx, "trunk" if tagged else "access", config["pvid"], tagged
                    )
                if poe_changed and self.poe_port(idx):
                    await self.source.api.set_poe(idx, bool(config["poe"]))
                self.record(action="port-change-applied", **summary)
            except HikvisionError as exc:
                self.record(
                    action="port-change-failed",
                    **summary,
                    code=exc.code,
                    switch_code=exc.switch_code,
                )

    def save_sample(self, kind: str, data: dict):
        directory = self.source.settings.state_dir
        try:
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            write_private(
                directory / f"controller-{kind}.json", {"received_at": time.time(), **data}
            )
        except OSError:
            pass
