"""Hikvision smart-managed (EI) switch vendor: web API reads, PoE and VLAN control."""

from switchbridge.core.config import Settings


def create_source(settings: Settings):
    from switchbridge.vendors.hikvision.source import HikvisionSource

    return HikvisionSource(settings)


def target(settings: Settings) -> dict:
    return {"host": settings.hik_host, "https": settings.hik_https}
