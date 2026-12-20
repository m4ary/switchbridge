import ipaddress
import os
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from switchbridge.core.profiles import profile


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    inform_url: str = "http://127.0.0.1:8080/inform"
    state_dir: Path = Path(".state")
    device_ip: str = "192.0.2.10"
    hostname: str = Field(default="switchbridge-lab", pattern=r"^[A-Za-z0-9-]{1,63}$")
    profile: str = "us8-experimental"
    packet_version: int = Field(default=1, ge=0, le=1)
    encryption: str = "cbc"
    interval: float = Field(default=10, ge=1, le=300)
    timeout: float = Field(default=10, ge=1, le=120)
    trace: bool = False
    synthetic_file: Path | None = None
    telemetry_source: Literal["synthetic", "routeros", "hikvision"] = "synthetic"
    routeros_host: str | None = None
    routeros_port: int = Field(default=8729, ge=1, le=65535)
    routeros_tls: bool = True
    routeros_user: str | None = Field(default=None, min_length=1, max_length=128, repr=False)
    routeros_password_file: Path | None = None
    routeros_ca_file: Path | None = None
    routeros_map_file: Path | None = None
    routeros_timeout: float = Field(default=10, ge=1, le=120)
    routeros_poll_interval: float = Field(default=10, ge=5, le=300)
    routeros_wan_interface: str = Field(default="ether1", min_length=1, max_length=128)
    hik_host: str | None = None
    hik_https: bool = False
    hik_user: str = Field(default="admin", min_length=1, max_length=64, repr=False)
    hik_password_file: Path | None = None
    hik_uplink_ports: str = Field(default="", max_length=64, pattern=r"^[0-9, ]*$")
    hik_timeout: float = Field(default=15, ge=1, le=120)
    hik_poll_interval: float = Field(default=10, ge=5, le=300)
    # What to do with UniFi PoE power-cycle and port VLAN/profile changes:
    # off = ignore, observe = record what UniFi sent, apply = make the change on the switch.
    hik_control: Literal["off", "observe", "apply"] = "observe"
    # Fixed firmware version reported to UniFi instead of the profile default.
    firmware_version: str | None = Field(default=None, pattern=r"^[0-9]{1,3}(\.[0-9]{1,6}){2,4}$")

    @property
    def bound_host(self) -> str | None:
        """Data-source address persisted with an identity (never reassigned silently)."""
        if self.telemetry_source == "routeros":
            return self.routeros_host
        if self.telemetry_source == "hikvision":
            return self.hik_host
        return None

    @property
    def uplink_ports(self) -> frozenset[int]:
        return frozenset(int(p) for p in self.hik_uplink_ports.replace(" ", "").split(",") if p)

    @field_validator("routeros_wan_interface")
    @classmethod
    def interface_name(cls, value):
        if any(ord(c) < 32 or ord(c) == 127 for c in value):
            raise ValueError("Control characters are not allowed")
        return value

    @field_validator(
        "synthetic_file",
        "routeros_password_file",
        "routeros_ca_file",
        "routeros_map_file",
        "hik_password_file",
        mode="before",
    )
    @classmethod
    def optional_scenario(cls, value):
        return None if value == "" else value

    @field_validator("routeros_host", "hik_host")
    @classmethod
    def valid_routeros_host(cls, value):
        if value is None:
            return value
        try:
            return str(ipaddress.ip_address(value))
        except ValueError:
            if (
                not value
                or len(value) > 253
                or any(
                    c not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.-"
                    for c in value
                )
            ):
                raise ValueError("Expected a hostname or IP, without URL or port") from None
        return value

    @field_validator("routeros_user")
    @classmethod
    def valid_routeros_user(cls, value):
        if value is not None and any(ord(c) < 32 or ord(c) == 127 for c in value):
            raise ValueError("Control characters are not allowed")
        return value

    @model_validator(mode="after")
    def source_settings(self):
        if self.profile != "us8-experimental" and self.telemetry_source == "synthetic":
            raise ValueError("This profile requires observed (RouterOS or Hikvision) telemetry")
        if self.telemetry_source == "hikvision":
            if not (self.hik_host and self.hik_password_file):
                raise ValueError("Hikvision host and password file are required")
            if profile(self.profile).kind != "switch":
                raise ValueError("Hikvision collection supports switch profiles only")
            if self.synthetic_file is not None:
                raise ValueError("Select either a synthetic scenario or Hikvision collection")
        if self.telemetry_source == "routeros":
            if not all(
                (
                    self.routeros_host,
                    self.routeros_user,
                    self.routeros_password_file,
                )
            ):
                raise ValueError("RouterOS host, user and password file are required")
            if profile(self.profile).kind == "switch" and self.routeros_map_file is None:
                raise ValueError("Switch collection requires a port map")
            if self.synthetic_file is not None:
                raise ValueError("Select either a synthetic scenario or RouterOS collection")
        return self

    @field_validator("inform_url")
    @classmethod
    def valid_url(cls, value: str) -> str:
        parsed = urlsplit(value)
        if (
            parsed.scheme not in ("http", "https")
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.path != "/inform"
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("Use an HTTP(S) /inform URL without credentials, query or fragment")
        _ = parsed.port
        return value

    @field_validator("device_ip")
    @classmethod
    def valid_ip(cls, value: str) -> str:
        return str(ipaddress.IPv4Address(value))

    @field_validator("encryption")
    @classmethod
    def valid_mode(cls, value: str) -> str:
        if value not in ("cbc", "gcm"):
            raise ValueError("Expected cbc or gcm")
        return value

    @field_validator("profile")
    @classmethod
    def valid_profile(cls, value: str) -> str:
        profile(value)
        return value

    @classmethod
    def from_env(cls) -> "Settings":
        return cls.model_validate(
            {
                name: os.environ[f"SWITCHBRIDGE_{name.upper()}"]
                for name in cls.model_fields
                if f"SWITCHBRIDGE_{name.upper()}" in os.environ
            }
        )
