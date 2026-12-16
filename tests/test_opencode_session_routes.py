"""C-1: OpenCode 方言的 session 路由（单数路径 /api/session/*）。

设计见 docs/plans/c-1-session-lifecycle-design.md §2.1 / §2.5：
- 成功 {"data": ...}，变更 204，错误 {"_tag": ...}
- 复数路径 /api/sessions/* 保持 CScode 方言不变
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from cscode.core.session import SessionLockManager, SessionV2
from cscode.server.app import app, state


@pytest.fixture
def client(tmp_path, monkeypatch) -> Iterator[TestClient]:
    monkeypatch.setenv("CSCODE_DB_PATH", str(tmp_path / "test.db"))
    with TestClient(app) as c:
        yield c


async def _populate(sid: str, turns: int) -> None:
    session = await SessionV2.load(state.event_store, sid)  # type: ignore[arg-type]
    for i in range(turns):
        await session.prompt(f"q{i}")
        await session.add_text(f"a{i}")


def _conversation(client: TestClient, title: str = "parent", turns: int = 2) -> tuple[str, list[str]]:
    """Create a session through the OpenCode route and give it ``turns`` Q/A pairs."""
    sid = client.post("/api/session", json={"title": title}).json()["data"]["id"]
    client.portal.call(_populate, sid, turns)  # type: ignore[attr-defined]
    ids = [m["id"] for m in client.get(f"/api/sessions/{sid}/messages").json()]
    return sid, ids


def _contents(client: TestClient, sid: str) -> list[str]:
    return [m["content"] for m in client.get(f"/api/sessions/{sid}/messages").json()]


def _new(client: TestClient, **payload: object) -> str:
    return str(client.post("/api/session", json=payload).json()["data"]["id"])


def _info(client: TestClient, sid: str) -> dict[str, object]:
    return dict(client.get(f"/api/session/{sid}").json()["data"])


# ── dialect envelope ──────────────────────────────────────────────────────


def test_create_and_get_use_data_envelope(client: TestClient) -> None:
    created = client.post("/api/session", json={"title": "envelope"})
    assert created.status_code == 200
    info = created.json()["data"]
    assert info["id"]
    assert info["title"] == "envelope"
    assert info["time"]["created"] > 0
    assert "parentID" not in info

    got = client.get(f"/api/session/{info['id']}")
    assert got.status_code == 200
    assert got.json() == {"data": info}


def test_legacy_plural_route_keeps_cscode_shape(client: TestClient) -> None:
    legacy = client.post("/api/sessions", json={"title": "legacy"})
    assert legacy.status_code == 200
    assert set(legacy.json()) == {"id", "title"}
    sid = legacy.json()["id"]
    bare = client.get(f"/api/sessions/{sid}").json()
    assert "data" not in bare and bare["id"] == sid
    patched = client.patch(f"/api/sessions/{sid}", json={"title": "x"})
    assert patched.status_code == 200 and patched.json() == {"status": "ok"}


def test_unknown_session_error_carries_session_id(client: TestClient) -> None:
    resp = client.get("/api/session/9999999999999999999")
    assert resp.status_code == 404
    body = resp.json()
    assert body["_tag"] == "SessionNotFoundError"
    assert body["sessionID"] == "9999999999999999999"


# ── list ──────────────────────────────────────────────────────────────────


def test_list_returns_data_with_limit_and_cursor(client: TestClient) -> None:
    for i in range(3):
        client.post("/api/session", json={"title": f"s{i}"})
    page = client.get("/api/session?limit=2").json()
    assert [s["title"] for s in page["data"]] == ["s2", "s1"]
    assert "next" in page["cursor"]
    page2 = client.get("/api/session", params={"limit": 2, "cursor": page["cursor"]["next"]}).json()
    assert [s["title"] for s in page2["data"]] == ["s0"]
    assert "next" not in page2["cursor"]


def test_list_invalid_cursor_is_rejected(client: TestClient) -> None:
    resp = client.get("/api/session", params={"cursor": "not-a-cursor"})
    assert resp.status_code == 400
    assert resp.json()["_tag"] == "InvalidCursorError"


def test_list_filters_by_archive_state_and_search(client: TestClient) -> None:
    keep = _new(client, title="alpha report")
    hide = _new(client, title="beta notes")
    assert client.patch(f"/api/session/{hide}", json={"archived": True}).status_code == 204

    def ids(params: dict[str, str]) -> list[str]:
        return [s["id"] for s in client.get("/api/session", params=params).json()["data"]]

    assert ids({"archived": "false"}) == [keep]
    assert ids({"archived": "true"}) == [hide]
    assert ids({"search": "REPORT"}) == [keep]


# ── create ────────────────────────────────────────────────────────────────


def test_create_with_client_id_is_idempotent(client: TestClient) -> None:
    first = client.post("/api/session", json={"id": "ses_custom", "title": "a"}).json()["data"]
    again = client.post("/api/session", json={"id": "ses_custom", "title": "b"}).json()["data"]
    assert first["id"] == again["id"] == "ses_custom"
    assert again["title"] == "a"


def test_create_with_unknown_parent_is_not_found(client: TestClient) -> None:
    resp = client.post("/api/session", json={"parentID": "ses_missing"})
    assert resp.status_code == 404
    assert resp.json()["_tag"] == "SessionNotFoundError"
    assert resp.json()["sessionID"] == "ses_missing"


# ── update / delete / switch ──────────────────────────────────────────────


def test_patch_archive_is_204_idempotent_and_exposes_time(client: TestClient) -> None:
    sid = _new(client)
    assert client.patch(f"/api/session/{sid}", json={"archived": True}).status_code == 204
    archived_at = _info(client, sid)["time"]["archived"]  # type: ignore[index]
    assert archived_at > 0
    assert client.patch(f"/api/session/{sid}", json={"archived": True}).status_code == 204
    assert _info(client, sid)["time"]["archived"] == archived_at  # type: ignore[index]
    assert client.patch(f"/api/session/{sid}", json={"archived": False}).status_code == 204
    assert "archived" not in _info(client, sid)["time"]  # type: ignore[operator]


def test_patch_title_and_metadata(client: TestClient) -> None:
    sid = _new(client)
    assert client.patch(f"/api/session/{sid}", json={"title": "renamed", "metadata": {"k": "v"}}).status_code == 204
    info = _info(client, sid)
    assert info["title"] == "renamed" and info["metadata"] == {"k": "v"}


def test_patch_unknown_session_is_404(client: TestClient) -> None:
    assert client.patch("/api/session/9999999999999999999", json={"title": "x"}).status_code == 404


def test_delete_is_204_and_removes_children(client: TestClient) -> None:
    parent, _ = _conversation(client)
    child = client.post(f"/api/session/{parent}/fork", json={}).json()["data"]["id"]
    assert client.delete(f"/api/session/{parent}").status_code == 204
    assert client.get(f"/api/session/{parent}").status_code == 404
    assert client.get(f"/api/session/{child}").status_code == 404


def test_switch_model_parses_provider_ref_and_agent(client: TestClient) -> None:
    sid = _new(client)
    assert client.post(f"/api/session/{sid}/model", json={"model": "anthropic/claude-x"}).status_code == 204
    assert _info(client, sid)["model"] == "anthropic/claude-x"
    assert client.post(f"/api/session/{sid}/agent", json={"agent": "build"}).status_code == 204
    assert _info(client, sid)["agent"] == "build"


# ── active / view ─────────────────────────────────────────────────────────


def test_active_lists_only_running_sessions(client: TestClient) -> None:
    sid = _new(client)
    assert client.get("/api/session/active").json() == {"data": {}}

    async def hold() -> None:
        assert await SessionLockManager.try_lock(sid)

    client.portal.call(hold)  # type: ignore[attr-defined]
    try:
        assert client.get("/api/session/active").json() == {"data": {sid: {"type": "running"}}}
    finally:
        client.portal.call(SessionLockManager.unlock, sid)  # type: ignore[attr-defined]
    assert client.get("/api/session/active").json() == {"data": {}}


def test_view_records_viewed_time(client: TestClient) -> None:
    sid = _new(client)
    idle_ms = 1_700_000_000_000
    assert client.post(f"/api/session/{sid}/view", json={"idle": idle_ms}).status_code == 204
    assert _info(client, sid)["time"]["viewed"] > 0  # type: ignore[index,operator]


# ── fork ──────────────────────────────────────────────────────────────────


def test_fork_without_before_copies_everything(client: TestClient) -> None:
    parent, ids = _conversation(client)
    resp = client.post(f"/api/session/{parent}/fork", json={})
    assert resp.status_code == 200
    info = resp.json()["data"]
    assert info["parentID"] == parent
    assert info["fork"]["boundary"] == {"type": "through", "messageID": ids[-1]}  # type: ignore[index]
    assert _contents(client, info["id"]) == ["q0", "a0", "q1", "a1"]  # type: ignore[arg-type]
    assert _contents(client, parent) == ["q0", "a0", "q1", "a1"]


def test_fork_with_before_cuts_history(client: TestClient) -> None:
    parent, ids = _conversation(client)
    info = client.post(f"/api/session/{parent}/fork", json={"before": ids[2]}).json()["data"]
    assert info["fork"]["boundary"] == {"type": "before", "messageID": ids[2]}  # type: ignore[index]
    assert _contents(client, info["id"]) == ["q0", "a0"]  # type: ignore[arg-type]


def test_fork_unknown_message_is_message_not_found(client: TestClient) -> None:
    parent, _ = _conversation(client)
    resp = client.post(f"/api/session/{parent}/fork", json={"before": "msg_nope"})
    assert resp.status_code == 404
    body = resp.json()
    assert body["_tag"] == "MessageNotFoundError"
    assert body["sessionID"] == parent and body["messageID"] == "msg_nope"


# ── revert ────────────────────────────────────────────────────────────────


def test_revert_stage_commit_clear(client: TestClient) -> None:
    sid, ids = _conversation(client)
    staged = client.post(f"/api/session/{sid}/revert/stage", json={"messageID": ids[1]})
    assert staged.status_code == 200
    assert staged.json() == {"data": {"messageID": ids[1]}}
    assert _info(client, sid)["revert"] == {"messageID": ids[1]}

    assert client.post(f"/api/session/{sid}/inbox", json={"content": "queued"}).status_code == 201
    assert client.post(f"/api/session/{sid}/revert/commit").status_code == 204
    assert _contents(client, sid) == ["q0", "a0"]
    assert client.get(f"/api/sessions/{sid}/inbox").json()["pending"] == []
    assert "revert" not in _info(client, sid)


def test_revert_clear_drops_boundary(client: TestClient) -> None:
    sid, ids = _conversation(client)
    client.post(f"/api/session/{sid}/revert/stage", json={"messageID": ids[0]})
    assert client.delete(f"/api/session/{sid}/revert").status_code == 204
    assert "revert" not in _info(client, sid)
    assert _contents(client, sid) == ["q0", "a0", "q1", "a1"]


def test_revert_stage_unknown_message(client: TestClient) -> None:
    sid, _ = _conversation(client)
    resp = client.post(f"/api/session/{sid}/revert/stage", json={"messageID": "msg_nope"})
    assert resp.status_code == 404 and resp.json()["_tag"] == "MessageNotFoundError"


def test_revert_stage_with_files_true_is_rejected(client: TestClient) -> None:
    sid, ids = _conversation(client)
    resp = client.post(f"/api/session/{sid}/revert/stage", json={"messageID": ids[0], "files": True})
    assert resp.status_code == 400
    assert resp.json()["_tag"] == "InvalidRequestError"


def test_revert_on_busy_session_is_409(client: TestClient) -> None:
    sid, ids = _conversation(client)

    async def hold() -> None:
        assert await SessionLockManager.try_lock(sid)

    client.portal.call(hold)  # type: ignore[attr-defined]
    try:
        resp = client.post(f"/api/session/{sid}/revert/stage", json={"messageID": ids[0]})
        assert resp.status_code == 409
        assert resp.json()["_tag"] == "SessionBusyError"
        assert resp.json()["sessionID"] == sid
        assert client.post(f"/api/session/{sid}/revert/commit").status_code == 409
    finally:
        client.portal.call(SessionLockManager.unlock, sid)  # type: ignore[attr-defined]


# ── review round 1: C1-1 recursive delete, C1-5 order ─────────────────────


def test_delete_removes_the_whole_fork_tree(client: TestClient) -> None:
    root, _ = _conversation(client)
    child = client.post(f"/api/session/{root}/fork", json={}).json()["data"]["id"]
    grandchild = client.post(f"/api/session/{child}/fork", json={}).json()["data"]["id"]
    assert client.delete(f"/api/session/{root}").status_code == 204
    for sid in (root, child, grandchild):
        assert client.get(f"/api/session/{sid}").status_code == 404, sid


def test_delete_of_busy_descendant_is_rejected(client: TestClient) -> None:
    root, _ = _conversation(client)
    child = client.post(f"/api/session/{root}/fork", json={}).json()["data"]["id"]

    async def hold() -> None:
        assert await SessionLockManager.try_lock(child)

    client.portal.call(hold)  # type: ignore[attr-defined]
    try:
        resp = client.delete(f"/api/session/{root}")
        assert resp.status_code == 409
        assert resp.json()["_tag"] == "SessionBusyError"
        assert resp.json()["sessionID"] == child
        assert client.get(f"/api/session/{root}").status_code == 200
    finally:
        client.portal.call(SessionLockManager.unlock, child)  # type: ignore[attr-defined]


def test_list_order_parameter(client: TestClient) -> None:
    first = _new(client, title="first")
    second = _new(client, title="second")
    desc = [s["id"] for s in client.get("/api/session").json()["data"][:2]]
    asc = [s["id"] for s in client.get("/api/session?order=asc").json()["data"][:2]]
    assert desc == [second, first]
    assert asc == [first, second]
    assert client.get("/api/session?order=sideways").status_code == 422

