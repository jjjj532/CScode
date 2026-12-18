"""Context occupancy of a session, in OpenCode's ``SessionContextUsage.Info`` shape.

CScode reports estimates (``prompt.source`` is ``"estimated"``). The only
measured numbers are the usage records providers return, which are stored on
``complete`` events; they feed ``cache`` and ``steps``.

The same measurement decides when automatic compaction runs, so what the
endpoint reports is exactly what the policy acts on.
"""

from __future__ import annotations

import dataclasses
import json
import math
from collections.abc import Iterable
from typing import Any, Final

from cscode.core.compaction import CompactionSettings
from cscode.core.session import SessionState, SessionV2
from cscode.core.token_estimate import estimate_tokens
from cscode.schema.messages import Message, MessageRole
from cscode.storage.event_store import Event, EventStore

TOP_ITEMS_DEFAULT: Final = 12
TOP_ITEMS_MAX: Final = 50
BUCKET_IDS: Final = ("baseline", "notices", "compaction", "chat")
LABEL_CHARS: Final = 60
_ZERO_CACHE: Final[dict[str, int]] = {"input": 0, "cacheRead": 0, "cacheWrite": 0}


def _label(text: str) -> str:
    preview = " ".join(text[:LABEL_CHARS].split())
    return preview + ("…" if len(text) > LABEL_CHARS else "")


def _json_text(definition: object) -> str:
    if dataclasses.is_dataclass(definition) and not isinstance(definition, type):
        return json.dumps(dataclasses.asdict(definition), default=str)
    dump = getattr(definition, "model_dump", None)
    if callable(dump):
        return json.dumps(dump(), default=str)
    return json.dumps(definition, default=str)


def tool_texts(registry: object) -> list[str]:
    """The tool definitions sent with every request, as the JSON text their size is measured on."""
    if registry is None:
        return []
    materialize = getattr(registry, "materialize", None)
    if not callable(materialize):
        return []
    return [_json_text(definition) for definition in materialize().definitions]


def measure_static_context(system_prompt: str, tools: list[str]) -> int:
    """Tokens every request carries regardless of the conversation."""
    return estimate_tokens(system_prompt) + sum(estimate_tokens(text) for text in tools)


def snapshot_of(state: SessionState) -> str:
    """The compaction snapshot: the only system message the projector keeps in ``messages``."""
    return next((message.content for message in state.messages if message.role == MessageRole.SYSTEM), "")


def measure_variable_context(state: SessionState) -> int:
    """Tokens of the instruction, the snapshot and the active messages."""
    return estimate_tokens(state.instruction) + measure_messages(state.messages)


def measure_messages(messages: Iterable[Message]) -> int:
    return sum(estimate_tokens(message.content) for message in messages)


def _part(label: str, source: str, text: str, include_text: bool) -> dict[str, Any]:
    part: dict[str, Any] = {"label": label, "source": source, "chars": len(text), "tokens": estimate_tokens(text)}
    if include_text:
        part["text"] = text
    return part


def _item(item_id: str, label: str, text: str, ref: dict[str, Any] | None = None) -> dict[str, Any]:
    item: dict[str, Any] = {"id": item_id, "label": label, "tokens": estimate_tokens(text), "chars": len(text)}
    if ref is not None:
        item["ref"] = ref
    return item


def _steps(epoch_events: list[Event]) -> list[dict[str, Any]]:
    """One entry per model call that reported usage, oldest first.

    ``delta`` is OpenCode's provider-delta: this call's prompt tokens minus the
    previous call's, or the prompt tokens themselves for the first call.
    """
    steps: list[dict[str, Any]] = []
    previous_prompt: int | None = None
    for event in epoch_events:
        usage = event.data.get("usage")
        if event.type != "complete" or not isinstance(usage, dict):
            continue
        produced = next(
            (earlier for earlier in reversed(epoch_events) if earlier.seq < event.seq and earlier.type == "text.ended"),
            None,
        )
        if produced is None:
            continue
        prompt_tokens = int(usage.get("prompt_tokens") or 0)
        text = str(produced.data.get("content") or "")
        steps.append(
            {
                "seq": event.seq,
                "messageID": str(produced.data.get("message_id") or ""),
                "prompt": prompt_tokens,
                "input": prompt_tokens,
                "output": int(usage.get("completion_tokens") or 0),
                "reasoning": 0,
                "cacheRead": 0,
                "cacheWrite": 0,
                "delta": prompt_tokens if previous_prompt is None else prompt_tokens - previous_prompt,
                "primary": "chat",
                "label": _label(text),
            }
        )
        previous_prompt = prompt_tokens
    return steps


