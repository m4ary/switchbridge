"""Vendor-neutral wired-client helpers: address validation and observed-time tracking."""

import ipaddress
import re
from dataclasses import replace

from switchbridge.core.snapshot import DeviceSnapshot


def mac_address(value: str | None) -> str | None:
    if value and re.fullmatch(r"(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}", value):
        raw = bytes.fromhex(value.replace(":", ""))
        if not raw[0] & 1 and any(raw):
            return value.lower()
    return None


def ipv4(value: str | None) -> str | None:
    try:
        address = ipaddress.IPv4Address(value)
        if not (
            address.is_multicast
            or address.is_unspecified
            or address.is_loopback
            or int(address) == 2**32 - 1
        ):
            return str(address)
    except (ValueError, TypeError):
        pass
    return None


class ClientTracker:
    """Continuous FDB observation time; missing rows expire on a complete successful poll."""

    def __init__(self):
        self._seen = {}

    def clear(self):
        self._seen.clear()

    def observe(self, snapshot: DeviceSnapshot, now: float) -> DeviceSnapshot:
        inventory = snapshot.wired
        if inventory is None or inventory.clients is None:
            self.clear()
            return snapshot
        seen, clients = {}, []
        for client in inventory.clients:
            key = (client.bridge, client.mac, client.vlan, client.interface)
            if client.attachment == "physical":
                seen[key] = self._seen.get(key, now)
                client = replace(client, observed_uptime_seconds=max(0, int(now - seen[key])))
            clients.append(client)
        self._seen = seen
        return replace(snapshot, wired=replace(inventory, clients=tuple(clients)))
