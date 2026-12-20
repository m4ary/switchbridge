import asyncio
import hashlib
import json

import httpx
import pytest

from switchbridge.core.config import Settings
from switchbridge.core.profiles import recommend
from switchbridge.vendors.hikvision.api import HikvisionAPI, HikvisionError, login_hash
from switchbridge.vendors.hikvision.source import (
    HikvisionSource,
    collect_switch,
    normalize_mac,
    parse_port_config,
    speed_mbps,
)

PASSWORD = "correct horse"


def settings(tmp_path, **extra):
    secret = tmp_path / "pw"
    secret.write_text(PASSWORD + "\n")
    return Settings(
        telemetry_source="hikvision",
        profile="usw-24-poe-experimental",
        hik_host="192.0.2.4",
        hik_password_file=secret,
        hik_uplink_ports="26",
        state_dir=tmp_path / "state",
        **extra,
    )


class FakeSwitch:
    """Implements the switch's challenge login and Search endpoints."""

    def __init__(self, ports=26):
        self.ports = ports
        self.sessions = set()
        self.calls = []
        self.challenge = ("salt123", "chal456", 5)

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.split("/iot/global/0-global")[1]
        if b": " in request.content or b", " in request.content:  # real firmware behaviour
            return httpx.Response(400, json={"code": "0x00100007"})
        body = json.loads(request.content or b"{}").get("data")
        self.calls.append(path)
        ok = lambda data: httpx.Response(200, json={"code": "0x00000000", "data": data})  # noqa
        if path.endswith("Session/AuthInfo"):
            salt, chal, it = self.challenge
            return ok({"salt": salt, "challenge": chal, "iterations": it, "sessionID": "s1"})
        if path.endswith("Session/Login"):
            salt, chal, it = self.challenge
            if body["password"] != login_hash("admin", PASSWORD, salt, chal, it):
                return httpx.Response(401, json={"code": "0x00200004", "data": {}})
            self.sessions.add("tag1")
            return ok({"sessionTag": "tag1"})
        if request.headers.get("SessionTag") not in self.sessions:
            return httpx.Response(401, json={"code": "0x0020000f", "data": {}})
        if path.endswith("GetSwitchSumInfo"):
            return ok(
                {
                    "deviceName": "office-switch",
                    "deviceUpTime": 1234,
                    "model": "DS-3E1526P-EI",
                    "softwareVersion": "V3.0.5 build 231208",
                    "macAddress": "E0-CA-3C-00-00-01",
                }
            )
        if path.endswith("SearchPortStatus"):
            rows = [
                {
                    "ID": i,
                    "name": f"GE{i}",
                    "en": 1,
                    "lnkSta": 1 if i in (1, 2, 26) else 0,
                    "rate": "1000M",
                    "dx": "full",
                    "poePow": 4.5 if i == 1 else 0,
                }
                for i in range(1, self.ports + 1)
            ]
            return ok({"matchResults": rows, "responseStatus": "OK"})
        if path.endswith("SearchPortStatistics"):
            rows = [
                {
                    "ID": i,
                    "portName": f"GE{i}",
                    "recvBytes": str(1000 * i),
                    "sendBytes": str(2000 * i),
                    "recvPackets": "10",
                    "sendPackets": "20",
                }
                for i in range(1, self.ports + 1)
            ]
            return ok({"matchResults": rows})
        if path.endswith("SearchPortPoeInfo"):
            return ok(
                {
                    "portPoeInfoList": [
                        {"portID": i, "enabled": i != 3, "power": 4.5 if i == 1 else 0}
                        for i in range(1, 25)
                    ]
                }
            )
        if path.endswith("SearchPortMacAddress"):
            pos = body["searchResultPosition"]
            rows = [
                {"macAddress": "AA-BB-CC-00-00-01", "portID": 1, "VLANID": 1},
                {"macAddress": "aa:bb:cc:00:00:02", "portName": "GE2", "VLANID": 20},
                {"macAddress": "AA-BB-CC-00-00-99", "portID": 26, "VLANID": 1},  # upstream
                {"macAddress": "E0-CA-3C-00-00-01", "portID": 1, "VLANID": 1},  # itself
            ]
            page = rows[pos - 1 : pos + 1]
            return ok(
                {"matchResults": page, "responseStatus": "MORE" if pos + 2 <= len(rows) else "OK"}
            )
        if path.endswith("SearchLLDPNeighbor"):
            return ok(
                {
                    "matchResults": [
                        {
                            "portAddress": "GE26",
                            "chassisID": "94:2a:6f:00:00:01",
                            "neighborhoodPortID": "Port 5",
                        }
                    ]
                }
            )
        return httpx.Response(404, json={"code": "0x00100001"})


