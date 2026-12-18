"""C-5: GET /api/experimental/session/{id}/context/usage — OpenCode SessionContextUsage.Info.

CScode reports estimates (prompt.source == "estimated"); steps come from the
usage recorded on `complete` events.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from cscode.server.app import app, state


@pytest.fixture
def client(tmp_path, monkeypatch) -> Iterator[TestClient]:
    monkeypatch.setenv("CSCODE_DB_PATH", str(tmp_path / "test.db"))
    with TestClient(app) as c:
        yield c


def _seed(client: TestClient, sid: str, events: list[dict[str, object]]) -> None:
    async def run() -> None:
        assert state.event_store is not None
        await state.event_store.append(sid, events)

    client.portal.call(run)  # type: ignore[attr-defined]


def _conversation() -> list[dict[str, object]]:
    return [
        {"type": "prompt.admitted", "data": {"content": "u" * 400, "message_id": "msg_u1"}},
        {"type": "text.ended", "data": {"content": "a" * 400, "message_id": "msg_a1"}},
        {"type": "complete", "data": {"usage": {"prompt_tokens": 100, "completion_tokens": 20}}},
        {"type": "prompt.admitted", "data": {"content": "v" * 400, "message_id": "msg_u2"}},
        {"type": "text.ended", "data": {"content": "b" * 400, "message_id": "msg_a2"}},
        {"type": "complete", "data": {"usage": {"prompt_tokens": 260, "completion_tokens": 30}}},
    ]


def _usage(client: TestClient, sid: str, **params: str) -> dict[str, object]:
    return dict(client.get(f"/api/experimental/session/{sid}/context/usage", params=params).json()["data"])


def test_usage_reports_window_buckets_and_totals(client: TestClient) -> None:
    sid = client.post("/api/session", json={}).json()["data"]["id"]
    _seed(client, sid, _conversation())

    data = _usage(client, sid)
    assert data["sessionID"] == sid
    assert data["prompt"]["source"] == "estimated"
    assert data["compacted"] is False and data["compactionCount"] == 0
    assert data["estimatedTotal"] == sum(bucket["tokens"] for bucket in data["buckets"])
    assert data["window"]["limit"] == 128_000
    assert data["window"]["compactionTrigger"] == 108_800
    assert data["window"]["reserve"] == 19_200
    assert data["window"]["measured"] == data["estimatedTotal"]
    assert data["window"]["lastOutput"] == 100
    chat = next(bucket for bucket in data["buckets"] if bucket["id"] == "chat")
    assert chat["count"] == 4 and chat["tokens"] == 400
    assert data["media"] == {"count": 0, "bytes": 0}


def test_steps_follow_the_recorded_usage_and_provider_delta(client: TestClient) -> None:
    sid = client.post("/api/session", json={}).json()["data"]["id"]
    _seed(client, sid, _conversation())

    steps = _usage(client, sid)["steps"]
    assert [(s["prompt"], s["input"], s["output"], s["delta"]) for s in steps] == [
        (100, 100, 20, 100),
        (260, 260, 30, 160),
    ]
    assert [s["messageID"] for s in steps] == ["msg_a1", "msg_a2"]
    assert data_cache_last(_usage(client, sid)) == {"input": 260, "cacheRead": 0, "cacheWrite": 0}


def data_cache_last(data: dict[str, object]) -> object:
    cache = data["cache"]
    assert isinstance(cache, dict)
    return cache["last"]


def test_top_items_and_include_text(client: TestClient) -> None:
    sid = client.post("/api/session", json={}).json()["data"]["id"]
    _seed(client, sid, _conversation())

    trimmed = _usage(client, sid, topItems="1")
    assert all(len(bucket["items"]) <= 1 for bucket in trimmed["buckets"])
    system = trimmed["prompt"]["system"]
    assert system and "text" not in system[0]
    with_text = _usage(client, sid, topItems="1", includeText="true")
    assert with_text["prompt"]["system"][0]["text"]

    for bad in ("0", "51", "abc"):
        resp = client.get(f"/api/experimental/session/{sid}/context/usage", params={"topItems": bad})
        assert resp.status_code == 400 and resp.json()["_tag"] == "InvalidRequestError", bad


def test_usage_after_compaction_shows_the_snapshot_and_a_smaller_context(client: TestClient) -> None:
    sid = client.post("/api/session", json={}).json()["data"]["id"]
    _seed(client, sid, _conversation())
    before = _usage(client, sid)

    assert client.post(f"/api/sessions/{sid}/compact").status_code == 200

    after = _usage(client, sid)
    assert after["compacted"] is True and after["compactionCount"] == 1
    assert next(b for b in after["buckets"] if b["id"] == "chat")["count"] == 0
    assert next(b for b in after["buckets"] if b["id"] == "compaction")["tokens"] > 0
    assert after["window"]["measured"] < before["window"]["measured"]
    # Usage recorded before the compaction belongs to the previous epoch.
    assert after["steps"] == []


def test_unknown_session_is_not_found(client: TestClient) -> None:
    resp = client.get("/api/experimental/session/9999999999999999999/context/usage")
    assert resp.status_code == 404 and resp.json()["_tag"] == "SessionNotFoundError"
