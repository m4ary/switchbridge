<p align="center">
  <img src="docs/assets/banner.svg" alt="SwitchBridge" width="860">
</p>

<p align="center">
  <b>Bring third-party switches into UniFi Network.</b><br>
  Adopt Hikvision and MikroTik switches as native UniFi devices: live ports, clients, PoE and remote power-cycle.
</p>

<p align="center">
  <a href="https://github.com/m4ary/switchbridge/releases"><img src="https://img.shields.io/github/v/release/m4ary/switchbridge?sort=semver&label=release" alt="Release"></a>
  <a href="https://github.com/m4ary/switchbridge/actions/workflows/ci.yml"><img src="https://github.com/m4ary/switchbridge/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="https://github.com/m4ary/switchbridge/pkgs/container/switchbridge"><img src="https://img.shields.io/badge/ghcr.io-switchbridge-2496ed?logo=docker&logoColor=white" alt="Container image"></a>
  <a href="LICENSE"><img src="https://img.shields.io/github/license/m4ary/switchbridge" alt="License"></a>
  <img src="https://img.shields.io/endpoint?url=https%3A%2F%2Fraw.githubusercontent.com%2Fm4ary%2Fswitchbridge%2Ftraffic%2Fclones.json" alt="Clones">
  <img src="https://img.shields.io/endpoint?url=https%3A%2F%2Fraw.githubusercontent.com%2Fm4ary%2Fswitchbridge%2Ftraffic%2Fviews.json" alt="Visits">
</p>

<p align="center">
  <a href="#quick-start">Quick start</a> ·
  <a href="#supported-hardware">Supported hardware</a> ·
  <a href="#how-it-works">How it works</a> ·
  <a href="docs/hikvision.md">Hikvision guide</a> ·
  <a href="docs/mikrotik/README.md">MikroTik guide</a> ·
  <a href="docs/adding-a-vendor.md">Add a vendor</a>
</p>

---

## Overview

UniFi Network only manages Ubiquiti hardware. Networks often also contain switches from
other vendors (a Hikvision PoE switch for cameras, a MikroTik in the rack), and those stay
invisible: no ports, no clients, no topology.

**SwitchBridge** closes that gap. It reads each switch through its own management API and
presents it to your UniFi controller as a UniFi switch. The controller adopts it like any
other device, and you get one view of your whole network.

- **Native adoption.** Switches appear in *Devices*, on the topology map and in client lists.
- **Real data only.** Port status, speed, traffic, PoE and clients come from the switch; nothing is simulated.
- **Control from UniFi.** Power-cycle a PoE camera from the UniFi app (Hikvision).
- **Safe by default.** UniFi commands are observed before they are applied, uplinks are always protected.
- **Web manager.** Add switches, discover your network and watch adoption at `http://<host>:8099`.
- **Extensible.** Each vendor is a small, self-contained module.

## Supported hardware

| Capability | Hikvision EI series | MikroTik RouterOS 7 |
|---|:---:|:---:|
| Adoption and online status | ✓ | ✓ |
| Ports: link, speed, duplex, traffic | ✓ | ✓ |
| Clients per port (with VLAN) | ✓ | ✓ |
| LLDP neighbours and topology | ✓ | ✓ |
| PoE status and power per port | ✓ | — |
| PoE power-cycle from UniFi | ✓ | — |
| Port VLAN changes from UniFi | Preview | — |
| Gateway / WAN (UGW3) | — | ✓ |
| CPU and memory | — | ✓ |
| Managed from the web UI | ✓ | Configuration file |

**Hikvision models**

| Model | Appears in UniFi as | Status |
|---|---|---|
| DS-3E1526P-EI | USW 24 PoE | Verified |
| DS-3E1518P-EI | USW 16 PoE | Expected to work |
| DS-3E1510P-EI | US-8-150W | Expected to work |
| DS-3E1505P-EI | USW Lite 8 PoE | Expected to work |
| Other EI models | Matched by port count | Expected to work |

Tested a model? Please [send a model report](https://github.com/m4ary/switchbridge/issues/new?template=model-report.yml).

## Quick start

**Requirements:** Docker on an always-on Linux host in the same network as your switches
and your UniFi console.

```sh
curl -O https://raw.githubusercontent.com/m4ary/switchbridge/main/compose.web.yml
docker compose -f compose.web.yml up -d
docker compose -f compose.web.yml exec web cat /data/web-password
```

Open `http://<host>:8099` and sign in with that password.

1. **Discover** your network, then select **Use as controller** on the console running UniFi Network.
2. **Add** your switch, enter its admin password and select **Test connection**.
3. Set the **uplink port** and **Save**.
4. In UniFi Network, open **Devices** and select **Adopt**.

The switch is online within a minute. See the [Hikvision guide](docs/hikvision.md) for
details and troubleshooting, or the [MikroTik guide](docs/mikrotik/README.md) for RouterOS.

## How it works

<p align="center">
  <img src="docs/assets/how-it-works.svg" alt="Switches are read through their own APIs, emulated as UniFi devices and adopted by UniFi Network" width="860">
</p>

Each switch gets its own UniFi identity, adoption key and worker process, so one switch
never affects another. Commands sent by UniFi (such as a PoE power-cycle) are passed back to
the vendor module, which applies them only when you allow it.

### Control modes

| Mode | What happens when you act in UniFi |
|---|---|
| **Off** | Ignored |
| **Observe** *(default)* | Recorded in the switch's activity log; nothing changes |
| **Apply** | Carried out on the switch; uplink ports are always refused |

## Security

- Switch passwords are stored only in the data volume with owner-only permissions, and are never logged.
- The web manager requires a password and protects every change against cross-site requests.
- The container runs as an unprivileged user with a read-only filesystem and no capabilities.
- Keep port 8099 on your management network. See [SECURITY.md](SECURITY.md) to report a vulnerability.

## Documentation

| Topic | |
|---|---|
| Hikvision setup, field mapping, PoE and VLAN control | [docs/hikvision.md](docs/hikvision.md) |
| MikroTik setup, port mapping, gateway mode | [docs/mikrotik/README.md](docs/mikrotik/README.md) |
| Adding support for another vendor | [docs/adding-a-vendor.md](docs/adding-a-vendor.md) |
| Architecture and protocol notes | [docs/architecture.md](docs/architecture.md), [docs/protocol-research.md](docs/protocol-research.md) |
| Adoption, re-adoption and limitations | [docs/adoption.md](docs/adoption.md), [docs/limitations.md](docs/limitations.md) |

## Contributing

Contributions are welcome, especially **model reports** and **new vendors**. Start with
[CONTRIBUTING.md](CONTRIBUTING.md) and the [vendor guide](docs/adding-a-vendor.md).

```sh
uv sync --extra dev
.venv/bin/pytest -q
.venv/bin/ruff check . && .venv/bin/ruff format --check .
```

## Acknowledgements

SwitchBridge builds on [unifi-simulator](https://github.com/MartinDejmal/unifi-simulator)
by Martin Dejmal, which implemented the UniFi device protocol and the MikroTik module.

## License

[MIT](LICENSE). See the [changelog](CHANGELOG.md) for release history.

<sub>SwitchBridge is an independent project and is not affiliated with or endorsed by Ubiquiti, Hikvision or MikroTik. UniFi is a trademark of Ubiquiti Inc.</sub>
