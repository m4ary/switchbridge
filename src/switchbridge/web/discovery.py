"""LAN discovery: Hikvision devices (SADP + API scan) and UniFi devices/controllers.

Everything here is read-only and unauthenticated:
- SADP: Hikvision's discovery protocol, an XML probe to multicast 239.255.255.250:37020.
- UniFi discovery: the 4-byte v1 probe to UDP 10001; devices answer with TLV records.
- Inform check: an empty POST to :8080/inform; the Network application answers 400.
- Switch API scan: the unauthenticated login-challenge request of the Hikvision switch
  web API (it starts no session and needs no password).
"""

import asyncio
import ipaddress
import json
import re
import socket
import struct
import time
import uuid
import xml.etree.ElementTree as ET

import httpx

SADP_GROUP, SADP_PORT = "239.255.255.250", 37020
UNIFI_PORT = 10001
UNIFI_GROUP = "233.89.188.1"
AUTH_INFO = "/iot/global/0-global/model/service/operate/Session/AuthInfo"

# UniFi discovery TLV types (v1).
UNIFI_TLV = {
    0x01: "mac",
    0x02: "ip_info",
    0x03: "firmware",
    0x0A: "uptime",
    0x0B: "hostname",
    0x0C: "model_short",
    0x0D: "essid",
    0x14: "model",
    0x15: "model",
}
# Models that can host the UniFi Network application (consoles / controllers).
CONSOLE_PREFIXES = (
    "UDM",
    "UDR",
    "UDW",
    "UCG",
    "UCK",
    "UXG",
    "UNVR",
    "UDMA",
    "UDMPRO",
    "UCKG2",
    "UCKP",
    "UCG-",
    "UX",
    "EFG",
)


def local_ipv4() -> str | None:
    """The host address used for the default route (no packets are sent)."""
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.connect(("192.0.2.1", 9))
        return probe.getsockname()[0]
    except OSError:
        return None
    finally:
        probe.close()


def arp_macs() -> dict[str, str]:
    try:
        lines = open("/proc/net/arp").read().splitlines()[1:]
    except OSError:
        return {}
    return {p[0]: p[3] for p in (line.split() for line in lines) if len(p) >= 4}


def arp_neighbors(network: str | None) -> list[str]:
    """IPv4 neighbours the host has seen recently (Linux), limited to the scanned network."""
    try:
        lines = open("/proc/net/arp").read().splitlines()[1:]
    except OSError:
        return []
    net = ipaddress.IPv4Network(network, strict=False) if network else None
    result = []
    for line in lines:
        parts = line.split()
        if len(parts) >= 4 and parts[3] != "00:00:00:00:00:00":
            try:
                ip = ipaddress.IPv4Address(parts[0])
            except ValueError:
                continue
            if net is None or ip in net:
                result.append(str(ip))
    return result


def default_network() -> str | None:
    ip = local_ipv4()
    return str(ipaddress.IPv4Network(f"{ip}/24", strict=False)) if ip else None


class _Collector(asyncio.DatagramProtocol):
    def __init__(self):
        self.packets: list[tuple[bytes, str]] = []

    def datagram_received(self, data, addr):
        if len(self.packets) < 512:
            self.packets.append((data[:8192], addr[0]))


async def _udp(send, wait: float, *, bind_port=0, multicast=False) -> list[tuple[bytes, str]]:
    loop = asyncio.get_running_loop()
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    if multicast:
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 1)
        local = local_ipv4()
        if local:
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(local))
        try:
            membership = struct.pack(
                "4s4s", socket.inet_aton(SADP_GROUP), socket.inet_aton(local or "0.0.0.0")
            )
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, membership)
        except OSError:
            pass
    sock.bind(("0.0.0.0", bind_port))
    sock.setblocking(False)
    transport, protocol = await loop.create_datagram_endpoint(_Collector, sock=sock)
    try:
        for _ in range(2):  # UDP is lossy: send twice
            send(transport)
            await asyncio.sleep(wait / 2)
    finally:
        transport.close()
    return protocol.packets


