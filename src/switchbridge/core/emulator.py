import asyncio
import json
import logging
import re
import time

import httpx
from pydantic import SecretStr

from switchbridge.core.config import Settings
from switchbridge.core.errors import SourceError
from switchbridge.core.profiles import profile
from switchbridge.core.protocol import BOOTSTRAP_KEY, MAX_PAYLOAD, ProtocolError, decode, encode
from switchbridge.core.scenario import ScenarioError
from switchbridge.core.sources import TelemetrySource, create_source, source_target
from switchbridge.core.storage import State, Store
from switchbridge.core.telemetry import inform
from switchbridge.core.transport import advertised_inform_url

logger = logging.getLogger("switchbridge")


FIRMWARE_PATTERN = r"^[0-9]{1,3}(\.[0-9]{1,6}){2,4}$"


def event(name: str, **fields):
    logger.info(json.dumps({"event": name, **fields}, separators=(",", ":")))


def apply_response(state: State, response: dict) -> float | None:
    """Allowlisted emulator metadata only. Never executes commands or RouterOS writes."""
    kind = response.get("_type")
    known = (
        kind
        if kind in ("noop", "setparam", "cmd", "reboot", "upgrade", "setdefault")
        else "unknown"
    )
    event("controller_response", type=known)
    if kind == "setparam":
        mgmt = response.get("mgmt_cfg", "")
        if not isinstance(mgmt, str):
            raise ProtocolError("Invalid management configuration")
        values = dict(line.split("=", 1) for line in mgmt.splitlines() if "=" in line)
        # Validate all accepted fields before mutating state.
        new_key = values.get("authkey")
        if new_key is not None:
            try:
                if len(new_key) != 32 or len(bytes.fromhex(new_key)) != 16:
                    raise ValueError
            except ValueError:
                raise ProtocolError("Invalid adoption key in response") from None
            if bytes.fromhex(new_key) == BOOTSTRAP_KEY:
                raise ProtocolError("Controller supplied bootstrap key as private key")
        cfg = response.get("cfgversion", values.get("cfgversion", state.cfgversion))
        if not isinstance(cfg, str) or len(cfg) > 256:
            raise ProtocolError("Invalid configuration version")
        mode = values.get("use_aes_gcm")
        if mode not in (None, "true", "false", "1", "0"):
            raise ProtocolError("Invalid encryption negotiation")
        if new_key is not None:
            state.authkey = SecretStr(new_key)
            state.phase = "key-received"
        state.cfgversion = cfg
        if mode is not None:
            state.encryption = "gcm" if mode in ("true", "1") else "cbc"
        # system_cfg is deliberately not persisted, applied or logged; it can contain credentials.
        event(
            "provisioning_metadata",
            private_key_received=new_key is not None,
            system_configuration_ignored="system_cfg" in response,
        )
        return 1
    if kind == "noop":
        if state.authkey is not None:
            state.phase = "exchanging"  # Wire exchange only; controller UI adoption unproven.
        delay = response.get("interval")
        if response.get("immediate") == 1:
            return 1
        if isinstance(delay, (float, int)) and not isinstance(delay, bool):
            if 1 <= delay <= 300:
                return float(delay)
        return None
    if kind == "setdefault" and state.authkey is not None:
        # Only called after a response decoded under this device's current private key.
        # Forget emulator adoption metadata, never RouterOS or the synthetic scenario.
        state.reset_adoption()
        event("adoption_reset", reason="controller", mac=state.mac)
        return 1
    upgrade = kind == "upgrade" or (
        kind == "cmd" and response.get("cmd") in ("upgrade", "upgrade-external")
    )
    if upgrade and state.authkey is not None:
        # Firmware hold: there is nothing to flash, so report the requested version as
        # installed. UniFi then shows the device as up to date instead of offering updates.
        version = response.get("version")
        if isinstance(version, str) and re.fullmatch(FIRMWARE_PATTERN, version):
            state.firmware_version = version
            event("firmware_held", version=version)
            return 1
        event("firmware_upgrade_ignored", reason="no-version")
        return None
    event("unsupported_message", action="ignored")
    return None


