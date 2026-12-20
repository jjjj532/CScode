"""Runtime objects of the Code Mode interpreter: results, scopes, signals, script functions.

``interpreter.py`` drives them and ``evaluate.py`` evaluates nodes with them; neither of
those needs the other at import time, which is what this module is for.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from cscode.core.codemode.diagnostic import Diagnostic
from cscode.core.codemode.values import PlainValue

if TYPE_CHECKING:
    from cscode.core.codemode.interpreter import Interpreter


@dataclass(frozen=True, slots=True)
class ScriptSuccess:
    """The script ran to the end. ``value`` is plain data."""

    ok: Literal[True]
    value: PlainValue
    logs: tuple[str, ...]
    truncated: bool
    warnings: tuple[Diagnostic, ...]
    tool_calls: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ScriptFailure:
    """The program failed. That is data for the model, not an exception for the host."""

    ok: Literal[False]
    error: Diagnostic
    logs: tuple[str, ...]
    truncated: bool
    tool_calls: tuple[str, ...]


ScriptResult = ScriptSuccess | ScriptFailure


class Frame:
    """One invocation, the module's or a function call's: what its nested blocks share."""

    __slots__ = ("handled",)

    handled: BaseException | None
    """The exception an enclosing ``except`` block of this invocation is handling."""

    def __init__(self) -> None:
        self.handled = None


class Scope:
    """One naming scope: the module's, a function call's, or a comprehension's.

    ``depth`` is the dynamic call depth of the activation the scope belongs to.
    """

    __slots__ = ("depth", "frame", "is_comprehension", "names", "parent")

    names: dict[str, object]
    depth: int
    parent: Scope | None
    frame: Frame
    is_comprehension: bool

    def __init__(
        self,
        names: dict[str, object],
        *,
        depth: int,
        parent: Scope | None = None,
        frame: Frame | None = None,
        is_comprehension: bool = False,
    ) -> None:
        self.names = names
        self.depth = depth
        self.parent = parent
        self.frame = frame if frame is not None else parent.frame if parent is not None else Frame()
        self.is_comprehension = is_comprehension

    def get(self, name: str) -> object:
        scope: Scope | None = self
        while scope is not None:
            if name in scope.names:
                return scope.names[name]
            scope = scope.parent
        raise NameError(f"name {name!r} is not defined")

    def set_outside_comprehension(self, name: str, value: object) -> None:
        """Bind in the nearest enclosing call or module scope, as the walrus operator does."""
        scope = self
        while scope.is_comprehension and scope.parent is not None:
            scope = scope.parent
        scope.names[name] = value


class Signal(BaseException):
    """Control flow inside one call: return, break or continue.

    Not an ``Exception``, so no ``except`` in a script ever sees it.
    """

    __slots__ = ()

    name: str


class Return(Signal):
    __slots__ = ("value",)
    name = "return"

    def __init__(self, value: object) -> None:
        super().__init__()
        self.value = value


class Break(Signal):
    __slots__ = ()
    name = "break"


class Continue(Signal):
    __slots__ = ()
    name = "continue"


class ScriptFunction:
    """A ``def`` or ``lambda`` the script made. Only the interpreter that made it can run it."""

    __slots__ = ("defaults", "name", "node", "scope", "_interpreter")

    def __init__(
        self, interpreter: Interpreter, node: ast.FunctionDef | ast.Lambda, scope: Scope
    ) -> None:
        self.name = getattr(node, "name", "<lambda>")
        self.node = node
        self.scope = scope
        self._interpreter = interpreter
        """Parameter name to its default, evaluated once where the function was defined."""
        self.defaults: dict[str, object] = {}

    async def __call__(self, *args: object, **kwargs: object) -> object:
        return await self._interpreter.invoke(self, list(args), dict(kwargs), caller=None)

    def __repr__(self) -> str:
        return f"<function {self.name}>"

    __str__ = __repr__
