# MikroTik validation log (upstream)

> Validation history of the upstream MikroTik backend, kept for reference.

## RUBIK standalone deployment package — 2026-10-16

The user confirmed the dual-role deployment working and requested an agent handoff
for RUBIK at `/mnt/appdata/containers/unifi-emulator`. They explicitly confirmed a
**different production controller**. The new `deploy/rubik` package therefore uses
fresh identities, three per-device bind state directories, two file secrets, a
pinned local image/source revision and a required external Docker network with
three explicitly selected IPs. No test adoption keys or lab controller are migrated.
The handoff leaves undisclosed controller URL/network/IP allocation to the deploying
agent's inspection on RUBIK and records cutover, acceptance, backup and rollback.

Compose validation checked all three profiles, actual advertised/network address
agreement, distinct bind paths, fixed MikroTik targets, default WAN `ether1`, shared
RB secret, read-only root, UID 10001 and no published ports. Each of the nine
required deployment variables was separately omitted and configuration failed as
expected. Compose normalizes `create_host_path: false` to an empty bind map; the
check accounts for that representation rather than assuming the key stays present.

An actual standalone Compose smoke copied the shipped file to a temporary appdata
layout, with private secret files and three bind directories prepared for UID/GID
10001. It used the existing production image (application/Dockerfile unchanged), a
disposable bridge, two native API fixture peers and an encrypted HTTP peer. Only
fixture target addresses/ports and inform cadence were overridden. All three
pre-start probes succeeded without creating identity files. Starting the services
created three distinct MACs/keys, then forced recreation retained each key/MAC and
resumed GCM. US8/CRS preserved 8/26 slot tables, UGW3 preserved actual fixture WAN
bytes, advertised IPs matched container IPs, and all three diagnose/health commands
passed. Temporary containers/network/image tag and fixture state were cleaned.

Ruff lint/format and diff checks passed. Application source, dependencies and lockfile
were unchanged; the earlier full-suite results below were not rerun for this
configuration/documentation-only package. No RUBIK connection, real MikroTik read,
production controller adoption or final LAN IP reservation was performed in the
cloud. Those checks are explicit acceptance steps for Soptík, not claimed outcomes.

## Simultaneous RB US8 + UGW3 and readoption fix — 2026-10-16

The user reported deleting the original US8 and hitting
`StateBindingError: RouterOS target differs from persisted identity` during
readoption/startup. The generic readoption example used only the synthetic Compose
file. It now distinguishes RouterOS and synthetic file lists; binding failures give
a concrete hint to restore the complete overrides/source/target/profile for that
volume. The guard is retained: no target/key/profile is silently reassigned.

The new `compose.rb760-dual.yml`, used instead of `compose.gateway.yml`, keeps
`emulator` as US8 in `simulator-state` and adds `emulator-gateway` using the existing
`rb760-gateway-state`. It gives the gateway its own IP (default 172.30.88.12), reuses
the RB read-only API secret and leaves CRS326 unchanged. Configuration merges passed
for default `ether1` and custom `pppoe-out1`, checking three distinct state mounts
and advertised/network IPs, profiles, source/target and shared RB secret.

Automated result: **240 passed, 5 skipped** (the existing Docker/real-controller
opt-ins). The new regression checks reproduce reset/start with a missing RouterOS
override, verify unchanged state files, then restore the source/target and reset
only US8 credentials while preserving its MAC/binding and the gateway file. Ruff
lint/format and the production image build passed. Dependencies/lockfile are unchanged.

A separate **actual Compose** run used the production image in an isolated bridge,
three disposable state volumes, independent native RouterOS API fixtures and an
encrypted HTTP controller peer. It first ran US8 + CRS, switched the RB service to
the single UGW3 override, then stopped it and migrated to the dual-role override.
After simulating deletion of only US8, the documented reset targeted its original
volume. Both RB services plus CRS then ran simultaneously: US8 retained its MAC and
received a new key; UGW3 retained its MAC/key at the new gateway IP; CRS continued
informs with its original key. All three used distinct keys/IPs/volumes, sent GCM
and passed health/diagnose. US8/CRS retained 8/26 port tables and UGW3 emitted WAN
interface telemetry. Only fixture endpoints, images and secrets were overridden;
the shipped services, networks and state mounts were used. Own test containers,
network and volumes were removed afterwards; permanent lab volumes were retained.

