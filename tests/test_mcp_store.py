"""C-6: the saved tool list of MCP servers (table ``mcp_tools``, migration 15)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from cscode.mcp.store import McpToolStore
from cscode.storage.db import Database


@pytest.fixture
async def db(tmp_path: Path) -> Database:
    database = Database(db_path=tmp_path / "mcp.db")
    await database.init()
    return database


async def test_init_creates_the_table(db: Database) -> None:
    row = await db.fetchone(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'mcp_tools'"
    )
    assert row is not None


async def test_save_replaces_the_list_of_its_server_and_leaves_other_servers_alone(
    db: Database,
) -> None:
    store = McpToolStore(db)
    echo: dict[str, Any] = {
        "name": "echo",
        "description": "Echo",
        "inputSchema": {"type": "object"},
    }
    fail: dict[str, Any] = {"name": "fail", "inputSchema": {"type": "object"}}

    await store.save("a", [echo, fail])
    await store.save("b", [echo])
    await store.save("a", [echo])

    assert await store.load("a") == [echo]
    assert await store.load("b") == [echo]


async def test_load_orders_by_name_and_returns_nothing_for_an_unknown_server(db: Database) -> None:
    store = McpToolStore(db)
    zeta = {"name": "zeta", "inputSchema": {"type": "object"}}
    alpha = {"name": "alpha", "inputSchema": {"type": "object"}}
    await store.save("a", [zeta, alpha])

    assert await store.load("a") == [alpha, zeta]
    assert await store.load("never-seen") == []


async def test_clear_removes_the_list_of_one_server(db: Database) -> None:
    store = McpToolStore(db)
    tool = {"name": "echo", "inputSchema": {"type": "object"}}
    await store.save("a", [tool])
    await store.save("b", [tool])

    await store.clear("a")

    assert await store.load("a") == []
    assert await store.load("b") == [tool]
