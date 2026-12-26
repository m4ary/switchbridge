# Changelog

## 1.0.1

### Fixed
- The web manager no longer reports the physical switch's IP for the emulated switch, which
  made UniFi raise "Multiple devices are using the same IP address". The default is now a
  stable per-device placeholder address; **IP shown in UniFi** still overrides it.
- An adopted switch no longer shows as offline between normal UniFi check-ins, which can be
  more than a minute apart. The limit is now 3 minutes.

### Changed
- Updated dependencies (httpx 0.29, pydantic 2.14.4) and GitHub Actions.
- Dependabot groups its updates into one pull request per ecosystem.

## 1.0.0

First SwitchBridge release.

### Added
- **Hikvision vendor** for smart-managed (EI) switches: web API login (PBKDF2
  challenge) with lockout-safe back-off, ports, speed, duplex, counters, PoE per port,
  MAC table clients with VLAN, LLDP neighbours.
- **Controller actions** for Hikvision with off / observe / apply modes: PoE
  power-cycle from UniFi (verified), port VLAN and PoE changes (experimental), uplink
  protection, recorded samples.
- **Web manager** on port 8099: add and edit switches, adoption status, per-port
  power-cycle / PoE / VLAN, clients, neighbours and activity, password login.
- **LAN discovery**: Hikvision SADP and web-API scan, UniFi device discovery and
  controller detection.
- **Firmware hold**: UniFi shows emulated switches as up to date.
- UniFi PoE switch profiles (USW Lite 8 PoE, US-8-150W, USW 16 PoE, USW 24 PoE,
  USW Pro 24 PoE) and Hikvision model recommendations.
- Multi-arch Docker image (`linux/amd64`, `linux/arm64`) on GHCR, CI and release workflows.

### Changed
- Project renamed from `mtunifi` to **SwitchBridge** (`switchbridge` package and CLI,
  `SWITCHBRIDGE_*` environment variables) and reorganised into `core/`, `web/` and
  `vendors/<name>/`.
- Vendor errors share `SourceError`; failures are logged as `source_failure`.

### Inherited
- UniFi device protocol (TNBU, AES-CBC/GCM, zlib), adoption and identity persistence,
  and the MikroTik RouterOS 7 backend from
  [MartinDejmal/unifi-simulator](https://github.com/MartinDejmal/unifi-simulator).
