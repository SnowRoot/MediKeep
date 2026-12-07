"""Tests for the MediKeep MCP server package (medikeep_mcp).

No MediKeep instance or network access is needed: a mock httpx transport is
injected into MediKeepClient, and the client is passed to build_server().

The MCP SDK is not a dependency of the MediKeep app itself, so the whole
module is skipped when it is not installed. Install the MCP server
dependencies first to run these tests:

    pip install -r medikeep_mcp/requirements.txt
    pytest tests/test_mcp_tools.py -v
"""

from __future__ import annotations

import base64
import json
import time
import urllib.parse
from typing import Any, Callable, Optional

import httpx
import pytest

pytest.importorskip("mcp")
pytest.importorskip("pyotp")

import pyotp  # noqa: E402
from mcp.server.mcpserver.exceptions import ToolError  # noqa: E402

from medikeep_mcp.client import API_PREFIX, MediKeepClient, MediKeepError  # noqa: E402
from medikeep_mcp.config import Config, load_config  # noqa: E402
from medikeep_mcp.server import build_server  # noqa: E402

BASE_URL = "http://medikeep.test"
USERNAME = "alice@example.com"
PASSWORD = "hunter22"
TOTP_SECRET = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"
# Matches the client's default token lifetime (ACCESS_TOKEN_EXPIRE_MINUTES=480).
TOKEN_TTL = 480 * 60
LOGIN_PATH = f"{API_PREFIX}/auth/login"
VERIFY_PATH = f"{API_PREFIX}/auth/two-factor/verify"
PROFILE_PATH = f"{API_PREFIX}/patients/me"
ACTIVE_PATIENT_PATH = f"{API_PREFIX}/patient-management/active/current"
PATIENTS_LIST_PATH = f"{API_PREFIX}/patient-management/"
RECENT_ACTIVITY_PATH = f"{API_PREFIX}/patients/recent-activity/"

READ_TOOL_NAMES = {
    "search_records",
    "get_patient_profile",
    "list_accessible_patients",
    "get_dashboard_stats",
    "get_recent_activity",
    "list_medications",
    "get_medication",
    "list_conditions",
    "list_allergies",
    "list_immunizations",
    "list_procedures",
    "list_treatments",
    "list_encounters",
    "list_practitioners",
    "list_lab_results",
    "get_lab_result",
    "get_lab_components",
    "search_lab_components",
    "list_vitals",
    "list_symptoms",
    "list_symptom_occurrences",
    "list_injuries",
    "list_imaging_studies",
}

WRITE_TOOL_NAMES = {
    "add_medication",
    "add_vital",
    "add_symptom",
    "log_symptom_occurrence",
    "add_condition",
    "add_allergy",
    "add_immunization",
    "add_lab_result",
    "add_encounter",
    "add_treatment",
    "add_procedure",
}


def _b64(data: dict) -> str:
    return base64.urlsafe_b64encode(json.dumps(data).encode()).rstrip(b"=").decode()


def make_jwt(exp: Optional[float] = None) -> str:
    """Build a structurally valid (unsigned) JWT with an optional exp claim."""
    payload: dict[str, Any] = {"sub": "patient-1"}
    if exp is not None:
        payload["exp"] = int(exp)
    return f"{_b64({'alg': 'HS256', 'typ': 'JWT'})}.{_b64(payload)}.signature"


def fresh_token() -> str:
    return make_jwt(time.time() + TOKEN_TTL)


class MockTransport(httpx.BaseTransport):
    """httpx transport that records requests and delegates to a handler."""

    def __init__(self, handler: Callable[[httpx.Request], httpx.Response]):
        self._handler = handler
        self.requests: list[httpx.Request] = []

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self._handler(request)


def make_client(transport: MockTransport, **kwargs: Any) -> MediKeepClient:
    defaults = dict(username=USERNAME, password=PASSWORD)
    defaults.update(kwargs)
    return MediKeepClient(BASE_URL, timeout=5, transport=transport, **defaults)


def make_config(**overrides: Any) -> Config:
    base = dict(
        base_url=BASE_URL,
        username=USERNAME,
        password=PASSWORD,
        totp_secret=None,
        api_token=None,
        host="0.0.0.0",
        port=8080,
        allow_write=False,
        request_timeout=5,
    )
    base.update(overrides)
    return Config(**base)


def build_tools(client: MediKeepClient, allow_write: bool = False):
    """Build the MCP server against ``client`` and return its tool manager."""
    server = build_server(make_config(allow_write=allow_write), client)
    return server._tool_manager


