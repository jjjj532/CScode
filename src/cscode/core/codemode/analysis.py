"""Static analysis for Code Mode scripts (design §3.2).

``parse`` is the only way source becomes a program: ``ast.parse`` plus a whitelist,
never ``eval`` or ``exec``. Anything outside the language is reported before the
script runs, with its line, instead of being degraded silently.
"""

from __future__ import annotations

import ast
from typing import Final

from cscode.core.codemode.diagnostic import Diagnostic, DiagnosticKind, Location

ALLOWED_STATEMENTS: Final[frozenset[type[ast.stmt]]] = frozenset(
    {
        ast.Assign,
        ast.AnnAssign,
        ast.AugAssign,
        ast.Expr,
        ast.If,
        ast.For,
        ast.While,
        ast.FunctionDef,
        ast.Return,
        ast.Break,
        ast.Continue,
        ast.Pass,
        ast.Try,
        ast.Raise,
    }
)

ALLOWED_EXPRESSIONS: Final[frozenset[type[ast.expr]]] = frozenset(
    {
        ast.Constant,
        ast.Name,
        ast.Attribute,
        ast.Tuple,
        ast.List,
        ast.Set,
        ast.Dict,
        ast.ListComp,
        ast.SetComp,
        ast.DictComp,
        ast.GeneratorExp,
        ast.BoolOp,
        ast.BinOp,
        ast.UnaryOp,
        ast.Compare,
        ast.Call,
        ast.Subscript,
        ast.Slice,
        ast.IfExp,
        ast.Lambda,
        ast.JoinedStr,
        ast.FormattedValue,
        ast.Starred,
        ast.NamedExpr,
    }
)

# Operators, contexts and the helper nodes that hang off statements and expressions.
# ``Del`` is absent on purpose: there is no ``del``.
ALLOWED_AUX: Final[frozenset[type[ast.AST]]] = frozenset(
    {
        ast.Module,
        ast.Load,
        ast.Store,
        ast.keyword,
        ast.arguments,
        ast.arg,
        ast.comprehension,
        ast.ExceptHandler,
        ast.Add,
        ast.Sub,
        ast.Mult,
        ast.Div,
        ast.FloorDiv,
        ast.Mod,
        ast.Pow,
        ast.LShift,
        ast.RShift,
        ast.BitOr,
        ast.BitXor,
        ast.BitAnd,
        ast.Invert,
        ast.Not,
        ast.UAdd,
        ast.USub,
        ast.And,
        ast.Or,
        ast.Eq,
        ast.NotEq,
        ast.Lt,
        ast.LtE,
        ast.Gt,
        ast.GtE,
        ast.Is,
        ast.IsNot,
        ast.In,
        ast.NotIn,
    }
)

FORBIDDEN_CALLS: Final[frozenset[str]] = frozenset(
    {
        "breakpoint",
        "compile",
        "delattr",
        "eval",
        "exec",
        "getattr",
        "globals",
        "help",
        "__import__",
        "input",
        "locals",
        "open",
        "setattr",
        "vars",
    }
)
"""Builtins that are escape hatches. They are never bound in a script, and a call
to the bare name is refused up front so the model learns it before any tool runs."""

_CONSTRUCT_NAMES: Final[dict[type[ast.AST], str]] = {
    ast.Import: "import statement",
    ast.ImportFrom: "from-import statement",
    ast.ClassDef: "class definition",
    ast.With: "with statement",
    ast.AsyncWith: "async with statement",
    ast.Global: "global statement",
    ast.Nonlocal: "nonlocal statement",
    ast.AsyncFunctionDef: "async def",
    ast.Yield: "yield expression",
    ast.YieldFrom: "yield from expression",
    ast.Delete: "del statement",
    ast.Assert: "assert statement",
    ast.Match: "match statement",
    ast.TryStar: "except* clause",
}

_CALL_HINTS: Final[dict[str, str]] = {
    "open": "Read and write files with tools.read and tools.write.",
    "eval": "Compute the value in the script itself.",
    "exec": "Compute the value in the script itself.",
    "compile": "Compute the value in the script itself.",
    "input": "There is no interactive input; take the value from a tool result.",
    "__import__": "Scripts cannot import; every tool is reachable through `tools`.",
    "getattr": "Only the methods listed for each type are accessible.",
    "setattr": "Attributes cannot be assigned; build a new value instead.",
    "delattr": "Attributes cannot be deleted; build a new value instead.",
    "vars": "Attributes cannot be inspected; use the methods listed for each type.",
    "globals": "Scripts have no globals to inspect.",
    "locals": "Scripts have no locals to inspect.",
    "help": "There is no help here; the catalog lists every available tool.",
    "breakpoint": "There is no debugger; print() writes to the logs.",
}

_PLAIN_CODE: Final = "Send plain Python exactly as written: no code fence, JSON or other wrapper."
_STAY_IN_LANGUAGE: Final = (
    "Code Mode runs plain Python without imports, classes, with, async or yield; "
    "call tools through `tools` instead."
)
_NO_UNDERSCORE: Final = (
    "Only the methods listed for each type are accessible; names starting with '_' are not."
)
_NO_ATTRIBUTE_STORE: Final = "Build a new dict instead of assigning to an attribute."


