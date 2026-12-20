<p align="center">
  <img src="docs/assets/banner.svg" alt="SwitchBridge: your Hikvision and MikroTik switches, inside UniFi Network" width="860">
</p>

<p align="center">
  <a href="https://github.com/m4ary/switchbridge/actions/workflows/ci.yml"><img src="https://github.com/m4ary/switchbridge/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="https://github.com/m4ary/switchbridge/actions/workflows/docker.yml"><img src="https://github.com/m4ary/switchbridge/actions/workflows/docker.yml/badge.svg" alt="Docker image"></a>
  <a href="https://github.com/m4ary/switchbridge/releases"><img src="https://img.shields.io/github/v/release/m4ary/switchbridge?sort=semver" alt="Release"></a>
  <img src="https://img.shields.io/badge/python-3.12%2B-3776ab" alt="Python 3.12+">
  <img src="https://img.shields.io/badge/arch-amd64%20%7C%20arm64-555" alt="amd64 | arm64">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-green" alt="MIT"></a>
</p>

**SwitchBridge makes third-party switches show up in UniFi Network as UniFi switches.**
It reads each real switch over its own API and speaks the UniFi *device* protocol to your
controller, so the switch is adopted, appears on the device list and topology, and reports
live ports, traffic, PoE and connected clients. For Hikvision it also carries some UniFi
actions back to the switch: **PoE power-cycle** from the UniFi app.

Supported today: **Hikvision** smart-managed (EI) switches and **MikroTik** RouterOS 7.
The vendor layer is small and pluggable: [add your own](docs/adding-a-vendor.md).

> Not affiliated with, endorsed by or supported by Ubiquiti, Hikvision or MikroTik.
> UniFi is a trademark of Ubiquiti Inc. This is an independent interoperability project;
> keep a way to reach your switches that does not depend on it.

## How it works

```mermaid
flowchart LR
    subgraph LAN
      HS[Hikvision switch<br/>web API] 
      MT[MikroTik<br/>RouterOS API]
    end
    subgraph SwitchBridge
      V1[vendors/hikvision] --> S[(common snapshot)]
      V2[vendors/mikrotik] --> S
      S --> E[UniFi device emulator<br/>one per switch]
      W[Web manager :8099] --> E
    end
    HS <--> V1
    MT <--> V2
    E <-->|inform :8080<br/>AES, adoption| C[UniFi Network<br/>controller]
    C -. power-cycle / port config .-> E -. apply .-> V1
```

Each switch gets its own emulated UniFi identity (MAC, adoption key, state). The emulator
sends what the switch really reports; nothing is invented. Commands from UniFi are only
applied when you allow it, per switch.

## Features

| | Hikvision EI | MikroTik RouterOS 7 |
|---|:---:|:---:|
| Adopt into UniFi Network, online/offline status | ✅ | ✅ |
| Ports: link, speed, duplex, traffic and packet counters | ✅ | ✅ |
| Connected clients per port (MAC table, VLAN) | ✅ | ✅ (with ARP/DHCP names) |
| LLDP neighbours / topology | ✅ when the switch reports them | ✅ |
| PoE status and power per port | ✅ | — |
| **PoE power-cycle from UniFi** | ✅ verified | — |
| Port VLAN from UniFi | 🧪 experimental (observe first) | — read-only by design |
| Gateway (UGW3) role with WAN | — | ✅ |
| CPU, memory, temperature | — not in the switch API | ✅ CPU and memory |
| Web manager, LAN discovery | ✅ | CLI and Compose |

Common to all vendors: AES-CBC/GCM inform, persisted identities, firmware hold (UniFi
shows the switch as up to date), one isolated worker process per switch.

## Quick start (Hikvision, web manager)

Requirements: Docker on an always-on Linux host in the same LAN as the switch and the
UniFi controller (x86-64 or ARM64, e.g. a Raspberry Pi 4/5).

```sh
curl -O https://raw.githubusercontent.com/m4ary/switchbridge/main/compose.web.yml
docker compose -f compose.web.yml up -d
docker compose -f compose.web.yml exec web cat /data/web-password
```

Open `http://<host>:8099`, sign in, then:

1. **Discover** scans your LAN. Click **Use as controller** on the console that runs
   UniFi Network, and **Add** on your Hikvision switch.
2. Enter the switch admin password, **Test connection**, pick the uplink port, **Save**.
3. In UniFi Network → Devices, click **Adopt**. The card turns *Adopted · Online*.

If **Test connection** says access is denied, add the host's IP to the switch's
management access list. Details: [Hikvision guide](docs/hikvision.md).

The image is `ghcr.io/m4ary/switchbridge` (tags `latest`, `1`, `1.0`, `1.0.0`) for
`linux/amd64` and `linux/arm64`.

## MikroTik

MikroTik uses environment configuration and Compose rather than the web manager; it is the
original backend of this project. Start with the [MikroTik guide](docs/mikrotik/README.md),
then [RouterOS setup](docs/mikrotik/routeros.md) and [port mapping](docs/mikrotik/routeros-mapping.md).

## Models

| Hikvision | Shown in UniFi as | Fallback (validated) |
|---|---|---|
| DS-3E1505P-EI | USW Lite 8 PoE | US-8 |
| DS-3E1510P-EI | US-8-150W | USW Pro 24 |
| DS-3E1518P-EI | USW 16 PoE | USW Pro 24 |
| DS-3E1526P-EI | USW 24 PoE ✅ adopted and in daily use | USW Pro 24 |
| other EI models | chosen by port count | USW Pro 24 |

## Documentation

- [Hikvision guide](docs/hikvision.md): setup, field mapping, PoE and VLAN control, limits
- [MikroTik guide](docs/mikrotik/README.md)
- [Adding a vendor](docs/adding-a-vendor.md)
- [Architecture](docs/architecture.md) and [protocol notes](docs/protocol-research.md)
- [Adoption and re-adoption](docs/adoption.md), [limitations](docs/limitations.md)
- [Security](SECURITY.md), [contributing](CONTRIBUTING.md), [changelog](CHANGELOG.md)

## Development

```sh
uv sync --extra dev
.venv/bin/pytest -q
.venv/bin/ruff check . && .venv/bin/ruff format --check .
.venv/bin/switchbridge web          # web manager on :8099 (data in $SWITCHBRIDGE_WEB_DATA)
.venv/bin/switchbridge sample       # print a synthetic inform payload, no network
```

The test suite never contacts real switches or controllers.

## Credits

SwitchBridge started as a fork of
[MartinDejmal/unifi-simulator](https://github.com/MartinDejmal/unifi-simulator), which
built the UniFi device protocol, adoption flow and the MikroTik backend. The Hikvision
vendor, web manager, discovery, controller actions and vendor layout were added here.
Both are MIT licensed.
