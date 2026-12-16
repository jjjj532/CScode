"""EventStore.read() must never silently truncate an aggregate (review addendum F-1).

33 call sites project session state from read(); all relied on the default
limit=1000, so a tool-heavy session would lose its tail.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest

from cscode.core.session import SessionV2
from cscode.storage.db import Database
from cscode.storage.event_store import EventStore


@pytest.fixture
async def event_store() -> AsyncIterator[EventStore]:
    db = Database(":memory:")
    await db.init()
    try:
        yield EventStore(db)
    finally:
        # aiosqlite runs a non-daemon worker thread; an unclosed connection kept
        # alive by a failure traceback would keep the test process from exiting.
        await db.close()


async def test_read_returns_every_event_past_the_default_limit(event_store: EventStore) -> None:
    await event_store.append("sess_big", [{"type": "step.started", "data": {"n": i}} for i in range(2500)])
    events = await event_store.read("sess_big")
    assert len(events) == 2500
    assert events[-1].seq == 2500
    assert [e.data["n"] for e in events] == list(range(2500))


async def test_read_pages_from_after_seq(event_store: EventStore) -> None:
    await event_store.append("sess_big", [{"type": "step.started", "data": {}} for _ in range(1500)])
    tail = await event_store.read("sess_big", after_seq=1200)
    assert len(tail) == 300 and tail[0].seq == 1201


async def test_session_projection_sees_the_whole_history(event_store: EventStore) -> None:
    session = await SessionV2.create(event_store, model="m")
    await event_store.append(
        str(session.session_id),
        [{"type": "prompt.admitted", "data": {"prompt": f"q{i}", "message_id": f"msg_{i:012d}"}} for i in range(1000)],
    )
    loaded = await SessionV2.load(event_store, str(session.session_id))
    assert loaded.state.seq == 1001
    assert len(loaded.state.messages) == 1000
    assert await loaded.find_message(str(loaded.state.messages[-1].id)) is not None
