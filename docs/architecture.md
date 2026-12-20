# Architecture

```mermaid
flowchart LR
    subgraph vendors
      H[hikvision: web API client, ControllerBridge]
      M[mikrotik: RouterOS API, FDB/ARP/DHCP, neighbors, UGW3 WAN]
      Y[synthetic: lab scenario file]
    end
    H & M & Y --> R[core/sources.py registry] --> E[core/emulator.py inform loop]
    E <--> P[core/protocol.py TNBU, AES-CBC/GCM, zlib] <-->|HTTP POST /inform| C[UniFi Network]
    S[core/storage.py identity, key, state] <--> E
    W[web/app.py manager :8099] -->|one worker process per switch| F[core/fleet.py]
    F --> E
    D[web/discovery.py SADP, UniFi UDP 10001] --> W
```

| Path | Role |
|---|---|
| `core/config.py` | Validated settings; every field is also `SWITCHBRIDGE_<FIELD>` |
| `core/protocol.py`, `core/transport.py` | Bounded binary codec; controller address handling |
| `core/emulator.py` | Inform loop, adoption state machine, firmware hold, passes controller commands to the vendor |
| `core/storage.py` | Per-device identity and adoption key: exclusive lock, atomic mode-0600 writes |
| `core/snapshot.py` | Vendor-neutral models (`DeviceSnapshot`, `PhysicalPort`, clients, neighbors) and the UniFi port/client payload |
| `core/profiles.py` | UniFi model profiles (model code, firmware, port slots, PoE ports) and model recommendations |
| `core/sources.py` | Vendor registry: `telemetry_source` → `vendors/<name>` |
| `core/errors.py` | `SourceError`, base for vendor errors with fixed, non-secret codes |
| `core/clients.py` | MAC validation and continuous client observation time |
| `core/fleet.py` | Supervises one isolated emulator process per device |
| `core/scenario.py` | Synthetic lab source with hot reload |
| `vendors/hikvision/` | EI web API (login, paging, read/write allow-lists), collection, PoE/VLAN `ControllerBridge` |
| `vendors/mikrotik/` | RouterOS API, port mapping, FDB/ARP/DHCP clients, neighbor evidence, UGW3 WAN |
| `web/app.py`, `web/static/` | Web manager: devices, adoption status, per-port actions, auth |
| `web/discovery.py` | LAN discovery of Hikvision devices and UniFi consoles |

Each emulated device has its own MAC, adoption key, state directory and process, so one
failing switch never affects another. Vendors return `None` for anything the switch does
not report; nothing is guessed. Adding a vendor: [adding-a-vendor.md](adding-a-vendor.md).

## Protocol and state details

`transport.py` resolves the controller's IPv4 address for the device-side JSON inform_url.
UniFi 10.6.106 rejects a DNS hostname in that field during adoption. The actual HTTP URL,
TLS hostname and stored controller binding retain the configured DNS name, allowing
Docker DNS updates without binding an identity permanently to a transient container IP.

The private adoption key is issued by the controller and persisted. No TLS/SSH device
keypair is generated because the implemented outbound protocol does not use one.
The public bootstrap constant is used only before receiving a private key. There is
no key downgrade fallback on HTTP errors. The explicit `reset-adoption` command or
a private-key `setdefault` clears adoption metadata while retaining MAC and controller
binding; the next inform uses bootstrap again. HTTP redirects and proxy-environment routing are disabled
for inform traffic; HTTPS uses normal certificate validation. A trusted private CA can
be installed in the runtime trust store; never disable certificate verification.

RouterOS collection separates logical and physical interfaces and records unavailable
fields rather than guessed values. FDB attachment uses bridge/MAC/VID identity and
explicit physical mapping; `None` versus empty client inventories preserves unavailable
versus authoritative empty FDB. A source gap clears observation timing; MAC tables
are omitted on FDB failure while port informs continue. Neighbor inventories similarly
distinguish unavailable from empty, retaining partial invalid evidence diagnostically.
See `mikrotik/topology.md` for provenance and conservative export rules. One Emulator/Store per device isolates keys,
controller state, collectors and reconnect handling. `core/fleet.py` validates a bounded
JSON inventory and supervises an independent instance of the normal CLI per device.
It labels logs, isolates startup/crash/retry behavior, aggregates read-only diagnostics
and stops workers on signals. Separate Compose services are the default two-device
lab deployment; inventory CLI is an alternative. See `mikrotik/multi-device.md`.
Persisted profile/RouterOS-host bindings prevent accidental identity reassignment;
legacy controller-bound states are recognized as US8. Private keys never enter inventory.

The scenario file is mounted as part of a read-only directory. Invalid runtime edits
retain the last valid in-memory scenario; invalid initial configuration fails startup.
Counter state is per-process and resets with device uptime on restart; it never changes
the persistent adoption identity. A separate atomic `telemetry.json` stores the latest
generated diagnostic snapshot without copying adoption keys into it. In RouterOS mode
this holds normalized observations, freshness, warnings and source error codes; it
never stores the API password. Required polling failure suppresses informs and keeps
the previous observation only for diagnosis, preserving the adoption key. RouterOS
uptime accompanies real counters, including after emulator restarts and device resets.

State does not persist raw controller configuration. CLI health checks recent valid
protocol exchange, selected-source freshness and last-error status, not controller UI state.
Health does not probe
the controller or start/change identity. No inbound application endpoint is exposed.
