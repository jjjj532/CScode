"""C-1: experimental session.stats — aggregates must match a direct SQL count."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from cscode.core.session import SessionV2
from cscode.server.app import app, state


@pytest.fixture
def client(tmp_path, monkeypatch) -> Iterator[TestClient]:
    monkeypatch.setenv("CSCODE_DB_PATH", str(tmp_path / "test.db"))
    with TestClient(app) as c:
        yield c


async def _seed(sid: str) -> None:
    session = await SessionV2.load(state.event_store, sid)  # type: ignore[arg-type]
    await session.update_metadata(model="m", provider="p")
    await session.prompt("q")
    await session.add_text("a")
    await state.event_store.append(  # type: ignore[union-attr]
        sid,
        [
            {"type": "step.started", "data": {}},
            {"type": "step.started", "data": {}},
            # Real streams emit tool.called twice per call (args started + ended).
            {"type": "tool.called", "data": {"tool_call_id": "c-read", "name": "read"}},
            {"type": "tool.called", "data": {"tool_call_id": "c-read", "name": "read"}},
            {"type": "tool.success", "data": {"tool_call_id": "c-read", "name": "read", "result": "ok"}},
            {"type": "tool.called", "data": {"tool_call_id": "c-grep", "name": "grep"}},
            {"type": "tool.called", "data": {"tool_call_id": "c-grep", "name": "grep"}},
            {"type": "tool.failed", "data": {"tool_call_id": "c-grep", "name": "grep", "error": "x"}},
            {"type": "complete", "data": {"usage": {"prompt_tokens": 10, "completion_tokens": 4}}},
        ],
    )


def test_stats_match_direct_sql_counts(client: TestClient) -> None:
    for _ in range(2):
        sid = client.post("/api/session", json={}).json()["data"]["id"]
        client.portal.call(_seed, sid)  # type: ignore[attr-defined]

    resp = client.get("/api/experimental/session/stats")
    assert resp.status_code == 200
    data = resp.json()["data"]

    async def count(sql: str) -> int:
        cursor = await state.db.conn.execute(sql)  # type: ignore[union-attr]
        return int((await cursor.fetchone())[0])

    for key, event_type in (("sessions", "session.created"), ("prompts", "prompt.admitted"), ("steps", "step.started")):
        assert data[key] == client.portal.call(count, f"SELECT COUNT(*) FROM events WHERE type = '{event_type}'")

    assert data["tokens"] == {"input": 20, "output": 8, "reasoning": 0, "cache": {"read": 0, "write": 0}}
    assert data["cost"] == 0 and data["subagents"] == 0
    assert data["tools"] == {"mode": "summary", "totals": {"calls": 4, "succeeded": 2, "failed": 2, "unfinished": 0}}
    assert data["activeDays"] == 1 and data["streak"] == 1 and len(data["activity"]) == 1
    assert data["models"] == [{"model": "p/m", "steps": 4, "tokens": {"input": 20, "output": 8, "reasoning": 0, "cache": {"read": 0, "write": 0}}, "cost": 0}]


def test_stats_tools_modes_and_range(client: TestClient) -> None:
    sid = client.post("/api/session", json={}).json()["data"]["id"]
    client.portal.call(_seed, sid)  # type: ignore[attr-defined]
    none = client.get("/api/experimental/session/stats", params={"tools": "none"}).json()["data"]["tools"]
    assert none == {"mode": "none"}
    detail = client.get("/api/experimental/session/stats", params={"tools": "detail"}).json()["data"]["tools"]
    assert detail["mode"] == "detail"
    assert sorted(u["name"] for u in detail["usage"]) == ["grep", "read"]

    assert client.get("/api/experimental/session/stats", params={"from": 4_102_444_800_000}).status_code == 400
    assert client.get("/api/experimental/session/stats", params={"tools": "bogus"}).status_code == 400
    assert client.get("/api/experimental/session/stats", params={"from": "abc"}).status_code == 400


def test_detail_usage_has_unfinished_and_counts_calls_by_id(client: TestClient) -> None:
    """Review C1-2: ToolUsage.unfinished is required; tool.called is emitted twice per call."""
    sid = client.post("/api/session", json={}).json()["data"]["id"]

    async def seed() -> None:
        await state.event_store.append(  # type: ignore[union-attr]
            sid,
            [
                # one call: started + ended -> two tool.called rows sharing a tool_call_id
                {"type": "tool.called", "data": {"tool_call_id": "c1", "name": "read"}},
                {"type": "tool.called", "data": {"tool_call_id": "c1", "name": "read"}},
                {"type": "tool.success", "data": {"tool_call_id": "c1", "name": "read", "result": "ok"}},
                # one call that never settled
                {"type": "tool.called", "data": {"tool_call_id": "c2", "name": "grep"}},
            ],
        )

    client.portal.call(seed)  # type: ignore[attr-defined]
    data = client.get("/api/experimental/session/stats", params={"tools": "detail"}).json()["data"]
    usage = {u["name"]: u for u in data["tools"]["usage"]}
    assert usage["read"] == {"name": "read", "calls": 1, "succeeded": 1, "failed": 0, "unfinished": 0}
    assert usage["grep"] == {"name": "grep", "calls": 1, "succeeded": 0, "failed": 0, "unfinished": 1}
    assert data["tools"]["totals"] == {"calls": 2, "succeeded": 1, "failed": 0, "unfinished": 1}


def test_sessions_counts_distinct_sessions_active_in_range(client: TestClient) -> None:
    """Review C1-4: OpenCode counts sessions with activity in range, not session.created events."""
    sid = _new_session(client)
    client.portal.call(_seed, sid)  # type: ignore[attr-defined]

    async def backdate_creation() -> float:
        await state.db.conn.execute(  # type: ignore[union-attr]
            "UPDATE events SET created_at = created_at - 86400 WHERE aggregate_id = ? AND type = 'session.created'",
            (sid,),
        )
        recent = await state.db.conn.execute(  # type: ignore[union-attr]
            "SELECT MIN(created_at) FROM events WHERE aggregate_id = ? AND type <> 'session.created'", (sid,)
        )
        return float((await recent.fetchone())[0])

    from_ms = client.portal.call(backdate_creation) * 1000  # type: ignore[attr-defined]
    data = client.get("/api/experimental/session/stats", params={"from": from_ms}).json()["data"]
    assert data["sessions"] == 1


def test_streak_is_the_longest_run_of_active_days() -> None:
    """Review C1-3: OpenCode reports the longest streak, not the trailing one."""
    from cscode.server.session_stats import _streak

    assert _streak(["2026-01-05", "2026-01-06", "2026-01-07", "2026-01-10"]) == 3
    assert _streak(["2026-01-01", "2026-01-03", "2026-01-04"]) == 2
    assert _streak([]) == 0


def _new_session(client: TestClient) -> str:
    return str(client.post("/api/session", json={}).json()["data"]["id"])