@pytest.fixture
def fake(monkeypatch):
    switch = FakeSwitch()
    transport = httpx.MockTransport(switch.handler)
    real = httpx.AsyncClient

    def client(*args, **kwargs):
        kwargs.pop("verify", None)
        return real(*args, transport=transport, **kwargs)

    monkeypatch.setattr("switchbridge.vendors.hikvision.api.httpx.AsyncClient", client)
    return switch


def test_login_hash_matches_web_ui_algorithm():
    inner = hashlib.sha256(b"adminsaltpw").hexdigest() + "chal"
    expected = hashlib.pbkdf2_hmac("sha256", inner.encode(), b"salt", 10, 64).hex()
    assert login_hash("admin", "pw", "salt", "chal", 10) == expected
    assert len(expected) == 128


def test_parsers():
    assert speed_mbps("1000M") == 1000
    assert speed_mbps("1G") == 1000
    assert speed_mbps(100) == 100
    assert speed_mbps("Auto") is None
    assert speed_mbps(3) == 100 and speed_mbps("4") == 1000 and speed_mbps(0) is None
    assert normalize_mac("E0-CA-3C-00-00-01") == "e0:ca:3c:00:00:01"
    assert normalize_mac("e0ca3c000001") == "e0:ca:3c:00:00:01"


def test_recommendation():
    assert recommend("DS-3E1526P-EI(AA0000000)")["recommended"] == "usw-24-poe-experimental"
    assert recommend("DS-3E1526P-EI")["fallback"] == "usw-pro24-experimental"
    assert recommend("unknown", 18)["recommended"] == "usw-16-poe-experimental"


async def test_collect_maps_ports_poe_clients_and_lldp(tmp_path, fake):
    s = settings(tmp_path)
    api = HikvisionAPI(s.hik_host, s.hik_user, s.hik_password_file)
    snap = await collect_switch(api, s)
    await api.close()
    assert len(snap.ports) == 26
    p1 = snap.ports[0]
    assert p1.up and p1.speed_mbps == 1000 and p1.full_duplex
    assert (p1.rx_bytes, p1.tx_bytes) == (1000, 2000)
    assert p1.poe_enabled and p1.poe_power_w == 4.5
    assert snap.ports[2].poe_enabled is False
    assert snap.ports[25].poe_enabled is None and snap.ports[25].is_uplink
    clients = {c.mac: c for c in snap.wired.clients}
    assert set(clients) == {"aa:bb:cc:00:00:01", "aa:bb:cc:00:00:02", "aa:bb:cc:00:00:99"}
    assert clients["aa:bb:cc:00:00:02"].port_idx == 2 and clients["aa:bb:cc:00:00:02"].vlan == 20
    assert clients["aa:bb:cc:00:00:99"].attachment == "uplink"
    [n] = snap.neighbors.observations
    assert n.port_idx == 26 and n.export_reason == "eligible"
    assert snap.health.identity == "office-switch"


async def test_source_body_and_relogin(tmp_path, fake):
    source = HikvisionSource(settings(tmp_path))
    body = await source.collect(0, "02:00:00:00:00:01")
    ports = body["port_table"]
    assert len(ports) == 26
    assert ports[0]["poe_power"] == "4.50" and ports[0]["poe_enable"] is True
    assert "port_poe" not in ports[25]
    assert [c["mac"] for c in ports[0]["mac_table"]] == ["aa:bb:cc:00:00:01"]
    assert ports[25]["mac_table"] == []  # upstream MACs are not local clients
    assert body["lldp_table"][0]["local_port_idx"] == 26
    assert source.last_summary["poe_power_w"] == 4.5
    fake.sessions.clear()  # session expired on the switch
    await source.collect(100, "02:00:00:00:00:01")
    assert source.status in ("active", "degraded")
    assert fake.calls.count("/model/service/operate/Session/Login") == 2
    await source.api.close()


