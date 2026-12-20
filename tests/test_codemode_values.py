"""Code Mode plain-data rules (design §3.3, §3.8): what may cross a script boundary."""

import pytest

from cscode.core.codemode.diagnostic import DiagnosticKind
from cscode.core.codemode.values import (
    MAX_DEPTH,
    Facade,
    NotPlainData,
    UnknownMember,
    format_json,
    to_plain,
)

KIND = DiagnosticKind.INVALID_DATA_VALUE


def cross(value: object, where: str = "the result") -> object:
    return to_plain(value, kind=KIND, where=where)


# ─── Values that cross ─────────────────────────────────────────────


@pytest.mark.parametrize("value", [None, True, False, 0, 7, -3, 1.5, "", "s"])
def test_scalars_cross_unchanged(value: object) -> None:
    assert cross(value) == value


def test_tuples_cross_as_lists_inside_rebuilt_containers() -> None:
    assert cross({"a": [1, (2, 3)], "b": ("x",)}) == {"a": [1, [2, 3]], "b": ["x"]}


def test_containers_are_rebuilt_so_the_receiver_cannot_reach_script_state() -> None:
    source = [1, {"n": 2}]

    crossed = cross(source)
    assert isinstance(crossed, list)
    crossed.append(3)
    assert isinstance(crossed[1], dict)
    crossed[1]["n"] = 9

    assert source == [1, {"n": 2}]


def nest(levels: int) -> object:
    nested: object = 0
    for _ in range(levels):
        nested = [nested]
    return nested


def test_a_value_at_the_depth_limit_crosses() -> None:
    assert cross(nest(MAX_DEPTH)) == nest(MAX_DEPTH)


# ─── Values that do not ─────────────────────────────────────────────


@pytest.mark.parametrize(
    ("value", "described_as"),
    [
        ({1, 2}, "set"),
        (frozenset({1}), "frozenset"),
        (b"ab", "bytes"),
        (1j, "complex"),
        (range(3), "range"),
        (zip([], []), "zip"),
        (enumerate([]), "enumerate"),
        ({}.keys(), "dict_keys"),
        (lambda x: x, "function"),
        (float("nan"), "nan"),
        (float("inf"), "infinity"),
        (float("-inf"), "infinity"),
        (print, "function"),
    ],
)
def test_other_values_are_refused_with_the_caller_s_kind_and_location(
    value: object, described_as: str
) -> None:
    with pytest.raises(NotPlainData) as excinfo:
        cross(value, where="tool 'read' output")

    diagnostic = excinfo.value.diagnostic
    assert diagnostic.kind == KIND
    assert "tool 'read' output" in diagnostic.message
    assert described_as in diagnostic.message
    assert diagnostic.suggestions


def test_dict_keys_must_be_strings() -> None:
    with pytest.raises(NotPlainData) as excinfo:
        cross({1: "a"})

    assert "str(key)" in "".join(excinfo.value.diagnostic.suggestions)


def test_a_value_nested_past_the_depth_limit_is_refused() -> None:
    with pytest.raises(NotPlainData) as excinfo:
        cross(nest(MAX_DEPTH + 1))

    assert str(MAX_DEPTH) in excinfo.value.diagnostic.message


def test_a_cycle_is_refused_by_the_depth_limit_not_by_hanging() -> None:
    cycle: list[object] = []
    cycle.append(cycle)

    with pytest.raises(NotPlainData):
        cross(cycle)


def test_a_refusal_inside_a_container_still_names_the_caller_s_location() -> None:
    with pytest.raises(NotPlainData) as excinfo:
        cross({"ok": 1, "bad": {1, 2}})

    assert "the result" in excinfo.value.diagnostic.message


# ─── Text for the model ─────────────────────────────────────────────


def test_a_string_result_is_handed_over_as_itself() -> None:
    assert format_json("line 1\nline 2\n") == "line 1\nline 2\n"


def test_other_results_become_compact_json() -> None:
    assert format_json({"a": [1, None, True], "b": "é"}) == '{"a":[1,null,true],"b":"é"}'


# ─── Named access without getattr ───────────────────────────────────


def test_a_facade_hands_out_only_its_members() -> None:
    facade = Facade("json", {"dumps": format_json})

    assert facade.member("dumps") is format_json
    with pytest.raises(UnknownMember) as excinfo:
        facade.member("nope")

    assert excinfo.value.message == "json has no member 'nope'"


def test_a_member_that_is_not_an_identifier_is_reached_with_brackets() -> None:
    # MCP tool names keep their hyphens: tools["server_tool-name"](...) is the only Python for them.
    facade = Facade("tools", {"a-b": format_json})

    assert facade["a-b"] is format_json
    with pytest.raises(UnknownMember):
        facade["nope"]
