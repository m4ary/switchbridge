"""Read-only client for the Hikvision smart-switch web "IoT" API (DS-3E15xx-EI family).

Login mirrors the switch's own web UI: Session/AuthInfo returns a one-time challenge,
the password is hashed with it (SHA-256 then PBKDF2-SHA256), and Session/Login returns
a session tag sent as the ``SessionTag`` header. Only Search*/get endpoints are
allowlisted; nothing here can change switch configuration.
"""

import asyncio
import hashlib
import json
import secrets
import time
from pathlib import Path

import httpx

from switchbridge.core.errors import SourceError

BASE = "/iot/global/0-global"
OK = "0x00000000"
# Read-only allowlist: name -> (kind, path). "service" = POST operate, "get" = attribute get.
READS = {
    "SumInfo": ("service", "PortMgr/GetSwitchSumInfo"),
    "PortStatus": ("service", "PortMgr/SearchPortStatus"),
    "PortStatistics": ("service", "PortMgr/SearchPortStatistics"),
    "PortPoe": ("service", "POE/SearchPortPoeInfo"),
    "MacTable": ("service", "L2TableMgr/SearchPortMacAddress"),
    "LLDPNeighbors": ("service", "LLDPMange/SearchLLDPNeighbor"),
    "PortVLAN": ("service", "L2Mgr/SearchPortVLAN"),
    "DeviceVersion": ("get", "InfoMgr/DeviceVersion"),
    "HeartBeat": ("service", "Session/HeartBeat"),
    "VLANs": ("service", "L2Mgr/SearchVLAN"),
}
# Write allowlist, used only for operator/controller-requested PoE and port VLAN changes.
WRITES = {
    "SetPortPoe": "POE/ModifyPortPoeInfo",
    "SetPortVLAN": "L2Mgr/ModifyBatchPortVLAN",
    "AddVLAN": "L2Mgr/AddVLAN",
}
LOCKOUT_CODES = {"0x00200004", "0x00200006"}  # wrong password / user locked (web UI codes)


class HikvisionError(SourceError):
    """Fixed codes only; never switch messages, passwords or session tags."""

    label = "Hikvision"

    def __init__(self, code: str, *, stage: str | None = None, switch_code: str | None = None):
        super().__init__(code, stage=stage)
        self.switch_code = switch_code

    def public(self) -> dict:
        hints = {
            "authentication-failed": "Check the switch password file (admin user)",
            "account-locked": "Too many failed logins; wait for the switch to unlock",
            "password-file-invalid": "Check the password file path and read permission",
            "access-denied": "Allow this host's IP in the switch management access list",
            "timeout": "Check reachability of the switch web interface",
            "request-rejected": "The switch rejected a read request",
            "unexpected-response": "Unexpected response format from the switch",
        }
        return {
            "code": self.code,
            "stage": self.stage,
            "switch_code": self.switch_code,
            "hint": hints.get(self.code, "Check switch reachability and credentials"),
        }


def login_hash(user: str, password: str, salt: str, challenge: str, iterations: int) -> str:
    inner = hashlib.sha256((user + salt + password).encode()).hexdigest() + challenge
    return hashlib.pbkdf2_hmac("sha256", inner.encode(), salt.encode(), iterations, 64).hex()


def read_password(path: Path) -> str:
    try:
        with path.open("rb") as handle:
            raw = handle.read(257)
        if not raw or len(raw) > 256:
            raise ValueError
        return raw.decode().rstrip("\r\n")
    except (OSError, ValueError, UnicodeError):
        raise HikvisionError("password-file-invalid", stage="credentials") from None


