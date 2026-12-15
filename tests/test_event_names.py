"""C-0: SSE 事件名映射 legacy ↔ OpenCode（session.<verb>）。"""

from __future__ import annotations

import pytest

from cscode.server.protocol.event_names import EVENT_NAMES, stamp, to_opencode


@pytest.mark.parametrize(
    ("legacy", "expected"),
    [
        ("step.started", "session.step.started"),
        ("step.ended", "session.step.ended"),
        ("text.delta", "session.text.delta"),
        ("text.ended", "session.text.ended"),
        ("tool.called", "session.tool.called"),
        ("tool.call_delta", "session.tool.input.delta"),
        ("tool.success", "session.tool.success"),
        ("tool.failed", "session.tool.failed"),
        ("prompt.admitted", "session.inbox.enqueued"),
        ("complete", "session.idle"),
        ("error", "session.execution.failed"),
        ("status", "session.status"),
        ("session", "session.created"),
    ],
)
def test_to_opencode_known_names(legacy: str, expected: str) -> None:
    assert to_opencode(legacy) == expected
    assert EVENT_NAMES[legacy] == expected


def test_reasoning_splits_by_data_status() -> None:
    assert to_opencode("reasoning", {"status": "started"}) == "session.reasoning.started"
    assert to_opencode("reasoning", {"status": "ended"}) == "session.reasoning.ended"
    assert to_opencode("reasoning", {"delta": "x"}) == "session.reasoning.delta"
    assert to_opencode("reasoning") == "session.reasoning.delta"


def test_types_without_opencode_equivalent_map_to_none() -> None:
    """No fabricated names: the old fallback emitted "session.session" and
    "session.unknown", which do not exist in the OpenCode event vocabulary."""
    assert to_opencode("unknown") is None
    assert to_opencode("file_created") is None
    assert to_opencode("session:title") is None
    assert to_opencode("whatever.thing") is None


def test_already_prefixed_name_is_unchanged() -> None:
    assert to_opencode("session.text.delta") == "session.text.delta"


def test_stamp_adds_event_field_without_mutating_or_changing_type() -> None:
    original: dict[str, object] = {"type": "text.delta", "data": {"content": "hi"}, "session_id": "s1"}
    stamped = stamp(original)
    assert stamped is not original
    assert original == {"type": "text.delta", "data": {"content": "hi"}, "session_id": "s1"}
    assert stamped["type"] == "text.delta"
    assert stamped["event"] == "session.text.delta"
    assert stamped["data"] == {"content": "hi"}
    assert stamped["session_id"] == "s1"


def test_stamp_leaves_unmapped_types_without_event_field() -> None:
    for legacy in ("unknown", "file_created", "session:title"):
        stamped = stamp({"type": legacy, "data": {"x": 1}, "session_id": "s1"})
        assert "event" not in stamped, legacy
        assert stamped["type"] == legacy


def test_stamp_marks_new_session_as_session_created() -> None:
    # app.py emits type "session" only when the session was just created.
    assert stamp({"type": "session", "session_id": "s9"})["event"] == "session.created"


def test_stamp_uses_data_for_reasoning_variants() -> None:
    assert stamp({"type": "reasoning", "data": {"status": "started"}})["event"] == "session.reasoning.started"
    assert stamp({"type": "reasoning", "data": {"delta": "..."}})["event"] == "session.reasoning.delta"
