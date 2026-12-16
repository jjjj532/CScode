"""C-1: Session 生命周期核心层 — message ID、状态扩展、fork / revert / archive / view.

对应 docs/plans/c-1-session-lifecycle-design.md §2.2 / §2.3。
"""

from __future__ import annotations

import time
from collections.abc import AsyncIterator

import pytest

from cscode.core.session import SessionProjector, SessionV2, legacy_message_id
from cscode.core.session_input import InputInbox
from cscode.schema.events import PersistenceEvent as Event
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


async def _conversation(store: EventStore, turns: int = 2) -> SessionV2:
    s = await SessionV2.create(store, model="m", title="parent")
    for i in range(turns):
        await s.prompt(f"q{i}")
        await s.add_text(f"a{i}")
    return s


# ── message ID ────────────────────────────────────────────────────────────


async def test_prompt_and_text_carry_message_ids(event_store: EventStore) -> None:
    s = await _conversation(event_store, turns=2)
    ids = [m.id for m in s.state.messages]
    assert len(ids) == 4 and len(set(ids)) == 4
    assert all(isinstance(i, str) and i.startswith("msg_") for i in ids)
    events = await event_store.read(str(s.session_id))
    carried = [e.data["message_id"] for e in events if e.type in ("prompt.admitted", "text.ended")]
    assert carried == ids
    assert s.state.message_seqs == (2, 3, 4, 5)


async def test_message_ids_survive_reload(event_store: EventStore) -> None:
    s = await _conversation(event_store)
    before = [m.id for m in s.state.messages]
    reloaded = await SessionV2.load(event_store, s.session_id)
    assert [m.id for m in reloaded.state.messages] == before


def test_caller_supplied_message_id_is_kept() -> None:
    state = SessionProjector.project(
        [
            Event("s", 1, "session.created", {"title": ""}, 1.0),
            Event("s", 2, "prompt.admitted", {"prompt": "hi", "message_id": "msg_custom"}, 2.0),
        ]
    )
    assert state.messages[0].id == "msg_custom"


def test_legacy_events_get_deterministic_message_ids() -> None:
    events = [
        Event("sess_legacy", 1, "session.created", {"title": ""}, 1.0),
        Event("sess_legacy", 2, "prompt.admitted", {"prompt": "hi"}, 2.0),
        Event("sess_legacy", 3, "text.ended", {"content": "yo"}, 3.0),
    ]
    first = SessionProjector.project(events)
    second = SessionProjector.project(events)
    ids = [m.id for m in first.messages]
    assert ids == [m.id for m in second.messages]
    assert ids == [legacy_message_id("sess_legacy", 2), legacy_message_id("sess_legacy", 3)]
    assert all(i.startswith("msg_") for i in ids)


async def test_find_message_returns_index_and_seq(event_store: EventStore) -> None:
    s = await _conversation(event_store)
    target = s.state.messages[2].id
    assert isinstance(target, str)
    assert await s.find_message(target) == (2, 4)
    assert await s.find_message("msg_missing") is None


# ── fork ──────────────────────────────────────────────────────────────────


async def test_fork_copies_history_and_records_parent(event_store: EventStore) -> None:
    parent = await _conversation(event_store)
    child = await parent.fork()
    st = child.state
    assert st.parent_id == str(parent.session_id)
    last_id = parent.state.messages[-1].id
    assert st.fork == {
        "sessionID": str(parent.session_id),
        "boundary": {"type": "through", "messageID": last_id},
    }
    assert [m.content for m in st.messages] == [m.content for m in parent.state.messages]
    assert [m.id for m in st.messages] == [m.id for m in parent.state.messages]
    assert st.title == "parent" and st.model == "m"


async def test_fork_before_message_cuts_history(event_store: EventStore) -> None:
    parent = await _conversation(event_store, turns=3)
    boundary = parent.state.messages[3].id  # second answer: keep first two pairs
    assert isinstance(boundary, str)
    child = await parent.fork(before=boundary)
    assert [m.content for m in child.state.messages] == ["q0", "a0", "q1"]
    assert child.state.fork is not None
    assert child.state.fork["boundary"] == {"type": "before", "messageID": boundary}


