"""MikroTik RouterOS 7 vendor: read-only API, switch (port/FDB/neighbor) and UGW3 gateway."""

from switchbridge.core.config import Settings


def create_source(settings: Settings):
    from switchbridge.vendors.mikrotik.source import RouterOSSource

    return RouterOSSource(settings)


def target(settings: Settings) -> dict:
    from switchbridge.vendors.mikrotik.api import api_target

    return api_target(settings)
