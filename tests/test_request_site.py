"""Cross-site request defense (ported from OpenCode server/src/request-site.ts + cors.ts)
and the tightened CORS policy. Security review addendum F-2 / F-3."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from cscode.server.app import app, forbidden_body
from cscode.server.request_site import is_allowed_cors_origin, is_allowed_request_origin, rejected

CROSS_SITE_MESSAGE = "Cross-site requests to the API are not allowed"


@pytest.fixture
def client(tmp_path, monkeypatch) -> Iterator[TestClient]:
    monkeypatch.setenv("CSCODE_DB_PATH", str(tmp_path / "test.db"))
    with TestClient(app) as c:
        yield c


# ── pure predicates (mirror request-site.ts / cors.ts) ────────────────────


@pytest.mark.parametrize(
    "origin",
    [
        "http://localhost:5173",
        "http://127.0.0.1:8080",
        "tauri://localhost",
        "http://tauri.localhost",
        "https://tauri.localhost",
        "oc://renderer",
    ],
)
def test_local_and_renderer_origins_are_allowed(origin: str) -> None:
    assert is_allowed_cors_origin(origin)


def test_arbitrary_sites_are_not_allowed() -> None:
    assert not is_allowed_cors_origin("https://evil.com")
    assert not is_allowed_cors_origin("https://opencode.ai")
    assert not is_allowed_cors_origin("http://127.0.0.1.evil.com")


def test_configured_origins_are_allowed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CSCODE_CORS_ORIGINS", "https://partner.example, https://two.example")
    assert is_allowed_cors_origin("https://partner.example")
    assert is_allowed_cors_origin("https://two.example")
    assert not is_allowed_cors_origin("https://three.example")


def test_request_origin_same_host_is_allowed() -> None:
    assert is_allowed_request_origin("http://127.0.0.1:8080", "127.0.0.1:8080")
    assert is_allowed_request_origin(None, "127.0.0.1:8080")
    assert not is_allowed_request_origin("https://evil.com", "127.0.0.1:8080")


def test_rejected_follows_opencode_rules() -> None:
    evil = {"sec-fetch-site": "cross-site", "origin": "https://evil.com"}
    assert rejected(evil, "/api/session", "127.0.0.1:8080")
    assert not rejected(evil, "/", "127.0.0.1:8080")  # only the API surface is protected
    assert not rejected(evil, "/assets/index.js", "127.0.0.1:8080")
    assert not rejected({}, "/api/session", "127.0.0.1:8080")  # CLI / TUI / SDK send no Sec-Fetch
    assert not rejected({"sec-fetch-site": "same-origin"}, "/api/session", "127.0.0.1:8080")
    assert not rejected({"sec-fetch-site": "none"}, "/api/session", "127.0.0.1:8080")
    # Navigate mode is rejected even when the origin would be allowed.
    navigate = {"sec-fetch-site": "cross-site", "sec-fetch-mode": "navigate", "origin": "http://localhost:5173"}
    assert rejected(navigate, "/api/session", "127.0.0.1:8080")
    # Cross-site but same host as the request (desktop webview) passes.
    assert not rejected({"sec-fetch-site": "cross-site", "origin": "http://127.0.0.1:8080"}, "/api/session", "127.0.0.1:8080")
    # Cross-site without an Origin header passes, as in OpenCode (response stays unreadable via CORS).
    assert not rejected({"sec-fetch-site": "cross-site"}, "/api/session", "127.0.0.1:8080")
    assert rejected({"sec-fetch-site": "same-site", "origin": "https://evil.com"}, "/API/Session", "127.0.0.1:8080")


# ── through the app ───────────────────────────────────────────────────────


def test_cross_site_api_call_is_forbidden_with_opencode_tag(client: TestClient) -> None:
    resp = client.post(
        "/api/session",
        json={"title": "hijack"},
        headers={"sec-fetch-site": "cross-site", "origin": "https://evil.com"},
    )
    assert resp.status_code == 403
    assert resp.json() == {"_tag": "ForbiddenError", "message": CROSS_SITE_MESSAGE}


def test_same_origin_and_header_less_clients_are_unaffected(client: TestClient) -> None:
    assert client.post("/api/session", json={"title": "ok"}).status_code == 200
    same_origin = client.get("/api/session", headers={"sec-fetch-site": "same-origin", "origin": "http://testserver"})
    assert same_origin.status_code == 200


def test_cors_no_longer_echoes_arbitrary_origins(client: TestClient) -> None:
    evil = client.options(
        "/api/session",
        headers={"origin": "https://evil.com", "access-control-request-method": "POST"},
    )
    assert "access-control-allow-origin" not in evil.headers
    local = client.options(
        "/api/session",
        headers={"origin": "http://localhost:5173", "access-control-request-method": "POST"},
    )
    assert local.headers.get("access-control-allow-origin") == "http://localhost:5173"


def test_forbidden_body_helper_matches_opencode_shape() -> None:
    assert forbidden_body("Only localhost requests are allowed.") == {
        "_tag": "ForbiddenError",
        "message": "Only localhost requests are allowed.",
    }
