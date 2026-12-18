from __future__ import annotations

import pytest

from cscode.core.messages import MessageRole
from cscode.server.compactor import Compactor
from cscode.server.projector import Projector
from cscode.storage.db import Database
from cscode.storage.event_store import EventStore


@pytest.fixture
async def db(tmp_path):
    from cscode.storage.db import Database
    db = Database(db_path=tmp_path / "test.db")
    await db.init()
    yield db
    await db.close()


@pytest.mark.asyncio
async def test_compact_creates_epoch_and_event(db):
    """Compaction creates a context_epochs row + compaction event in EventStore."""
    store = EventStore(db)
    projector = Projector(db)
    compactor = Compactor(db, store, projector)
    sid = "s1"

    await store.append(sid, [
        {"type": "prompt.admitted", "data": {"content": "hello"}},
        {"type": "text.ended", "data": {"content": "hi"}},
    ])

    baseline_seq = await compactor.compact(sid, system_prompt="sys")

    events = await store.read(sid)
    compaction_events = [e for e in events if e.type == "compaction"]
    assert len(compaction_events) == 1
    ce = compaction_events[0]
    assert ce.data["baseline_seq"] == baseline_seq

    epoch = await projector._get_latest_epoch(sid)
    assert epoch is not None
    assert epoch["baseline_seq"] == baseline_seq
    assert epoch["epoch"] == 1


@pytest.mark.asyncio
async def test_build_context_uses_epoch(db):
    """After compaction, build_context uses snapshot + events after baseline."""
    store = EventStore(db)
    projector = Projector(db)
    compactor = Compactor(db, store, projector)
    sid = "s1"

    await store.append(sid, [
        {"type": "prompt.admitted", "data": {"content": "hello"}},
        {"type": "text.ended", "data": {"content": "hi there"}},
    ])

    await compactor.compact(sid, system_prompt="sys")

    await store.append(sid, [
        {"type": "prompt.admitted", "data": {"content": "followup"}},
        {"type": "text.ended", "data": {"content": "sure thing"}},
    ])

    msgs = await projector.build_context(sid, store, system_prompt="sys")
    assert len(msgs) == 3
    assert msgs[0].role == MessageRole.SYSTEM
    assert "compact" in msgs[0].content.lower()
    assert msgs[1].role == MessageRole.USER
    assert msgs[1].content == "followup"
    assert msgs[2].role == MessageRole.ASSISTANT
    assert msgs[2].content == "sure thing"


@pytest.mark.asyncio
async def test_build_context_no_epoch(db):
    """No epoch = original behavior unchanged."""
    store = EventStore(db)
    projector = Projector(db)
    sid = "s1"

    await store.append(sid, [
        {"type": "prompt.admitted", "data": {"content": "hello"}},
        {"type": "text.ended", "data": {"content": "hi"}},
    ])

    msgs = await projector.build_context(sid, store, system_prompt="sys")
    assert len(msgs) == 3
    assert msgs[0].role == MessageRole.SYSTEM
    assert msgs[0].content == "sys"
    assert msgs[1].role == MessageRole.USER
    assert msgs[2].role == MessageRole.ASSISTANT


@pytest.mark.asyncio
async def test_multiple_compactions(db):
    """Second compaction creates epoch 2, build_context uses latest."""
    store = EventStore(db)
    projector = Projector(db)
    compactor = Compactor(db, store, projector)
    sid = "s1"

    await store.append(sid, [
        {"type": "prompt.admitted", "data": {"content": "msg1"}},
        {"type": "text.ended", "data": {"content": "reply1"}},
    ])
    await compactor.compact(sid, system_prompt="sys")
    epoch1 = await projector._get_latest_epoch(sid)

    await store.append(sid, [
        {"type": "prompt.admitted", "data": {"content": "msg2"}},
        {"type": "text.ended", "data": {"content": "reply2"}},
    ])
    await compactor.compact(sid, system_prompt="sys")
    epoch2 = await projector._get_latest_epoch(sid)

    assert epoch1 is not None
    assert epoch2 is not None
    assert epoch2["epoch"] == 2
    assert epoch2["baseline_seq"] > epoch1["baseline_seq"]

    await store.append(sid, [
        {"type": "prompt.admitted", "data": {"content": "msg3"}},
        {"type": "text.ended", "data": {"content": "reply3"}},
    ])

    msgs = await projector.build_context(sid, store, system_prompt="sys")
    assert len(msgs) == 3
    assert msgs[0].role == MessageRole.SYSTEM
    assert msgs[1].content == "msg3"
    assert msgs[2].content == "reply3"


@pytest.mark.asyncio
async def test_compact_empty_session(db):
    """Compacting a session with no events creates nothing."""
    store = EventStore(db)
    projector = Projector(db)
    compactor = Compactor(db, store, projector)
    sid = "s1"

    baseline_seq = await compactor.compact(sid)
    assert baseline_seq == 0

    epoch = await projector._get_latest_epoch(sid)
    assert epoch is None