# ------------------------------------------------------------------ Hikvision SADP


def parse_sadp(data: bytes, source: str) -> dict | None:
    try:
        root = ET.fromstring(data.decode("utf-8", "replace").strip())
    except ET.ParseError:
        return None
    if root.tag != "ProbeMatch":
        return None

    def text(tag):
        node = root.find(tag)
        value = (node.text or "").strip() if node is not None else ""
        return value[:128] or None

    serial = text("DeviceSN") or ""
    model = text("DeviceDescription") or (re.match(r"([A-Z0-9-]+)", serial) or [None])[0]
    return {
        "ip": text("IPv4Address") or source,
        "mac": (text("MAC") or "").lower().replace("-", ":") or None,
        "model": model,
        "serial": serial or None,
        "firmware": " ".join(filter(None, (text("SoftwareVersion"), text("DSPVersion")))) or None,
        "type": text("DeviceType"),
        "activated": (text("Activated") or "").lower() in ("true", "1"),
        "http_port": int(p) if (p := text("HttpPort")) and p.isdigit() else None,
        "via": "sadp",
    }


async def sadp_discover(wait: float = 3) -> list[dict]:
    probe = (
        '<?xml version="1.0" encoding="utf-8"?><Probe><Uuid>'
        f"{str(uuid.uuid4()).upper()}</Uuid><Types>inquiry</Types></Probe>"
    ).encode()
    try:
        packets = await _udp(
            lambda t: t.sendto(probe, (SADP_GROUP, SADP_PORT)),
            wait,
            bind_port=SADP_PORT,
            multicast=True,
        )
    except OSError:
        try:  # Port 37020 may be taken; replies to a random port still arrive.
            packets = await _udp(
                lambda t: t.sendto(probe, (SADP_GROUP, SADP_PORT)), wait, multicast=True
            )
        except OSError:
            return []
    found = {}
    for data, source in packets:
        item = parse_sadp(data, source)
        if item and item["ip"]:
            found[item["ip"]] = item
    return list(found.values())


async def switch_api_scan(network: str, per_host: float = 1.5, limit: int = 64) -> list[dict]:
    """Find Hikvision switches with the web IoT API by their login-challenge endpoint."""
    net = ipaddress.IPv4Network(network, strict=False)
    if net.num_addresses > 1024:
        raise ValueError("Scan at most a /22 network")
    hosts = [str(h) for h in net.hosts()]
    body = json.dumps({"data": {"username": "admin", "random": "10000000"}}, separators=(",", ":"))
    sem = asyncio.Semaphore(limit)
    found = []
    async with httpx.AsyncClient(timeout=per_host, trust_env=False, follow_redirects=False) as c:

        async def check(host):
            async with sem:
                try:
                    r = await c.post(
                        f"http://{host}{AUTH_INFO}",
                        content=body,
                        headers={"Content-Type": "application/json"},
                    )
                    data = r.json()
                except (httpx.HTTPError, ValueError):
                    return
                if isinstance(data, dict) and str(data.get("code", "")).startswith("0x"):
                    found.append({"ip": host, "via": "api", "switch_api": True})

        await asyncio.gather(*(check(h) for h in hosts))
    return found


# ------------------------------------------------------------------ UniFi


def parse_unifi(data: bytes, source: str) -> dict | None:
    if len(data) < 4 or data[0] not in (1, 2):
        return None
    length = struct.unpack(">H", data[2:4])[0]
    if length == 0:
        return None  # our own probe, looped back
    payload, info, pos = data[4 : 4 + length], {"ip": source}, 0
    while pos + 3 <= len(payload):
        kind, size = payload[pos], struct.unpack(">H", payload[pos + 1 : pos + 3])[0]
        value = payload[pos + 3 : pos + 3 + size]
        pos += 3 + size
        name = UNIFI_TLV.get(kind)
        if name == "mac" and size == 6:
            info["mac"] = ":".join(f"{b:02x}" for b in value)
        elif name == "ip_info" and size == 10:
            info.setdefault("mac", ":".join(f"{b:02x}" for b in value[:6]))
            # Keep the address that answered; multi-homed consoles list other interfaces too.
            reported = socket.inet_ntoa(value[6:10])
            if reported != source:
                info.setdefault("other_ips", []).append(reported)
        elif name == "uptime" and size == 4:
            info["uptime"] = struct.unpack(">I", value)[0]
        elif name:
            text = value.decode("utf-8", "replace").strip("\x00 ")[:128]
            if text:
                info.setdefault(name, text)
    if "mac" not in info:
        return None
    model = (info.get("model_short") or info.get("model") or "").upper()
    info["console"] = model.startswith(CONSOLE_PREFIXES)
    info["via"] = "unifi-discovery"
    return info


