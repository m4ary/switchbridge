"""Vendor registry: maps a configured telemetry source to the vendor package that serves it.

A vendor package (``switchbridge.vendors.<name>``) exposes two functions:

* ``create_source(settings) -> TelemetrySource``
* ``target(settings) -> dict``: the non-secret address shown in diagnostics.

See docs/adding-a-vendor.md.
"""

import importlib
from typing import Protocol

from switchbridge.core.config import Settings
from switchbridge.core.scenario import SyntheticSource

# telemetry_source value -> vendor package. "routeros" is MikroTik's OS name.
VENDORS = {
    "routeros": "switchbridge.vendors.mikrotik",
    "hikvision": "switchbridge.vendors.hikvision",
}


class TelemetrySource(Protocol):
    status: str
    last_summary: dict | None

    async def collect(self, now: float, device_mac: str) -> dict: ...


def vendor(name: str):
    return importlib.import_module(VENDORS[name])


def create_source(settings: Settings) -> TelemetrySource:
    if settings.telemetry_source == "synthetic":
        return SyntheticSource(settings.synthetic_file)
    return vendor(settings.telemetry_source).create_source(settings)


def source_target(settings: Settings) -> dict:
    if settings.telemetry_source == "synthetic":
        return {}
    return vendor(settings.telemetry_source).target(settings)