class TestSummarizer:
    """G-1: Compactor 可选 LLM 摘要（spec §4.1.4 验收 5）。"""

    @pytest.mark.asyncio
    async def test_without_summarizer_keeps_compatible_text(self, db: Database) -> None:
        """无 summarizer → snapshot 保持兼容固定文本。"""
        store = EventStore(db)
        projector = Projector(db)
        compactor = Compactor(db, store, projector)
        sid = "s1"

        await store.append(sid, [
            {"type": "prompt.admitted", "data": {"content": "hello"}},
            {"type": "text.ended", "data": {"content": "hi"}},
        ])

        await compactor.compact(sid, system_prompt="sys")
        epoch = await projector._get_latest_epoch(sid)
        assert epoch is not None
        assert "Compacted 2 earlier messages" in epoch["snapshot"]
        assert "sys" in epoch["snapshot"]

    @pytest.mark.asyncio
    async def test_with_summarizer_produces_summary(self, db: Database) -> None:
        """有 summarizer → snapshot 为真实摘要。"""
        store = EventStore(db)
        projector = Projector(db)

        def fake_summarize(serialized: str) -> str:
            assert "[User]:" in serialized or "[user]:" in serialized or "hello" in serialized
            return "SUMMARY: user asked hello, assistant replied hi"

        compactor = Compactor(db, store, projector, summarizer=fake_summarize)
        sid = "s1"

        await store.append(sid, [
            {"type": "prompt.admitted", "data": {"content": "hello"}},
            {"type": "text.ended", "data": {"content": "hi"}},
        ])

        await compactor.compact(sid)
        epoch = await projector._get_latest_epoch(sid)
        assert epoch is not None
        assert epoch["snapshot"] == "SUMMARY: user asked hello, assistant replied hi"

    @pytest.mark.asyncio
    async def test_summarizer_failure_falls_back(self, db: Database) -> None:
        """summarizer 抛错 → 回退兼容文本（logger.exception 记录，不静默）。"""
        store = EventStore(db)
        projector = Projector(db)

        def broken_summarize(serialized: str) -> str:
            raise RuntimeError("llm down")

        compactor = Compactor(db, store, projector, summarizer=broken_summarize)
        sid = "s1"

        await store.append(sid, [
            {"type": "prompt.admitted", "data": {"content": "hello"}},
        ])

        await compactor.compact(sid, system_prompt="sys")
        epoch = await projector._get_latest_epoch(sid)
        assert epoch is not None
        assert "Compacted 1 earlier messages" in epoch["snapshot"]

    @pytest.mark.asyncio
    async def test_summarizer_empty_result_falls_back(self, db: Database) -> None:
        """summarizer 返回空 → 回退兼容文本。"""
        store = EventStore(db)
        projector = Projector(db)
        compactor = Compactor(db, store, projector, summarizer=lambda s: "")
        sid = "s1"

        await store.append(sid, [
            {"type": "prompt.admitted", "data": {"content": "hello"}},
        ])

        await compactor.compact(sid)
        epoch = await projector._get_latest_epoch(sid)
        assert epoch is not None
        assert "has been compacted" in epoch["snapshot"]


# ── C-5: async summarizer, keep_tokens, abort on failure ──────────────────


async def _three_exchanges(store: EventStore, sid: str) -> None:
    await store.append(sid, [
        {"type": "prompt.admitted", "data": {"content": "q1", "message_id": "msg_q1"}},
        {"type": "text.ended", "data": {"content": "a1", "message_id": "msg_a1"}},
        {"type": "prompt.admitted", "data": {"content": "q2", "message_id": "msg_q2"}},
        {"type": "text.ended", "data": {"content": "a2", "message_id": "msg_a2"}},
        {"type": "prompt.admitted", "data": {"content": "Q" * 400, "message_id": "msg_q3"}},
        {"type": "text.ended", "data": {"content": "A" * 400, "message_id": "msg_a3"}},
    ])


@pytest.mark.asyncio
async def test_async_summarizer_is_awaited(db):
    store = EventStore(db)

    async def summarize(text: str) -> str:
        return "ASYNC SUMMARY"

    compactor = Compactor(db, store, Projector(db), summarizer=summarize)
    await store.append("s1", [{"type": "prompt.admitted", "data": {"content": "hello"}}])
    await compactor.compact("s1")
    compaction = [e for e in await store.read("s1") if e.type == "compaction"]
    assert compaction[0].data["snapshot"] == "ASYNC SUMMARY"


@pytest.mark.asyncio
async def test_keep_tokens_leaves_the_recent_tail_active(db):
    store = EventStore(db)
    compactor = Compactor(db, store, Projector(db), summarizer=lambda text: "SUM")
    await _three_exchanges(store, "s1")

    # The tail A3 (100 tokens) + Q3 (100 tokens) is the shortest suffix worth >= 120 tokens.
    baseline = await compactor.compact("s1", keep_tokens=120)

    assert baseline == 4
    events = await store.read("s1")
    assert [e.seq for e in events if e.type == "compaction"] == [7]
    assert [e.data.get("message_id") for e in events if 4 < e.seq < 7] == ["msg_q3", "msg_a3"]


