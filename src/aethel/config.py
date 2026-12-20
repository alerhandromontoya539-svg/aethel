from __future__ import annotations

import os
import ipaddress
from dataclasses import dataclass
from pathlib import Path


def default_data_dir() -> Path:
    override = os.environ.get("AETHEL_HOME")
    if override:
        return Path(override).expanduser()
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA")
        if base:
            return Path(base) / "Aethel"
    return Path.home() / ".local" / "share" / "aethel"


@dataclass(slots=True)
class Settings:
    data_dir: Path
    agent_id: str = "aethel-primary"
    host: str = "127.0.0.1"
    port: int = 8765
    tls_cert: Path | None = None
    tls_key: Path | None = None
    allow_lan: bool = False
    autonomy_poll_seconds: float = 10.0

    @property
    def database_path(self) -> Path:
        return self.data_dir / "aethel.sqlite3"

    def validate_server(self) -> None:
        if not 1 <= self.port <= 65535:
            raise ValueError("port must be between 1 and 65535")
        if self.host.casefold() == "localhost":
            is_loopback = True
        else:
            try:
                address = ipaddress.ip_address(self.host)
            except ValueError as exc:
                raise ValueError("bind host must be localhost or an explicit IP address") from exc
            is_loopback = address.is_loopback
        if not is_loopback:
            if not address.is_private:
                raise ValueError("LAN binding is restricted to a private IP address")
            if not self.allow_lan:
                raise ValueError("non-loopback binding requires explicit LAN opt-in")
            if self.tls_cert is None or self.tls_key is None:
                raise ValueError("LAN binding requires TLS certificate and private key")
            if not self.tls_cert.is_file() or not self.tls_key.is_file():
                raise ValueError("configured TLS certificate/key do not exist")
            if self.host in {"0.0.0.0", "::"}:
                raise ValueError("wildcard binds are disabled; select a private LAN address")
