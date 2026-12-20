"""The ``tools`` facade (design §3.3): how a script calls the run's tools.

Every call goes through the ``settle`` that ``ToolRegistryV2.materialize`` returned, so
permissions, argument validation and error handling are those of a native call. What a
tool returns crosses into the script as plain data; a failure is a ``ToolError``.
"""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Awaitable, Callable, Iterable, Iterator, Mapping
from functools import partial
from typing import Any, Final, cast

from pydantic import BaseModel

from cscode.core.codemode.diagnostic import Diagnostic, DiagnosticError, DiagnosticKind
from cscode.core.codemode.limits import Budget
from cscode.core.codemode.values import Facade, NotPlainData, to_plain
from cscode.schema.messages import SystemPart, TextPart
from cscode.tools2.base import ToolResult

Settle = Callable[[str, dict[str, object]], Awaitable[ToolResult[Any]]]
"""The ``settle(name, args)`` of one materialization."""

_KEYWORDS_ONLY: Final = "Pass the tool's input fields by name, exactly as the catalog lists them."


class ToolError(DiagnosticError):
    """A tool refused the call or failed. A script catches it with ``except ToolError as e``."""

    def __init__(
        self,
        message: str,
        *,
        kind: DiagnosticKind = DiagnosticKind.TOOL_FAILURE,
        suggestions: tuple[str, ...] = (),
    ) -> None:
        super().__init__(Diagnostic(kind, message, suggestions=suggestions))


def tool_value(result: ToolResult[Any]) -> object:
    """What a successful tool result hands a script: its structured output, else its text.

    Raises:
        ToolError: ``InvalidToolOutput`` when the output cannot cross as plain data.
    """
    if result.value is not None:
        value: object = result.value.json
        if result.value.kind == "text":
            value = result.value.text
        elif result.value.kind == "error":
            raise ToolError(result.value.error or "Tool returned an error")
        elif result.value.kind == "content":
            value = "\n".join(
                part.text
                for part in (result.value.content or [])
                if isinstance(part, (TextPart, SystemPart))
            )
    else:
        value = result.data
    if isinstance(value, BaseModel):
        # pydantic gives every model a `__str__` (its repr). One that overrides it, as the
        # MCP output does, says its text form is the result; any other model is structured.
        if type(value).__str__ is not BaseModel.__str__:
            return str(value)
        value = value.model_dump(mode="json")
    try:
        return to_plain(value, kind=DiagnosticKind.INVALID_TOOL_OUTPUT, where="the tool's output")
    except NotPlainData as error:
        raise ToolError(
            error.diagnostic.message,
            kind=DiagnosticKind.INVALID_TOOL_OUTPUT,
            suggestions=error.diagnostic.suggestions,
        ) from None


class _Tools(Mapping[str, Callable[..., object]]):
    """The members of the ``tools`` facade: one callable per tool the policy lets a script reach."""

    __slots__ = ("_available", "_budget", "_direct", "_hidden", "_known", "_settle")

    def __init__(
        self,
        settle: Settle,
        budget: Budget,
        *,
        known: Iterable[str],
        available: Iterable[str],
        hidden: Iterable[str] = (),
        direct: Iterable[str] = (),
    ) -> None:
        self._settle = settle
        self._budget = budget
        self._known = frozenset(known)
        self._available = tuple(sorted(available))
        self._hidden = frozenset(hidden)
        self._direct = frozenset(direct)

    def __getitem__(self, name: str) -> Callable[..., object]:
        if name in self._hidden:
            # Hidden only while bash is callable, so searching through it is always an option.
            raise ToolError(
                f"`{name}` is not available in Code Mode",
                kind=DiagnosticKind.UNKNOWN_TOOL,
                suggestions=("Search with `tools.bash` instead.",),
            )
        if name in self._direct:
            raise ToolError(
                f"`{name}` is called directly as a tool, never inside `execute`",
                kind=DiagnosticKind.UNKNOWN_TOOL,
            )
        if name not in self._known:
            # A tool that is registered but not permitted is known: settle gives its own answer.
            raise ToolError(
                f"tools has no tool {name!r}",
                kind=DiagnosticKind.UNKNOWN_TOOL,
                suggestions=(f"Tools a script can call: {', '.join(self._available)}.",),
            )
        return partial(self._call, name)

    def __iter__(self) -> Iterator[str]:
        return iter(self._available)

    def __len__(self) -> int:
        return len(self._available)

    async def _call(self, name: str, *args: object, **kwargs: object) -> object:
        if args:
            raise ToolError(
                f"tools.{name} takes keyword arguments only: tools.{name}(field=value)",
                suggestions=(_KEYWORDS_ONLY,),
            )
        try:
            arguments = to_plain(
                kwargs,
                kind=DiagnosticKind.INVALID_TOOL_INPUT,
                where=f"an argument of tool '{name}'",
            )
        except NotPlainData as error:
            raise ToolError(
                error.diagnostic.message,
                kind=DiagnosticKind.INVALID_TOOL_INPUT,
                suggestions=error.diagnostic.suggestions,
            ) from None
        self._budget.admit_tool_call(name)
        result = await self._settle(name, cast("dict[str, object]", arguments))
        if not result.success:
            raise ToolError(result.error or f"Tool '{name}' failed")
        return tool_value(result)


