"""C-0: OpenCode 参数名别名（协议兼容层）。

验证：/api/session/{sessionID} 风格的别名路由存在且与原 {session_id} 路由同构；
包装函数正确把 OpenCode 参数名映射回原函数参数；非路径参数不受影响。
"""

from __future__ import annotations

import inspect
from collections.abc import Iterator

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from cscode.server.app import api_router, app
from cscode.server.compat import register_opencode_param_aliases, rename_path_params, wrap_endpoint
from cscode.server.routes import config_router, permissions_router, sessions_router, tools_router


@pytest.fixture
def client(tmp_path, monkeypatch) -> Iterator[TestClient]:
    monkeypatch.setenv("CSCODE_DB_PATH", str(tmp_path / "test.db"))
    with TestClient(app) as c:
        yield c


def _route_paths() -> set[tuple[str, frozenset[str]]]:
    # FastAPI 0.13x keeps include_router live: app.routes is a route tree with
    # _IncludedRouter placeholders, so inspect the flat APIRouter instead.
    out: set[tuple[str, frozenset[str]]] = set()
    for r in api_router.routes:
        if isinstance(r, APIRoute):
            out.add((r.path, frozenset(r.methods)))
    return out


def test_rename_path_params_rewrites_known_names() -> None:
    assert rename_path_params("/api/session/{session_id}") == "/api/session/{sessionID}"
    assert rename_path_params("/api/session/{session_id}/messages") == "/api/session/{sessionID}/messages"
    assert rename_path_params("/api/workspaces/{workspace_id}") == "/api/workspaces/{workspaceID}"
    assert rename_path_params("/api/credentials/{cred_id}") == "/api/credentials/{credentialID}"
    assert rename_path_params("/api/permission-rules/{rule_id:int}") == "/api/permission-rules/{ruleID:int}"


def test_rename_path_params_leaves_unknown_and_plain_paths() -> None:
    assert rename_path_params("/api/sessions") == "/api/sessions"
    assert rename_path_params("/api/session/{other}/x") == "/api/session/{other}/x"
    assert rename_path_params("/api/health") == "/api/health"


def test_wrap_endpoint_maps_param_name_and_preserves_annotations() -> None:
    async def endpoint(session_id: str, verbose: bool = False) -> dict[str, object]:
        return {"id": session_id, "verbose": verbose}

    wrapped = wrap_endpoint(endpoint, {"sessionID": "session_id"})
    params = inspect.signature(wrapped).parameters
    original = inspect.signature(endpoint).parameters
    assert list(params) == ["sessionID", "verbose"]
    assert params["sessionID"].annotation == original["session_id"].annotation
    assert params["verbose"].default is False
    assert wrapped.__name__ == "endpoint"


def test_sessionid_alias_routes_registered() -> None:
    routes = _route_paths()
    # The singular family is the OpenCode dialect (C-1): /api/session/{sessionID} is
    # declared there; the alias layer still covers the plural family and CScode-only
    # sub-resources that have no OpenCode equivalent.
    assert ("/api/sessions/{sessionID}", frozenset({"GET"})) in routes
    assert ("/api/sessions/{sessionID}/inbox", frozenset({"POST"})) in routes
    assert ("/api/session/{sessionID}/inbox", frozenset({"POST"})) in routes
    assert ("/api/session/{sessionID}/messages", frozenset({"GET"})) in routes


def test_singular_session_route_is_opencode_dialect(client: TestClient) -> None:
    created = client.post("/api/sessions", json={"title": "compat"})
    assert created.status_code == 200
    sid = created.json()["id"]

    legacy = client.get(f"/api/sessions/{sid}")
    opencode = client.get(f"/api/session/{sid}")

    assert legacy.status_code == opencode.status_code == 200
    assert legacy.json()["id"] == sid
    assert set(opencode.json()) == {"data"}
    assert opencode.json()["data"]["id"] == sid
    assert opencode.json()["data"]["title"] == legacy.json()["title"]


def test_list_singular_is_opencode_envelope_with_same_sessions(client: TestClient) -> None:
    plural = client.get("/api/sessions")
    singular = client.get("/api/session")
    assert plural.status_code == singular.status_code == 200
    assert [s["id"] for s in singular.json()["data"]] == [s["id"] for s in plural.json()]
    assert "cursor" in singular.json()


