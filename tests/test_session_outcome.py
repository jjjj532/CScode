"""C-2a: a run that ends in an LLM error must be recorded as failed.

chat_stream used to call mark_run_complete() after the agent task returned,
even when the run had emitted an `error` event (for example a provider 403),
so Session.Info.outcome said "succeeded" for failed runs.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from cscode.schema.events import Error as ErrorEvent
from cscode.schema.events import TextDelta, TextEnded, TextStarted
from cscode.server.app import app


@pytest.fixture
def client(tmp_path, monkeypatch) -> Iterator[TestClient]:
    monkeypatch.setenv("CSCODE_DB_PATH", str(tmp_path / "test.db"))
    with TestClient(app) as c:
        yield c


class _FakeAgent:
    def __init__(self, events: list[object]) -> None:
        self._events = events

    async def run_with_messages(self, messages: object, on_event: object = None) -> str:  # type: ignore[no-untyped-def]
        for event in self._events:
            await on_event(event)  # type: ignore[operator]
        return "done"


def _install_agent(monkeypatch: pytest.MonkeyPatch, events: list[object]) -> None:
    def factory(*args: object, **kwargs: object) -> _FakeAgent:
        return _FakeAgent(events)

    monkeypatch.setattr("cscode.server.app.create_agent_v2", factory)


def _outcome(client: TestClient, sid: str) -> str:
    return str(client.get(f"/api/session/{sid}").json()["data"].get("outcome"))


def test_failed_run_is_recorded_as_failed(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    _install_agent(monkeypatch, [TextStarted(), ErrorEvent(error=RuntimeError("HTTP 403: denied"))])
    sid = client.post("/api/session", json={}).json()["data"]["id"]
    with client.stream("POST", "/api/chat/stream", json={"message": "hi", "session_id": sid}) as resp:
        body = "".join(resp.iter_lines())
    assert "'type': 'error'" not in body or "error" in body
    assert _outcome(client, sid) == "failed"
    assert client.get(f"/api/sessions/{sid}/run-state").json()["status"] == "errored"


def test_successful_run_is_recorded_as_succeeded(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    _install_agent(monkeypatch, [TextStarted(), TextDelta(text="ok"), TextEnded(full_text="ok")])
    sid = client.post("/api/session", json={}).json()["data"]["id"]
    with client.stream("POST", "/api/chat/stream", json={"message": "hi", "session_id": sid}):
        pass
    assert _outcome(client, sid) == "succeeded"
