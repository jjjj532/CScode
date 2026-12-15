"""C-0: /api/experimental 路由器（新端点默认落点）。"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from cscode.server.app import app
from cscode.server.routes.experimental import EXPERIMENTAL_DESCRIPTION, experimental_router


@pytest.fixture
def client(tmp_path, monkeypatch) -> Iterator[TestClient]:
    monkeypatch.setenv("CSCODE_DB_PATH", str(tmp_path / "test.db"))
    with TestClient(app) as c:
        yield c


def test_router_prefix_is_api_experimental() -> None:
    assert experimental_router.prefix == "/api/experimental"


def test_ping_returns_200(client: TestClient) -> None:
    resp = client.get("/api/experimental/ping")
    assert resp.status_code == 200
    assert resp.json() == {"pong": True, "experimental": True}


def test_experimental_routes_carry_guarantee_notice() -> None:
    for route in experimental_router.routes:
        assert route.description is not None
        assert EXPERIMENTAL_DESCRIPTION in route.description


def test_experimental_routes_are_in_openapi(client: TestClient) -> None:
    schema = client.get("/openapi.json").json()
    assert "/api/experimental/ping" in schema["paths"]


def test_description_wording_matches_opencode_group_comment() -> None:
    # Review F-6: OpenCode words it "without compatibility guarantees"
    # (protocol/src/groups/experimental.ts: server.experimental).
    assert EXPERIMENTAL_DESCRIPTION == "Experimental: without compatibility guarantees."
