"""Server settings, read from environment variables."""
from __future__ import annotations

import ipaddress
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

DB_NAME = "ftccad.db"


class ConfigError(Exception):
    """A setting is missing or wrong; the message is meant to be shown as it is."""


def _check_host(host: str) -> None:
    text = host.strip().strip("[]")
    unspecified = text in ("", "*")
    if not unspecified:
        try:
            unspecified = ipaddress.ip_address(text).is_unspecified
        except ValueError:
            pass
    if unspecified:
        raise ConfigError(
            "FTCCAD_PUBLIC_HOST must be this computer's private Tailscale address, "
            "not an address that listens everywhere."
        )


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    public_host: str
    public_port: int = 8787
    mcp_port: int = 8788
    max_jobs: int = 2
    laptop_wait_s: int = 1800

    def __post_init__(self):
        _check_host(self.public_host)

    @property
    def db_path(self) -> Path:
        return self.data_dir / DB_NAME

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> Settings:
        data_dir = data_dir_from_env(env)
        host = env.get("FTCCAD_PUBLIC_HOST")
        if host is None:
            raise ConfigError("Set FTCCAD_PUBLIC_HOST to this computer's Tailscale address.")
        return cls(
            data_dir,
            host,
            _number(env, "FTCCAD_PUBLIC_PORT", 8787, 1, 65535),
            _number(env, "FTCCAD_MCP_PORT", 8788, 1, 65535),
            _number(env, "FTCCAD_MAX_JOBS", 2, 1, 1000),
            _number(env, "FTCCAD_LAPTOP_WAIT_S", 1800, 1, 10**7),
        )


def data_dir_from_env(env: Mapping[str, str]) -> Path:
    value = env.get("FTCCAD_DATA_DIR", "").strip()
    if not value:
        raise ConfigError("Set FTCCAD_DATA_DIR to the folder for the server's data.")
    return Path(value)


def _number(env: Mapping[str, str], name: str, default: int, low: int, high: int) -> int:
    if name not in env:
        return default
    try:
        value = int(env[name])
    except ValueError:
        value = low - 1
    if not low <= value <= high:
        raise ConfigError(f"{name} must be a whole number from {low} to {high}.")
    return value