async def unifi_discover(wait: float = 3) -> list[dict]:
    try:

        def send(transport):
            for target in (("255.255.255.255", UNIFI_PORT), (UNIFI_GROUP, UNIFI_PORT)):
                transport.sendto(b"\x01\x00\x00\x00", target)

        packets = await _udp(send, wait)
    except OSError:
        return []
    found = {}
    for data, source in packets:
        item = parse_unifi(data, source)
        if item:
            found[item["mac"]] = item
    return list(found.values())


async def inform_check(hosts: list[str], per_host: float = 2) -> dict[str, bool]:
    """True when :8080/inform behaves like the UniFi Network application."""
    async with httpx.AsyncClient(timeout=per_host, trust_env=False, follow_redirects=False) as c:

        async def check(host):
            try:
                r = await c.post(f"http://{host}:8080/inform", content=b"")
                return host, r.status_code == 400
            except httpx.HTTPError:
                return host, False

        return dict(await asyncio.gather(*(check(h) for h in hosts)))


async def discover(network: str | None = None, scan: bool = True) -> dict:
    started = time.monotonic()
    network = network or default_network()
    tasks = [sadp_discover(), unifi_discover()]
    if scan and network:
        tasks.append(switch_api_scan(network))
    results = await asyncio.gather(*tasks, return_exceptions=True)
    sadp = results[0] if isinstance(results[0], list) else []
    unifi = results[1] if isinstance(results[1], list) else []
    api = results[2] if len(results) > 2 and isinstance(results[2], list) else []

    hikvision = {d["ip"]: d for d in sadp}
    for item in api:
        hikvision.setdefault(item["ip"], {"ip": item["ip"], "via": "api"})["switch_api"] = True
    # Candidate controllers: discovered consoles, plus the default gateway (.1) of the LAN.
    candidates = {d["ip"] for d in unifi if d.get("console")} | set(arp_neighbors(network))
    if network:
        candidates.add(str(next(ipaddress.IPv4Network(network, strict=False).hosts())))
    candidates -= set(hikvision)
    informs = await inform_check(sorted(candidates))
    controllers = []
    macs = arp_macs()
    for host, ok in informs.items():
        if not ok:
            continue
        device = next((d for d in unifi if d["ip"] == host), {})
        controllers.append(
            {
                "ip": host,
                "model": device.get("model") or device.get("model_short"),
                "hostname": device.get("hostname"),
                "mac": device.get("mac") or macs.get(host),
                "inform_url": f"http://{host}:8080/inform",
            }
        )
    for item in hikvision.values():
        model = item.get("model") or ""
        item["supported"] = bool(item.get("switch_api")) or model.startswith("DS-3E")
        item["kind"] = (
            "switch"
            if model.startswith("DS-3E") or item.get("switch_api")
            else (
                "recorder"
                if re.match(r"(DS|iDS)-[79]", model)
                else "camera"
                if re.match(r"(DS|iDS)-2", model)
                else "other"
            )
        )
    return {
        "network": network,
        "seconds": round(time.monotonic() - started, 1),
        "hikvision": sorted(hikvision.values(), key=lambda d: ipaddress.IPv4Address(d["ip"])),
        "unifi_devices": sorted(unifi, key=lambda d: ipaddress.IPv4Address(d["ip"])),
        "controllers": controllers,
        "errors": [type(r).__name__ for r in results if isinstance(r, BaseException)],
    }