async def test_forked_child_is_independent(event_store: EventStore) -> None:
    parent = await _conversation(event_store)
    child = await parent.fork()
    await child.prompt("only child")
    assert len(parent.state.messages) == 4
    assert len((await SessionV2.load(event_store, parent.session_id)).state.messages) == 4
    assert len(child.state.messages) == 5


async def test_fork_unknown_message_raises_lookup_error(event_store: EventStore) -> None:
    parent = await _conversation(event_store)
    with pytest.raises(LookupError):
        await parent.fork(before="msg_nope")


# ── revert stage / commit / clear ─────────────────────────────────────────


async def test_stage_commit_revert_truncates_and_clears_inbox(event_store: EventStore) -> None:
    s = await _conversation(event_store, turns=3)
    boundary = s.state.messages[1].id
    assert isinstance(boundary, str)

    staged = await s.stage_revert(boundary)
    assert staged == {"messageID": boundary}
    assert s.state.revert == {"messageID": boundary}

    inbox = InputInbox(event_store, str(s.session_id))
    await inbox.enqueue("queued after boundary")

    await s.commit_revert()
    assert [m.content for m in s.state.messages] == ["q0", "a0"]
    assert s.state.revert is None
    await inbox.reload()
    assert inbox.state.pending == ()


async def test_clear_revert_drops_staged_boundary(event_store: EventStore) -> None:
    s = await _conversation(event_store)
    await s.stage_revert(str(s.state.messages[0].id))
    await s.clear_revert()
    assert s.state.revert is None
    assert len(s.state.messages) == 4


async def test_stage_revert_unknown_message_raises_lookup_error(event_store: EventStore) -> None:
    s = await _conversation(event_store)
    with pytest.raises(LookupError):
        await s.stage_revert("msg_nope")


# ── archive / view / run timing ───────────────────────────────────────────


async def test_archive_is_idempotent_and_reversible(event_store: EventStore) -> None:
    s = await _conversation(event_store, turns=1)
    assert s.state.archived_at == 0.0
    assert await s.set_archived(True)
    first = s.state.archived_at
    assert first > 0
    assert not await s.set_archived(True)  # no-op, no event
    assert s.state.archived_at == first
    assert await s.set_archived(False)
    assert s.state.archived_at == 0.0
    assert not await s.set_archived(False)


async def test_mark_viewed_records_time_and_idle_boundary(event_store: EventStore) -> None:
    s = await _conversation(event_store, turns=1)
    idle_ms = 1_700_000_000_000.0
    await s.mark_viewed(idle_ms)
    assert s.state.viewed_at > 0
    assert s.state.viewed_idle_ms == idle_ms


def test_run_events_project_busy_idle_and_outcome() -> None:
    base = [Event("s", 1, "session.created", {}, 1.0)]
    running = SessionProjector.project(base + [Event("s", 2, "session.run_started", {}, 10.0)])
    assert running.busy_at == 10.0 and running.outcome == ""
    done = SessionProjector.project(
        base
        + [Event("s", 2, "session.run_started", {}, 10.0), Event("s", 3, "session.run_completed", {}, 20.0)]
    )
    assert done.idle_at == 20.0 and done.outcome == "succeeded"
    stopped = SessionProjector.project(
        base
        + [Event("s", 2, "session.run_started", {}, 10.0), Event("s", 3, "session.run_stopped", {}, 20.0)]
    )
    assert stopped.outcome == "interrupted"
    errored = SessionProjector.project(
        base
        + [Event("s", 2, "session.run_started", {}, 10.0), Event("s", 3, "session.run_errored", {}, 20.0)]
    )
    assert errored.outcome == "failed"


def test_create_with_metadata_and_unknown_events_do_not_break_projection() -> None:
    t = time.time()
    state = SessionProjector.project(
        [
            Event("s", 1, "session.created", {"title": "", "metadata": {"team": "x"}}, t),
            Event("s", 2, "session.updated", {"metadata": {"team": "y", "n": 2}}, t),
        ]
    )
    assert state.metadata == {"team": "y", "n": 2}
