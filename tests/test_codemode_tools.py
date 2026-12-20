"""The `tools` facade (design §3.3, §3.9): a script calling the run's tools through settle."""

import asyncio
from typing import Any

import pytest
from pydantic import BaseModel

from cscode.core.codemode.diagnostic import DiagnosticKind as Kind
from cscode.core.codemode.interpreter import Interpreter
from cscode.core.codemode.limits import Budget, Limits
from cscode.core.codemode.tools import ToolError, bindings, tool_value
from cscode.core.permission_v2 import Rule, RuleEffect, Ruleset
from cscode.core.tool_registry import ToolRegistryV2
from cscode.schema.tool_result import ToolResultValue
from cscode.tools2.base import Tool, ToolResult

# ─── Tools for the tests ───────────────────────────────────────────


class AddInput(BaseModel):
    a: int
    b: int = 1


class AddOutput(BaseModel):
    total: int


class AddTool(Tool[AddInput, AddOutput]):
    name = "add"
    description = "Add two numbers"
    input_schema = AddInput
    output_schema = AddOutput

    async def execute(self, input: AddInput) -> ToolResult[AddOutput]:
        return ToolResult(success=True, data=AddOutput(total=input.a + input.b))


class FailTool(Tool[AddInput, AddOutput]):
    name = "fail"
    description = "Always fails"
    input_schema = AddInput
    output_schema = AddOutput

    async def execute(self, input: AddInput) -> ToolResult[AddOutput]:
        return ToolResult(success=False, error="boom")


class FreeInput(BaseModel):
    data: dict[str, Any]


class FreeOutput(BaseModel):
    data: dict[str, Any]


class FreeTool(Tool[FreeInput, FreeOutput]):
    name = "free"
    description = "Accepts any dict"
    input_schema = FreeInput
    output_schema = FreeOutput

    async def execute(self, input: FreeInput) -> ToolResult[FreeOutput]:
        return ToolResult(success=True, data=FreeOutput(data=input.data))


class TextOutput(BaseModel):
    text: str

    def __str__(self) -> str:
        return self.text


class TextTool(Tool[FreeInput, TextOutput]):
    """An output that says its text form is the result, the way MCP tools do."""

    name = "text"
    description = "Returns text"
    input_schema = FreeInput
    output_schema = TextOutput

    async def execute(self, input: FreeInput) -> ToolResult[TextOutput]:
        return ToolResult(success=True, data=TextOutput(text="plain words"))


class GateTool(Tool[FreeInput, FreeOutput]):
    name = "gate"
    description = "Waits until the gate is opened"
    input_schema = FreeInput
    output_schema = FreeOutput

    def __init__(self, gate: asyncio.Event) -> None:
        # Per test: an Event belongs to the event loop that first waits on it.
        self._gate = gate

    async def execute(self, input: FreeInput) -> ToolResult[FreeOutput]:
        await self._gate.wait()
        return ToolResult(success=True, data=FreeOutput(data={"through": True}))


class OpenTool(Tool[FreeInput, FreeOutput]):
    name = "open"
    description = "Opens the gate"
    input_schema = FreeInput
    output_schema = FreeOutput

    def __init__(self, gate: asyncio.Event) -> None:
        self._gate = gate

    async def execute(self, input: FreeInput) -> ToolResult[FreeOutput]:
        self._gate.set()
        return ToolResult(success=True, data=FreeOutput(data={"opened": True}))


def registry(gate: asyncio.Event) -> ToolRegistryV2:
    reg = ToolRegistryV2()

    class SearchTool(FreeTool):
        """Spelled like a tool the policy hides."""

        name = "glob"

    class AskTool(FreeTool):
        """Spelled like a tool that stays a native call."""

        name = "question"

    for tool in (
        AddTool(),
        FailTool(),
        FreeTool(),
        TextTool(),
        GateTool(gate),
        OpenTool(gate),
        SearchTool(),
        AskTool(),
    ):
        reg.register_tool(tool)
    return reg