This run did not contact physical MikroTik equipment or repeat actual UniFi/browser
validation. Earlier UniFi 10.6.106 acceptance of the same wire profiles is below.
See [dual-role migration](gateway-wan.md#run-us8-and-ugw3-together).

## UGW3 profile and selected RouterOS WAN — 2026-10-16

Following the user's successful M5 deployment, the RB760iGS can opt into
`ugw3-experimental` with `SWITCHBRIDGE_ROUTEROS_WAN_INTERFACE=ether1` by default.
The gateway Compose override reuses the RB API target/account/secret but mounts a
new identity volume. Three-file rollback still selects the retained US8 volume;
the CRS profile, address and state mount are unchanged. Four-file configuration
merges passed for both `ether1` and `pppoe-out1`.

Final automated result with Docker opt-in: **242 passed, 1 skipped** (the separate
real-controller pytest opt-in). Eight new unit/native API cases cover TCP and
verified TLS, CBC-to-GCM exchange, scoped/denied/ambiguous IPv4, exact large counters,
selected Ethernet/PPPoE/VLAN counters without parent summing, link loss/recovery,
uptime/counter reset and failed API streams without fabricated telemetry or key loss.
The additional UID-10001/read-only-container case verifies UGW3 production-image
telemetry, optional IPv4, health/probe and persisted GCM identity across recreation.
Existing US8 and CRS326 container cases passed. Ruff lint/format, Docker build and
synthetic Docker smoke passed; dependencies and lockfile were unchanged.

The production image also ran against the actual isolated UniFi **10.6.106**
controller with independent native API peers, alongside the unchanged CRS326 profile.
UGW3 reached Connected under a new key/GCM and the CRS retained 26 ports. A sample
`wan1` exposed RX=5,375,000 / TX=1,075,000 bytes, derived rates about 161,917 / 32,383
bytes/s, IP 198.51.100.2 and speed 1000 Mb/s. These are fixture observations and
controller sampling, not hardware throughput calibration. Denying `/ip/address/print`
produced an unknown source IP/degraded diagnostics while counters and health continued.
Recreating with WAN selection `ether2` retained the gateway MAC/key and changed the
controller WAN IP to 203.0.113.9. After resetting fixture uptime/counters, the first
fresh controller sample omitted derived rates; a subsequent sample reported
RX=1,216,020 bytes, about 63,791 RX / 7,974 TX bytes/s and Connected with the same
identity. CRS health remained successful. An initial harness used a fixed 800,000-byte
threshold, which expired before the next positive-rate sample; the corrected check
compares the counter/uptime decrease against the actual pre-reset observation.
It does not require a rate on the reset sample itself.

An initial production-adapter run reached Connected but arbitrary RouterOS interface
names populated only `uplink`, leaving `wan1` absent. The final adapter therefore
exports the UGW3 logical WAN alias `eth0` while retaining the selected source name in
diagnostics. WAN acceptance above was rerun with that final mapping. Early lab API
attempts also exposed an unfinished setup wizard and inconsistent cached site state;
the disposable lab setup was completed through the supported API before the final run.
No controller database writes or production device state changes were used.

Actual RB WAN traffic, browser graphs and long-term history are not established by
API fixtures. Deployment and rollback are in [gateway setup](gateway-wan.md).

## Milestone 5: independent devices and CRS326 profile — 2026-10-16

The user reported the M4 deployment working before requesting M5, with a second
CRS326 target at 192.168.0.251, and subsequently confirmed M5 deployed and working. The cloud TCP attempt to 192.168.0.251:8728 was
refused; no physical CRS credentials/readings were available. RouterOS data below
comes from independent native API peers, not the actual CRS. The existing user RB
adoption volume/controller was never modified by these experiments.

Final automated result with Docker opt-in: **233 passed, 1 skipped** (the separate
real-controller pytest opt-in). The regular suite completed with **230 passed,
4 skipped**. Docker checks include US8 TCP/TLS and the 26-slot profile over verified
TLS. Inventory checks cover
path/symlink overlap, duplicate identity/address/endpoint rejection, environment
isolation, targeted commands, corrupt state isolation and profile/target guards.
Native wire tests retain 26 ports, 10 Gb links, large integer counters, FDB clients
and LLDP on SFP+ slot 26. Process tests use two different passwords/keys and prove
healthy informs continue through the other device's failed start and SIGKILL, then
recover under the same key. SIGTERM releases both state locks; a subsequent fleet
`--once` reuses GCM identities. Aggregated diagnostics/health do not create missing
state or rewrite existing identity files.

An additional production-image, UID-10001/read-only-root check ran the **inventory
supervisor inside one container**, using two RouterOS peers (TCP and verified TLS),
separate mounted secrets, and separate child state directories. Two container
recreations retained distinct keys and switched both devices from CBC to GCM;
aggregate diagnose, health and probe passed with 6/26 observed physical ports.

The isolated UniFi 10.6.106 experiment used two independent production containers:
US8 plus `US24PRO2`. Both reached Connected simultaneously. The controller retained
8/26 slots, 10,000 Mb/s links on slots 25/26, LLDP on slot 26 and client associations
on RB port 2 and CRS ports 24/26. Breaking the CRS API stream retained its key while
RB health and successful-inform timestamps continued advancing. Recreating the CRS
container with its original volume restored healthy source/inform exchange under
the same MAC and retained private key; the RB identity remained unchanged.

Ruff lint/format, the Docker build and merged three-file Compose validation passed.
The final image also passed the existing synthetic Docker smoke (GCM, persisted
identity, scenario clients/LLDP, health and UID). No dependencies or lockfile changed.
Windows secret creation now avoids POSIX-only permission calls and writes UTF-8/LF;
its Windows branch was not executed in this Linux environment.

Initial Docker checks caught mode-0600 public example files created in this cloud:
UID 10001 could not read the new map, correctly reporting `port-map-invalid`.
Public map/inventory permissions were corrected to 0644 before rerunning. An early
lab recreation also hit Docker's asynchronous `--rm` name-removal race; the harness
now gives the recreated container a fresh name while retaining the same state volume. These were
cloud/harness failures, not accepted passing runs or reasons to disable assertions.
No private traces, credentials, controller keys or database edits are included.
Browser rendering and actual CRS hardware remain unverified. Deployment and profile
limits are in [multi-device setup](multi-device.md).

## Gateway/WAN feasibility experiment — 2026-10-16

A separate fresh synthetic `UGW3` device, using candidate firmware 4.4.57.5578372,
adopted in UniFi 10.6.106 with a newly issued private key and GCM, reached Connected
and was classified `type=ugw`. Device-side `config_port_table`, `if_table` counters
and `uplink=eth0` were consumed into controller `wan1`. The observed sample had
RX=2,500,000 / TX=500,000 bytes and nonzero derived rates (about 117,261 RX and
23,452 TX bytes/s), from nominal fixture increments 125,000 / 25,000 bytes/s.
Integer elapsed sampling/controller timing explains why this is not an exact-rate
calibration. No live WAN interface, route, internet/latency/speed-test or browser
history was tested. Only the experiment's own synthetic gateway was adopted/deleted.

This establishes feasibility for a separate gateway adapter, not a shipped gateway
profile or a migration of the user's RB. M5 preserves its existing US8 identity.
See [the recommendation, required observations and migration contract](gateway-wan.md).

## Milestone 4: observed neighbors and topology provenance — 2026-10-16

The user later reported the M4 deployment working before requesting M5.
Before requesting M4, they confirmed deployment and visible M3 clients on their
RB760iGS / RouterOS 7.24.4. M4 itself was checked against independent native API
TCP/TLS fixtures and the actual isolated UniFi 10.6.106 controller, using the production
Docker image. RouterOS neighbor data in this experiment was synthetic API fixture
data, not a read from the physical MikroTik. No production identities or keys were
imported; only the experiment's own temporary device was adopted/deleted via lab API.

| Experiment | Observed outcome |
| --- | --- |
| Two LLDP-only cache records | Controller Connected; both local/remote port and neighbor MAC records retained |
| Missing description | Controller accepted the second LLDP record without `chassis_descr` |
| Neighbor move 1→2 | Controller replaced two prior records with one record on port 2 |
| Neighbor API permission denied | Source neighbors=null/degraded; device stayed Connected, health passed; controller had zero LLDP records in this run |
| MNDP-only record | One diagnostic observation, zero exported LLDP records and zero controller LLDP records |
| Empty cache | Source observations/count=0, same emulator identity and adoption |
| Missing/merged protocol, unknown remote port/MAC | Unit/native API checks preserve diagnostic evidence without fabricating an LLDP link |
| Bridge/bond/ambiguous ports | Unresolved or conflicting evidence suppressed; verified physical+bridge alias accepted |
| Malformed required row | Partial evidence retained diagnostically, whole LLDP field omitted; client/port informs and key retained |
| Broken/oversized neighbor stream | Whole poll fails safely; no partial topology or synthetic fallback |

Automated result with Docker opt-in: **212 passed, 1 skipped** (the separate opt-in
real-controller pytest). Both UID-10001/read-only container cases checked actual
LLDP MAC/local/remote port values over TCP and verified API-SSL, CBC-to-GCM exchange
and identity persistence. Ruff lint/format and the Docker build passed. The actual
controller experiment independently exercised Connected, LLDP acceptance, move,
permission loss, MNDP-only and empty cache. The final image also passed the existing
synthetic Docker smoke check (GCM/key persistence, scenario clients/LLDP and health).
Dependencies and the lockfile were unchanged. No controller graph/browser rendering
or physical-hardware M4 neighbor behavior is claimed. See [the export contract](topology.md).

## Milestone 3: FDB clients, VLAN and IPv4 enrichment — 2026-10-16

The user confirmed M2 live port activity and correct statistics from their RB760iGS
in UniFi before requesting M3. They subsequently confirmed visible M3 clients on that
hardware before requesting M4. M3 was exercised with native RouterOS API wire fixtures and
the actual isolated UniFi 10.6.106 controller, using the production Docker image.
Every client entered through encrypted device-side informs; no controller client
creation/purge, direct database writes or real-device identity/key imports were used.

| Experiment | Observed outcome |
| --- | --- |
| Unfiltered bridge | Two FDB clients on port 2; unknown VID omitted rather than defaulted to VLAN 1 |
| ARP/DHCP enrichment | Known client IP/name accepted; external hardware-learned client retained with unknown IP/name |
| Local identities | Interface, bridge/admin, local-FDB and emulator MACs excluded in tests |
| Move and loss of enrichment | Source moved client 2→3; controller recorded port 3 and IP=null in that test |
| FDB permission denied | Port informs continued, controller stayed Connected, source client count=null/degraded |
| Complete empty FDB | Source emitted empty MAC tables/count=0; controller retained two cached client records |
| VLAN-aware bridge | New clients in VID 20/30 appeared on controller ports 2/3 with their scoped IPv4 values |
| Same MAC across VLANs | Native API/normalizer tests retained independent VID/IP records; controller's single-MAC view is not guaranteed to show both |
| Invalid/oversized FDB | Invalid identity rows yielded unknown inventory; native row limit aborted the poll without silently presenting a partial FDB as complete |
| Ambiguity | Bond/unmapped/static-only/contradictory attachments and duplicate bridge namespaces were not guessed into live physical ports |

The first real-controller run accepted ordinary global client MACs, an unknown-IP
hardware-learned client and live moves. A repeated run reusing those test MACs did
not establish the expected fresh associations within its test window; cached prior
port associations were retained. A full rerun with fresh, unique fixture MACs/IPs
passed initial attachment, movement, unavailable/empty FDB and VLAN 20/30 checks.
No cached client purge was used. This confirms the existing controller cache caveat
also matters when repeatedly forgetting/recreating test switches with reused clients.
No immediate offline timing or rapid reassociation guarantee is claimed.

Automated result with Docker opt-in: **188 passed, 1 skipped** (opt-in real-controller
pytest). Checks cover FDB authority vs ARP/DHCP-only rows, MAC movement/expiry/gaps,
unicast/global/local MACs, unknown/conflicting IP, bound/active DHCP identity and
server scope, VLAN-aware/unaware bridges, VID ranges/current membership, invalid
hostnames, down/disabled ports, optional permission/stream failures, packet age,
same GCM identity/key, and bounded response rejection. Both API/TLS container cases
verified actual emitted client MAC/IP data and unknown IP/VID omission as UID 10001.
Ruff lint/format and the Docker build passed; dependencies/lockfile were unchanged.
The same final image passed the existing synthetic Docker smoke check, including
GCM identity/key persistence, M1 clients/LLDP, read-only mounts and health.
Browser rendering was not inspected by the agent; hardware client visibility is now user-confirmed.

## RouterOS connection diagnostics — 2026-10-16

The user reported generic `RouterOS connection-failed` during the local probe.
They confirmed TCP connectivity from the Docker host and, using the PowerShell
stdin test, from the simulator Compose container to 192.168.0.249:8728 with TLS=false.
This establishes TCP reachability, not successful API authentication/collection.
The original message does not identify the failing API stage or exact socket error.

The client now classifies refusal, DNS/routing failures, reset/EOF, timeout and TLS
errors separately and reports a safe stage, numeric errno and configured target.
Raw exception/server text, partial responses and credentials are never included.
Tests cover real loopback refusal through the CLI, EOF during `/interface/print`,
authentication stage and sanitized OS error classification. Both production-image
TCP/TLS container checks also close the fixture listener and verify the resulting
`startup_error` contains `connection-refused`, target port and connect stage.
Result: **162 passed, 1 skipped** with Docker opt-in; regular suite **160 passed,
3 skipped**. Docker build and Ruff lint/format passed.

The updated user-side probe reported `connection-closed` at `/login`. The user then
identified the API service's allowed source IP range as the cause and confirmed the
probe succeeded after correcting that restriction. This is user-reported successful
read-only collection on the RB760iGS / RouterOS 7.24.4, following both host/container
TCP checks. The normalized result and actual-hardware UniFi display were not supplied,
so exact field values, optional warnings and UI behavior remain unreviewed.

## Milestone 2: RouterOS API collector — 2026-10-16

The user selected an RB760iGS at 192.168.0.249:8728 running RouterOS 7.24.4 and
explicitly requested native API without TLS. The cloud TCP connection was refused;
no RouterOS credentials were present. The initial checks below used fixtures; the
subsequent successful user-side hardware probe is recorded above. Full field/UI
validation remains separate. The local probe procedure is in `routeros.md`.

The implementation was tested against independent loopback RouterOS sentence peers,
both plaintext TCP and certificate-verified API-SSL. The fixtures represent six physical
ports, bridges, VLANs, a bond, very large counters, uptime and CPU/memory. No actual
MikroTik state was read or modified by those tests.

| Check | Observed outcome |
| --- | --- |
| Stable explicit RB760iGS mapping | Six named Ethernet/SFP ports despite reversed API ordering; two disabled US8 slots |
| Data fidelity | RX above 2^53 retained exactly, observed 1 Gb/s / 100 Mb/s links, down/disabled ports, device uptime |
| Logical interfaces/offload | Bridge, VLAN parent/ID and bond members retained separately; configured hw=yes did not fabricate active offload |
| Optional failure | Permission/endpoint rejection marked unavailable/degraded, unknown speed/duplex/health omitted |
| Required failure | No inform or synthetic replacement; old observation retained only for diagnosis, adoption key preserved |
| Recovery/reset | Bounded reconnect/backoff, counter/uptime decrease warning, no identity reset |
| Protocol bounds/auth | Reserved/oversized lengths, malformed/missing counters, unsafe command paths and authentication failures rejected/redacted |
| API-SSL | Trusted fixture accepted; untrusted and wrong-host certificates rejected before credentials |
| Container, TCP and TLS | UID 10001, read-only root, mounted secret/map/CA, CBC-to-GCM exchange, same identity/key across recreation, probe and health passed |
| Compose override | Same simulator project/state volume, dedicated lab network/static IP, explicit plaintext 8728, no synthetic file |
| Actual UniFi 10.6.106, RouterOS fixture source | Adopted/Connected via controller API, eight slots, source port 1 speed=1000 and RX=9007199254740994, reserved slot 7 down, CPU=23 / memory=50.0 accepted |

The last check used the production container and a real isolated UniFi controller,
but RouterOS observations came from the wire fixture, **not the physical RB760iGS**.
Browser rendering, real switch-chip counter accuracy and actual hardware reconnect
remain unverified. Only this experiment's synthetic device was adopted/deleted through
the lab API; no database edits or user adoption volumes were used.

Final automated result with Docker opt-in enabled: **153 passed, 1 skipped** (real
controller pytest opt-in). The two Docker cases are skipped without their explicit
opt-in; the regular suite is 151 passed / 3 skipped. Ruff lint/format, Docker build
with TLS verification retained, and merged Compose validation passed. Existing M0/M1
and re-adoption tests remain green. No dependency or lockfile changes were required.
The rebuilt image also passed the existing synthetic `scripts/docker-smoke.py`
check, including GCM/key persistence, scenario mounts, clients/LLDP and health.

## Re-adoption after deleting a device in 10.6.106

A fresh M1 container was adopted and reached Connected. It was stopped, then its
record was deleted through the controller's device deletion API. Restarting the
same container and volume reproduced the user's result: GCM `exchanging`, private
key retained, HTTP 400, and no matching device offered by the controller.

The rebuilt image ran `reset-adoption` as UID 10001 against that same named volume.
Its output retained the exact synthetic MAC and reported factory/no private key.
The same scenario then rediscovered that MAC as pending (`state=2`, `adopted=false`).
After Adopt, the controller reported Connected (`state=1`, `adopted=true`); diagnostic
output showed GCM/exchanging, a private key, no error and all three synthetic clients.
The container health command passed. No identity-file editing, manual key import,
database writes or deletion of the state volume was used. Browser UI was not inspected.

Final automated results: **95 passed, 1 skipped** (opt-in controller pytest), Ruff
lint/format and Docker build passed. New tests check the POST `/inform` request,
private-key HTTP 400 retention, one-time recovery hint, explicit bootstrap recovery,
valid private GCM `setdefault` versus wrong-key rejection, exclusive reset ownership,
MAC/telemetry preservation, missing state and controller-binding mismatch rejection.
The `setdefault` response path was tested with an encrypted synthetic peer; reception
of that command from a real controller was not observed in the offline deletion test.

## Milestone 1: synthetic telemetry on 10.6.106

The user confirmed the M0 adoption fix in their controller. M1 was then tested against
the same isolated LinuxServer 10.6.106 image used below, with a fresh synthetic identity.
An administrator lab session was established through the existing controller setup API.
All client/LLDP data below entered through device-side encrypted informs, not controller
client creation or database edits. Browser UI rendering was not inspected.

| Experiment | Observed outcome |
| --- | --- |
| Fresh M1 device adoption | Adopted, Connected (`state=1`), GCM setparam/noop |
| Demo port table | Eight ports, 1/2 at 1000 Mb/s, 3 at 100 Mb/s, others down |
| Traffic counters | Increasing RX/TX; controller rate fields about 125008 RX / 64004 TX bytes/s vs configured 125000 / 64000 (sampling/rounding) |
| Wired clients | All three MACs appeared in stat/sta with correct initial switch and ports 2/3/3 |
| Unknown IP / VLAN | Unknown-IP client had no fabricated IP; VLAN 20 retained |
| LLDP | Both source-supported neighbor records retained in device API |
| Live port edits | Port 2 down, port 3 changed to 10 Mb/s, port 5 up; state stayed Connected |
| LLDP removal | Port 2 down removed that neighbor from device LLDP table |
| Down-link counters | Port 2 bytes stayed fixed while active port 1 increased |
| Client move 3 -> 5 | Correct association appeared through stat/sta without new adoption |
| Malformed runtime JSON | Last good scenario retained, same key/identity exchanging, no input content logged |
| Valid file recovery | Source returned to active with three clients; controller restored port states and two LLDP records |
| Fast reverse client move 5 -> 3 | **Partial:** source emitted port 3 but controller kept cached sw_port=5; exact aging unresolved |
| Client removed by link down | **Partial:** controller retained cached record with old last_seen for at least 132 seconds |

The device API removes nested mac_table after processing it; separate wired client
records demonstrate it was consumed, not rejected. No fake station fields, fabricated
unknown IP, forced controller client purge, RouterOS connection or management writes
were used. The validation scenario was a Git-ignored local copy, preserving the shipped demo.

Automated coverage includes configuration validation, bounds, MAC/VLAN uniqueness,
large/fractional/reset/paused counters, live moves, hot reload/failure recovery,
diagnostics redaction, identity isolation and actual encrypted fixture exchanges.
Final results: **89 passed, 1 skipped** (explicit real-controller pytest opt-in),
Ruff lint/format passed, Compose configuration validated, final Docker image built
with TLS verification retained. The M1 container smoke check passed as UID 10001
with a read-only scenario mount, GCM key/identity persistence, three clients, two
LLDP records, diagnostic snapshot and protocol health.
See `synthetic-telemetry.md` for usage and the distinction between controller API
acceptance, cache behavior and unverified topology/chart rendering.

## Subsequent fix: real UniFi Network 10.6.106 adoption

A user reported Ready to Adopt -> Adopting and HTTP 404 -> 400 on 10.6.106.
The same failure was reproduced in the isolated LinuxServer lab (same image digest
as `deploy/lab/README.md`). Controller debug logging identified
`invalid inform_ip unifi-network-application`: the device's JSON inform_url contained
a Docker DNS name. CBC/GCM and packet version changes alone did not resolve it.

The fix advertises resolved IPv4 in JSON while retaining the configured DNS HTTP/TLS
destination and saved controller binding. A first corrected bootstrap request received
a new private key. The rebuilt production container then completed encrypted GCM
provisioning and noop exchanges. The actual controller API reported `adopted=true`,
`state=1` (Connected), eight ports, port 1 up at 1000 Mb/s. Emulator health passed.
No real-device key, manual key injection, SSH server or direct database modification
was used. An isolated lab administrator session was established through the setup API;
the browser wizard and port rendering were not inspected. Do not describe this as UI
validation or proof of supported configuration effects.

Current automated results: **60 passed, 1 skipped** (the default opt-in controller
test remains disabled). New checks cover DNS vs advertised address, unchanged HTTP Host
and saved binding, HTTPS scheme/port preservation, literal IPs, DNS failures/timeouts
and explicit IPv6 rejection. Ruff and Docker build passed. The rebuilt image also
passed `scripts/docker-smoke.py` with the synthetic peer and retained UID 10001/health.

A second, fresh production-image container with a new random synthetic identity and
empty state volume also completed adoption end to end: factory -> key-received ->
exchanging, with the actual controller reporting adopted/Connected. That test used the
normal image entrypoint, configured DNS URL and default CBC bootstrap; no packet
patching, preloaded key or state edits were used.

The first device was sampled through the real controller API for **320 seconds**,
including an emulator container restart with its existing state volume. All samples
reported `adopted=true`, `state=1`, eight ports and last_seen age at most 10 seconds.
The final sample was 320 seconds after the baseline with last_seen age 2 seconds.
The emulator retained its MAC/private key and continued successful GCM noop exchanges;
its health command passed. Controller restart and browser UI rendering were not tested.
Temporary debug settings were removed and only test containers started for this
experiment were stopped afterwards; persistent lab data and the primary identity were
retained. No raw traces or credentials were added to Git.

Earlier baseline results follow for historical context.

## Original onboarding baseline

Environment: Linux x86_64, host Python 3.12.14, uv 0.12.23, Docker 28.4.0,
Compose 2.40.3. Container runtime Python 3.12.15. No RouterOS device or user-supplied
controller/credentials were available. User requested a local lab test procedure.

| Check | Observed outcome |
| --- | --- |
| Frozen installation, `sh scripts/install-cloud.sh`, including second execution | Passed; lockfile unchanged |
| `pytest -q` | 50 passed, 1 skipped (opt-in actual-controller test) |
| Ruff lint and format | Passed |
| CBC/GCM independent PyCryptodome wire comparison, packet versions 0/1 | Passed with synthetic data; not a real device capture |
| Real loopback HTTP fixture: key rotation, encrypted noop, process-state restore, outage, controller restart | Passed; peer is synthetic, not UniFi |
| State integrity, per-device isolation, file locking, redaction and unsafe command handling | Passed |
| CLI sample and diagnose | Passed; eight synthetic ports, no network action or exposed key |
| Docker image build | Passed with build-time host CA bundle; dependency TLS/checksum verification retained |
| `scripts/docker-smoke.py` | Passed: real container informs to synthetic HTTP peer, retained identity/key across container recreation, GCM, health, UID 10001, read-only root and dropped capabilities |
| Base + lab Compose configuration validation | Passed with explicit lab inform URL |
| UniFi Network 8.0.24 container startup | Passed; controller logs reported startup completed |
| Initial CBC inform to that uninitialized controller | **Failed: HTTP 404**; no decoded protocol response, no key received |
| Adopted/Connected UI, sustained heartbeats to adopted real controller | **Not tested / not demonstrated**; lab setup wizard not completed |
| Switch port rendering, clients, VLANs, topology, RouterOS | Not tested; latter features outside M0 |
| GitHub Actions workflow | Provided; not executed on GitHub |

Controller image tested: `jacobalberty/unifi:v8.0.24`, pull digest
`sha256:23d3114328fcb21fd7a0ae37a38d7b65b4e21adc653b58aeadc1e3aecc4b30d6`.
The failed inform occurred before local administrator creation (read-only query
confirmed zero administrators and zero device records). The cause of the 404 is not
established; it cannot prove the payload is accepted, invalid, or undiscoverable after
controller initialization. No database writes, bypassed adoption, UI login, real-device
identity import or packet captures were used. Only this disposable controller was
started and stopped; its independent volume and image remain available locally.

## Compatibility matrix

| Target | Transport/startup | Adoption / Connected | Switch telemetry UI |
| --- | --- | --- | --- |
| Synthetic HTTP peer | Confirmed locally, CBC/GCM, versions 0/1 | State-machine simulation only | No UI exists |
| UniFi Network 8.0.24, US8 candidate | Controller started; pre-wizard inform returned 404 | Not yet tested after wizard | Not yet tested |
| UniFi Network 10.6.106, US8 candidate | Live encrypted key/provisioning/noop exchange | Adopted/Connected observed via controller API after DNS payload fix | Eight ports accepted into API; UI rendering not inspected |
| Newer UniFi Network versions | Not yet tested | Not yet tested | Not yet tested |
| RouterOS 7 | Not implemented | Not applicable yet | Not yet tested |

## Original M0 gate (before the 10.6.106 fix)

Complete the isolated controller wizard on a local machine, attempt adoption from
Devices, and observe the switch remain Connected for at least five minutes. See
`adoption.md` for exact commands and evidence to retain. If the switch is absent or
adoption stalls, obtain a private authorized US8 protocol trace to resolve required
identity/capability/state fields and SSH requirements. Do not begin full RouterOS
integration or claim compatibility based on the synthetic peer tests.

## Build trust correction

The first Docker build failed with a certificate verification error because the clean
base image lacked the cloud network proxy CA. No verification bypass was used.
BuildKit secret `build_ca` supplied the existing host trust bundle to pip and uv only
during installation; it is not copied into the runtime image. The successful command:

```sh
BUILDX_CONFIG=/workspace/.cache/buildx docker build \
  --secret id=build_ca,src=/etc/ssl/certs/ca-certificates.crt -t switchbridge:dev .
.venv/bin/python scripts/docker-smoke.py
```

`compose.cloud.yml` provides the same build secret for Compose. Home-cache writes are
redirected into `/workspace/.cache`. On an ordinary host with public trusted TLS, the
base Dockerfile needs no extra build secret. Do not use insecure/trusted-host flags.

## Persistence scope

Source is committed locally. No Git push or publication was performed. Cloud setup
instructions are saved separately as a configuration draft, not executed by saving.
Current-instance success does not prove a new task restores local-only Git commits
or Docker volumes. Before relying on remote `main`, publish the source through your
normal Git review workflow; the remote was empty at the start of this task.
