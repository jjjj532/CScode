"""C-5: automatic compaction follows the token policy instead of a message count.

The agents are fakes: the chat agent echoes, the summarizer agent returns a fixed
summary. That is enough to verify when compaction runs and what it writes; the
quality of a real summary needs a real model and is registered as deferred.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Iterator
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from cscode.core.config import Config
from cscode.schema.errors import LLMError, LLMErrorReason
from cscode.schema.events import TextDelta, TextEnded, TextStarted
from cscode.server.app import app, state

LONG = "x" * 12_000  # ~3000 estimated tokens


class _ChatAgent:
    seen: list[list[object]] = []

    async def run_with_messages(self, messages: list[object], on_event: object = None) -> str:  # type: ignore[no-untyped-def]
        _ChatAgent.seen.append(list(messages))
        for event in (TextStarted(), TextDelta(text="ok"), TextEnded(full_text="ok")):
            await on_event(event)  # type: ignore[operator]
        return "ok"


class _SummarizerAgent:
    requests: list[list[object]] = []
    fail = False

    @property
    def llm_client(self) -> "_SummarizerClient":
        return _SummarizerClient()


class _SummarizerClient:
    route = SimpleNamespace(model="m")

    async def generate(self, request: object) -> object:
        _SummarizerAgent.requests.append(list(request.messages))  # type: ignore[attr-defined]
        if _SummarizerAgent.fail:
            raise LLMError(module="t", method="g", reason=LLMErrorReason.AUTHENTICATION, message="403")
        return type("R", (), {"content": "SUMMARY OF EARLIER WORK"})()


@pytest.fixture
def client(tmp_path, monkeypatch) -> Iterator[TestClient]:
    monkeypatch.setenv("CSCODE_DB_PATH", str(tmp_path / "test.db"))
    _ChatAgent.seen = []
    _SummarizerAgent.requests = []
    _SummarizerAgent.fail = False
    monkeypatch.setattr("cscode.server.app.create_agent_v2", lambda *a, **k: _ChatAgent())
    monkeypatch.setattr("cscode.app.summarizer.create_agent_v2", lambda *a, **k: _SummarizerAgent())
    with TestClient(app) as c:
        yield c


def _policy(monkeypatch: pytest.MonkeyPatch, **compaction: object) -> None:
    settings = {"context_window": 3000, "keep_tokens": 50, **compaction}

    def load(*args: object, **kwargs: object) -> Config:
        return Config(model="m", provider="p", compaction=settings)

    monkeypatch.setattr("cscode.core.config.load_config", load)


def _say(client: TestClient, sid: str, text: str = LONG) -> None:
    with client.stream("POST", "/api/chat/stream", json={"message": text, "session_id": sid}) as resp:
        assert resp.status_code == 200
        "".join(resp.iter_lines())


def _wait_for(client: TestClient, predicate: object, timeout: float = 5.0) -> bool:  # type: ignore[no-untyped-def]
    deadline = time.time() + timeout
    while time.time() < deadline:
        client.portal.call(asyncio.sleep, 0.05)  # type: ignore[attr-defined]
        if predicate():
            return True
    return False


def _compaction_events(client: TestClient, sid: str) -> list[dict[str, object]]:
    async def read() -> list[dict[str, object]]:
        assert state.event_store is not None
        return [dict(e.data) for e in await state.event_store.read(sid) if e.type == "compaction"]

    return client.portal.call(read)  # type: ignore[attr-defined]


def test_background_compaction_runs_after_a_run_that_crossed_the_ceiling(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _policy(monkeypatch)
    sid = client.post("/api/session", json={}).json()["data"]["id"]
    _say(client, sid, "earlier question about the build")
    assert _compaction_events(client, sid) == []
    _say(client, sid)

    assert _wait_for(client, lambda: bool(_compaction_events(client, sid)))
    (compaction,) = _compaction_events(client, sid)
    assert compaction["snapshot"] == "SUMMARY OF EARLIER WORK"
    (request,) = _SummarizerAgent.requests
    # Only the exchange before the kept tail is summarized.
    assert any("earlier question about the build" in str(message) for message in request)
    assert not any(LONG[:200] in str(message) for message in request)
    usage = client.get(f"/api/experimental/session/{sid}/context/usage").json()["data"]
    assert usage["compacted"] is True


def test_inline_compaction_when_background_is_off(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    _policy(monkeypatch, background=False)
    sid = client.post("/api/session", json={}).json()["data"]["id"]
    _say(client, sid, "earlier question about the build")
    client.portal.call(asyncio.sleep, 0.2)  # type: ignore[attr-defined]
    assert _compaction_events(client, sid) == []

    # The long prompt is the one that would cross the ceiling: compaction runs right before it.
    _say(client, sid)
    assert len(_compaction_events(client, sid)) == 1
    (request,) = _SummarizerAgent.requests
    assert any("earlier question about the build" in str(message) for message in request)
    # That prompt ran on the base system prompt followed by the summary.
    base_prompt, snapshot = _ChatAgent.seen[-1][:2]
    assert "You are CScode" in str(base_prompt)
    assert "SUMMARY OF EARLIER WORK" in str(snapshot)

    _say(client, sid, "short follow-up")
    assert len(_compaction_events(client, sid)) == 1


def test_auto_off_never_compacts(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    _policy(monkeypatch, auto=False)
    sid = client.post("/api/session", json={}).json()["data"]["id"]
    _say(client, sid, "earlier question about the build")
    _say(client, sid)
    _say(client, sid, "and another one")
    client.portal.call(asyncio.sleep, 0.3)  # type: ignore[attr-defined]
    assert _compaction_events(client, sid) == []
    assert _SummarizerAgent.requests == []


def test_a_failed_summary_leaves_the_history_untouched(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    _policy(monkeypatch)
    _SummarizerAgent.fail = True
    sid = client.post("/api/session", json={}).json()["data"]["id"]
    _say(client, sid, "earlier question about the build")
    _say(client, sid)
    client.portal.call(asyncio.sleep, 0.5)  # type: ignore[attr-defined]

    assert _compaction_events(client, sid) == []
    assert len(_SummarizerAgent.requests) == 1  # the summary was attempted and failed
    usage = client.get(f"/api/experimental/session/{sid}/context/usage").json()["data"]
    assert usage["compacted"] is False
    assert next(b for b in usage["buckets"] if b["id"] == "chat")["count"] == 4


def test_a_short_conversation_is_left_alone(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    _policy(monkeypatch)
    sid = client.post("/api/session", json={}).json()["data"]["id"]
    _say(client, sid, "hi")
    client.portal.call(asyncio.sleep, 0.3)  # type: ignore[attr-defined]
    assert _compaction_events(client, sid) == []
