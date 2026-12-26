import ipaddress
import json

import httpx
import pytest
from aiohttp.test_utils import TestClient, TestServer
from test_hikvision import WritableSwitch

from switchbridge.web.app import MANAGER, DeviceConfig, adoption_status, build_app, shown_ip

H = {"X-Requested-With": "switchbridge"}


@pytest.fixture
def switch(monkeypatch):
    fake = WritableSwitch()
    transport = httpx.MockTransport(fake.handler)
    real = httpx.AsyncClient

    def client(*args, **kwargs):
        kwargs.pop("verify", None)
        return real(*args, transport=transport, **kwargs)

    monkeypatch.setattr("switchbridge.vendors.hikvision.api.httpx.AsyncClient", client)
    return fake


@pytest.fixture
async def client(tmp_path, monkeypatch):
    monkeypatch.delenv("SWITCHBRIDGE_WEB_PASSWORD_FILE", raising=False)
    (tmp_path / "web-password").write_text("letmein")

    async def no_worker(self, device):  # Worker processes are covered by fleet tests.
        return None

    monkeypatch.setattr("switchbridge.web.app.Manager.start", no_worker)
    app = build_app(tmp_path)
    async with TestClient(TestServer(app)) as c:
        c.data = tmp_path
        yield c


async def login(c):
    r = await c.post("/api/login", json={"password": "letmein"})
    assert r.status == 200


async def test_requires_login_and_header(client):
    assert (await client.get("/api/overview")).status == 401
    assert (await client.post("/api/login", json={"password": "nope"})).status == 401
    await login(client)
    assert (await client.get("/api/overview")).status == 200
    r = await client.post("/api/devices", json={})
    assert r.status == 403  # missing anti-CSRF header


async def test_add_device_test_and_port_actions(client, switch):
    await login(client)
    r = await client.put(
        "/api/controller", headers=H, json={"inform_url": "http://192.0.2.1:8080/inform"}
    )
    assert r.status == 200
    r = await client.post(
        "/api/test", headers=H, json={"host": "192.0.2.4", "password": "correct horse"}
    )
    result = await r.json()
    assert result["ok"] and result["recommended"] == "usw-24-poe-experimental"
    assert result["ports"] == 26
    r = await client.post(
        "/api/devices",
        headers=H,
        json={
            "name": "office-switch",
            "host": "192.0.2.4",
            "password": "correct horse",
            "profile": "usw-24-poe-experimental",
            "uplink_ports": "26",
        },
    )
    assert r.status == 200, await r.text()
    device = await r.json()
    assert device["id"] == "office-switch" and device["has_password"]
    assert "password" not in json.dumps(device).replace("has_password", "")
    secret = client.data / "secrets" / "office-switch"
    assert secret.read_text() == "correct horse" and oct(secret.stat().st_mode)[-3:] == "600"
    assert "correct horse" not in (client.data / "devices.json").read_text()
    r = await client.post(
        "/api/devices/office-switch/ports/2/poe", headers=H, json={"enabled": False}
    )
    assert r.status == 200
    assert ("ModifyPortPoeInfo", [{"portID": 2, "enabled": False}]) in switch.writes
    r = await client.post(
        "/api/devices/office-switch/ports/26/vlan", headers=H, json={"mode": "access", "pvid": 20}
    )
    assert r.status == 409  # uplink protected
    r = await client.post(
        "/api/devices/office-switch/ports/3/vlan",
        headers=H,
        json={"mode": "trunk", "pvid": 1, "vlans": [20, 30]},
    )
    assert r.status == 200
    assert (
        "ModifyBatchPortVLAN",
        {
            "portList": [
                {
                    "portID": 3,
                    "vlanType": "trunk",
                    "trunkMode": {"VLANIDList": "1,20,30", "pVid": 1},
                }
            ]
        },
    ) in switch.writes
    overview = await (await client.get("/api/overview")).json()
    assert overview["devices"][0]["adoption"]["label"]


def test_adoption_labels():
    base = dict(
        running=True,
        configured=True,
        has_password=True,
        enabled=True,
        error=None,
        source_error=None,
    )
    assert adoption_status(**base, phase="factory", age=5)["key"] == "pending"
    assert adoption_status(**base, phase="exchanging", age=5)["key"] == "connected"
    # UniFi itself asks for check-ins more than a minute apart.
    assert adoption_status(**base, phase="exchanging", age=80)["key"] == "connected"
    assert adoption_status(**base, phase="exchanging", age=500)["key"] == "offline"
    assert (
        adoption_status(**base | {"source_error": "timeout"}, phase="exchanging", age=5)["key"]
        == "switch-error"
    )


def test_shown_ip_never_duplicates_the_physical_switch():
    def device(device_id="switcher", **fields):
        return DeviceConfig(id=device_id, name="Switcher", host="192.0.2.4", **fields)

    automatic = shown_ip(device())
    assert ipaddress.IPv4Address(automatic) in ipaddress.IPv4Network("198.18.0.0/15")
    assert shown_ip(device()) == automatic  # stable across restarts
    assert shown_ip(device("other")) != automatic
    # A stored copy of the switch address is the same mistake.
    assert shown_ip(device(device_ip="192.0.2.4")) == automatic
    assert shown_ip(device(device_ip="192.0.2.250")) == "192.0.2.250"


async def test_emulator_settings_use_shown_ip(client):
    device = DeviceConfig(id="switcher", name="Switcher", host="192.0.2.4")
    manager = client.app[MANAGER]
    manager.config.controller.inform_url = "http://192.0.2.1:8080/inform"
    settings = manager.settings(device)
    assert settings.hik_host == "192.0.2.4"
    assert settings.device_ip == shown_ip(device) != settings.hik_host
    assert manager.status(device)["shown_ip"] == settings.device_ip
