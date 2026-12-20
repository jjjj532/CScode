"""The ``execute`` tool (design §3.4, §3.5): runs one Code Mode script for the model.

One call is one fresh program with its own budgets. The script reaches tools only through
the ``settle`` this tool was built with, the same one native calls use. What the model
reads follows the reference's ``formatResult``: the value, then warnings, then logs; on a
failure, the error with its suggestion and the tool calls that had already run.
"""

from __future__ import annotations

from collections.abc import Iterable

from pydantic import BaseModel

from cscode.core.codemode.interpreter import Interpreter
from cscode.core.codemode.limits import Budget, Limits
from cscode.core.codemode.runtime import ScriptResult
from cscode.core.codemode.tools import Settle, bindings
from cscode.core.codemode.values import format_json
from cscode.tools2.base import Tool, ToolResult

DESCRIPTION = "\n".join(
    (
        "Run Python in a confined Code Mode runtime to script tool calls and compose their results.",
        "Send plain Python exactly as written: no code fence, JSON or other wrapper.",
        "The `session_id` global is the calling session's ID.",
        "Each call is a fresh program; nothing carries over from earlier calls.",
        "No imports, files, network or timers. All external access is via `tools`.",
        "Inside `execute`, call only the tools the Code Mode instructions list, through `tools`, "
        "with their exact names and signatures; a tool shown outside that list is not available here. "
        'Don\'t invent or normalize names; keep bracket notation like `tools["server_tool-name"](input)`.',
        "The last top-level expression is the result. Prefer a final expression that returns one value.",
        "Do as much as you can in one script: independent calls together with `all_settled`, "
        "dependent steps in order.",
    )
)


class ExecuteInput(BaseModel):
    code: str
    """Python source, exactly as written: plain code with no fence or wrapper."""


class ExecuteOutput(BaseModel):
    output: str
    """What the model reads: the result, then warnings, then logs."""
    tool_calls: list[str] = []
    """The tools the script called, in order."""

    def __str__(self) -> str:
        # The agent hands `str(result.data)` to the model.
        return self.output


class ExecuteTool(Tool[ExecuteInput, ExecuteOutput]):
    """Built per request by the wiring, which hands it the request's ``settle``.

    ``known`` names every registered tool and ``available`` the ones a script can call
    (see :func:`cscode.core.codemode.tools.bindings`).
    """

    name = "execute"
    description = DESCRIPTION
    input_schema = ExecuteInput
    output_schema = ExecuteOutput

    def __init__(
        self,
        *,
        settle: Settle,
        known: Iterable[str],
        available: Iterable[str],
        hidden: Iterable[str] = (),
        direct: Iterable[str] = (),
        limits: Limits | None = None,
        session_id: str = "",
    ) -> None:
        self._settle = settle
        self._known = tuple(known)
        self._available = tuple(available)
        self._hidden = tuple(hidden)
        self._direct = tuple(direct)
        self._limits = limits if limits is not None else Limits()
        self._session_id = session_id

    async def execute(self, input: ExecuteInput) -> ToolResult[ExecuteOutput]:
        budget = Budget(self._limits)
        interpreter = Interpreter(
            budget,
            bindings=bindings(
                self._settle,
                budget,
                known=self._known,
                available=self._available,
                hidden=self._hidden,
                direct=self._direct,
            ),
            session_id=self._session_id,
        )
        return to_tool_result(await interpreter.run(input.code))


def to_tool_result(result: ScriptResult) -> ToolResult[ExecuteOutput]:
    """A script's outcome as the agent sees any tool's: a program failure is an error result."""
    metadata = {
        "tool_calls": ",".join(result.tool_calls),
        "truncated": "true" if result.truncated else "false",
    }
    if result.ok:
        return ToolResult(
            success=True,
            data=ExecuteOutput(output=format_result(result), tool_calls=list(result.tool_calls)),
            metadata=metadata,
        )
    return ToolResult(success=False, error=format_result(result), metadata=metadata)


def format_result(result: ScriptResult) -> str:
    """The text the model reads for one run."""
    parts: list[str] = []
    if result.ok:
        # A program that only logs says nothing with a `null` line in front of its logs.
        if result.value is not None or not (result.warnings or result.logs):
            parts.append(format_json(result.value))
        if result.warnings:
            parts.append(
                "Warnings:\n" + "\n".join(f"- [{w.kind}] {w.message}" for w in result.warnings)
            )
    else:
        error = result.error
        where = f"line {error.location.line}: " if error.location is not None else ""
        lines = [where + error.message]
        lines += [suggestion for suggestion in error.suggestions if suggestion not in error.message]
        if result.tool_calls:
            lines.append("Tool calls that ran: " + ", ".join(result.tool_calls))
        parts.append("\n".join(lines))
    if result.logs:
        # `print` already ends its lines; the entries are concatenated, not joined.
        parts.append("Logs:\n" + "".join(result.logs))
    return "\n\n".join(part for part in parts if part)