class Emulator:
    def __init__(
        self, settings: Settings, store: Store, state: State, source: TelemetrySource | None = None
    ):
        self.settings, self.store, self.state = settings, store, state
        self.started = time.monotonic()
        self.delay = settings.interval
        self.source = source if source is not None else create_source(settings)
        self._reset_hint_logged = False

    async def exchange(self, client: httpx.AsyncClient) -> bool:
        state = self.state
        if state.controller_url not in (None, self.settings.inform_url):
            raise RuntimeError(
                "State belongs to another controller; use a separate state directory"
            )
        previous_binding = (state.profile, state.routeros_host)
        state.bind(
            self.settings.profile,
            self.settings.bound_host,
        )
        if previous_binding != (state.profile, state.routeros_host):
            self.store.save(state)
        state.controller_url = self.settings.inform_url
        key = bytes.fromhex(state.authkey.get_secret_value()) if state.authkey else BOOTSTRAP_KEY
        mode = state.encryption if state.authkey else self.settings.encryption
        state.last_attempt = time.time()
        previous_phase = state.phase
        try:
            try:
                async with asyncio.timeout(self.settings.timeout):
                    report_url = await advertised_inform_url(self.settings.inform_url)
            except TimeoutError:
                raise ProtocolError("Controller IPv4 DNS resolution failed") from None
            body = inform(
                self.settings,
                state,
                int(time.monotonic() - self.started),
                inform_url=report_url,
                snapshot=await self.source.collect(time.monotonic(), state.mac),
            )
            state.last_telemetry = time.time()
            self.store.save_telemetry(
                self.source.last_summary | {"updated_at": state.last_telemetry}
            )
            event(
                "telemetry_generated",
                ports=len(body.get("port_table", [])),
                wan_interface=self.settings.routeros_wan_interface
                if profile(self.settings.profile).kind == "gateway"
                else None,
                source=self.settings.telemetry_source,
                clients=self.source.last_summary["active_clients"],
                neighbors=len(body["lldp_table"]) if "lldp_table" in body else None,
                scenario_status=self.source.status,
            )
            packet = encode(body, state.mac, key, mode=mode, version=self.settings.packet_version)
            event(
                "inform_request",
                bytes=len(packet),
                phase=state.phase,
                encryption=mode,
                controller_url=self.settings.inform_url,
                advertised_inform_url=report_url,
                default=body["default"],
                has_private_key=state.authkey is not None,
            )
            async with client.stream(
                "POST",
                self.settings.inform_url,
                content=packet,
                headers={
                    "Content-Type": "application/x-binary",
                    "User-Agent": "AirControl Agent v1.0",
                    "Accept-Encoding": "identity",
                },
            ) as response:
                if response.status_code != 200:
                    raise ProtocolError(f"Controller HTTP {response.status_code}")
                if response.headers.get("content-encoding", "identity") != "identity":
                    raise ProtocolError("Unsupported HTTP content encoding")
                raw = bytearray()
                async for chunk in response.aiter_raw():
                    raw.extend(chunk)
                    if len(raw) > MAX_PAYLOAD + 40:
                        raise ProtocolError("Controller response too large")
            decoded = decode(bytes(raw), key)
            if decoded.mac != state.mac:
                raise ProtocolError("Response identity mismatch")
            if mode == "gcm" and decoded.mode != "gcm":
                raise ProtocolError("Encryption downgrade rejected")
            if self.settings.trace:
                # Trace metadata only; never untrusted strings, bodies, keys or configuration.
                event(
                    "protocol_trace",
                    version=decoded.version,
                    encryption=decoded.mode,
                    bytes=len(raw),
                    field_count=len(decoded.body),
                )
            delay = apply_response(state, decoded.body)
            handler = getattr(self.source, "handle_controller", None)
            if handler is not None and decoded.body.get("_type") in ("cmd", "setparam"):
                try:
                    await handler(decoded.body)
                except Exception as exc:  # noqa: BLE001 - control must never break informs
                    event(
                        "controller_action_failed",
                        category=type(exc).__name__,
                        code=getattr(exc, "code", None),
                    )
            self.delay = delay if delay is not None else self.settings.interval
            state.last_inform = time.time()
            state.last_error = None
            self._reset_hint_logged = False
            event("inform_success", phase=state.phase)
        except (httpx.HTTPError, ProtocolError, ScenarioError, SourceError) as exc:
            # Exception strings from HTTP libraries can include URLs or credentials: never log them.
            state.last_error = (
                str(exc)
                if isinstance(exc, (ProtocolError, ScenarioError, SourceError))
                else type(exc).__name__
            )
            if isinstance(exc, SourceError) and self.source.last_summary is not None:
                self.store.save_telemetry(self.source.last_summary | {"updated_at": time.time()})
                event("source_failure", **exc.public(), source_target=source_target(self.settings))
            self.delay = min(60, max(self.settings.interval, self.delay * 2))
            event("inform_failure", reason=state.last_error, retry_seconds=self.delay)
            if (
                state.authkey is not None
                and state.last_error == "Controller HTTP 400"
                and not self._reset_hint_logged
            ):
                event(
                    "adoption_recovery_required",
                    hint=(
                        "Private-key inform rejected. If the device was forgotten "
                        "in the controller, stop the emulator and run reset-adoption; "
                        "HTTP 400 alone does not prove this."
                    ),
                )
                self._reset_hint_logged = True
            self.store.save(state)
            return False
        if state.phase != previous_phase:
            event("state_transition", previous=previous_phase, current=state.phase)
        self.store.save(state)
        return True

    async def run(self, once: bool = False) -> bool:
        async with httpx.AsyncClient(
            timeout=self.settings.timeout, follow_redirects=False, trust_env=False
        ) as client:
            while True:
                success = await self.exchange(client)
                if once:
                    return success
                await asyncio.sleep(self.delay)
