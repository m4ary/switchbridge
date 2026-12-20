# Security

SwitchBridge holds switch admin passwords and can change switch ports, so treat the host
it runs on like network infrastructure.

## Design

- Switch passwords live only in the data volume (`/data/secrets/<id>`, mode 0600) or in a
  password file you mount; they are never logged, returned by the API or stored in state.
- Adoption keys are per device, stored with atomic mode-0600 writes, and never logged.
- The web manager requires a password (generated on first start, `/data/web-password`),
  uses an HttpOnly SameSite=Strict session cookie, rate-limits failed logins and requires
  a custom header on every state-changing request.
- Controller commands are off/observe/apply per switch (default observe). Uplink ports
  are never changed. Vendor clients use explicit allow-lists of API calls.
- The container runs as an unprivileged user with a read-only root filesystem, no Linux
  capabilities and `no-new-privileges`.

## Recommendations

- Do not expose port 8099 to the internet. Keep it on the management LAN or behind a VPN.
- Restrict the switch's management access list to the SwitchBridge host.
- Use a dedicated read-only account where the vendor supports one (MikroTik).

## Reporting a vulnerability

Please use GitHub's **private vulnerability reporting** (Security → Report a
vulnerability) rather than a public issue. Include the version, vendor/model and steps
to reproduce. Do not include real passwords, adoption keys or packet captures with secrets.
