"""The `execute` tool (design §3.4, §3.5): one script, one result, for the model."""

from typing import Any

from pydantic import BaseModel

from cscode.core.codemode.limits import Limits
from cscode.core.tool_registry import ToolRegistryV2
from cscode.tools2.base import Tool, ToolResult
from cscode.tools2.codemode.execute import ExecuteInput, ExecuteTool
from cscode.tools2.registry import ToolRegistry


class EchoInput(BaseModel):
    text: str


class EchoOutput(BaseModel):
    text: str


class EchoTool(Tool[EchoInput, EchoOutput]):
    name = "echo"
    description = "Echoes its text"
    input_schema = EchoInput
    output_schema = EchoOutput
    calls = 0

    async def execute(self, input: EchoInput) -> ToolResult[EchoOutput]:
        type(self).calls += 1
        return ToolResult(success=True, data=EchoOutput(text=input.text.upper()))


class BoomTool(Tool[EchoInput, EchoOutput]):
    name = "boom"
    description = "Always fails"
    input_schema = EchoInput
    output_schema = EchoOutput

    async def execute(self, input: EchoInput) -> ToolResult[EchoOutput]:
        return ToolResult(success=False, error="it went boom")


def make(**limits: int) -> tuple[ExecuteTool, list[Any]]:
    reg = ToolRegistryV2()
    for tool in (EchoTool(), BoomTool()):
        reg.register_tool(tool)
    materialized = reg.materialize()
    tool = ExecuteTool(
        settle=materialized.settle,
        known=reg.list_tools(),
        available=[definition.name for definition in materialized.definitions],
        limits=Limits(**limits),
        session_id="s-1",
    )
    return tool, materialized.definitions


async def execute(code: str, **limits: int) -> ToolResult[Any]:
    """The way the wiring runs it: through a registry's settle, which validates the input."""
    tool, _ = make(**limits)
    registry = ToolRegistry()
    registry.register(tool)
    _, settle = registry.materialize()
    return await settle("execute", {"code": code})


# ─── Definition ────────────────────────────────────────────────────


def test_the_definition_names_the_tool_and_takes_plain_code() -> None:
    tool, _ = make()
    definition = tool.to_definition()

    assert definition.name == "execute"
    assert definition.input_schema["required"] == ["code"]
    assert "plain Python" in definition.description and "tools" in definition.description


# ─── Success ───────────────────────────────────────────────────────


async def test_one_script_two_tools_one_result() -> None:
    EchoTool.calls = 0

    result = await execute(
        "outcomes = all_settled([lambda: tools.echo(text='a'), lambda: tools.boom(text='b')])\n"
        "[(o['status'], o.get('value', o.get('reason'))) for o in outcomes]"
    )

    assert result.success
    assert EchoTool.calls == 1, "boom does not count; the two settles are in tool_calls"
    assert str(result.data) == '[["fulfilled",{"text":"A"}],["rejected","it went boom"]]'
    assert result.data.tool_calls == ["echo", "boom"]
    assert result.metadata["tool_calls"] == "echo,boom"


async def test_a_string_result_is_handed_over_as_itself() -> None:
    result = await execute("tools.echo(text='hi')['text']")

    assert str(result.data) == "HI"


async def test_a_program_that_only_logs_has_no_null_line() -> None:
    result = await execute("print('x')\nprint('y')")

    assert str(result.data) == "Logs:\nx\ny\n"


async def test_a_program_with_nothing_to_show_gives_null() -> None:
    # The JSON of "no value" is null, as in the reference.
    result = await execute("pass")

    assert result.success
    assert str(result.data) == "null"


async def test_a_none_result_next_to_logs_is_left_out() -> None:
    result = await execute("print('before')\nNone")

    assert str(result.data) == "Logs:\nbefore\n"


async def test_the_script_sees_the_session_id() -> None:
    result = await execute("session_id")

    assert str(result.data) == "s-1"


async def test_each_call_is_a_fresh_program() -> None:
    assert (await execute("x = 1")).success

    second = await execute("x")

    assert not second.success
    assert "NameError" in (second.error or "")


async def test_truncated_output_is_reported_as_a_warning() -> None:
    result = await execute("print('x' * 500)", max_output_bytes=60)

    assert result.success
    assert "Warnings:\n- [Truncated]" in str(result.data)
    assert result.metadata["truncated"] == "true"


# ─── Failure ───────────────────────────────────────────────────────


async def test_a_failing_script_is_an_error_result_with_its_line() -> None:
    result = await execute("a = 1\nb = a / 0")

    assert not result.success
    assert (result.error or "").startswith("line 2: ZeroDivisionError: division by zero")
    assert result.data is None


async def test_a_failure_names_the_tool_calls_that_already_ran() -> None:
    result = await execute("tools.echo(text='a')\n1 / 0")

    assert not result.success
    assert "Tool calls that ran: echo" in (result.error or "")
    assert result.metadata["tool_calls"] == "echo"


async def test_an_uncaught_tool_failure_is_the_error() -> None:
    result = await execute("tools.boom(text='x')")

    assert not result.success
    assert (result.error or "").startswith("line 1: it went boom")


async def test_a_refused_construct_comes_with_its_suggestion() -> None:
    result = await execute("import os")

    assert not result.success
    error = result.error or ""
    assert error.startswith("line 1: import statement is not available in Code Mode")
    assert "call tools through `tools`" in error


async def test_a_budget_error_is_an_error_result_not_an_exception() -> None:
    result = await execute("while True:\n    pass", max_steps=50)

    assert not result.success
    assert "step limit of 50" in (result.error or "")


async def test_the_logs_so_far_survive_a_failure() -> None:
    result = await execute("print('got here')\nraise ValueError('nope')")

    assert not result.success
    assert (result.error or "").endswith("Logs:\ngot here\n")


# ─── Through a registry's settle, like any other tool ──────────────


async def test_invalid_input_reads_like_any_other_tool_s() -> None:
    tool, _ = make()
    registry = ToolRegistry()
    registry.register(tool)
    _, settle = registry.materialize()

    invalid = await settle("execute", {"wrong": 1})

    assert not invalid.success
    assert (invalid.error or "").startswith("Invalid arguments for execute")


async def test_a_backend_that_raises_still_gives_an_error_result() -> None:
    async def broken(name: str, args: dict[str, object]) -> ToolResult[Any]:
        raise RuntimeError("backend down")

    registry = ToolRegistry()
    registry.register(ExecuteTool(settle=broken, known=["x"], available=["x"]))
    _, settle = registry.materialize()

    result = await settle("execute", {"code": "tools.x(a=1)"})

    assert not result.success
    assert "RuntimeError: backend down" in (result.error or "")


async def test_limits_apply_to_each_call_on_its_own() -> None:
    tool, _ = make(max_tool_calls=1)

    first = await tool.execute(ExecuteInput(code="tools.echo(text='a')"))
    second = await tool.execute(ExecuteInput(code="tools.echo(text='b')"))

    assert first.success and second.success, "one call's tool calls do not count against the next"