def test_alias_subresource_reaches_handler(client: TestClient) -> None:
    sid = client.post("/api/sessions", json={"title": "compat"}).json()["id"]
    resp = client.get(f"/api/session/{sid}/info")
    assert resp.status_code == 200
    assert resp.json()["session_id"] == sid


def test_register_is_idempotent() -> None:
    before = len(api_router.routes)
    register_opencode_param_aliases(api_router, sessions_router, config_router, permissions_router, tools_router)
    assert len(api_router.routes) == before


def test_wrapped_endpoint_is_dispatched_by_fastapi(tmp_path) -> None:
    """URLs carry no parameter names, so on the real app the legacy route always
    matches first. Prove the wrapper's signature drives FastAPI's dependency
    injection on an isolated app instead (path + body + query parameters)."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient as _Client

    received: list[tuple[str, object, object]] = []

    async def endpoint(session_id: str, body: dict[str, int] | None = None, verbose: bool = False) -> dict[str, object]:
        received.append((session_id, body, verbose))
        return {"id": session_id, "body": body, "verbose": verbose}

    tiny = FastAPI()
    tiny.add_api_route("/item/{sessionID}", wrap_endpoint(endpoint, {"sessionID": "session_id"}), methods=["POST"])

    with _Client(tiny) as client:
        resp = client.post("/item/s-42?verbose=true", json={"n": 7})

    assert resp.status_code == 200, resp.text
    assert resp.json() == {"id": "s-42", "body": {"n": 7}, "verbose": True}
    assert received == [("s-42", {"n": 7}, True)]


def test_alias_paths_never_carry_doubled_prefix() -> None:
    doubled = [p for p, _ in _route_paths() if p.startswith("/api/api/")]
    assert doubled == []
    assert ("/api/sessions/{sessionID}/info", frozenset({"GET"})) in _route_paths()
    assert ("/api/workspaces/{workspaceID}", frozenset({"GET"})) in _route_paths()


def test_wrapped_sync_endpoint_stays_sync(tmp_path) -> None:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient as _Client

    def endpoint(session_id: str) -> dict[str, str]:
        return {"id": session_id}

    wrapped = wrap_endpoint(endpoint, {"sessionID": "session_id"})
    assert not inspect.iscoroutinefunction(wrapped)
    tiny = FastAPI()
    tiny.add_api_route("/item/{sessionID}", wrapped, methods=["GET"])
    with _Client(tiny) as client:
        assert client.get("/item/s7").json() == {"id": "s7"}


def test_wrapped_async_endpoint_stays_coroutine() -> None:
    async def endpoint(session_id: str) -> None:
        return None

    assert inspect.iscoroutinefunction(wrap_endpoint(endpoint, {"sessionID": "session_id"}))


def test_alias_routes_preserve_status_code_and_route_options() -> None:
    """Review F-1: aliases used to drop the decorator's status_code (201/204 became 200)."""
    by_path: dict[str, list[APIRoute]] = {}
    for r in api_router.routes:
        if isinstance(r, APIRoute):
            by_path.setdefault(r.path, []).append(r)
    checked = 0
    for router in (api_router, sessions_router, config_router, permissions_router, tools_router):
        for r in router.routes:
            if not isinstance(r, APIRoute):
                continue
            alias_path = rename_path_params(r.path)
            if alias_path == r.path:
                continue
            for method in r.methods or ():
                alias = next((a for a in by_path.get(alias_path, []) if method in (a.methods or set())), None)
                assert alias is not None, (alias_path, method)
                assert alias.status_code == r.status_code, (r.path, alias_path, method)
                assert alias.response_model == r.response_model, (r.path, alias_path)
                assert len(alias.dependencies) == len(r.dependencies), (r.path, alias_path)
                checked += 1
    assert checked > 20


def test_inbox_alias_keeps_201_and_204(client: TestClient) -> None:
    sid = client.post("/api/sessions", json={"title": "alias-status"}).json()["id"]
    for base in ("/api/sessions", "/api/session"):
        created = client.post(f"{base}/{sid}/inbox", json={"content": "hi"})
        assert created.status_code == 201, base
        assert "id" in created.json()
        cleared = client.delete(f"{base}/{sid}/inbox")
        assert cleared.status_code == 204, base
        assert cleared.content == b""
