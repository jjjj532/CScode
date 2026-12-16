"""Aggregate session activity for OpenCode's experimental ``session.stats``.

Shape mirrors ``SessionStats.Info`` (``packages/schema/src/session-stats.ts``)
and the counting rules mirror ``core/src/session/stats.ts``:
``sessions`` counts the sessions with activity in the range (not creation
events), ``streak`` is the longest run of active days, and tool ``unfinished``
is the set of calls that never settled. Everything is derived from the
``events`` table, so the numbers match a direct SQL query.

CScode does not record per-step model attribution or pricing yet: ``cost`` is
always 0 and a session's activity is attributed to the model it currently uses
(both registered as deviations in the C-1 design).
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from datetime import datetime
from datetime import timezone as _timezone
from typing import Any
from zoneinfo import ZoneInfo

from cscode.storage.db import Database

_MODEL_EVENT_TYPES = ("session.created", "session.updated")
_TOOL_EVENT_TYPES = ("tool.called", "tool.success", "tool.failed")


def _empty_tokens() -> dict[str, Any]:
    return {"input": 0, "output": 0, "reasoning": 0, "cache": {"read": 0, "write": 0}}


def _add_usage(total: dict[str, Any], usage: object) -> None:
    if not isinstance(usage, dict):
        return
    total["input"] += int(usage.get("prompt_tokens") or 0)
    total["output"] += int(usage.get("completion_tokens") or 0)


def _merge_tokens(total: dict[str, Any], other: dict[str, Any]) -> None:
    total["input"] += other.get("input", 0)
    total["output"] += other.get("output", 0)


def _streak(days: list[str]) -> int:
    """Longest run of consecutive active days inside the range (OpenCode longestStreak)."""
    active = set(days)
    best = 0
    for day in days:
        if datetime.fromordinal(datetime.fromisoformat(day).toordinal() - 1).date().isoformat() in active:
            continue
        length = 1
        cursor = datetime.fromisoformat(day).date()
        while True:
            cursor = datetime.fromordinal(cursor.toordinal() + 1).date()
            if cursor.isoformat() not in active:
                break
            length += 1
        best = max(best, length)
    return best


async def _rows(db: Database, sql: str, params: tuple[object, ...]) -> list[Any]:
    cursor = await db.conn.execute(sql, params)
    return list(await cursor.fetchall())


async def compute_session_stats(
    db: Database,
    from_ms: float | None = None,
    to_ms: float | None = None,
    timezone: str = "UTC",
    tools_mode: str = "summary",
) -> dict[str, Any]:
    now_ms = datetime.now(_timezone.utc).timestamp() * 1000
    range_to = to_ms if to_ms is not None else now_ms
    earliest = (await _rows(db, "SELECT MIN(created_at) FROM events", ()))[0][0]
    range_from = from_ms if from_ms is not None else (float(earliest) * 1000 if earliest is not None else now_ms)
    if range_from > range_to:
        raise ValueError("from must not be after to")

    where = "created_at >= ? AND created_at < ?"
    params: tuple[object, ...] = (range_from / 1000, range_to / 1000)

    counts = {
        str(row["type"]): int(row[1])
        for row in await _rows(db, f"SELECT type, COUNT(*) FROM events WHERE {where} GROUP BY type", params)
    }
    active_sessions = {
        str(row["aggregate_id"])
        for row in await _rows(db, f"SELECT DISTINCT aggregate_id FROM events WHERE {where}", params)
    }

    tokens = _empty_tokens()
    tokens_by_session: dict[str, dict[str, Any]] = defaultdict(_empty_tokens)
    steps_by_session: Counter[str] = Counter()
    for row in await _rows(
        db,
        f"SELECT aggregate_id, type, data FROM events WHERE type IN ('step.started', 'complete') AND {where}",
        params,
    ):
        aggregate = str(row["aggregate_id"])
        if row["type"] == "step.started":
            steps_by_session[aggregate] += 1
            continue
        usage = json.loads(row["data"]).get("usage")
        _add_usage(tokens, usage)
        _add_usage(tokens_by_session[aggregate], usage)

    # tool.called is emitted twice per call (args started + args ended), so calls
    # are counted by (session, tool_call_id); a call is unfinished when it never settled.
    started: dict[str, set[tuple[str, str]]] = defaultdict(set)
    settled: set[tuple[str, str]] = set()
    failed: Counter[str] = Counter()
    for row in await _rows(
        db,
        f"SELECT aggregate_id, type, data FROM events WHERE type IN (?, ?, ?) AND {where}",
        (*_TOOL_EVENT_TYPES, *params),
    ):
        data = json.loads(row["data"])
        # Keyed by session too: a tool_call_id only has to be unique within one session.
        call = (str(row["aggregate_id"]), str(data.get("tool_call_id") or ""))
        name = str(data.get("name") or "")
        if row["type"] == "tool.called":
            started[name].add(call)
        else:
            settled.add(call)
            if row["type"] == "tool.failed":
                failed[name] += 1

    def _entry(name: str) -> dict[str, int]:
        calls = len(started[name])
        return {
            "calls": calls,
            "succeeded": calls - failed[name] - len(started[name] - settled),
            "failed": failed[name],
            "unfinished": len(started[name] - settled),
        }

    per_tool = {name: _entry(name) for name in started}
    totals = {
        "calls": sum(entry["calls"] for entry in per_tool.values()),
        "succeeded": sum(entry["succeeded"] for entry in per_tool.values()),
        "failed": sum(entry["failed"] for entry in per_tool.values()),
        "unfinished": sum(entry["unfinished"] for entry in per_tool.values()),
    }
    if tools_mode == "none":
        tools: dict[str, Any] = {"mode": "none"}
    elif tools_mode == "detail":
        tools = {
            "mode": "detail",
            "totals": totals,
            "usage": [{"name": name, **entry} for name, entry in sorted(per_tool.items())],
        }
    else:
        tools = {"mode": "summary", "totals": totals}

    tz = ZoneInfo(timezone)
    per_day: Counter[str] = Counter()
    for row in await _rows(db, f"SELECT created_at FROM events WHERE type = 'step.started' AND {where}", params):
        per_day[datetime.fromtimestamp(float(row[0]), tz).date().isoformat()] += 1
    days = sorted(per_day)

    # Current provider/model per session, read from the created/updated events in
    # seq order instead of replaying each session's whole history.
    current: dict[str, list[str]] = {}
    placeholders = ", ".join("?" for _ in _MODEL_EVENT_TYPES)
    for row in await _rows(
        db,
        f"SELECT aggregate_id, data FROM events WHERE type IN ({placeholders}) ORDER BY aggregate_id, seq",
        _MODEL_EVENT_TYPES,
    ):
        data = json.loads(row["data"])
        pair = current.setdefault(str(row["aggregate_id"]), ["", ""])
        if "provider" in data:
            pair[0] = str(data.get("provider") or "")
        if "model" in data:
            pair[1] = str(data.get("model") or "")

    models: dict[str, dict[str, Any]] = {}
    for aggregate in active_sessions:
        ref = "/".join(current.get(aggregate, ["", ""]))
        entry: dict[str, Any] = models.setdefault(
            ref, {"model": ref, "steps": 0, "tokens": _empty_tokens(), "cost": 0}
        )
        entry["steps"] += steps_by_session[aggregate]
        _merge_tokens(entry["tokens"], tokens_by_session[aggregate])

    return {
        "range": {"from": range_from, "to": range_to},
        "sessions": len(active_sessions),
        "subagents": 0,
        "prompts": counts.get("prompt.admitted", 0),
        "steps": counts.get("step.started", 0),
        "tokens": tokens,
        "cost": 0,
        "tools": tools,
        "activeDays": len(days),
        "streak": _streak(days),
        "activity": [{"date": day, "steps": per_day[day]} for day in days],
        "models": list(models.values()),
    }
