"""The Code Mode interpreter (design §3.2, §3.4): the run loop around the node evaluators.

It evaluates only the nodes ``analysis`` lets through, and never with ``eval`` or ``exec``.
The language has no ``await``, so a call that returns an awaitable (a tool call) is awaited
where the script makes it. Four budgets stop a run and none of them can be caught by the
script: budget errors are not ``Exception``. The node evaluators live in ``evaluate.py``
and the objects they share in ``runtime.py``.
"""

from __future__ import annotations

import ast
import asyncio
import inspect
import traceback
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from typing import Final, cast

from cscode.core.codemode.analysis import UnsupportedSyntax, parse
from cscode.core.codemode.builtins import EXCEPTIONS, function_table, method_table
from cscode.core.codemode.diagnostic import Diagnostic, DiagnosticError, DiagnosticKind, Location
from cscode.core.codemode.evaluate import (
    EXPRESSIONS,
    STATEMENTS,
    ExpressionHandler,
    StatementHandler,
    bind_parameters,
)
from cscode.core.codemode.limits import Budget, BudgetExceeded, fit_output, timeout_diagnostic
from cscode.core.codemode.runtime import (
    Frame,
    Return,
    Scope,
    ScriptFailure,
    ScriptFunction,
    ScriptResult,
    ScriptSuccess,
    Signal,
)
from cscode.core.codemode.values import Facade, NotPlainData, UnknownMember, format_json, to_plain
from cscode.utils.logging import get_logger

logger = get_logger(__name__)

MAX_CALL_DEPTH: Final = 50
"""Script calls that may be nested. Each costs a few Python frames and Python's own limit is 1000."""

_DEPTH_LIMIT: Final = Diagnostic(
    DiagnosticKind.CALL_DEPTH_EXCEEDED,
    f"Script nested its calls more than {MAX_CALL_DEPTH} deep.",
    suggestions=("Rewrite the recursion as a loop, or split the work.",),
)

_EVALUATOR_MODULES: Final = frozenset(
    {"cscode.core.codemode.interpreter", "cscode.core.codemode.evaluate"}
)


def _location_of(error: BaseException) -> Location | None:
    """Where in the script an error surfaced. Evaluator frames keep their node in a local."""
    for frame, _ in reversed(list(traceback.walk_tb(error.__traceback__))):
        if frame.f_globals.get("__name__") in _EVALUATOR_MODULES:
            node = cast("ast.stmt | ast.expr | None", frame.f_locals.get("node"))
            if node is not None and hasattr(node, "lineno"):
                return Location(line=node.lineno, column=node.col_offset + 1)
    return None


def _describe(error: Exception) -> Diagnostic:
    """The failure for an error the script did not catch."""
    if isinstance(error, DiagnosticError):
        return replace(error.diagnostic, location=error.diagnostic.location or _location_of(error))
    text = str(error)
    message = f"{type(error).__name__}: {text}" if text else type(error).__name__
    return Diagnostic(DiagnosticKind.EXECUTION_FAILURE, message, location=_location_of(error))


