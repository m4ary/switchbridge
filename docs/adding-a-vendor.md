# Adding a vendor

A vendor is a small package that reads one brand of switch and fills in a common
`DeviceSnapshot`. Everything UniFi-related (protocol, encryption, adoption, identity,
firmware hold, web manager, discovery) is shared, so a new vendor is typically a few
hundred lines plus tests. Hikvision is about 800 lines including PoE and VLAN control.

```
src/switchbridge/
  core/                 shared: protocol, emulator, config, snapshot, profiles, sources
  web/                  web manager and LAN discovery
  vendors/
    hikvision/          __init__.py  api.py  source.py
    mikrotik/           __init__.py  api.py  source.py  clients.py  neighbors.py  gateway.py  values.py
    yourvendor/         <- new
```

## 1. Read the switch: `api.py`

Write a small client for the switch's API (HTTP, SSH, SNMP, ...). Rules the existing
vendors follow:

- **Read-only by default.** Keep an explicit allow-list of the calls you make; writes go in
  a separate, smaller allow-list.
- **Errors carry fixed codes only.** Subclass `SourceError` and never put device messages,
  URLs or passwords in the message:

  ```python
  from switchbridge.core.errors import SourceError


  class AcmeError(SourceError):
      label = "Acme"

      def public(self) -> dict:
          hints = {"authentication-failed": "Check the switch password file"}
          return {
              "code": self.code,
              "stage": self.stage,
              "hint": hints.get(self.code, "Check switch reachability"),
          }
  ```

- **Passwords come from a file** (`*_password_file`), read at login, never logged.
- **Back off** after authentication failures so the switch never locks the account.

## 2. Build a snapshot: `source.py`

Convert what you read into `switchbridge.core.snapshot` types:

| Type | Fill in |
|---|---|
| `DeviceHealth` | version, uptime, optional CPU/memory/board |
| `PhysicalPort` | `port_idx` (1-based, front-panel order), `name`, `up`, `enabled`, `speed_mbps`, `full_duplex`, `rx_bytes`/`tx_bytes`, optional packets and PoE fields, `is_uplink` |
| `ClientInventory` / `WiredClient` | MACs learned per port (`attachment="physical"`), optional VLAN, IP, hostname |
| `NeighborInventory` | LLDP/CDP neighbours, if the switch reports them |

Use `None` for anything the switch does not report; never guess. Then expose a source
object with this shape (`core.sources.TelemetrySource`):

```python
class AcmeSource:
    def __init__(self, settings: Settings):
        self.status = "unavailable"      # "active", "degraded" or "unavailable"
        self.last_summary = None         # dict shown in the web manager / telemetry.json

    async def collect(self, now: float, device_mac: str) -> dict:
        snapshot = ...                   # poll the switch (respect a poll interval)
        snapshot = self._clients.observe(snapshot, now)   # core.clients.ClientTracker
        self.last_summary = {"source": "acme", "status": self.status, ...}
        return unifi_snapshot(snapshot, port_count=profile(settings.profile).port_count)

    # Optional: UniFi commands (cmd / setparam). Absent means commands are ignored.
    async def handle_controller(self, body: dict): ...
```

`collect` returns the UniFi port/client payload, or raises your `SourceError`; the emulator
then reports the switch as unreachable while keeping the device adopted. Look at
`vendors/hikvision/source.py` for a complete, compact example, including counter-reset
detection and poll back-off.

## 3. Register it

`vendors/acme/__init__.py`:

```python
from switchbridge.core.config import Settings


def create_source(settings: Settings):
    from switchbridge.vendors.acme.source import AcmeSource

    return AcmeSource(settings)


def target(settings: Settings) -> dict:  # non-secret, for diagnostics
    return {"host": settings.acme_host}
```

Then in `core/`:

1. `sources.py`: add `"acme": "switchbridge.vendors.acme"` to `VENDORS`.
2. `config.py`: add `"acme"` to `telemetry_source`, your settings (`acme_host`,
   `acme_password_file`, ...; every field is also an environment variable
   `SWITCHBRIDGE_ACME_HOST`), return the host from `bound_host`, and validate required
   fields in the model validator.
3. `storage.py`: allow `"acme"` where observed sources are listed (`load_telemetry`).

## 4. Pick UniFi models

UniFi decides the port layout from the model code. Choose an existing profile in
`core/profiles.py` with the same port count (copper + SFP) and PoE ports, or add one.
Profiles marked `validated=False` are offered as experimental with a validated fallback.
If your vendor has a model list, add a map like `HIKVISION_MODELS` so the web manager can
recommend a profile.

## 5. Controller actions (optional)

UniFi sends power-cycle as a `cmd` and port settings as `switch.port.N.*` lines in
`system_cfg`. `vendors/hikvision/source.py` (`ControllerBridge`) shows the safe pattern:

- three modes, **off / observe / apply**, defaulting to observe;
- record samples of what UniFi sent before acting on them;
- the first config push is a baseline; only apply ports that changed afterwards;
- refuse uplink ports;
- never let an action failure break the inform loop.

## 6. Web manager and discovery (optional)

The web manager currently creates Hikvision devices (`web/app.py`: `DeviceConfig`,
`Manager.settings`). To manage your vendor there, add a `vendor` field and map it to your
settings. Discovery (`web/discovery.py`) can add a probe for your brand next to SADP.

## 7. Tests

Add `tests/unit/test_acme.py` with a fake switch (see `FakeSwitch` in
`tests/unit/test_hikvision.py`): parsing, a full collect, login failure and back-off, and
each controller action in observe and apply mode. Tests must never contact real devices.

```sh
.venv/bin/pytest -q && .venv/bin/ruff check . && .venv/bin/ruff format --check .
```

Open a pull request with the model and firmware you tested, and what UniFi showed.