async def run(
    source: str,
    permissions: list[Ruleset] | None = None,
    *,
    gate: asyncio.Event | None = None,
    **limits: int,
) -> object:
    """One script, the way the `execute` tool will run it: one Interpreter, one result."""
    reg = registry(gate if gate is not None else asyncio.Event())
    materialized = reg.materialize(permissions)
    budget = Budget(Limits(**limits))
    interpreter = Interpreter(
        budget,
        bindings=bindings(
            materialized.settle,
            budget,
            known=reg.list_tools(),
            available=[
                d.name for d in materialized.definitions if d.name not in ("glob", "question")
            ],
            hidden=("glob",),
            direct=("question",),
        ),
    )
    return await interpreter.run(source)


# ─── What a tool returns to the script ─────────────────────────────


async def test_a_structured_output_is_a_dict() -> None:
    result = await run("tools.add(a=2, b=3)")

    assert result.value == {"total": 5}
    assert result.tool_calls == ("add",)


async def test_arguments_are_keyword_arguments() -> None:
    result = await run("tools.add(2)")

    assert not result.ok and result.error.kind == Kind.TOOL_FAILURE
    assert "keyword" in result.error.message


async def test_an_output_that_defines_str_is_its_text() -> None:
    assert (await run("tools.text(data={})")).value == "plain words"


@pytest.mark.parametrize(
    ("result", "expected"),
    [
        (ToolResult(success=True, data=AddOutput(total=4)), {"total": 4}),
        (ToolResult(success=True, data=None), None),
        (ToolResult(success=True, data=TextOutput(text="t")), "t"),
        (ToolResult(success=True, value=ToolResultValue.from_json({"a": [1]})), {"a": [1]}),
        (ToolResult(success=True, value=ToolResultValue.from_text("hi")), "hi"),
        (ToolResult(success=True, data=[1, 2]), [1, 2]),
    ],
)
def test_tool_value(result: ToolResult[Any], expected: object) -> None:
    assert tool_value(result) == expected


def test_an_output_that_is_not_plain_data_is_refused() -> None:
    with pytest.raises(ToolError) as excinfo:
        tool_value(ToolResult(success=True, value=ToolResultValue.from_json({1: 2})))

    assert excinfo.value.diagnostic.kind == Kind.INVALID_TOOL_OUTPUT


# ─── Failures ──────────────────────────────────────────────────────


async def test_a_failed_tool_raises_tool_error_uncaught_it_fails_the_run() -> None:
    result = await run("tools.fail(a=1)")

    assert not result.ok
    assert result.error.kind == Kind.TOOL_FAILURE
    assert result.error.message == "boom"
    assert result.error.location.line == 1


async def test_a_failed_tool_can_be_caught_as_tool_error() -> None:
    assert (
        await run("try:\n    tools.fail(a=1)\nexcept ToolError as e:\n    str(e)")
    ).value == "boom"


async def test_an_unknown_tool_is_a_tool_error_that_lists_what_exists() -> None:
    result = await run("tools.nope(a=1)")

    assert result.error.kind == Kind.UNKNOWN_TOOL
    assert "nope" in result.error.message
    assert "add" in result.error.suggestions[0], "the suggestion names the tools a script can call"
    assert (await run("try:\n    tools.nope()\nexcept ToolError:\n    'caught'")).value == "caught"


async def test_invalid_arguments_read_exactly_as_a_native_call() -> None:
    native = await registry(asyncio.Event()).materialize().settle("add", {"a": "x"})
    through_code_mode = await run("try:\n    tools.add(a='x')\nexcept ToolError as e:\n    str(e)")

    assert native.error is not None
    assert through_code_mode.value == native.error


