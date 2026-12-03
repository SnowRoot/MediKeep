"""HTTP client for the MediKeep REST API with automatic token management.

Auth model
----------
MediKeep signs JWTs with a limited lifetime (default 480 minutes, see
ACCESS_TOKEN_EXPIRE_MINUTES). For a long-running MCP service the client
therefore logs in with stored credentials (username/password) on startup and
re-logins before the token expires. If the account has two-factor auth
enabled the login response is an MfaChallenge; a TOTP code is generated from
the configured TOTP secret and verified via /auth/two-factor/verify.

A static pre-issued JWT can be supplied instead (MEDIKEEP_API_TOKEN); it is
then used as-is and never refreshed.

Credentials and tokens are never written to logs.
"""

from __future__ import annotations

import base64
import json
import logging
import threading
import time
from typing import Any, Optional

import httpx
import pyotp

logger = logging.getLogger("medikeep-mcp")

API_PREFIX = "/api/v1"

# Matches the app default of ACCESS_TOKEN_EXPIRE_MINUTES=480.
DEFAULT_TOKEN_TTL_SECONDS = 480 * 60
# Re-login once we have used this fraction of the token's lifetime.
TOKEN_REFRESH_FRACTION = 0.8


class MediKeepError(RuntimeError):
    """A MediKeep API request failed."""

    def __init__(self, message: str, status_code: Optional[int] = None, detail: Any = None):
        super().__init__(message)
        self.status_code = status_code
        self.detail = detail


