import struct

from switchbridge.web.discovery import parse_sadp, parse_unifi

SADP = b"""<?xml version="1.0" encoding="UTF-8"?>
<ProbeMatch><Uuid>X</Uuid><Types>inquiry</Types><DeviceType>10692361</DeviceType>
<DeviceDescription>DS-3E1526P-EI</DeviceDescription>
<DeviceSN>DS-3E1526P-EI20230101AA0000000</DeviceSN><MAC>e0-ca-3c-00-00-01</MAC>
<IPv4Address>192.0.2.4</IPv4Address><SoftwareVersion>V3.0.5</SoftwareVersion>
<DSPVersion>build 231208</DSPVersion><Activated>true</Activated><HttpPort>80</HttpPort>
</ProbeMatch>"""


def test_parse_sadp():
    item = parse_sadp(SADP, "192.0.2.4")
    assert item["model"] == "DS-3E1526P-EI" and item["mac"] == "e0:ca:3c:00:00:01"
    assert item["firmware"] == "V3.0.5 build 231208" and item["activated"]
    assert parse_sadp(b"<Probe/>", "1.2.3.4") is None
    assert parse_sadp(b"not xml", "1.2.3.4") is None


def tlv(kind, value):
    return bytes([kind]) + struct.pack(">H", len(value)) + value


def test_parse_unifi():
    payload = (
        tlv(0x02, bytes.fromhex("942a6f000001") + bytes([192, 0, 2, 1]))
        + tlv(0x0B, b"gateway")
        + tlv(0x0C, b"UCG-Ultra")
        + tlv(0x03, b"4.1.13")
    )
    data = bytes([1, 0]) + struct.pack(">H", len(payload)) + payload
    item = parse_unifi(data, "192.0.2.1")
    assert item["mac"] == "94:2a:6f:00:00:01" and item["hostname"] == "gateway"
    assert item["console"] is True and item["firmware"] == "4.1.13"
    assert parse_unifi(b"\x01\x00\x00\x00", "192.0.2.9") is None
    multi = parse_unifi(data, "192.0.2.50")
    assert multi["ip"] == "192.0.2.50" and multi["other_ips"] == ["192.0.2.1"]