class UnsupportedSyntax(Exception):
    """A construct the Code Mode language does not include, or text that is not Python.

    Raised by :func:`parse` before anything in the script runs.
    """

    kind: DiagnosticKind
    message: str
    line: int | None
    column: int | None
    suggestions: tuple[str, ...]

    def __init__(
        self,
        message: str,
        *,
        kind: DiagnosticKind = DiagnosticKind.UNSUPPORTED_SYNTAX,
        line: int | None = None,
        column: int | None = None,
        suggestions: tuple[str, ...] = (),
    ) -> None:
        super().__init__(message)
        self.kind = kind
        self.message = message
        self.line = line
        self.column = column
        self.suggestions = suggestions

    def diagnostic(self) -> Diagnostic:
        if self.line is None:
            location = None
        else:
            location = Location(line=self.line, column=1 if self.column is None else self.column)
        return Diagnostic(
            kind=self.kind,
            message=self.message,
            location=location,
            suggestions=self.suggestions,
        )

    def __str__(self) -> str:
        if self.line is None:
            return self.message
        return f"line {self.line}: {self.message}"


def parse(source: str) -> ast.Module:
    """Parse ``source`` into a module the interpreter may run.

    Raises:
        UnsupportedSyntax: ``ParseError`` when the text is not Python, otherwise
            ``UnsupportedSyntax`` for the first construct outside the language.
    """
    try:
        tree = ast.parse(source, mode="exec")
    except SyntaxError as e:
        raise UnsupportedSyntax(
            f"not valid Python: {e.msg}",
            kind=DiagnosticKind.PARSE_ERROR,
            line=e.lineno,
            column=None if e.offset is None else e.offset,
            suggestions=(_PLAIN_CODE,),
        ) from None
    except ValueError as e:
        # ast.parse raises ValueError (not SyntaxError) for some inputs, e.g. a null byte.
        raise UnsupportedSyntax(
            f"not valid Python: {e}",
            kind=DiagnosticKind.PARSE_ERROR,
            suggestions=(_PLAIN_CODE,),
        ) from None
    check(tree)
    return tree


def check(tree: ast.AST) -> None:
    """Raise :class:`UnsupportedSyntax` for the first node the language does not include."""
    for node in ast.walk(tree):
        _check_node(node)


def _located(message: str, node: ast.AST, *suggestions: str) -> UnsupportedSyntax:
    # Operator and context nodes carry no position; the caller passes one that does.
    # ast columns are 0-based; Location is 1-based.
    line: int | None = getattr(node, "lineno", None)
    column: int | None = getattr(node, "col_offset", None)
    return UnsupportedSyntax(
        message,
        line=line,
        column=None if column is None else column + 1,
        suggestions=suggestions,
    )


def _unsupported(node: ast.AST) -> UnsupportedSyntax:
    construct = _CONSTRUCT_NAMES.get(type(node), type(node).__name__)
    return _located(f"{construct} is not available in Code Mode", node, _STAY_IN_LANGUAGE)


def _check_node(node: ast.AST) -> None:
    # Specific checks come first: they name the construct and own a source position.
    if isinstance(node, ast.Attribute):
        if node.attr.startswith("_"):
            raise _located(
                f"attribute `{node.attr}` is not accessible in Code Mode", node, _NO_UNDERSCORE
            )
        if not isinstance(node.ctx, ast.Load):
            raise _located(
                "assigning to an attribute is not available in Code Mode", node, _NO_ATTRIBUTE_STORE
            )
    elif isinstance(node, (ast.FunctionDef, ast.Lambda)):
        if isinstance(node, ast.FunctionDef):
            if node.decorator_list:
                raise _located(
                    "decorators are not available in Code Mode",
                    node.decorator_list[0],
                    _STAY_IN_LANGUAGE,
                )
            if getattr(node, "type_params", ()):
                raise _located(
                    "type parameters are not available in Code Mode", node, _STAY_IN_LANGUAGE
                )
        if node.args.posonlyargs:
            # bind_parameters does not bind them, so the call would fail at run time
            # with a message about the wrong count; refusing before running says why.
            raise _located(
                "positional-only parameters are not available in Code Mode", node, _STAY_IN_LANGUAGE
            )
    elif isinstance(node, ast.Call):
        if isinstance(node.func, ast.Name) and node.func.id in FORBIDDEN_CALLS:
            name = node.func.id
            raise _located(
                f"`{name}` is not available in Code Mode",
                node,
                _CALL_HINTS.get(name, _STAY_IN_LANGUAGE),
            )
    elif isinstance(node, ast.BinOp):
        if isinstance(node.op, ast.MatMult):
            raise _located("@ operator is not available in Code Mode", node, _STAY_IN_LANGUAGE)
    elif isinstance(node, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
        if any(generator.is_async for generator in node.generators):
            raise _located(
                "async comprehension is not available in Code Mode", node, _STAY_IN_LANGUAGE
            )

    node_type = type(node)
    if (
        node_type not in ALLOWED_STATEMENTS
        and node_type not in ALLOWED_EXPRESSIONS
        and node_type not in ALLOWED_AUX
    ):
        raise _unsupported(node)
