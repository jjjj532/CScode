"""C-1: a session's own model must reach inference (pre-existing bug fixed here).

POST /sessions/{id}/model stored the choice on the session while every chat kept
building its agent from the global config.
"""

from __future__ import annotations

import dataclasses
from collections.abc import AsyncIterator

import pytest

from cscode.core.config import load_config
from cscode.core.session import SessionV2
from cscode.server.app import _config_for_session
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


async def test_session_on_default_model_keeps_global_config(event_store: EventStore) -> None:
    base = load_config()
    session = await SessionV2.create(event_store, model=base.model, provider=base.provider)
    assert _config_for_session(session, base) is base


async def test_switched_model_overrides_provider_and_model(event_store: EventStore) -> None:
    base = load_config()
    session = await SessionV2.create(event_store, model=base.model, provider=base.provider)
    await session.update_metadata(model="claude-x", provider="anthropic")
    effective = _config_for_session(session, base)
    assert effective is not base
    assert (effective.provider, effective.model) == ("anthropic", "claude-x")
    untouched = dataclasses.replace(base, model="", provider="")
    assert dataclasses.replace(effective, model="", provider="") == untouched