async def test_wrong_password_backs_off(tmp_path, fake):
    s = settings(tmp_path)
    s.hik_password_file.write_text("wrong")
    source = HikvisionSource(s)
    with pytest.raises(HikvisionError) as err:
        await source.collect(0, "02:00:00:00:00:01")
    assert err.value.code == "authentication-failed"
    logins = fake.calls.count("/model/service/operate/Session/Login")
    with pytest.raises(HikvisionError):
        await source.collect(10_000, "02:00:00:00:00:01")
    assert fake.calls.count("/model/service/operate/Session/Login") == logins  # no hammering
    assert "wrong" not in json.dumps(source.last_summary)


class WritableSwitch(FakeSwitch):
    def __init__(self):
        super().__init__()
        self.writes = []

    def handler(self, request):
        path = request.url.path
        if any(path.endswith(w) for w in ("ModifyPortPoeInfo", "ModifyBatchPortVLAN", "AddVLAN")):
            self.writes.append((path.rsplit("/", 1)[1], json.loads(request.content)["data"]))
            return httpx.Response(200, json={"code": "0x00000000", "data": {}})
        if path.endswith("SearchVLAN") and request.headers.get("SessionTag") in self.sessions:
            return httpx.Response(
                200, json={"code": "0x00000000", "data": {"matchResults": [{"VLANID": 1}]}}
            )
        return super().handler(request)


@pytest.fixture
def writable(monkeypatch):
    switch = WritableSwitch()
    transport = httpx.MockTransport(switch.handler)
    real = httpx.AsyncClient

    def client(*args, **kwargs):
        kwargs.pop("verify", None)
        return real(*args, transport=transport, **kwargs)

    monkeypatch.setattr("switchbridge.vendors.hikvision.api.httpx.AsyncClient", client)
    return switch


def test_parse_port_config():
    ports, unknown = parse_port_config(
        "users.1.password=secret\nswitch.port.3.pvid=20\nswitch.port.3.tagged=30-32,40\n"
        "switch.port.4.poe=off\nswitch.port.4.name=Cam\n"
    )
    assert ports == {3: {"pvid": 20, "tagged": (30, 31, 32, 40)}, 4: {"poe": False}}
    assert unknown == ["name"]


async def test_power_cycle_observe_then_apply(tmp_path, writable, monkeypatch):
    monkeypatch.setattr("switchbridge.vendors.hikvision.api.asyncio.sleep", _no_sleep)
    source = HikvisionSource(settings(tmp_path))
    await source.collect(0, "02:00:00:00:00:01")
    await source.handle_controller({"_type": "cmd", "cmd": "power-cycle", "port_idx": 1})
    assert writable.writes == [] and source.bridge.last["action"] == "power-cycle-observed"
    assert (tmp_path / "state" / "controller-command.json").exists()
    source.settings.hik_control = "apply"
    await source.handle_controller({"_type": "cmd", "cmd": "power-cycle", "port_idx": 1})
    await asyncio.gather(*source.bridge.tasks)
    assert writable.writes == [
        ("ModifyPortPoeInfo", [{"portID": 1, "enabled": False}]),
        ("ModifyPortPoeInfo", [{"portID": 1, "enabled": True}]),
    ]
    await source.handle_controller({"_type": "cmd", "cmd": "power-cycle", "port_idx": 26})
    assert source.bridge.last["action"] == "power-cycle-refused"
    await source.api.close()


async def test_port_config_applies_only_changes_and_spares_uplink(tmp_path, writable):
    source = HikvisionSource(settings(tmp_path, hik_control="apply"))
    await source.collect(0, "02:00:00:00:00:01")
    base = "switch.port.2.pvid=1\nswitch.port.26.pvid=1\n"
    await source.handle_controller({"_type": "setparam", "system_cfg": base})
    assert writable.writes == []  # adoption default is only recorded
    await source.handle_controller(
        {"_type": "setparam", "system_cfg": "switch.port.2.pvid=20\nswitch.port.26.pvid=30\n"}
    )
    assert ("AddVLAN", {"VLANID": 20}) in writable.writes
    assert (
        "ModifyBatchPortVLAN",
        {"portList": [{"portID": 2, "vlanType": "access", "accessMode": {"VLANID": 20}}]},
    ) in writable.writes
    assert not any(
        w[0] == "ModifyBatchPortVLAN" and w[1]["portList"][0]["portID"] == 26
        for w in writable.writes
    )
    assert source.bridge.last["action"] == "port-change-refused"
    await source.api.close()


async def _no_sleep(_):
    return None