def default_handler(token: Optional[str] = None, payload: Any = None):
    """Handler that answers logins and all other requests with 200."""
    token = token or fresh_token()

    def handle(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == LOGIN_PATH:
            return httpx.Response(200, json={"access_token": token})
        return httpx.Response(200, json={"ok": True} if payload is None else payload)

    return handle


ENV_KEYS = (
    "MEDIKEEP_BASE_URL",
    "MEDIKEEP_USERNAME",
    "MEDIKEEP_PASSWORD",
    "MEDIKEEP_API_TOKEN",
    "MEDIKEEP_TOTP_SECRET",
    "MCP_HOST",
    "MCP_PORT",
    "MCP_ALLOW_WRITE",
    "MCP_REQUEST_TIMEOUT",
)


@pytest.fixture
def clean_env(monkeypatch):
    for key in ENV_KEYS:
        monkeypatch.delenv(key, raising=False)


class TestLoadConfig:
    def test_defaults(self, clean_env):
        cfg = load_config()
        assert cfg.base_url == "http://localhost:8000"
        assert cfg.username is None
        assert cfg.password is None
        assert cfg.totp_secret is None
        assert cfg.api_token is None
        assert cfg.host == "0.0.0.0"
        assert cfg.port == 8080
        assert cfg.allow_write is False
        assert cfg.request_timeout == 30.0
        assert not cfg.uses_static_token

    def test_env_values(self, clean_env, monkeypatch):
        monkeypatch.setenv("MEDIKEEP_BASE_URL", "http://med:8000/")
        monkeypatch.setenv("MEDIKEEP_USERNAME", USERNAME)
        monkeypatch.setenv("MEDIKEEP_PASSWORD", PASSWORD)
        monkeypatch.setenv("MEDIKEEP_TOTP_SECRET", TOTP_SECRET)
        monkeypatch.setenv("MCP_HOST", "127.0.0.1")
        monkeypatch.setenv("MCP_PORT", "9000")
        monkeypatch.setenv("MCP_ALLOW_WRITE", "yes")
        monkeypatch.setenv("MCP_REQUEST_TIMEOUT", "12.5")
        cfg = load_config()
        assert cfg.base_url == "http://med:8000"  # trailing slash stripped
        assert cfg.username == USERNAME
        assert cfg.password == PASSWORD
        assert cfg.totp_secret == TOTP_SECRET
        assert cfg.host == "127.0.0.1"
        assert cfg.port == 9000
        assert cfg.allow_write is True
        assert cfg.request_timeout == 12.5

    def test_api_token(self, clean_env, monkeypatch):
        monkeypatch.setenv("MEDIKEEP_API_TOKEN", "static.jwt")
        cfg = load_config()
        assert cfg.api_token == "static.jwt"
        assert cfg.uses_static_token

    @pytest.mark.parametrize("raw", ["0", "false", "no", "off", ""])
    def test_allow_write_false_values(self, clean_env, monkeypatch, raw):
        monkeypatch.setenv("MCP_ALLOW_WRITE", raw)
        assert load_config().allow_write is False

    @pytest.mark.parametrize("raw", ["1", "true", "TRUE", "yes", "on"])
    def test_allow_write_true_values(self, clean_env, monkeypatch, raw):
        monkeypatch.setenv("MCP_ALLOW_WRITE", raw)
        assert load_config().allow_write is True


class TestClientAuth:
    def test_login_is_form_encoded_and_token_used_as_bearer(self):
        token = fresh_token()
        profile = {"id": 7, "first_name": "Alice"}

        def handle(request: httpx.Request) -> httpx.Response:
            if request.method == "POST" and request.url.path == LOGIN_PATH:
                assert request.headers["content-type"].startswith(
                    "application/x-www-form-urlencoded"
                )
                form = urllib.parse.parse_qs(request.content.decode())
                assert form == {"username": [USERNAME], "password": [PASSWORD]}
                return httpx.Response(
                    200, json={"access_token": token, "token_type": "Bearer"}
                )
            assert request.method == "GET"
            assert request.url.path == PROFILE_PATH
            assert request.headers["authorization"] == f"Bearer {token}"
            return httpx.Response(200, json=profile)

        transport = MockTransport(handle)
        with make_client(transport) as client:
            assert client.get("patients/me") == profile

        assert [r.method for r in transport.requests] == ["POST", "GET"]

    def test_login_failure_raises(self):
        def handle(request: httpx.Request) -> httpx.Response:
            return httpx.Response(401, json={"detail": "Incorrect credentials"})

        transport = MockTransport(handle)
        with make_client(transport) as client:
            with pytest.raises(MediKeepError) as exc_info:
                client.get("patients/me")
        err = exc_info.value
        assert err.status_code == 401
        assert "login failed" in str(err)
        assert "Incorrect credentials" in str(err)
        assert err.detail == "Incorrect credentials"

    def test_login_response_without_token_raises(self):
        transport = MockTransport(
            lambda r: httpx.Response(200, json={"token_type": "Bearer"})
        )
        with make_client(transport) as client:
            with pytest.raises(MediKeepError, match="access_token"):
                client.get("patients/me")

    def test_no_credentials_raises_without_http(self):
        transport = MockTransport(lambda r: httpx.Response(200, json={}))
        client = MediKeepClient(BASE_URL, timeout=5, transport=transport)
        with pytest.raises(MediKeepError, match="credentials configured"):
            client.get("patients/me")
        assert transport.requests == []  # no request was even attempted

    def test_static_token_skips_login(self):
        token = "static.jwt"

        def handle(request: httpx.Request) -> httpx.Response:
            assert request.url.path == PROFILE_PATH
            assert request.headers["authorization"] == f"Bearer {token}"
            return httpx.Response(200, json={"id": 7})

        transport = MockTransport(handle)
        with make_client(transport, api_token=token) as client:
            assert client.get("patients/me") == {"id": 7}

        assert [r.url.path for r in transport.requests] == [PROFILE_PATH]

    def test_totp_flow(self):
        token = fresh_token()
        verify_calls: list[dict] = []

        def handle(request: httpx.Request) -> httpx.Response:
            if request.method == "POST" and request.url.path == LOGIN_PATH:
                return httpx.Response(
                    200, json={"mfa_required": True, "mfa_ticket": "ticket-123"}
                )
            if request.method == "POST" and request.url.path == VERIFY_PATH:
                body = json.loads(request.content)
                verify_calls.append(body)
                return httpx.Response(200, json={"access_token": token})
            assert request.url.path == PROFILE_PATH
            assert request.headers["authorization"] == f"Bearer {token}"
            return httpx.Response(200, json={"id": 7})

        transport = MockTransport(handle)
        with make_client(transport, totp_secret=TOTP_SECRET) as client:
            assert client.get("patients/me") == {"id": 7}

        assert [r.url.path for r in transport.requests] == [LOGIN_PATH, VERIFY_PATH, PROFILE_PATH]
        # The TOTP code must be a valid code for the configured secret.
        (body,) = verify_calls
        assert body["mfa_ticket"] == "ticket-123"
        assert body["method"] == "totp"
        assert pyotp.TOTP(TOTP_SECRET).verify(body["code"], valid_window=1)

    def test_totp_required_but_no_secret_raises(self):
        def handle(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200, json={"mfa_required": True, "mfa_ticket": "ticket-123"}
            )

        transport = MockTransport(handle)
        with make_client(transport) as client:
            with pytest.raises(MediKeepError, match="two-factor"):
                client.get("patients/me")
        assert [r.url.path for r in transport.requests] == [LOGIN_PATH]

    def test_totp_verification_rejected(self):
        def handle(request: httpx.Request) -> httpx.Response:
            if request.url.path == VERIFY_PATH:
                return httpx.Response(403, json={"detail": "Invalid code"})
            return httpx.Response(
                200, json={"mfa_required": True, "mfa_ticket": "ticket-123"}
            )

        transport = MockTransport(handle)
        with make_client(transport, totp_secret=TOTP_SECRET) as client:
            with pytest.raises(MediKeepError) as exc_info:
                client.get("patients/me")
        assert exc_info.value.status_code == 403
        assert "two-factor verification failed" in str(exc_info.value)

    def test_401_triggers_relogin_and_retry(self):
        token1, token2 = fresh_token(), fresh_token()
        logins = {"count": 0}
        data_calls = {"count": 0}

        def handle(request: httpx.Request) -> httpx.Response:
            if request.method == "POST" and request.url.path == LOGIN_PATH:
                logins["count"] += 1
                token = token1 if logins["count"] == 1 else token2
                return httpx.Response(200, json={"access_token": token})
            data_calls["count"] += 1
            if data_calls["count"] == 1:
                assert request.headers["authorization"] == f"Bearer {token1}"
                return httpx.Response(401, json={"detail": "Token expired"})
            assert request.headers["authorization"] == f"Bearer {token2}"
            return httpx.Response(200, json={"id": 7})

        transport = MockTransport(handle)
        with make_client(transport) as client:
            assert client.get("patients/me") == {"id": 7}

        assert logins["count"] == 2
        assert data_calls["count"] == 2

    def test_relogin_when_fraction_of_lifetime_used(self):
        token1, token2 = fresh_token(), fresh_token()
        logins = {"count": 0}

        def handle(request: httpx.Request) -> httpx.Response:
            if request.method == "POST" and request.url.path == LOGIN_PATH:
                logins["count"] += 1
                token = token1 if logins["count"] == 1 else token2
                return httpx.Response(200, json={"access_token": token})
            return httpx.Response(200, json={"id": 7})

        transport = MockTransport(handle)
        with make_client(transport) as client:
            client.get("patients/me")
            # Age the stored token past the 0.8 refresh fraction.
            client._token_obtained_at = time.time() - TOKEN_TTL * 0.8 - 5
            client.get("patients/me")

        assert logins["count"] == 2
        last_data = [
            r for r in transport.requests if r.url.path == PROFILE_PATH
        ][-1]
        assert last_data.headers["authorization"] == f"Bearer {token2}"

    def test_relogin_when_jwt_about_to_expire(self):
        token1 = make_jwt(time.time() + 30)  # under 60s remaining
        token2 = fresh_token()
        logins = {"count": 0}

        def handle(request: httpx.Request) -> httpx.Response:
            if request.method == "POST" and request.url.path == LOGIN_PATH:
                logins["count"] += 1
                token = token1 if logins["count"] == 1 else token2
                return httpx.Response(200, json={"access_token": token})
            return httpx.Response(200, json={"id": 7})

        transport = MockTransport(handle)
        with make_client(transport) as client:
            client.get("patients/me")
            client.get("patients/me")

        assert logins["count"] == 2


class TestClientErrors:
    def _error_client(
        self, response: httpx.Response
    ) -> tuple[MediKeepClient, MockTransport]:
        # Login succeeds; the error is returned for the data request itself.
        def handle(request: httpx.Request) -> httpx.Response:
            if request.method == "POST" and request.url.path == LOGIN_PATH:
                return httpx.Response(200, json={"access_token": fresh_token()})
            return response

        transport = MockTransport(handle)
        return make_client(transport), transport

    def test_api_error_raises_medikeeperror(self):
        client, _ = self._error_client(
            httpx.Response(500, json={"detail": "boom"})
        )
        with client:
            with pytest.raises(MediKeepError) as exc_info:
                client.get("patients/me")
        err = exc_info.value
        assert err.status_code == 500
        assert "500" in str(err)
        assert "boom" in str(err)
        assert err.detail == "boom"

    def test_api_error_detail_is_truncated(self):
        client, _ = self._error_client(
            httpx.Response(500, json={"detail": "x" * 2000})
        )
        with client:
            with pytest.raises(MediKeepError) as exc_info:
                client.get("patients/me")
        message = str(exc_info.value)
        assert "x" * 500 in message
        assert "x" * 501 not in message

    def test_non_json_error_body_is_included(self):
        client, _ = self._error_client(httpx.Response(502, text="Bad Gateway"))
        with client:
            with pytest.raises(MediKeepError, match="Bad Gateway"):
                client.get("patients/me")

    def test_401_is_not_retried_for_static_token(self):
        def handle(request: httpx.Request) -> httpx.Response:
            return httpx.Response(401, json={"detail": "Token expired"})

        transport = MockTransport(handle)
        with make_client(transport, api_token="static.jwt") as client:
            with pytest.raises(MediKeepError) as exc_info:
                client.get("patients/me")
        assert exc_info.value.status_code == 401
        # No re-login attempt was made (static tokens are never refreshed).
        assert [r.url.path for r in transport.requests] == [PROFILE_PATH]


class TestToolRegistration:
    def test_read_tools_registered_by_default(self):
        transport = MockTransport(default_handler())
        tm = build_tools(make_client(transport), allow_write=False)
        names = {t.name for t in tm.list_tools()}
        assert names == READ_TOOL_NAMES

    def test_write_tools_registered_when_enabled(self):
        transport = MockTransport(default_handler())
        tm = build_tools(make_client(transport), allow_write=True)
        names = {t.name for t in tm.list_tools()}
        assert names == READ_TOOL_NAMES | WRITE_TOOL_NAMES

    def test_write_tools_absent_when_disabled(self):
        transport = MockTransport(default_handler())
        tm = build_tools(make_client(transport), allow_write=False)
        names = {t.name for t in tm.list_tools()}
        assert not (names & WRITE_TOOL_NAMES)
        assert tm.get_tool("add_medication") is None

    def test_all_tools_have_descriptions(self):
        transport = MockTransport(default_handler())
        tm = build_tools(make_client(transport), allow_write=True)
        assert len(tm.list_tools()) == len(READ_TOOL_NAMES | WRITE_TOOL_NAMES)
        for tool in tm.list_tools():
            assert tool.description


class TestToolBehavior:
    def test_search_records_sends_query_params(self):
        captured: dict[str, Any] = {}

        def handle(request: httpx.Request) -> httpx.Response:
            if request.method == "POST" and request.url.path == LOGIN_PATH:
                return httpx.Response(200, json={"access_token": fresh_token()})
            assert request.url.path == f"{API_PREFIX}/search/"
            captured["params"] = request.url.params
            return httpx.Response(200, json={"medications": [{"id": 1}]})

        transport = MockTransport(handle)
        tm = build_tools(make_client(transport))
        result = tm.get_tool("search_records").fn(
            q="aspirin", types=["medications", "lab_results"]
        )
        assert result == {"medications": [{"id": 1}]}

        params = captured["params"]
        assert params["q"] == "aspirin"
        items = params.multi_items()
        assert ("types", "medications") in items
        assert ("types", "lab_results") in items
        assert params["sort"] == "relevance"  # default
        assert params["limit"] == "20"  # default
        assert params["skip"] == "0"  # default
        assert "date_from" not in params  # None values are stripped
        assert "date_to" not in params

    def test_get_medication_builds_detail_path(self):
        captured: dict[str, Any] = {}

        def handle(request: httpx.Request) -> httpx.Response:
            if request.method == "POST" and request.url.path == LOGIN_PATH:
                return httpx.Response(200, json={"access_token": fresh_token()})
            captured["path"] = request.url.path
            return httpx.Response(200, json={"id": 42, "medication_name": "Aspirin"})

        transport = MockTransport(handle)
        tm = build_tools(make_client(transport))
        result = tm.get_tool("get_medication").fn(medication_id=42)
        assert result["id"] == 42
        assert captured["path"] == f"{API_PREFIX}/medications/42"

    def test_list_tool_strips_none_filters(self):
        captured: dict[str, Any] = {}

        def handle(request: httpx.Request) -> httpx.Response:
            if request.method == "POST" and request.url.path == LOGIN_PATH:
                return httpx.Response(200, json={"access_token": fresh_token()})
            captured["params"] = request.url.params
            return httpx.Response(200, json=[])

        transport = MockTransport(handle)
        tm = build_tools(make_client(transport))
        result = tm.get_tool("list_medications").fn()

        # Bare JSON arrays from list endpoints are wrapped so the MCP SDK
        # renders structured content (an empty list would be no content).
        # An empty page is shorter than the limit, so has_more is False.
        assert result == {"items": [], "count": 0, "has_more": False}

        params = captured["params"]
        assert "name" not in params
        assert "status" not in params
        assert "patient_id" not in params
        assert params["limit"] == "50"
        assert params["skip"] == "0"

    def test_list_tool_wraps_nonempty_array(self):
        def handle(request: httpx.Request) -> httpx.Response:
            if request.method == "POST" and request.url.path == LOGIN_PATH:
                return httpx.Response(200, json={"access_token": fresh_token()})
            return httpx.Response(200, json=[{"id": 1}, {"id": 2}])

        transport = MockTransport(handle)
        tm = build_tools(make_client(transport))
        result = tm.get_tool("list_medications").fn()
        # 2 records < the default limit of 50: the list is complete.
        assert result == {"items": [{"id": 1}, {"id": 2}], "count": 2, "has_more": False}

    def test_list_tool_flags_has_more_when_page_is_full(self):
        # The API returns bare arrays without a total count, so a full page
        # is the only truncation signal: the wrapper must flag it and tell
        # the caller how to fetch the next page.
        def handle(request: httpx.Request) -> httpx.Response:
            if request.method == "POST" and request.url.path == LOGIN_PATH:
                return httpx.Response(200, json={"access_token": fresh_token()})
            assert request.url.params["limit"] == "10"
            assert request.url.params["skip"] == "20"
            return httpx.Response(
                200, json=[{"id": i} for i in range(10)]  # exactly limit items
            )

        transport = MockTransport(handle)
        tm = build_tools(make_client(transport))
        result = tm.get_tool("list_medications").fn(limit=10, skip=20)
        assert result["count"] == 10
        assert result["has_more"] is True
        assert "skip=30" in result["hint"]  # 20 + 10: next page offset
        assert "limit=10" in result["hint"]

    def test_get_lab_result_builds_detail_path(self):
        captured: dict[str, Any] = {}

        def handle(request: httpx.Request) -> httpx.Response:
            if request.method == "POST" and request.url.path == LOGIN_PATH:
                return httpx.Response(200, json={"access_token": fresh_token()})
            captured["path"] = request.url.path
            return httpx.Response(
                200, json={"id": 7, "test_name": "CBC", "files": [{"id": 1}]}
            )

        transport = MockTransport(handle)
        tm = build_tools(make_client(transport))
        result = tm.get_tool("get_lab_result").fn(lab_result_id=7)
        assert result["id"] == 7
        assert captured["path"] == f"{API_PREFIX}/lab-results/7"

    def test_get_lab_components_builds_components_path(self):
        captured: dict[str, Any] = {}

        def handle(request: httpx.Request) -> httpx.Response:
            if request.method == "POST" and request.url.path == LOGIN_PATH:
                return httpx.Response(200, json={"access_token": fresh_token()})
            captured["path"] = request.url.path
            captured["params"] = dict(request.url.params)
            return httpx.Response(
                200,
                json=[
                    {"id": 36, "test_name": "Żelazo", "value": 179, "unit": "µg/dL"}
                ],
            )

        transport = MockTransport(handle)
        tm = build_tools(make_client(transport))
        result = tm.get_tool("get_lab_components").fn(lab_result_id=7, limit=500)
        # The measured values of a lab result come from its components.
        assert result["items"][0]["test_name"] == "Żelazo"
        assert result["has_more"] is False
        assert captured["path"] == f"{API_PREFIX}/lab-test-components/lab-result/7/components"
        assert captured["params"] == {"limit": "500", "skip": "0"}

    def test_search_lab_components_passes_query_and_drops_empty_filters(self):
        captured: dict[str, Any] = {}

        def handle(request: httpx.Request) -> httpx.Response:
            if request.method == "POST" and request.url.path == LOGIN_PATH:
                return httpx.Response(200, json={"access_token": fresh_token()})
            captured["path"] = request.url.path
            captured["params"] = dict(request.url.params)
            return httpx.Response(200, json=[{"id": 36, "test_name": "Żelazo"}])

        transport = MockTransport(handle)
        tm = build_tools(make_client(transport))
        result = tm.get_tool("search_lab_components").fn(query="żelazo")
        assert result["count"] == 1
        assert captured["path"] == f"{API_PREFIX}/lab-test-components/components/search"
        # None filters must be dropped, not sent as empty query params.
        assert captured["params"] == {"q": "żelazo", "limit": "100", "skip": "0"}

    def test_get_patient_profile_uses_active_patient(self):
        active = {"id": 2, "first_name": "Grzegorz"}
        own = {"id": 4, "first_name": "Wiktoria"}
        paths: list[str] = []

        def handle(request: httpx.Request) -> httpx.Response:
            if request.method == "POST" and request.url.path == LOGIN_PATH:
                return httpx.Response(200, json={"access_token": fresh_token()})
            paths.append(request.url.path)
            if request.url.path == ACTIVE_PATIENT_PATH:
                return httpx.Response(200, json=active)
            return httpx.Response(200, json=own)

        transport = MockTransport(handle)
        tm = build_tools(make_client(transport))
        result = tm.get_tool("get_patient_profile").fn()
        assert result == active
        # The ambiguous patients/me endpoint must not be consulted.
        assert paths == [ACTIVE_PATIENT_PATH]

    def test_get_patient_profile_falls_back_when_active_is_null(self):
        own = {"id": 4, "first_name": "Wiktoria"}

        def handle(request: httpx.Request) -> httpx.Response:
            if request.method == "POST" and request.url.path == LOGIN_PATH:
                return httpx.Response(200, json={"access_token": fresh_token()})
            if request.url.path == ACTIVE_PATIENT_PATH:
                # 200 with a null body: no active patient set.
                return httpx.Response(200, json=None)
            assert request.url.path == PROFILE_PATH
            return httpx.Response(200, json=own)

        transport = MockTransport(handle)
        tm = build_tools(make_client(transport))
        assert tm.get_tool("get_patient_profile").fn() == own
        assert [r.url.path for r in transport.requests] == [
            LOGIN_PATH,
            ACTIVE_PATIENT_PATH,
            PROFILE_PATH,
        ]

    def test_get_patient_profile_falls_back_when_active_errors(self):
        own = {"id": 4, "first_name": "Wiktoria"}

        def handle(request: httpx.Request) -> httpx.Response:
            if request.method == "POST" and request.url.path == LOGIN_PATH:
                return httpx.Response(200, json={"access_token": fresh_token()})
            if request.url.path == ACTIVE_PATIENT_PATH:
                return httpx.Response(
                    404, json={"detail": "Not Found"}
                )
            assert request.url.path == PROFILE_PATH
            return httpx.Response(200, json=own)

        transport = MockTransport(handle)
        tm = build_tools(make_client(transport))
        assert tm.get_tool("get_patient_profile").fn() == own

    def test_list_accessible_patients_calls_management_list(self):
        payload = {
            "patients": [
                {"id": 2, "first_name": "Grzegorz", "permission_level": "full"},
                {"id": 4, "first_name": "Wiktoria", "permission_level": "full"},
            ],
            "total_count": 2,
            "owned_count": 2,
            "shared_count": 0,
        }

        def handle(request: httpx.Request) -> httpx.Response:
            if request.method == "POST" and request.url.path == LOGIN_PATH:
                return httpx.Response(200, json={"access_token": fresh_token()})
            assert request.url.path == PATIENTS_LIST_PATH
            return httpx.Response(200, json=payload)

        transport = MockTransport(handle)
        tm = build_tools(make_client(transport))
        assert tm.get_tool("list_accessible_patients").fn() == payload

    def test_get_recent_activity_uses_active_patient(self):
        feed = [
            {
                "id": 1,
                "model_name": "Medication",
                "action": "created",
                "description": "Created Medication: Aspirin",
                "timestamp": "2026-01-01T00:00:00Z",
            }
        ]

        def handle(request: httpx.Request) -> httpx.Response:
            if request.method == "POST" and request.url.path == LOGIN_PATH:
                return httpx.Response(200, json={"access_token": fresh_token()})
            if request.url.path == ACTIVE_PATIENT_PATH:
                return httpx.Response(200, json={"id": 2})
            assert request.url.path == RECENT_ACTIVITY_PATH
            params = request.url.params
            # Scoped to the active patient, with the limit forwarded.
            assert params["patient_id"] == "2"
            assert params["limit"] == "10"
            return httpx.Response(200, json=feed)

        transport = MockTransport(handle)
        tm = build_tools(make_client(transport))
        result = tm.get_tool("get_recent_activity").fn(limit=10)
        assert result == {"items": feed, "count": 1, "has_more": False}

    def test_get_recent_activity_without_active_patient(self):
        def handle(request: httpx.Request) -> httpx.Response:
            if request.method == "POST" and request.url.path == LOGIN_PATH:
                return httpx.Response(200, json={"access_token": fresh_token()})
            if request.url.path == ACTIVE_PATIENT_PATH:
                # No active patient set: the feed falls back to the
                # endpoint's own default patient resolution.
                return httpx.Response(200, json=None)
            assert request.url.path == RECENT_ACTIVITY_PATH
            assert "patient_id" not in request.url.params
            return httpx.Response(200, json=[])

        transport = MockTransport(handle)
        tm = build_tools(make_client(transport))
        assert tm.get_tool("get_recent_activity").fn() == {
            "items": [],
            "count": 0,
            "has_more": False,
        }

    def test_get_recent_activity_clamps_limit_to_endpoint_max(self):
        def handle(request: httpx.Request) -> httpx.Response:
            if request.method == "POST" and request.url.path == LOGIN_PATH:
                return httpx.Response(200, json={"access_token": fresh_token()})
            if request.url.path == ACTIVE_PATIENT_PATH:
                return httpx.Response(200, json={"id": 2})
            assert request.url.path == RECENT_ACTIVITY_PATH
            # The endpoint rejects limit > 50; the tool clamps instead.
            assert request.url.params["limit"] == "50"
            return httpx.Response(200, json=[])

        transport = MockTransport(handle)
        tm = build_tools(make_client(transport))
        assert tm.get_tool("get_recent_activity").fn(limit=100) == {
            "items": [],
            "count": 0,
            "has_more": False,
        }

    # Tools that accept an optional patient_id so the caller can read a
    # different accessible patient's records (family members, ...). The API
    # validates access server-side (get_accessible_patient_id); the tool
    # only forwards the parameter.
    PATIENT_SCOPED_TOOLS = (
        "search_records",
        "list_medications",
        "list_conditions",
        "list_allergies",
        "list_immunizations",
        "list_procedures",
        "list_treatments",
        "list_encounters",
        "list_lab_results",
        "list_vitals",
        "list_symptoms",
        "list_injuries",
        "list_imaging_studies",
    )

    def test_patient_scoped_tools_forward_patient_id(self):
        seen: dict[str, Any] = {}

        def handle(request: httpx.Request) -> httpx.Response:
            if request.method == "POST" and request.url.path == LOGIN_PATH:
                return httpx.Response(200, json={"access_token": fresh_token()})
            seen[request.url.path] = request.url.params
            return httpx.Response(200, json=[])

        transport = MockTransport(handle)
        tm = build_tools(make_client(transport))
        for name in self.PATIENT_SCOPED_TOOLS:
            tm.get_tool(name).fn(patient_id=4)
        assert len(seen) == len(self.PATIENT_SCOPED_TOOLS)
        for path, params in seen.items():
            assert params["patient_id"] == "4", path

    def test_patient_scoped_tools_omit_patient_id_by_default(self):
        seen: dict[str, Any] = {}

        def handle(request: httpx.Request) -> httpx.Response:
            if request.method == "POST" and request.url.path == LOGIN_PATH:
                return httpx.Response(200, json={"access_token": fresh_token()})
            seen[request.url.path] = request.url.params
            return httpx.Response(200, json=[])

        transport = MockTransport(handle)
        tm = build_tools(make_client(transport))
        for name in self.PATIENT_SCOPED_TOOLS:
            tm.get_tool(name).fn()
        for path, params in seen.items():
            # No patient requested: the API must fall back to its own
            # default (the user's patient), not receive patient_id=None.
            assert "patient_id" not in params, path

    def test_search_lab_components_forwards_patient_id(self):
        captured: dict[str, Any] = {}

        def handle(request: httpx.Request) -> httpx.Response:
            if request.method == "POST" and request.url.path == LOGIN_PATH:
                return httpx.Response(200, json={"access_token": fresh_token()})
            captured["params"] = dict(request.url.params)
            return httpx.Response(200, json=[])

        transport = MockTransport(handle)
        tm = build_tools(make_client(transport))
        tm.get_tool("search_lab_components").fn(query="żelazo", patient_id=4)
        assert captured["params"]["q"] == "żelazo"
        assert captured["params"]["patient_id"] == "4"

    def test_get_recent_activity_explicit_patient_skips_active_lookup(self):
        def handle(request: httpx.Request) -> httpx.Response:
            if request.method == "POST" and request.url.path == LOGIN_PATH:
                return httpx.Response(200, json={"access_token": fresh_token()})
            return httpx.Response(200, json=[])

        transport = MockTransport(handle)
        tm = build_tools(make_client(transport))
        tm.get_tool("get_recent_activity").fn(patient_id=4)
        # An explicit patient_id is used as-is; the active-patient lookup
        # (which could resolve to a different person) is skipped.
        assert [r.url.path for r in transport.requests] == [
            LOGIN_PATH,
            RECENT_ACTIVITY_PATH,
        ]
        assert transport.requests[-1].url.params["patient_id"] == "4"

    def test_list_practitioners_calls_user_level_endpoint(self):
        captured: dict[str, Any] = {}

        def handle(request: httpx.Request) -> httpx.Response:
            if request.method == "POST" and request.url.path == LOGIN_PATH:
                return httpx.Response(200, json={"access_token": fresh_token()})
            captured["path"] = request.url.path
            captured["params"] = dict(request.url.params)
            return httpx.Response(
                200, json=[{"id": 1, "first_name": "Anna", "last_name": "Nowak"}]
            )

        transport = MockTransport(handle)
        tm = build_tools(make_client(transport))
        result = tm.get_tool("list_practitioners").fn()
        assert result["count"] == 1
        assert captured["path"] == f"{API_PREFIX}/practitioners/"
        # User-level data: no patient scoping, None filters dropped.
        assert "patient_id" not in captured["params"]
        assert "specialty_id" not in captured["params"]

    def test_list_symptom_occurrences_builds_path(self):
        captured: dict[str, Any] = {}

        def handle(request: httpx.Request) -> httpx.Response:
            if request.method == "POST" and request.url.path == LOGIN_PATH:
                return httpx.Response(200, json={"access_token": fresh_token()})
            captured["path"] = request.url.path
            captured["params"] = dict(request.url.params)
            return httpx.Response(200, json=[{"id": 5, "severity": "mild"}])

        transport = MockTransport(handle)
        tm = build_tools(make_client(transport))
        result = tm.get_tool("list_symptom_occurrences").fn(symptom_id=12)
        assert result["items"][0]["severity"] == "mild"
        assert captured["path"] == f"{API_PREFIX}/symptoms/12/occurrences"
        assert captured["params"]["limit"] == "100"

    def test_add_medication_posts_json_body(self):
        captured: dict[str, Any] = {}
        created = {"id": 9, "medication_name": "Aspirin 81mg"}

        def handle(request: httpx.Request) -> httpx.Response:
            if request.method == "POST" and request.url.path == LOGIN_PATH:
                return httpx.Response(200, json={"access_token": fresh_token()})
            assert request.url.path == f"{API_PREFIX}/medications/"
            assert request.headers["content-type"].startswith("application/json")
            captured["body"] = json.loads(request.content)
            return httpx.Response(201, json=created)

        transport = MockTransport(handle)
        tm = build_tools(make_client(transport), allow_write=True)
        result = tm.get_tool("add_medication").fn(
            medication_name="Aspirin 81mg", patient_id=7, dosage="81mg"
        )
        assert result == created
        # Defaults are applied; None arguments are stripped from the body.
        assert captured["body"] == {
            "medication_name": "Aspirin 81mg",
            "patient_id": 7,
            "medication_type": "prescription",
            "dosage": "81mg",
            "status": "active",
        }

    def test_api_error_becomes_tool_error(self):
        def handle(request: httpx.Request) -> httpx.Response:
            if request.method == "POST" and request.url.path == LOGIN_PATH:
                return httpx.Response(200, json={"access_token": fresh_token()})
            return httpx.Response(500, json={"detail": "boom"})

        transport = MockTransport(handle)
        tm = build_tools(make_client(transport))
        with pytest.raises(ToolError) as exc_info:
            tm.get_tool("get_patient_profile").fn()
        assert "boom" in str(exc_info.value)
        assert "500" in str(exc_info.value)

    def test_error_envelope_surfaces_message_when_detail_null(self):
        # MediKeep's standard error envelope (e.g. PERM-403) keeps the
        # human-readable reason in "message" with "detail": null.
        def handle(request: httpx.Request) -> httpx.Response:
            if request.method == "POST" and request.url.path == LOGIN_PATH:
                return httpx.Response(200, json={"access_token": fresh_token()})
            return httpx.Response(
                403,
                json={
                    "data": None,
                    "status": "FAIL",
                    "message": "Password change required before accessing this resource",
                    "error_code": "PERM-403",
                    "description": "You must change your password.",
                    "detail": None,
                },
            )

        transport = MockTransport(handle)
        tm = build_tools(make_client(transport))
        with pytest.raises(ToolError) as exc_info:
            tm.get_tool("get_patient_profile").fn()
        message = str(exc_info.value)
        assert "Password change required" in message
        assert "null" not in message
        assert "403" in message

    def test_validation_error_detail_is_surfaced(self):
        def handle(request: httpx.Request) -> httpx.Response:
            if request.method == "POST" and request.url.path == LOGIN_PATH:
                return httpx.Response(200, json={"access_token": fresh_token()})
            return httpx.Response(
                422,
                json={"detail": [{"loc": ["body", "medication_name"], "msg": "field required"}]},
            )

        transport = MockTransport(handle)
        tm = build_tools(make_client(transport), allow_write=True)
        with pytest.raises(ToolError) as exc_info:
            tm.get_tool("add_medication").fn(medication_name="Aspirin", patient_id=7)
        assert "field required" in str(exc_info.value)
        assert "medication_name" in str(exc_info.value)
