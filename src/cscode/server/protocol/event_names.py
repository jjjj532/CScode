"""SSE event-name mapping: CScode legacy ``type`` <-> OpenCode ``session.<verb>``.

OpenCode V2 names every session bus event ``session.<verb>`` (see
``packages/schema/src/session-event.ts``). CScode's stream uses un-prefixed
names that the web UI's ``applyEvent`` and the UAT scripts depend on, so the
two vocabularies coexist on ``/api/chat/stream``: ``type`` stays legacy and
``event`` carries the OpenCode name.

Only names with a real OpenCode equivalent get an ``event`` field. Types that
are internal to CScode's stream (``unknown``, ``file_created``,
``session:title``) are left unstamped rather than mapped onto a fabricated
``session.*`` name that no OpenCode client knows.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final

EVENT_NAMES: Final[dict[str, str]] = {
    "step.started": "session.step.started",
    "step.ended": "session.step.ended",
    "text.delta": "session.text.delta",
    "text.ended": "session.text.ended",
    "tool.called": "session.tool.called",
    "tool.call_delta": "session.tool.input.delta",
    "tool.success": "session.tool.success",
    "tool.failed": "session.tool.failed",
    "prompt.admitted": "session.inbox.enqueued",
    "complete": "session.idle",
    "error": "session.execution.failed",
    "status": "session.status",
    # app.py emits this only when the stream just created the session.
    "session": "session.created",
}

_SESSION_PREFIX: Final = "session."
_REASONING: Final = "reasoning"


def to_opencode(legacy_type: str, data: Mapping[str, object] | None = None) -> str | None:
    """Return the OpenCode event name for a legacy ``type``, or ``None`` if it has none.

    ``reasoning`` is one legacy event with three shapes; ``data`` disambiguates
    it into ``started`` / ``ended`` / ``delta``.
    """
    if legacy_type.startswith(_SESSION_PREFIX):
        return legacy_type
    if legacy_type == _REASONING:
        status = data.get("status") if data is not None else None
        if status == "started":
            return "session.reasoning.started"
        if status == "ended":
            return "session.reasoning.ended"
        return "session.reasoning.delta"
    return EVENT_NAMES.get(legacy_type)


def stamp(sse_event: dict[str, object]) -> dict[str, object]:
    """Return a copy of ``sse_event`` carrying the OpenCode name in ``event``.

    ``type`` is left untouched so legacy consumers keep working; events without
    an OpenCode equivalent come back unchanged (no ``event`` key).
    """
    type_ = sse_event.get("type")
    if not isinstance(type_, str):
        return dict(sse_event)
    data = sse_event.get("data")
    data_map: Mapping[str, object] | None = data if isinstance(data, dict) else None
    name = to_opencode(type_, data_map)
    if name is None:
        return dict(sse_event)
    return {**sse_event, "event": name}