class HikvisionAPI:
    """Long-lived session; re-logs in on expiry, backs off hard after a rejected password."""

    def __init__(self, host: str, user: str, password_file: Path, *, https=False, timeout=15.0):
        scheme = "https" if https else "http"
        self.root = f"{scheme}://{host}{BASE}"
        self.user, self.password_file, self.timeout = user, password_file, timeout
        self.tag: str | None = None
        self.stage = "connect"
        self._client: httpx.AsyncClient | None = None
        self._login_blocked_until = 0.0
        self._lock = asyncio.Lock()

    def client(self) -> httpx.AsyncClient:
        if self._client is None:
            # Never follow redirects or use proxy environment for switch credentials.
            self._client = httpx.AsyncClient(
                timeout=self.timeout, follow_redirects=False, trust_env=False, verify=True
            )
        return self._client

    async def close(self):
        if self._client is not None:
            if self.tag:
                try:
                    await self._post("/model/service/operate/Session/Logout", None, auth=True)
                except (HikvisionError, httpx.HTTPError):
                    pass
            await self._client.aclose()
            self._client, self.tag = None, None

    async def _post(self, path: str, data, *, auth: bool) -> tuple[int, dict]:
        headers = {"Content-Type": "application/json"}
        if auth and self.tag:
            headers["SessionTag"] = self.tag
        # Compact JSON: the switch firmware rejects bodies with spaces (0x00100007).
        body = json.dumps({"data": data} if data is not None else {}, separators=(",", ":"))
        try:
            response = await self.client().post(self.root + path, content=body, headers=headers)
        except httpx.TimeoutException:
            raise HikvisionError("timeout", stage=self.stage) from None
        except httpx.HTTPError:
            raise HikvisionError("connection-failed", stage=self.stage) from None
        if response.status_code == 403:
            raise HikvisionError("access-denied", stage=self.stage)
        try:
            payload = response.json()
            if not isinstance(payload, dict):
                raise ValueError
        except ValueError:
            raise HikvisionError("unexpected-response", stage=self.stage) from None
        return response.status_code, payload

    async def login(self):
        if time.monotonic() < self._login_blocked_until:
            raise HikvisionError("authentication-failed", stage="login-backoff")
        password = read_password(self.password_file)
        self.stage = "auth-info"
        _, info = await self._post(
            "/model/service/operate/Session/AuthInfo",
            {"username": self.user, "random": str(secrets.randbelow(9 * 10**7) + 10**7)},
            auth=False,
        )
        data = info.get("data") or {}
        if info.get("code") != OK or not {"salt", "challenge", "iterations", "sessionID"} <= set(
            data
        ):
            raise HikvisionError(
                "unexpected-response", stage=self.stage, switch_code=info.get("code")
            )
        self.stage = "login"
        _, result = await self._post(
            "/model/service/operate/Session/Login",
            {
                "isSessionIDValidLongTerm": False,
                "password": login_hash(
                    self.user, password, data["salt"], data["challenge"], int(data["iterations"])
                ),
                "sessionID": data["sessionID"],
                "sessionIDVersion": data.get("SessionIDVersion", "V1.0"),
                "username": self.user,
                "isNeedSessionTag": True,
            },
            auth=False,
        )
        tag = (result.get("data") or {}).get("sessionTag")
        if result.get("code") != OK or not tag:
            locked = (result.get("data") or {}).get("lockStatus") == "lock"
            # A wrong password must not be retried quickly: the switch locks the account.
            self._login_blocked_until = time.monotonic() + (900 if locked else 300)
            raise HikvisionError(
                "account-locked" if locked else "authentication-failed",
                stage=self.stage,
                switch_code=result.get("code"),
            )
        self.tag = tag

    async def read(self, name: str, *, page_size: int | None = None, limit: int = 4096):
        """Allowlisted read; Search endpoints are paged and return a merged list."""
        kind, path = READS[name]
        async with self._lock:
            if not self.tag:
                await self.login()
            for attempt in (1, 2):
                self.stage = name
                if kind == "get":
                    status, payload = await self._post(
                        f"/model/attribute/get/{path}", None, auth=True
                    )
                    rows = None
                elif page_size is None:
                    status, payload = await self._post(
                        f"/model/service/operate/{path}", None, auth=True
                    )
                    rows = None
                else:
                    status, payload, rows = await self._search(path, page_size, limit)
                if status == 401 or payload.get("code") in ("0x0020000f", "0x00200010"):
                    self.tag = None  # Session expired: log in once more, then give up.
                    if attempt == 1:
                        await self.login()
                        continue
                    raise HikvisionError("authentication-failed", stage=name)
                if payload.get("code") != OK:
                    raise HikvisionError(
                        "request-rejected", stage=name, switch_code=payload.get("code")
                    )
                data = payload.get("data")
                if rows is not None:
                    return rows
                if isinstance(data, dict) and kind == "get":
                    return data.get("Value", data)
                return data
        raise HikvisionError("unexpected-response", stage=name)

    async def write(self, name: str, data):
        path = WRITES[name]
        async with self._lock:
            if not self.tag:
                await self.login()
            for attempt in (1, 2):
                self.stage = name
                status, payload = await self._post(
                    f"/model/service/operate/{path}", data, auth=True
                )
                if status == 401 or payload.get("code") in ("0x0020000f", "0x00200010"):
                    self.tag = None
                    if attempt == 1:
                        await self.login()
                        continue
                    raise HikvisionError("authentication-failed", stage=name)
                if payload.get("code") != OK:
                    raise HikvisionError(
                        "request-rejected", stage=name, switch_code=payload.get("code")
                    )
                return payload.get("data")

    async def set_poe(self, port: int, enabled: bool):
        await self.write("SetPortPoe", [{"portID": port, "enabled": enabled}])

    async def power_cycle(self, port: int, off_seconds: float = 5):
        await self.set_poe(port, False)
        try:
            await asyncio.sleep(off_seconds)
        finally:
            await self.set_poe(port, True)  # Always try to restore power.

    async def set_port_vlan(self, port: int, mode: str, pvid: int, vlans: list[int] = ()):
        if not 1 <= pvid <= 4094 or any(not 1 <= v <= 4094 for v in vlans):
            raise HikvisionError("request-rejected", stage="SetPortVLAN")
        existing = {r.get("VLANID") for r in await self.read("VLANs", page_size=500)}
        for vlan in sorted({pvid, *vlans} - existing):
            await self.write("AddVLAN", {"VLANID": vlan})
        entry = {"portID": port, "vlanType": mode}
        if mode == "access":
            entry["accessMode"] = {"VLANID": pvid}
        elif mode == "trunk":
            allowed = sorted({pvid, *vlans})
            entry["trunkMode"] = {"VLANIDList": ",".join(map(str, allowed)), "pVid": pvid}
        else:
            raise HikvisionError("request-rejected", stage="SetPortVLAN")
        await self.write("SetPortVLAN", {"portList": [entry]})

    async def _search(self, path: str, size: int, limit: int):
        search_id, position, rows = secrets.token_hex(8), 1, []
        while True:
            status, payload = await self._post(
                f"/model/service/operate/{path}",
                {"searchID": search_id, "maxResults": size, "searchResultPosition": position},
                auth=True,
            )
            if status != 200 or payload.get("code") != OK:
                return status, payload, None
            data = payload.get("data") or {}
            page = next(
                (v for k, v in data.items() if isinstance(v, list)), []
            )  # matchResults or portPoeInfoList, depending on endpoint
            rows.extend(r for r in page if isinstance(r, dict))
            if data.get("responseStatus") != "MORE" or not page or len(rows) >= limit:
                return status, payload, rows[:limit]
            position += len(page)