async def test_a_denied_tool_stays_denied() -> None:
    # A denied tool is not offered to the model, but a script that names it still gets
    # settle's own answer rather than "unknown tool".
    denied = Ruleset(
        name="no-math",
        rules=[Rule(effect=RuleEffect.ALLOW), Rule(action="add", effect=RuleEffect.DENY)],
    )
    native = await registry(asyncio.Event()).materialize([denied]).settle("add", {"a": 1})

    result = await run("tools.add(a=1)", permissions=[denied])

    assert native.success is False
    assert result.error.kind == Kind.TOOL_FAILURE
    assert result.error.message == native.error


async def test_a_hidden_tool_is_not_callable_from_a_script() -> None:
    # Hidden means neither offered nor callable, even though it is registered and permitted.
    result = await run("tools.glob(data={})")

    assert not result.ok
    assert result.error.kind == Kind.UNKNOWN_TOOL
    assert "`glob` is not available in Code Mode" in result.error.message
    assert "bash" in "".join(result.error.suggestions)


async def test_a_native_call_is_refused_inside_a_script() -> None:
    result = await run("tools.question(data={})")

    assert not result.ok
    assert result.error.kind == Kind.UNKNOWN_TOOL
    assert "`question` is called directly as a tool" in result.error.message


async def test_an_argument_that_is_not_plain_data_never_reaches_the_tool() -> None:
    result = await run("tools.free(data={1: 2})")

    assert not result.ok
    assert result.error.kind == Kind.INVALID_TOOL_INPUT
    assert "str(key)" in "".join(result.error.suggestions)


# ─── Budget ────────────────────────────────────────────────────────


async def test_tool_calls_are_recorded_in_order_and_stop_at_the_limit() -> None:
    result = await run(
        "tools.add(a=1)\ntry:\n    tools.add(a=2)\nexcept Exception:\n    pass", max_tool_calls=1
    )

    assert not result.ok
    assert result.error.kind == Kind.TOOL_CALL_LIMIT_EXCEEDED
    assert result.tool_calls == ("add",)


# ─── all_settled ───────────────────────────────────────────────────


async def test_all_settled_runs_thunks_at_the_same_time() -> None:
    gate = asyncio.Event()
    result = await run(
        "all_settled([lambda: tools.gate(data={}), lambda: tools.open(data={})])", gate=gate
    )

    assert result.ok, result
    assert [outcome["status"] for outcome in result.value] == ["fulfilled", "fulfilled"]
    assert result.tool_calls == ("gate", "open")


async def test_all_settled_keeps_order_and_reports_each_outcome() -> None:
    result = await run("all_settled([lambda: tools.fail(a=1), lambda: tools.add(a=1), 7])")

    assert result.value == [
        {"status": "rejected", "reason": "boom"},
        {"status": "fulfilled", "value": {"total": 2}},
        {"status": "rejected", "reason": "TypeError: 'int' object is not callable"},
    ]


async def test_all_settled_of_nothing_is_empty() -> None:
    assert (await run("all_settled([])")).value == []


async def test_a_budget_error_in_one_thunk_stops_its_siblings_and_leaves_no_task_behind() -> None:
    gate = asyncio.Event()
    before = len(asyncio.all_tasks())
    runaway = "lambda: [i for i in range(10 ** 7)]"  # at the range cap, far past the step budget

    result = await run(
        f"all_settled([lambda: tools.gate(data={{}}), {runaway}])", gate=gate, max_steps=5000
    )

    assert not result.ok
    assert result.error.kind == Kind.STEP_LIMIT_EXCEEDED
    assert result.tool_calls == ("gate",), "the gate call had been admitted when the run stopped"
    assert len(asyncio.all_tasks()) == before


async def test_the_time_limit_also_stops_thunks_that_are_still_waiting() -> None:
    gate = asyncio.Event()
    before = len(asyncio.all_tasks())

    result = await run("all_settled([lambda: tools.gate(data={})])", gate=gate, timeout_ms=40)

    assert result.error.kind == Kind.TIMEOUT_EXCEEDED
    assert len(asyncio.all_tasks()) == before