@pytest.mark.asyncio
async def test_summarizer_receives_only_the_compacted_span(db):
    store = EventStore(db)
    received: list[str] = []

    def summarize(text: str) -> str:
        received.append(text)
        return "SUM"

    compactor = Compactor(db, store, Projector(db), summarizer=summarize)
    await _three_exchanges(store, "s1")
    await compactor.compact("s1", keep_tokens=120)
    assert len(received) == 1
    assert "q1" in received[0] and "Q" * 400 not in received[0]


@pytest.mark.asyncio
async def test_nothing_is_compacted_when_keep_covers_the_whole_history(db):
    store = EventStore(db)
    compactor = Compactor(db, store, Projector(db), summarizer=lambda text: "SUM")
    await _three_exchanges(store, "s1")
    assert await compactor.compact("s1", keep_tokens=100_000) == 0
    assert not [e for e in await store.read("s1") if e.type == "compaction"]


@pytest.mark.asyncio
async def test_abort_on_summarizer_failure_writes_nothing(db):
    store = EventStore(db)

    def summarize(text: str) -> str:
        raise RuntimeError("provider down")

    compactor = Compactor(db, store, Projector(db), summarizer=summarize)
    await _three_exchanges(store, "s1")
    before = len(await store.read("s1"))

    assert await compactor.compact("s1", on_failure="abort") == 0
    assert len(await store.read("s1")) == before
    assert await Projector(db)._get_latest_epoch("s1") is None


@pytest.mark.asyncio
async def test_per_call_summarizer_replaces_the_configured_one(db):
    store = EventStore(db)
    compactor = Compactor(db, store, Projector(db), summarizer=lambda text: "DEFAULT")
    await store.append("s1", [{"type": "prompt.admitted", "data": {"content": "hello"}}])
    await compactor.compact("s1", summarizer=lambda text: "OVERRIDE")
    compaction = [e for e in await store.read("s1") if e.type == "compaction"]
    assert compaction[0].data["snapshot"] == "OVERRIDE"


@pytest.mark.asyncio
async def test_keep_budget_filled_by_the_newest_messages_leaves_nothing_to_compact(db):
    """A huge latest message must not trigger a summary of an empty span."""
    store = EventStore(db)
    calls: list[str] = []
    compactor = Compactor(db, store, Projector(db), summarizer=lambda text: calls.append(text) or "SUM")
    await store.append("s1", [
        {"type": "session.created", "data": {}},
        {"type": "prompt.admitted", "data": {"content": "Q" * 4000, "message_id": "msg_q"}},
        {"type": "text.ended", "data": {"content": "ok", "message_id": "msg_a"}},
    ])

    assert await compactor.compact("s1", keep_tokens=100) == 0
    assert calls == []
    assert not [e for e in await store.read("s1") if e.type == "compaction"]


@pytest.mark.asyncio
async def test_compacting_again_with_nothing_new_and_no_keep_budget_is_a_noop(db):
    """The legacy endpoint's keep_tokens=0 on an already fully folded session."""
    store = EventStore(db)
    compactor = Compactor(db, store, Projector(db), summarizer=lambda text: "SUM")
    await store.append("s1", [{"type": "prompt.admitted", "data": {"content": "hello"}}])
    assert await compactor.compact("s1") == 1
    before = len(await store.read("s1"))

    assert await compactor.compact("s1") == 0
    assert len(await store.read("s1")) == before


@pytest.mark.asyncio
async def test_history_folded_by_an_earlier_compaction_is_never_summarized_again(db):
    store = EventStore(db)
    calls: list[str] = []
    compactor = Compactor(db, store, Projector(db), summarizer=lambda text: calls.append(text) or "SUM")

    await store.append("s1", [
        {"type": "prompt.admitted", "data": {"content": "first", "message_id": "msg_1"}},
        {"type": "text.ended", "data": {"content": "reply", "message_id": "msg_2"}},
        {"type": "prompt.admitted", "data": {"content": "Q" * 4000, "message_id": "msg_3"}},
        {"type": "text.ended", "data": {"content": "ok", "message_id": "msg_4"}},
    ])
    assert await compactor.compact("s1", keep_tokens=100) == 2

    # Nothing new was said: a second compaction has nothing to fold.
    assert await compactor.compact("s1", keep_tokens=100) == 0
    assert len(calls) == 1
    assert "first" in calls[0] and "Q" * 4000 not in calls[0]

    # Once more was said, only the new part is summarized and the old snapshot carries over.
    await store.append("s1", [
        {"type": "prompt.admitted", "data": {"content": "later", "message_id": "msg_5"}},
        {"type": "text.ended", "data": {"content": "sure", "message_id": "msg_6"}},
    ])
    assert await compactor.compact("s1", keep_tokens=0) == 7
    assert len(calls) == 2
    compactions = [e.data for e in await store.read("s1") if e.type == "compaction"]
    assert compactions[-1]["snapshot"] == "SUM\n\nSUM"
    assert compactions[-1]["message_count"] == 4