class MediKeepClient:
    """A small synchronous client for the MediKeep API.

    Parameters
    ----------
    base_url:
        MediKeep base URL, e.g. ``http://localhost:8000``.
    username / password / totp_secret:
        Credentials for automatic login and re-login.
    api_token:
        Optional static JWT. When given, no login requests are made.
    transport:
        Optional httpx transport, used by tests to inject a mock.
    """

    def __init__(
        self,
        base_url: str,
        *,
        username: Optional[str] = None,
        password: Optional[str] = None,
        totp_secret: Optional[str] = None,
        api_token: Optional[str] = None,
        timeout: float = 30.0,
        transport: Optional[httpx.BaseTransport] = None,
    ):
        self._username = username
        self._password = password
        self._totp_secret = totp_secret
        self._static_token = api_token
        self._token: Optional[str] = api_token
        self._token_obtained_at = time.time() if api_token else 0.0
        self._token_ttl: float = DEFAULT_TOKEN_TTL_SECONDS
        self._http = httpx.Client(
            base_url=base_url.rstrip("/"),
            timeout=timeout,
            transport=transport,
        )
        # httpx.Client is not thread-safe and MCP tool calls run in worker
        # threads; serialize the token lifecycle and requests.
        self._lock = threading.RLock()

    # ------------------------------------------------------------------ #
    # Token management
    # ------------------------------------------------------------------ #

    @staticmethod
    def _jwt_expires_at(token: str) -> Optional[float]:
        """Decode the JWT payload (unverified) to read the exp claim."""
        try:
            payload_b64 = token.split(".")[1]
            padding = "=" * (-len(payload_b64) % 4)
            payload = json.loads(base64.urlsafe_b64decode(payload_b64 + padding))
            return float(payload["exp"]) if "exp" in payload else None
        except (IndexError, KeyError, ValueError, TypeError):
            return None

    def _token_needs_refresh(self) -> bool:
        if self._static_token or not self._token:
            return not self._token
        now = time.time()
        age = now - self._token_obtained_at
        if age >= self._token_ttl * TOKEN_REFRESH_FRACTION:
            return True
        expires_at = self._jwt_expires_at(self._token)
        if expires_at is not None and expires_at - now < 60:
            return True
        return False

    def _login(self) -> str:
        """Log in (handling the optional 2FA step) and return a JWT."""
        if not self._username or not self._password:
            raise MediKeepError(
                "No MediKeep credentials configured. Set MEDIKEEP_USERNAME and "
                "MEDIKEEP_PASSWORD, or MEDIKEEP_API_TOKEN."
            )
        resp = self._http.post(
            f"{API_PREFIX}/auth/login",
            data={"username": self._username, "password": self._password},
        )
        body = self._parse_body(resp)
        if resp.status_code >= 400:
            raise MediKeepError(
                f"MediKeep login failed (HTTP {resp.status_code}): {_sanitize_detail(body)}",
                status_code=resp.status_code,
                detail=_sanitize_detail(body),
            )
        if body.get("mfa_required"):
            if not self._totp_secret:
                raise MediKeepError(
                    "The MediKeep account requires two-factor auth. Set "
                    "MEDIKEEP_TOTP_SECRET (the TOTP secret), or use a static "
                    "MEDIKEEP_API_TOKEN instead."
                )
            body = self._verify_totp(body["mfa_ticket"])
        token = body.get("access_token")
        if not token:
            raise MediKeepError("MediKeep login response did not include an access_token")
        return token

    def _verify_totp(self, mfa_ticket: str) -> dict[str, Any]:
        code = pyotp.TOTP(self._totp_secret).now()
        resp = self._http.post(
            f"{API_PREFIX}/auth/two-factor/verify",
            json={"mfa_ticket": mfa_ticket, "code": code, "method": "totp"},
        )
        body = self._parse_body(resp)
        if resp.status_code >= 400:
            raise MediKeepError(
                f"MediKeep two-factor verification failed (HTTP {resp.status_code}): "
                f"{_sanitize_detail(body)}",
                status_code=resp.status_code,
                detail=_sanitize_detail(body),
            )
        return body

    def _store_token(self, token: str) -> None:
        self._token = token
        self._token_obtained_at = time.time()
        expires_at = self._jwt_expires_at(token)
        if expires_at is not None:
            self._token_ttl = max(expires_at - time.time(), 60)
        else:
            self._token_ttl = DEFAULT_TOKEN_TTL_SECONDS
        logger.info("Obtained a new MediKeep access token (ttl %.0fs)", self._token_ttl)

    def ensure_token(self) -> str:
        """Return a valid token, logging in (or re-logging in) if needed."""
        with self._lock:
            if self._token_needs_refresh() or not self._token:
                self._store_token(self._login())
            assert self._token is not None
            return self._token

    # ------------------------------------------------------------------ #
    # HTTP
    # ------------------------------------------------------------------ #

    @staticmethod
    def _parse_body(resp: httpx.Response) -> Any:
        try:
            return resp.json()
        except ValueError:
            return resp.text[:500] if resp.text else None

    def request(
        self,
        method: str,
        path: str,
        *,
        params: Optional[dict[str, Any]] = None,
        json_body: Optional[dict[str, Any]] = None,
    ) -> Any:
        """Perform an authenticated request and return the decoded JSON body."""
        with self._lock:
            full_path = path if path.startswith("/") else f"{API_PREFIX}/{path.lstrip('/')}"
            response = self._http.request(
                method,
                full_path,
                params=params,
                json=json_body,
                headers={"Authorization": f"Bearer {self.ensure_token()}"},
            )
            if response.status_code == 401 and not self._static_token:
                # Token may have been revoked or expired server-side: re-login once.
                logger.info("Got 401 from MediKeep; re-logging in and retrying once")
                self._store_token(self._login())
                response = self._http.request(
                    method,
                    full_path,
                    params=params,
                    json=json_body,
                    headers={"Authorization": f"Bearer {self._token}"},
                )
            if response.status_code >= 400:
                body = self._parse_body(response)
                raise MediKeepError(
                    f"MediKeep API error {response.status_code} on {method} {path}: "
                    f"{_sanitize_detail(body)}",
                    status_code=response.status_code,
                    detail=_sanitize_detail(body),
                )
            if response.status_code == 204 or not response.content:
                return None
            return self._parse_body(response)

    def get(self, path: str, **params: Any) -> Any:
        clean = {k: v for k, v in params.items() if v is not None}
        return self.request("GET", path, params=clean)

    def post(self, path: str, **body: Any) -> Any:
        clean = {k: v for k, v in body.items() if v is not None}
        return self.request("POST", path, json_body=clean)

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> "MediKeepClient":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


def _sanitize_detail(body: Any) -> str:
    """Render an API error body for messages/logs without leaking secrets.

    MediKeep error responses use an envelope like
    ``{"status": "FAIL", "message": "...", "error_code": "...", "detail": null}``
    where the human-readable reason is in ``message`` and ``detail`` is null,
    so fall back to ``message`` when ``detail`` is missing or empty.
    """
    if isinstance(body, dict):
        detail = body.get("detail") or body.get("message") or body
    else:
        detail = body
    if isinstance(detail, str):
        return detail[:500]
    try:
        return json.dumps(detail, default=str)[:500]
    except (TypeError, ValueError):
        return str(detail)[:500]
