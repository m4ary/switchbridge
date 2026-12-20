"""Explicit device profiles; a device's class is never inferred from its address."""

from dataclasses import dataclass


@dataclass(frozen=True)
class DeviceProfile:
    name: str
    model: str
    display: str
    version: str
    required_version: str
    max_speeds: tuple[int, ...]
    kind: str = "switch"
    poe_ports: tuple[int, ...] = ()
    validated: bool = True  # Adoption observed against a real controller.

    @property
    def port_count(self) -> int:
        return len(self.max_speeds)


PROFILES = {
    "us8-experimental": DeviceProfile(
        "us8-experimental", "US8", "UniFi Switch 8", "4.3.28.11361", "5.4.0", (1000,) * 8
    ),
    "usw-pro24-experimental": DeviceProfile(
        "usw-pro24-experimental",
        "US24PRO2",
        "UniFi Switch Pro 24",
        "6.6.61.15153",
        "5.13.10",
        (1000,) * 24 + (10000,) * 2,
    ),
    "ugw3-experimental": DeviceProfile(
        "ugw3-experimental",
        "UGW3",
        "UniFi Security Gateway",
        "4.4.57.5578372",
        "5.4.0",
        (),
        "gateway",
    ),
}

# PoE-capable switch profiles matched to Hikvision EI port layouts (copper + SFP).
# Model codes follow the UniFi device inform model; adoption is not yet validated
# for these, so the web UI labels them experimental and offers a validated fallback.
_GEN2 = "6.6.61.15153"
PROFILES |= {
    "usw-lite-8-poe-experimental": DeviceProfile(
        "usw-lite-8-poe-experimental",
        "USL8LP",
        "USW Lite 8 PoE",
        _GEN2,
        "5.13.10",
        (1000,) * 8,
        poe_ports=(1, 2, 3, 4),
        validated=False,
    ),
    "us8-150w-experimental": DeviceProfile(
        "us8-150w-experimental",
        "US8P150",
        "UniFi Switch 8 150W",
        "4.3.28.11361",
        "5.4.0",
        (1000,) * 10,
        poe_ports=tuple(range(1, 9)),
        validated=False,
    ),
    "usw-16-poe-experimental": DeviceProfile(
        "usw-16-poe-experimental",
        "USL16P",
        "USW 16 PoE",
        _GEN2,
        "5.13.10",
        (1000,) * 18,
        poe_ports=tuple(range(1, 17)),
        validated=False,
    ),
    "usw-24-poe-experimental": DeviceProfile(
        "usw-24-poe-experimental",
        "USL24P",
        "USW 24 PoE",
        _GEN2,
        "5.13.10",
        (1000,) * 26,
        poe_ports=tuple(range(1, 25)),
        validated=False,
    ),
    "usw-pro-24-poe-experimental": DeviceProfile(
        "usw-pro-24-poe-experimental",
        "US24PRO",
        "USW Pro 24 PoE",
        _GEN2,
        "5.13.10",
        (1000,) * 24 + (10000,) * 2,
        poe_ports=tuple(range(1, 25)),
        validated=False,
    ),
}

# Hikvision smart-managed (EI) switch -> closest UniFi model by port layout and PoE.
# "fallback" is a validated profile with the same or larger port count (no PoE detail).
HIKVISION_MODELS = {
    "DS-3E1505P-EI": ("usw-lite-8-poe-experimental", "us8-experimental"),
    "DS-3E1510P-EI": ("us8-150w-experimental", "usw-pro24-experimental"),
    "DS-3E1518P-EI": ("usw-16-poe-experimental", "usw-pro24-experimental"),
    "DS-3E1526P-EI": ("usw-24-poe-experimental", "usw-pro24-experimental"),
}


def recommend(model: str | None, port_count: int | None = None) -> dict:
    """Recommended and validated-fallback profile for a Hikvision model or port count."""
    key = (model or "").upper().split("(")[0].strip()
    if key in HIKVISION_MODELS:
        best, fallback = HIKVISION_MODELS[key]
    else:
        fits = [
            p for p in PROFILES.values() if p.kind == "switch" and p.port_count >= (port_count or 0)
        ]
        fits.sort(key=lambda p: (p.port_count, not p.poe_ports))
        best = fits[0].name if fits else "usw-pro24-experimental"
        valid = [p for p in fits if p.validated]
        fallback = valid[0].name if valid else "usw-pro24-experimental"
    return {"recommended": best, "fallback": fallback}


def profile(name: str) -> DeviceProfile:
    try:
        return PROFILES[name]
    except KeyError:
        raise ValueError("Unsupported device profile") from None