async def context_usage(
    session: SessionV2,
    *,
    event_store: EventStore,
    settings: CompactionSettings,
    system_prompt: str,
    tools: list[str],
    top_items: int = TOP_ITEMS_DEFAULT,
    include_text: bool = False,
) -> dict[str, Any]:
    state = session.state
    events = await event_store.read(str(session.session_id))
    compactions = [event for event in events if event.type == "compaction"]
    baseline_seq = int(compactions[-1].data.get("baseline_seq", 0)) if compactions else 0
    epoch_events = [event for event in events if event.seq > baseline_seq]
    snapshot = snapshot_of(state)
    active_messages = [message for message in state.messages if message.role != MessageRole.SYSTEM]

    bucket_items: dict[str, list[dict[str, Any]]] = {
        "baseline": [_item("system_prompt", "System prompt", system_prompt)],
        "notices": [_item("instruction", "Session instruction", state.instruction)] if state.instruction else [],
        "compaction": [_item("snapshot", "Compaction snapshot", snapshot)] if snapshot else [],
        "chat": [
            _item(
                str(message.id or f"seq:{index}"),
                _label(message.content),
                message.content,
                {"kind": "message", "messageID": message.id} if message.id else None,
            )
            for index, message in enumerate(active_messages)
        ],
    }
    # Tool definitions are listed under the prompt's tools[] and counted in the baseline bucket.
    bucket_items["baseline"] += [
        _item(f"tool:{index}", f"Tool {index + 1}", text, {"kind": "tools", "index": index})
        for index, text in enumerate(tools)
    ]
    buckets = [
        {
            "id": bucket_id,
            "tokens": sum(item["tokens"] for item in items),
            "count": len(items),
            "items": items[:top_items],
        }
        for bucket_id, items in ((bucket_id, bucket_items[bucket_id]) for bucket_id in BUCKET_IDS)
    ]
    estimated_total = sum(bucket["tokens"] for bucket in buckets)

    steps = _steps(epoch_events)
    cache: dict[str, int] = dict(_ZERO_CACHE)
    for step in steps:
        cache["input"] += step["prompt"]
    window: dict[str, Any] = {
        "measured": estimated_total,
        "limit": settings.context_window,
        "lastOutput": estimate_tokens(state.messages[-1].content)
        if state.messages and state.messages[-1].role == MessageRole.ASSISTANT
        else 0,
        "lastReasoning": 0,
        "model": f"{state.provider}/{state.model}",
    }
    ceiling = settings.ceiling
    if math.isfinite(ceiling):
        window["compactionTrigger"] = int(ceiling)
        window["reserve"] = settings.context_window - int(ceiling)

    return {
        "sessionID": str(session.session_id),
        "throughSeq": state.seq,
        "compacted": bool(compactions),
        "compactionCount": len(compactions),
        "estimatedTotal": estimated_total,
        "window": window,
        "cache": {
            "last": {"input": steps[-1]["prompt"], "cacheRead": 0, "cacheWrite": 0} if steps else dict(_ZERO_CACHE),
            "session": cache,
            "misses": 0,
        },
        "media": {"count": 0, "bytes": 0},
        "prompt": {
            "source": "estimated",
            "system": [_part("System prompt", "cscode", system_prompt, include_text)]
            + ([_part("Session instruction", "session", state.instruction, include_text)] if state.instruction else []),
            "tools": [_part(f"Tool {index + 1}", "tool", text, include_text) for index, text in enumerate(tools)],
        },
        "buckets": buckets,
        "steps": steps,
    }
