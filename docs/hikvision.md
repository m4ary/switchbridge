# Hikvision smart-managed (EI) switches

SwitchBridge reads Hikvision DS-3E15xx-EI switches through the same web API their own web
interface uses, and presents each one to UniFi Network as a UniFi switch.

Tested with a **DS-3E1526P-EI**, firmware **V3.0.5 build 231208**, adopted by a UniFi
Express. Other EI models with the same web interface should work; please report results.

## Before you start

- **No SNMP, no API keys.** EI switches only have the web interface and its `admin` user.
  SwitchBridge signs in like the browser does (salted PBKDF2 challenge) and keeps one
  session open. It backs off for 5 minutes after a rejected password, and 15 minutes if the
  switch reports the account locked, so a wrong password cannot lock you out.
- **Management access list.** Many EI switches answer only the IPs on their management
  allow-list. If **Test connection** reports *access denied* or the switch does not answer
  at all, add the SwitchBridge host's IP there.
- **Host networking.** The web manager uses `network_mode: host` so discovery (SADP
  multicast, UniFi broadcast on UDP 10001) works. It listens on port 8099.

## Set up

1. `docker compose -f compose.web.yml up -d`, then read the password with
   `docker compose -f compose.web.yml exec web cat /data/web-password`.
2. Open `http://<host>:8099` → **Discover**. Pick the controller that runs UniFi Network,
   then **Add** the switch. The model, recommended profile and address are filled in.
3. Enter the admin password, **Test connection**, and set **Uplink port(s)**: the port
   towards your router or UniFi switch. Uplink ports are never changed from UniFi, and the
   MACs learned on them are not listed as clients.
4. **Save**. In UniFi Network → Devices, **Adopt** the new switch.

The password is stored only in `/data/secrets/<id>` (mode 0600) inside the data volume.

## What UniFi sees

| UniFi field | Hikvision source |
|---|---|
| Model, name, firmware | profile model; `GetSwitchSumInfo.deviceName`; firmware hold (see below) |
| IP address | a placeholder in 198.18.0.0/15, or **IP shown in UniFi**; never the switch's own address |
| Uptime | `GetSwitchSumInfo.deviceUpTime` |
| Port up, speed, duplex, enabled | `SearchPortStatus`: `lnkSta`, `rate`, `dx`, `en` |
| Port bytes and packets | `SearchPortStatistics`: `recvBytes`, `sendBytes`, `recvPackets`, `sendPackets` |
| PoE enabled and watts per port | `SearchPortPoeInfo`, `SearchPortStatus.poePow` |
| Total PoE / budget | `GetSwitchSumInfo.currentPoePower`, `maxPower` |
| Clients per port, VLAN | MAC address table (uplink and the switch's own MAC excluded) |
| Neighbours | `SearchLLDPNeighbor` when the switch reports LLDP |

The `rate` field is a code, not Mbps: 0 auto, 1 = 10M, 3 = 100M, 4 = 1000M (from the
switch's own UI). **Not available** from EI firmware: CPU, memory, temperature, fan.
UniFi shows those as empty.

## Control from UniFi

Each switch has a **UniFi control** mode in the web manager:

| Mode | Behaviour |
|---|---|
| Off | UniFi commands are ignored |
| Observe (default) | Commands are recorded in `state/<id>/controller-*.json` and the Activity tab, nothing changes |
| Apply | Supported commands are carried out on the switch |

- **PoE power-cycle** (verified): the port's PoE is switched off for 5 seconds, then on.
  Only PoE ports, never uplink ports.
- **Port VLAN / PoE mode** (experimental): UniFi sends port settings in its config push.
  The first push after start is only a baseline; afterwards only ports that *changed* in
  UniFi are applied, so settings already on the switch are not overwritten. Uplink ports
  are refused. VLANs missing on the switch are created first.

UniFi owns port configuration: it cannot learn VLANs from a switch. To make UniFi show a
VLAN that is already on the switch, create the network (VLAN ID) in UniFi and set the same
native/tagged VLANs on those ports in the Port Manager, with control on **Observe** first.
Check the recorded sample, then switch to **Apply**.

The web manager also has direct per-port buttons (power-cycle, PoE on/off, VLAN) that work
regardless of the UniFi control mode.

## Firmware hold

There is no UniFi firmware to install, so the emulator reports a version UniFi accepts:

- Leave **Firmware shown in UniFi** empty: when you click **Update** in UniFi (or
  auto-update runs), the requested version is recorded as installed, and UniFi then shows
  the switch as up to date.
- Or type the version UniFi offers, and it is reported from the start.

## Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `unexpected-response, 0x00100007` | Request body rejected; update SwitchBridge (the switch needs compact JSON) |
| `access-denied` or no answer | Add the host to the switch management access list |
| `authentication-failed`, then a wait | Wrong password; fix it in the edit form, retry after the back-off |
| *Ready to adopt* never appears | Wrong controller inform URL, or port 8080 blocked to the controller |
| UniFi: *Multiple devices are using the same IP address* | Update SwitchBridge, or set **IP shown in UniFi** to an unused address: the emulated switch was reporting the physical switch's IP |
| Adopted, then *offline* | The switch is not answering; see the card's switch error |
