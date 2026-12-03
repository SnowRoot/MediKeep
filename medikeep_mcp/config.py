"""Environment-driven configuration for the MediKeep MCP server."""

from __future__ import annotations

import os
from dataclasses import dataclass


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Config:
    """Runtime configuration for the MCP server and its MediKeep client."""

    # Base URL of the MediKeep API (no trailing slash).
    base_url: str
    # Credentials used to obtain a JWT (auto re-login). Either these OR api_token.
    username: str | None
    password: str | None
    # Optional TOTP secret so 2FA accounts can log in non-interactively.
    totp_secret: str | None
    # Optional pre-issued JWT. When set, credentials are ignored and the token
    # is used as-is (no re-login). Useful for 2FA users who raise
    # ACCESS_TOKEN_EXPIRE_MINUTES.
    api_token: str | None
    # Server bind settings.
    host: str
    port: int
    # Enable write (mutating) tools. Read tools are always available.
    allow_write: bool
    # Per-request HTTP timeout (seconds).
    request_timeout: float

    @property
    def uses_static_token(self) -> bool:
        return bool(self.api_token)


def load_config() -> Config:
    """Build a Config from the process environment."""
    base_url = os.getenv("MEDIKEEP_BASE_URL", "http://localhost:8000").rstrip("/")
    return Config(
        base_url=base_url,
        username=os.getenv("MEDIKEEP_USERNAME") or None,
        password=os.getenv("MEDIKEEP_PASSWORD") or None,
        totp_secret=os.getenv("MEDIKEEP_TOTP_SECRET") or None,
        api_token=os.getenv("MEDIKEEP_API_TOKEN") or None,
        host=os.getenv("MCP_HOST", "0.0.0.0"),
        port=int(os.getenv("MCP_PORT", "8080")),
        allow_write=_env_bool("MCP_ALLOW_WRITE", False),
        request_timeout=float(os.getenv("MCP_REQUEST_TIMEOUT", "30")),
    )