class Interpreter:
    """Evaluates one script at a time. ``run`` may be called again; nothing carries over.

    The same ``Budget`` should serve one run: the ``tools`` facade admits its calls to
    it, so a script and the tools it calls share every counter.
    """

    def __init__(
        self,
        budget: Budget,
        *,
        bindings: Mapping[str, object] | None = None,
        session_id: str = "",
    ) -> None:
        self.budget = budget
        functions = function_table(self)
        chargeable: set[int] = set()
        for item in functions.values():
            if isinstance(item, Facade):
                chargeable.update(id(member) for member in item.members.values())
            else:
                chargeable.add(id(item))
        self.methods = method_table(self)
        """The method whitelist attribute access binds from, ``list.sort`` included."""
        chargeable.update(
            id(member) for table in self.methods.values() for member in table.values()
        )
        # What a builtin builds is charged to the step budget. A tool result is not: the
        # tool already limited it, as it would for a native call.
        self.chargeable = frozenset(chargeable)
        self._globals: dict[str, object] = {}
        self._logs: list[str] = []
        self._last: object = None
        self._result_node: ast.expr | None = None
        # Bindings come after the builtins so the host can always reach `tools` and friends.
        self._base_globals: dict[str, object] = {
            **functions,
            **EXCEPTIONS,
            **dict(bindings or {}),
            "session_id": session_id,
        }

    @property
    def statement_handlers(self) -> Mapping[type[ast.AST], StatementHandler]:
        return STATEMENTS

    @property
    def expression_handlers(self) -> Mapping[type[ast.AST], ExpressionHandler]:
        return EXPRESSIONS

    # ─── What the evaluators and the builtins ask of a run ──────────

    def log(self, text: str) -> None:
        """Append to the logs; ``print`` writes here."""
        self._logs.append(text)

    def charge(self, count: int) -> None:
        """Steps for what a builtin built in place: ``host.charge`` of the method wrappers."""
        self.budget.step(max(count, 0))

    async def call(self, function: object, /, *args: object, **kwargs: object) -> object:
        """Run a callable for a builtin such as ``sorted(key=...)``."""
        result = cast("Callable[..., object]", function)(*args, **kwargs)
        return await result if inspect.isawaitable(result) else result

    async def invoke(
        self,
        function: ScriptFunction,
        args: list[object],
        kwargs: dict[str, object],
        *,
        caller: Scope | None,
    ) -> object:
        """Call a script function. ``caller`` is the scope the call was made from, if any."""
        depth = 0 if caller is None else caller.depth
        if depth >= MAX_CALL_DEPTH:
            raise BudgetExceeded(_DEPTH_LIMIT)
        scope = Scope({}, depth=depth + 1, parent=function.scope, frame=Frame())
        await bind_parameters(self, function, args, kwargs, scope)
        node = function.node
        if isinstance(node, ast.Lambda):
            return await self.eval(node.body, scope)
        try:
            await self.exec_block(node.body, scope)
        except Return as returned:
            return returned.value
        return None

    def note_result(self, value: object, node: ast.expr, scope: Scope) -> None:
        """A top-level expression statement: the program's result is the last one to run."""
        if scope.depth == 0:
            self._last = value
            self._result_node = node

    async def eval(self, node: ast.expr, scope: Scope) -> object:
        self.budget.step()
        try:
            return await EXPRESSIONS[type(node)](self, node, scope)
        except UnknownMember as error:
            # The script reached for a member that does not exist: Python would say AttributeError.
            raise AttributeError(error.message) from None

    async def exec_statement(self, node: ast.stmt, scope: Scope) -> None:
        self.budget.step()
        await STATEMENTS[type(node)](self, node, scope)

    async def exec_block(self, body: Sequence[ast.stmt], scope: Scope) -> None:
        for statement in body:
            await self.exec_statement(statement, scope)

    # ─── Run ──────────────────────────────────────────────────────────

    async def run(self, source: str) -> ScriptResult:
        self._globals = dict(self._base_globals)
        self._logs = []
        self._last = None
        self._result_node = None
        try:
            tree = parse(source)
        except UnsupportedSyntax as error:
            return self._failure(error.diagnostic())
        limit = asyncio.timeout(self.budget.limits.timeout_ms / 1000)
        try:
            async with limit:
                await self.exec_block(tree.body, Scope(self._globals, depth=0))
        except BudgetExceeded as error:
            # The line where the budget ran out, so the model can see which loop it was.
            return self._failure(replace(error.diagnostic, location=_location_of(error)))
        except TimeoutError as error:
            if not limit.expired():
                return self._failure(_describe(error))
            return self._failure(timeout_diagnostic(self.budget.limits))
        except Signal as signal:
            # Python refuses a stray break or continue before running; here it surfaces at run time.
            return self._failure(
                Diagnostic(
                    DiagnosticKind.EXECUTION_FAILURE,
                    f"SyntaxError: '{signal.name}' outside loop",
                    location=_location_of(signal),
                )
            )
        except RecursionError:
            return self._failure(_DEPTH_LIMIT)
        except Exception as error:
            # The script's own uncaught error, or a bug in this interpreter: either way the
            # run failed and the model gets a line to look at.
            logger.debug("Code Mode script failed: %s", _describe(error).message)
            return self._failure(_describe(error))
        try:
            value = to_plain(self._last, kind=DiagnosticKind.INVALID_DATA_VALUE, where="the result")
        except NotPlainData as error:
            node = self._result_node
            location = (
                None if node is None else Location(line=node.lineno, column=node.col_offset + 1)
            )
            return self._failure(replace(error.diagnostic, location=location))
        output = fit_output(format_json(value), self._logs, self.budget.limits.max_output_bytes)
        return ScriptSuccess(
            True,
            value,
            output.logs,
            output.truncated,
            output.warnings,
            tuple(self.budget.tool_calls),
        )

    def _failure(self, diagnostic: Diagnostic) -> ScriptFailure:
        output = fit_output("", self._logs, self.budget.limits.max_output_bytes)
        return ScriptFailure(
            False, diagnostic, output.logs, output.truncated, tuple(self.budget.tool_calls)
        )
