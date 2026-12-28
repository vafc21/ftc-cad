"""Server settings, read from environment variables."""
from __future__ import annotations

import ipaddress
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

DB_NAME = "ftccad.db"


class ConfigError(Exception):
    """A setting is missing or wrong; the message is meant to be shown as it is."""


# The only addresses the public port may use: this computer's Tailscale address, or loopback
# for tests and development. Nothing else, so the server cannot end up on a home or school network.
_ALLOWED = [ipaddress.ip_network(n) for n in (
    "100.64.0.0/10", "fd7a:115c:a1e0::/48", "127.0.0.0/8", "::1/128",
)]


def _allowed(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return any(address in net for net in _ALLOWED if net.version == address.version)


def is_allowed_address(text: str) -> bool:
    """A client address that may join: Tailscale or loopback. An IPv4 address written as IPv6 counts as IPv4."""
    try:
        address = ipaddress.ip_address(text)
    except ValueError:
        return False
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    return _allowed(address)


def _clean_host(host: str) -> str:
    text = host.strip().removeprefix("[").removesuffix("]").strip()
    try:
        address = ipaddress.ip_address(text)
    except ValueError:
        address = None
    if address is None or not _allowed(address):
        raise ConfigError(
            "FTCCAD_PUBLIC_HOST must be this computer's Tailscale address. "
            "Use the address from `tailscale ip -4`."
        )
    return str(address)


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    public_host: str
    public_port: int = 8787
    mcp_port: int = 8788
    max_jobs: int = 2
    laptop_wait_s: int = 1800

    def __post_init__(self):
        object.__setattr__(self, "public_host", _clean_host(self.public_host))

    @property
    def db_path(self) -> Path:
        return self.data_dir / DB_NAME

    @property
    def files_dir(self) -> Path:
        """The file store: imported STEP files, once per SHA-256."""
        return files_dir_of(self.data_dir)

    @property
    def parts_dir(self) -> Path:
        """The part library's own database (parts.db), and downloads while they are checked."""
        return parts_dir_of(self.data_dir)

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
            mcp_port_from_env(env),
            _number(env, "FTCCAD_MAX_JOBS", 2, 1, 1000),
            _number(env, "FTCCAD_LAPTOP_WAIT_S", 1800, 1, 10**7),
        )


def data_dir_from_env(env: Mapping[str, str]) -> Path:
    value = env.get("FTCCAD_DATA_DIR", "").strip()
    if not value:
        raise ConfigError("Set FTCCAD_DATA_DIR to the folder for the server's data.")
    return Path(value)


def files_dir_of(data_dir: Path) -> Path:
    """The file store in a data folder."""
    return data_dir / "files"


def parts_dir_of(data_dir: Path) -> Path:
    """The part library's folder in a data folder."""
    return data_dir / "parts"


def mcp_port_from_env(env: Mapping[str, str]) -> int:
    return _number(env, "FTCCAD_MCP_PORT", 8788, 1, 65535)


def backup_dir_from_env(env: Mapping[str, str]) -> Path:
    """Where the nightly copies of the database (and, in `files`, of the file store) go: FTCCAD_BACKUP_DIR, else
    `backups` next to the data."""
    value = env.get("FTCCAD_BACKUP_DIR", "").strip()
    return Path(value) if value else data_dir_from_env(env).parent / "backups"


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
