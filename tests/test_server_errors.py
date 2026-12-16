"""C-0: OpenCode 兼容错误 envelope。

线上格式对齐 Effect HttpApi：{"_tag": "<Tag>", "message": "...", ...}，同时保留
FastAPI 的 detail 以兼容现有测试与脚本。Tag 名与字段对照 OpenCode v2.5.1
packages/protocol/src/errors.ts 与 server/src/middleware/schema-error.ts。
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from cscode.server.app import app
from cscode.server.errors import error_body, register_error_handlers


@pytest.fixture
def client(tmp_path, monkeypatch) -> Iterator[TestClient]:
    monkeypatch.setenv("CSCODE_DB_PATH", str(tmp_path / "test.db"))
    with TestClient(app) as c:
        yield c


def test_error_body_maps_status_to_opencode_tags() -> None:
    cases = {
        400: "InvalidRequestError",
        401: "UnauthorizedError",
        403: "ForbiddenError",
        404: "NotFound",
        409: "ConflictError",
        422: "InvalidRequestError",
        429: "RateLimited",
        503: "ServiceUnavailableError",
    }
    for status, tag in cases.items():
        body = error_body(HTTPException(status_code=status, detail="x"), path="/api/anything")
        assert body["_tag"] == tag, status
        assert body["message"] == "x"
        assert body["detail"] == "x"


def test_error_body_has_no_status_field() -> None:
    # OpenCode error classes carry no status; the HTTP status code is the source of truth.
    body = error_body(HTTPException(status_code=409, detail="x"), path="/api/x")
    assert "status" not in body


def test_error_body_unknown_5xx_is_unknown_error() -> None:
    body = error_body(HTTPException(status_code=502, detail="bad gateway"), path="/api/x")
    assert body["_tag"] == "UnknownError"


@pytest.mark.parametrize(
    ("path", "tag", "extra"),
    [
        ("/api/session/123", "SessionNotFoundError", {"sessionID": "123"}),
        ("/api/sessions/123/messages", "SessionNotFoundError", {"sessionID": "123"}),
        ("/api/session/123", "SessionNotFoundError", {"sessionID": "123"}),
        ("/api/workspaces/9", "ProjectNotFoundError", {}),
        ("/api/providers/x", "ProviderNotFoundError", {}),
        ("/api/agents/x", "AgentNotFoundError", {}),
        ("/api/catalog/agents/x", "AgentNotFoundError", {}),
        ("/api/skills/x", "SkillNotFoundError", {}),
        ("/api/mcp/x", "McpServerNotFoundError", {}),
        ("/api/permission/x", "PermissionNotFoundError", {}),
        ("/api/files/x", "FileNotFoundError", {}),
        ("/api/anything/else", "NotFound", {}),
    ],
)
def test_error_body_dispatches_404_by_resource(path: str, tag: str, extra: dict[str, str]) -> None:
    body = error_body(HTTPException(status_code=404, detail="nope"), path=path)
    assert body["_tag"] == tag, path
    for key, value in extra.items():
        assert body[key] == value


def test_error_body_session_id_only_on_session_paths() -> None:
    assert "sessionID" not in error_body(HTTPException(status_code=404, detail="x"), path="/api/workspaces/9")
    assert "sessionID" not in error_body(HTTPException(status_code=400, detail="x"), path="/api/session/123")


def test_error_body_detail_dict_is_preserved() -> None:
    detail = {"code": "E1", "why": "z"}
    body = error_body(HTTPException(status_code=400, detail=detail), path="/api/x")
    assert body["detail"] == detail
    assert isinstance(body["message"], str)


def test_session_404_response_has_tag_session_id_and_detail(client: TestClient) -> None:
    resp = client.get("/api/session/9999999999999999999")
    assert resp.status_code == 404
    body = resp.json()
    assert body["_tag"] == "SessionNotFoundError"
    assert body["sessionID"] == "9999999999999999999"
    assert body["message"] == "Session not found: 9999999999999999999"
    assert body["detail"] == body["message"]


def test_http_422_has_invalid_request_tag_without_kind(client: TestClient) -> None:
    resp = client.post("/api/permission/request/xyz/reply", json={"mode": "bogus"})
    assert resp.status_code == 422
    body = resp.json()
    assert body["_tag"] == "InvalidRequestError"
    assert body["message"] == "mode: must be 'once', 'always' or 'reject', got 'bogus'"
    assert body["detail"] == body["message"]
    assert "kind" not in body


def test_query_validation_error_uses_decode_source_kind(client: TestClient) -> None:
    resp = client.get("/api/sessions?limit=abc")
    assert resp.status_code == 422
    body = resp.json()
    assert body["_tag"] == "InvalidRequestError"
    assert body["kind"] == "Query"
    assert body["field"] == "limit"
    assert isinstance(body["message"], str) and body["message"]
    assert "issues" not in body
    assert isinstance(body["detail"], list)


def test_body_validation_error_uses_payload_kind(client: TestClient) -> None:
    resp = client.post("/api/sessions", json={"title": ["not", "a", "string"]})
    assert resp.status_code == 422
    body = resp.json()
    assert body["_tag"] == "InvalidRequestError"
    assert body["kind"] == "Payload"
    assert body["field"] == "title"


def test_unhandled_exception_returns_unknown_error(tmp_path) -> None:
    from fastapi import FastAPI

    async def _probe() -> None:
        raise RuntimeError("kaboom")

    # Isolated app: adding routes to the mounted main router at runtime is not
    # guaranteed to be picked up by FastAPI's live include.
    tiny = FastAPI()
    register_error_handlers(tiny)
    tiny.add_api_route("/boom", _probe, methods=["GET"])
    # Starlette's ServerErrorMiddleware re-raises after calling the handler;
    # disable raise_server_exceptions to observe the handler's 500 body.
    with TestClient(tiny, raise_server_exceptions=False) as client:
        resp = client.get("/boom")
    assert resp.status_code == 500
    assert resp.json() == {"_tag": "UnknownError", "message": "Internal server error"}