async def all_settled(thunks: Iterable[object]) -> list[dict[str, object]]:
    """Run ``thunks`` at the same time and report every outcome, like ``Promise.allSettled``.

    Each outcome is ``{"status": "fulfilled", "value": v}`` or
    ``{"status": "rejected", "reason": "..."}``, in the order of ``thunks``. A budget error
    is not an outcome: it ends the run, and the thunks still running are stopped first.
    """
    tasks = [asyncio.ensure_future(_invoke(thunk)) for thunk in thunks]
    try:
        # Not asyncio.gather: with return_exceptions it hands a BaseException back as an
        # outcome (measured on 3.11 and 3.14), and a budget error must not become a result.
        fatal: BaseException | None = None
        pending = set(tasks)
        while pending and fatal is None:
            # FIRST_EXCEPTION returns as soon as any thunk ends with an exception of any kind.
            done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_EXCEPTION)
            for task in done:
                if task.cancelled():
                    fatal = asyncio.CancelledError()
                    continue
                error = task.exception()
                if error is not None and not isinstance(error, Exception):
                    fatal = error
        if fatal is not None:
            raise fatal
    except BaseException:
        # Intentional: a budget error, or the run itself was cancelled. Stop the siblings
        # before it propagates, so no tool call outlives the script that started it.
        for task in tasks:
            task.cancel()
        remaining = [task for task in tasks if not task.done()]
        if remaining:
            await asyncio.wait(remaining)
        raise
    return [_settled(_outcome(task)) for task in tasks]


async def _invoke(thunk: object) -> object:
    result = cast("Callable[..., object]", thunk)()
    return await result if inspect.isawaitable(result) else result


def _outcome(task: asyncio.Future[object]) -> object:
    """A finished thunk's exception, or its value. A cancelled or fatally failed thunk never
    gets here: all_settled re-raised it."""
    if task.cancelled():
        raise asyncio.CancelledError()
    error = task.exception()
    return error if error is not None else task.result()


def _settled(outcome: object) -> dict[str, object]:
    if isinstance(outcome, BaseException):
        if isinstance(outcome, DiagnosticError):
            reason = outcome.diagnostic.message
        else:
            reason = f"{type(outcome).__name__}: {outcome}"
        return {"status": "rejected", "reason": reason}
    return {"status": "fulfilled", "value": outcome}


def bindings(
    settle: Settle,
    budget: Budget,
    *,
    known: Iterable[str],
    available: Iterable[str],
    hidden: Iterable[str] = (),
    direct: Iterable[str] = (),
) -> dict[str, object]:
    """The globals a Code Mode run has beyond the language: ``tools``, ``all_settled`` and
    ``ToolError``.

    ``known`` names every registered tool, permitted or not; ``available`` names the ones
    the model was offered, which is what an unknown name suggests. ``hidden`` and ``direct``
    are the policy's: refused here, whatever the permission rules say.
    """
    tools = Facade(
        "tools",
        _Tools(settle, budget, known=known, available=available, hidden=hidden, direct=direct),
    )
    return {"tools": tools, "all_settled": all_settled, "ToolError": ToolError}
