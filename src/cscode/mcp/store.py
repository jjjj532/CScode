"""Saved tool lists for MCP servers.

OpenCode keeps the last tool list a server reported, so a server that is down
still has its tools listed and a new process does not wait for the server to
connect before the model can see them.
"""

from __future__ import annotations

import json
import time
from typing import Any

from cscode.storage.db import Database


class McpToolStore:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def save(self, server: str, tools: list[dict[str, Any]]) -> None:
        """Replace the saved list of ``server`` with ``tools``."""
        now = time.time()
        await self._db.conn.execute("DELETE FROM mcp_tools WHERE server = ?", (server,))
        for tool in tools:
            await self._db.conn.execute(
                "INSERT OR REPLACE INTO mcp_tools (server, name, definition_json, updated_at) VALUES (?, ?, ?, ?)",
                (server, str(tool.get("name", "")), json.dumps(tool), now),
            )
        await self._db.conn.commit()

    async def load(self, server: str) -> list[dict[str, Any]]:
        cursor = await self._db.conn.execute(
            "SELECT definition_json FROM mcp_tools WHERE server = ? ORDER BY name", (server,)
        )
        rows = await cursor.fetchall()
        return [json.loads(row["definition_json"]) for row in rows]

    async def clear(self, server: str) -> None:
        await self._db.conn.execute("DELETE FROM mcp_tools WHERE server = ?", (server,))
        await self._db.conn.commit()
