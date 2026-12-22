"""The Code Mode node evaluators (design §3.2): one function per allowed statement or expression.

Each takes the running ``Interpreter`` first, then the node and its scope, and reaches the
runtime only through its public surface: ``eval``, ``exec_block``, ``invoke``,
``note_result``, ``budget``, ``methods`` and ``chargeable``.
"""

from __future__ import annotations

import ast
import inspect
import operator
import re
from collections.abc import (
    Awaitable,
    Callable,
    Container,
    Iterable,
    Iterator,
    Mapping,
    Sequence,
)
from types import MethodType
from typing import TYPE_CHECKING, Any, Final, cast

from cscode.core.codemode.builtins import bind_method
from cscode.core.codemode.runtime import Break, Continue, Return, Scope, ScriptFunction
from cscode.core.codemode.values import Facade

if TYPE_CHECKING:
    from cscode.core.codemode.interpreter import Interpreter

StatementHandler = Callable[["Interpreter", ast.stmt, Scope], Awaitable[None]]
ExpressionHandler = Callable[["Interpreter", ast.expr, Scope], Awaitable[object]]

MAX_SEQUENCE: Final = 10_000_000
"""Longest string or sequence a script may build in one operation."""
MAX_EXPONENT: Final = 10_000
MAX_SHIFT: Final = 10_000
MAX_BITS: Final = 100_000
"""Largest integer, in bits, that ``**``, ``<<`` or ``*`` may build. Dividing one big
integer by another is quadratic in CPython: measured at 0.31 s for a million bits and
4 ms here. Python itself refuses to print an integer of more than 4300 digits, a seventh
of what this allows."""
MAX_FORMAT_NUMBER: Final = 1_000_000
"""Largest number anywhere in a format spec, a width or a precision."""
_TOO_LARGE: Final = " is too large for Code Mode"

_NUMBERS: Final = re.compile(r"\d+")


# ─── Operators ─────────────────────────────────────────────────────


def size(value: object) -> int:
    """What a bulk operation produced, to charge it to the step budget."""
    if isinstance(value, (str, bytes, bytearray, list, tuple, dict, set, frozenset)):
        return len(value)
    return 0


def iter_values(value: object) -> Iterator[object]:
    """``iter(value)`` on a script value: Python's own TypeError when it is not iterable."""
    return iter(cast("Iterable[object]", value))


def _multiply(left: object, right: object) -> object:
    for sequence, count in ((left, right), (right, left)):
        if isinstance(sequence, (str, bytes, list, tuple)) and type(count) is int:
            if len(sequence) * max(count, 0) > MAX_SEQUENCE:
                raise ValueError(
                    f"repeating a {len(sequence)}-item sequence {count} times{_TOO_LARGE}"
                )
    if type(left) is int and type(right) is int:
        # `**` and `<<` have a bit budget; without this, repeated squaring walks around it.
        left_bits, right_bits = left.bit_length(), right.bit_length()
        if left_bits + right_bits > MAX_BITS:
            raise ValueError(f"multiplying a {left_bits}-bit by a {right_bits}-bit integer{_TOO_LARGE}")
    return operator.mul(left, right)


def _power(left: object, right: object) -> object:
    if type(left) is int and type(right) is int:
        if abs(right) > MAX_EXPONENT or left.bit_length() * right > MAX_BITS:
            raise ValueError(f"raising to the power {right}{_TOO_LARGE}")
    return operator.pow(left, right)


def _shift_left(left: object, right: object) -> object:
    if type(left) is int and type(right) is int:
        if right > MAX_SHIFT or left.bit_length() + right > MAX_BITS:
            raise ValueError(f"shifting left by {right}{_TOO_LARGE}")
    return operator.lshift(left, right)


def _contains(left: object, right: object) -> bool:
    return operator.contains(cast("Container[object]", right), left)


def _not_contains(left: object, right: object) -> bool:
    return not operator.contains(cast("Container[object]", right), left)


BINARY: Final[dict[type[ast.AST], Callable[..., object]]] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: _multiply,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: _power,
    ast.LShift: _shift_left,
    ast.RShift: operator.rshift,
    ast.BitOr: operator.or_,
    ast.BitXor: operator.xor,
    ast.BitAnd: operator.and_,
}

UNARY: Final[dict[type[ast.AST], Callable[..., object]]] = {
    ast.Invert: operator.invert,
    ast.Not: operator.not_,
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}

COMPARE: Final[dict[type[ast.AST], Callable[..., object]]] = {
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
    ast.Is: operator.is_,
    ast.IsNot: operator.is_not,
    ast.In: _contains,
    ast.NotIn: _not_contains,
}


def binary(run: Interpreter, op: ast.operator, left: object, right: object) -> object:
    """Apply a binary operator; what it builds is charged to the step budget."""
    result = BINARY[type(op)](left, right)
    run.budget.step(size(result))
    return result


# ─── Statements ────────────────────────────────────────────────────


async def assign(run: Interpreter, node: ast.stmt, scope: Scope) -> None:
    assert isinstance(node, ast.Assign)
    value = await run.eval(node.value, scope)
    for target in node.targets:
        await bind(run, target, value, scope)


async def annotated_assign(run: Interpreter, node: ast.stmt, scope: Scope) -> None:
    assert isinstance(node, ast.AnnAssign)
    if node.value is not None:  # an annotation is documentation here: never evaluated
        await bind(run, node.target, await run.eval(node.value, scope), scope)


async def augmented_assign(run: Interpreter, node: ast.stmt, scope: Scope) -> None:
    assert isinstance(node, ast.AugAssign)
    current = await run.eval(node.target, scope)
    total = binary(run, node.op, current, await run.eval(node.value, scope))
    await bind(run, node.target, total, scope)


async def expression_statement(run: Interpreter, node: ast.stmt, scope: Scope) -> None:
    assert isinstance(node, ast.Expr)
    run.note_result(await run.eval(node.value, scope), node.value, scope)


async def if_statement(run: Interpreter, node: ast.stmt, scope: Scope) -> None:
    assert isinstance(node, ast.If)
    if await run.eval(node.test, scope):
        await run.exec_block(node.body, scope)
    elif node.orelse:
        await run.exec_block(node.orelse, scope)


async def for_statement(run: Interpreter, node: ast.stmt, scope: Scope) -> None:
    assert isinstance(node, ast.For)
    items = iter_values(await run.eval(node.iter, scope))
    broke = False
    for item in items:
        run.budget.step()
        await bind(run, node.target, item, scope)
        try:
            await run.exec_block(node.body, scope)
        except Break:
            broke = True
            break
        except Continue:
            continue
    if not broke and node.orelse:
        await run.exec_block(node.orelse, scope)


async def while_statement(run: Interpreter, node: ast.stmt, scope: Scope) -> None:
    assert isinstance(node, ast.While)
    broke = False
    while await run.eval(node.test, scope):
        run.budget.step()
        try:
            await run.exec_block(node.body, scope)
        except Break:
            broke = True
            break
        except Continue:
            continue
    if not broke and node.orelse:
        await run.exec_block(node.orelse, scope)


async def function_def(run: Interpreter, node: ast.stmt, scope: Scope) -> None:
    assert isinstance(node, ast.FunctionDef)
    scope.names[node.name] = await make_function(run, node, scope)


async def return_statement(run: Interpreter, node: ast.stmt, scope: Scope) -> None:
    assert isinstance(node, ast.Return)
    raise Return(None if node.value is None else await run.eval(node.value, scope))


async def break_statement(run: Interpreter, node: ast.stmt, scope: Scope) -> None:
    raise Break()


async def continue_statement(run: Interpreter, node: ast.stmt, scope: Scope) -> None:
    raise Continue()


async def pass_statement(run: Interpreter, node: ast.stmt, scope: Scope) -> None:
    return None


async def raise_statement(run: Interpreter, node: ast.stmt, scope: Scope) -> None:
    assert isinstance(node, ast.Raise)
    if node.exc is None:
        if scope.frame.handled is None:
            raise RuntimeError("No active exception to re-raise")
        raise scope.frame.handled
    error = await exception_of(run, node.exc, scope)
    if node.cause is not None:
        error.__cause__ = await exception_of(run, node.cause, scope)
    raise error


async def exception_of(run: Interpreter, node: ast.expr, scope: Scope) -> BaseException:
    """The exception a ``raise`` names: an instance, or a class to instantiate."""
    value = await run.eval(node, scope)
    if isinstance(value, type) and issubclass(value, BaseException):
        value = value()
    if not isinstance(value, BaseException):
        raise TypeError("exceptions must derive from BaseException")
    return value


async def try_statement(run: Interpreter, node: ast.stmt, scope: Scope) -> None:
    assert isinstance(node, ast.Try)
    try:
        try:
            await run.exec_block(node.body, scope)
        except Exception as error:
            # Only what a script may catch: signals and budget errors are not Exceptions.
            for handler in node.handlers:
                if not await matches(run, handler.type, error, scope):
                    continue
                previous, scope.frame.handled = scope.frame.handled, error
                try:
                    if handler.name:
                        scope.names[handler.name] = error
                    await run.exec_block(handler.body, scope)
                finally:
                    scope.frame.handled = previous
                    if handler.name:  # Python releases the name when the handler ends
                        scope.names.pop(handler.name, None)
                break
            else:
                raise
        else:
            if node.orelse:
                await run.exec_block(node.orelse, scope)
    finally:
        if node.finalbody:
            await run.exec_block(node.finalbody, scope)


async def matches(
    run: Interpreter, clause: ast.expr | None, error: Exception, scope: Scope
) -> bool:
    if clause is None:
        return True
    classes = cast(
        "type[BaseException] | tuple[type[BaseException], ...]", await run.eval(clause, scope)
    )
    return isinstance(error, classes)


# ─── Binding ───────────────────────────────────────────────────────


async def bind(run: Interpreter, target: ast.expr, value: object, scope: Scope) -> None:
    """Assign ``value`` to an assignment or loop target."""
    if isinstance(target, ast.Name):
        scope.names[target.id] = value
    elif isinstance(target, ast.Subscript):
        container = await run.eval(target.value, scope)
        index = await run.eval(target.slice, scope)
        if isinstance(index, slice) and isinstance(container, list):
            before = len(container)
            cast("Any", container)[index] = value
            run.budget.step(max(len(container) - before, 0))  # it adds in place, like extend
        else:
            cast("Any", container)[index] = value
    elif isinstance(target, (ast.Tuple, ast.List)):
        await unpack(run, target, list(iter_values(value)), scope)
    else:
        raise AssertionError(f"unexpected assignment target {type(target).__name__}")


async def unpack(
    run: Interpreter, target: ast.Tuple | ast.List, items: list[object], scope: Scope
) -> None:
    run.budget.step(size(items))  # the caller copied the value to unpack; the copy is not free
    elements = list(target.elts)
    star = next((i for i, element in enumerate(elements) if isinstance(element, ast.Starred)), None)
    if star is None:
        if len(items) != len(elements):
            raise ValueError(unpack_error(len(elements), len(items)))
    else:
        rest = len(elements) - star - 1
        if len(items) < len(elements) - 1:
            raise ValueError(unpack_error(len(elements) - 1, len(items)))
        starred = cast("ast.Starred", elements[star])
        assert isinstance(starred.value, ast.Name)
        scope.names[starred.value.id] = items[star : len(items) - rest]
        elements = elements[:star] + elements[star + 1 :]
        items = items[:star] + items[len(items) - rest :]
    for element, item in zip(elements, items):
        await bind(run, element, item, scope)


def unpack_error(expected: int, got: int) -> str:
    if got < expected:
        return f"not enough values to unpack (expected {expected}, got {got})"
    return f"too many values to unpack (expected {expected})"


# ─── Calls ─────────────────────────────────────────────────────────


async def make_function(
    run: Interpreter, node: ast.FunctionDef | ast.Lambda, scope: Scope
) -> ScriptFunction:
    """Define a function. Defaults are evaluated now, once, in the defining scope, as Python does."""
    function = ScriptFunction(run, node, scope)
    spec = node.args
    positional = [parameter.arg for parameter in spec.args]
    for name, default in zip(positional[len(positional) - len(spec.defaults) :], spec.defaults):
        function.defaults[name] = await run.eval(default, scope)
    for parameter, default_node in zip(spec.kwonlyargs, spec.kw_defaults):
        if default_node is not None:
            function.defaults[parameter.arg] = await run.eval(default_node, scope)
    return function


async def bind_parameters(
    run: Interpreter,
    function: ScriptFunction,
    args: list[object],
    kwargs: dict[str, object],
    scope: Scope,
) -> None:
    """Bind a call's arguments to the function's parameters, with Python's own complaints."""
    spec = function.node.args
    name = f"{function.name}()"
    positional = [parameter.arg for parameter in spec.args]
    keyword_only = {parameter.arg for parameter in spec.kwonlyargs}
    supplied = dict(zip(positional, args))
    rest = args[len(positional) :]
    if rest and spec.vararg is None:
        raise TypeError(
            f"{name} takes {len(positional)} positional argument(s) but {len(args)} were given"
        )
    extra: dict[str, object] = {}
    for key, value in kwargs.items():
        if key in supplied:
            raise TypeError(f"{name} got multiple values for argument '{key}'")
        if key in positional or key in keyword_only:
            supplied[key] = value
        elif spec.kwarg is None:
            raise TypeError(f"{name} got an unexpected keyword argument '{key}'")
        else:
            extra[key] = value
    if spec.vararg is not None:
        supplied[spec.vararg.arg] = tuple(rest)
    if spec.kwarg is not None:
        supplied[spec.kwarg.arg] = extra
    for parameter_name, default in function.defaults.items():
        supplied.setdefault(parameter_name, default)
    require_missing(name, "positional", [p for p in positional if p not in supplied])
    require_missing(name, "keyword-only", [p for p in keyword_only if p not in supplied])
    scope.names.update(supplied)


def require_missing(name: str, kind: str, missing: list[str]) -> None:
    """Python's own complaint for a parameter that was neither passed nor given a default."""
    if not missing:
        return
    listed = " and ".join(f"'{parameter_name}'" for parameter_name in missing)
    plural = "" if len(missing) == 1 else "s"
    raise TypeError(f"{name} missing {len(missing)} required {kind} argument{plural}: {listed}")


# ─── Expressions ───────────────────────────────────────────────────


async def constant(run: Interpreter, node: ast.expr, scope: Scope) -> object:
    assert isinstance(node, ast.Constant)
    return node.value


async def name(run: Interpreter, node: ast.expr, scope: Scope) -> object:
    assert isinstance(node, ast.Name)
    return scope.get(node.id)


async def named_expression(run: Interpreter, node: ast.expr, scope: Scope) -> object:
    assert isinstance(node, ast.NamedExpr)
    value = await run.eval(node.value, scope)
    assert isinstance(node.target, ast.Name)
    scope.set_outside_comprehension(node.target.id, value)
    return value


async def attribute(run: Interpreter, node: ast.expr, scope: Scope) -> object:
    assert isinstance(node, ast.Attribute)
    value = await run.eval(node.value, scope)
    if isinstance(value, Facade):
        return value.member(node.attr)
    return bind_method(value, node.attr, run.methods)


async def tuple_display(run: Interpreter, node: ast.expr, scope: Scope) -> object:
    assert isinstance(node, ast.Tuple)
    items = await display_items(run, node, scope)
    run.budget.step(size(items))
    return tuple(items)


async def list_display(run: Interpreter, node: ast.expr, scope: Scope) -> object:
    assert isinstance(node, ast.List)
    items = await display_items(run, node, scope)
    run.budget.step(size(items))
    return items


async def set_display(run: Interpreter, node: ast.expr, scope: Scope) -> object:
    assert isinstance(node, ast.Set)
    items = set(await display_items(run, node, scope))
    run.budget.step(size(items))
    return items


async def display_items(
    run: Interpreter, node: ast.Tuple | ast.List | ast.Set, scope: Scope
) -> list[object]:
    items: list[object] = []
    for element in node.elts:
        if isinstance(element, ast.Starred):
            items.extend(iter_values(await run.eval(element.value, scope)))
        else:
            items.append(await run.eval(element, scope))
    return items


async def dict_display(run: Interpreter, node: ast.expr, scope: Scope) -> object:
    assert isinstance(node, ast.Dict)
    result: dict[object, object] = {}
    for key_node, value_node in zip(node.keys, node.values):
        key = None if key_node is None else await run.eval(key_node, scope)
        value = await run.eval(value_node, scope)
        if key_node is None:
            result.update(keywords(value))
        else:
            result[key] = value
    run.budget.step(size(result))
    return result


async def call(run: Interpreter, node: ast.expr, scope: Scope) -> object:
    assert isinstance(node, ast.Call)
    function = await run.eval(node.func, scope)
    args, kwargs = await arguments(run, node, scope)
    if isinstance(function, ScriptFunction):
        return await run.invoke(function, args, kwargs, caller=scope)
    result = cast("Callable[..., object]", function)(*args, **kwargs)
    if inspect.isawaitable(result):
        result = await result
    if builds_data(function, run.chargeable):
        run.budget.step(size(result))
    return result


async def arguments(
    run: Interpreter, node: ast.Call, scope: Scope
) -> tuple[list[object], dict[str, object]]:
    args: list[object] = []
    for element in node.args:
        if isinstance(element, ast.Starred):
            args.extend(iter_values(await run.eval(element.value, scope)))
        else:
            args.append(await run.eval(element, scope))
    kwargs: dict[str, object] = {}
    name = f"{callee(node)}()"
    for keyword in node.keywords:
        value = await run.eval(keyword.value, scope)
        if keyword.arg is None:
            for key, item in keywords(value).items():
                if key in kwargs:
                    raise TypeError(f"{name} got multiple values for keyword argument '{key}'")
                kwargs[key] = item
        else:
            if keyword.arg in kwargs:
                raise TypeError(f"{name} got multiple values for keyword argument '{keyword.arg}'")
            kwargs[keyword.arg] = value
    run.budget.step(size(args) + size(kwargs))  # *args and **kwargs copy what they were given
    return args, kwargs


def builds_data(function: object, chargeable: frozenset[int]) -> bool:
    """Whether a call was to a builtin, whose result is charged to the step budget."""
    target = function.__func__ if isinstance(function, MethodType) else function
    return id(target) in chargeable


def callee(node: ast.Call) -> str:
    function = node.func
    if isinstance(function, ast.Name):
        return function.id
    if isinstance(function, ast.Attribute):
        return function.attr
    return "function"


def keywords(mapping: object) -> dict[str, object]:
    """The ``**mapping`` of a call or a dict display: a mapping with string keys."""
    if not isinstance(mapping, Mapping):
        raise TypeError(f"argument after ** must be a mapping, not {type(mapping).__name__}")
    for key in mapping:
        if not isinstance(key, str):
            raise TypeError("keywords must be strings")
    return dict(mapping)


async def subscript(run: Interpreter, node: ast.expr, scope: Scope) -> object:
    assert isinstance(node, ast.Subscript)
    container = await run.eval(node.value, scope)
    index = await run.eval(node.slice, scope)
    result = cast("Any", container)[index]
    if isinstance(index, slice):
        run.budget.step(size(result))  # a slice copies what it takes
    return result


async def slice_value(run: Interpreter, node: ast.expr, scope: Scope) -> object:
    assert isinstance(node, ast.Slice)
    parts = [
        None if part is None else await run.eval(part, scope)
        for part in (node.lower, node.upper, node.step)
    ]
    return slice(*cast("list[int | None]", parts))


async def conditional_expression(run: Interpreter, node: ast.expr, scope: Scope) -> object:
    assert isinstance(node, ast.IfExp)
    chosen = node.body if await run.eval(node.test, scope) else node.orelse
    return await run.eval(chosen, scope)


async def boolean(run: Interpreter, node: ast.expr, scope: Scope) -> object:
    assert isinstance(node, ast.BoolOp)
    is_and = isinstance(node.op, ast.And)
    result: object = None
    for index, value_node in enumerate(node.values):
        result = await run.eval(value_node, scope)
        last = index == len(node.values) - 1
        if not last and bool(result) != is_and:
            return result
    return result


async def unary_expression(run: Interpreter, node: ast.expr, scope: Scope) -> object:
    assert isinstance(node, ast.UnaryOp)
    return UNARY[type(node.op)](await run.eval(node.operand, scope))


async def binary_expression(run: Interpreter, node: ast.expr, scope: Scope) -> object:
    assert isinstance(node, ast.BinOp)
    left = await run.eval(node.left, scope)
    return binary(run, node.op, left, await run.eval(node.right, scope))


async def comparison(run: Interpreter, node: ast.expr, scope: Scope) -> object:
    assert isinstance(node, ast.Compare)
    left = await run.eval(node.left, scope)
    for kind, comparator in zip(node.ops, node.comparators):
        right = await run.eval(comparator, scope)
        if not COMPARE[type(kind)](left, right):
            return False
        left = right
    return True


async def lambda_expression(run: Interpreter, node: ast.expr, scope: Scope) -> object:
    assert isinstance(node, ast.Lambda)
    return await make_function(run, node, scope)


async def starred(run: Interpreter, node: ast.expr, scope: Scope) -> object:
    # Unpacked by the call or display that contains it; there is nothing to evaluate alone.
    assert isinstance(node, ast.Starred)
    return await run.eval(node.value, scope)


async def comprehend(
    run: Interpreter,
    generators: Sequence[ast.comprehension],
    scope: Scope,
    emit: Callable[[Scope], Awaitable[None]],
) -> None:
    """Nested loops of a comprehension in a scope of their own; the first iterable is
    evaluated outside it, as Python does."""

    inner = Scope({}, depth=scope.depth, parent=scope, is_comprehension=True)
    first = iter_values(await run.eval(generators[0].iter, scope))

    async def loop(level: int, items: Iterator[object]) -> None:
        for item in items:
            run.budget.step()
            await bind(run, generators[level].target, item, inner)
            passed = True
            for condition in generators[level].ifs:
                if not await run.eval(condition, inner):
                    passed = False
                    break
            if not passed:
                continue
            if level + 1 < len(generators):
                await loop(
                    level + 1, iter_values(await run.eval(generators[level + 1].iter, inner))
                )
            else:
                await emit(inner)

    await loop(0, first)


async def list_comprehension(run: Interpreter, node: ast.expr, scope: Scope) -> object:
    assert isinstance(node, ast.ListComp)
    element = node.elt
    out: list[object] = []

    async def emit(inner: Scope) -> None:
        out.append(await run.eval(element, inner))

    await comprehend(run, node.generators, scope, emit)
    return out


async def set_comprehension(run: Interpreter, node: ast.expr, scope: Scope) -> object:
    assert isinstance(node, ast.SetComp)
    element = node.elt
    out: set[object] = set()

    async def emit(inner: Scope) -> None:
        out.add(await run.eval(element, inner))

    await comprehend(run, node.generators, scope, emit)
    return out


async def dict_comprehension(run: Interpreter, node: ast.expr, scope: Scope) -> object:
    assert isinstance(node, ast.DictComp)
    key_node, value_node = node.key, node.value
    out: dict[object, object] = {}

    async def emit(inner: Scope) -> None:
        out[await run.eval(key_node, inner)] = await run.eval(value_node, inner)

    await comprehend(run, node.generators, scope, emit)
    return out


async def generator_expression(run: Interpreter, node: ast.expr, scope: Scope) -> object:
    # Evaluated eagerly: elements may call tools, and a Python generator cannot await.
    assert isinstance(node, ast.GeneratorExp)
    element = node.elt
    items: list[object] = []

    async def emit(inner: Scope) -> None:
        items.append(await run.eval(element, inner))

    await comprehend(run, node.generators, scope, emit)
    return iter(items)


async def joined_string(run: Interpreter, node: ast.expr, scope: Scope) -> object:
    assert isinstance(node, ast.JoinedStr)
    parts: list[str] = []
    for value in node.values:
        if isinstance(value, ast.FormattedValue):
            parts.append(str(await formatted_value(run, value, scope)))
        else:
            assert isinstance(value, ast.Constant)
            parts.append(str(value.value))
    joined = "".join(parts)
    run.budget.step(size(joined))  # str() and repr() of a large value make a large string
    return joined


async def formatted_value(run: Interpreter, node: ast.expr, scope: Scope) -> object:
    assert isinstance(node, ast.FormattedValue)
    value = await run.eval(node.value, scope)
    if node.conversion == 115:
        value = str(value)
    elif node.conversion == 114:
        value = repr(value)
    elif node.conversion == 97:
        value = ascii(value)
    spec = "" if node.format_spec is None else await run.eval(node.format_spec, scope)
    if not isinstance(spec, str):
        raise TypeError("format spec must be str")
    for number in _NUMBERS.findall(spec):
        if int(number) > MAX_FORMAT_NUMBER:
            raise ValueError(f"format width or precision {number}{_TOO_LARGE}")
    rendered = format(value, spec)
    run.budget.step(size(rendered))  # a conversion or a wide spec builds a string
    return rendered


# ─── Dispatch ──────────────────────────────────────────────────────

STATEMENTS: Final[dict[type[ast.AST], StatementHandler]] = {
    ast.Assign: assign,
    ast.AnnAssign: annotated_assign,
    ast.AugAssign: augmented_assign,
    ast.Expr: expression_statement,
    ast.If: if_statement,
    ast.For: for_statement,
    ast.While: while_statement,
    ast.FunctionDef: function_def,
    ast.Return: return_statement,
    ast.Break: break_statement,
    ast.Continue: continue_statement,
    ast.Pass: pass_statement,
    ast.Try: try_statement,
    ast.Raise: raise_statement,
}

EXPRESSIONS: Final[dict[type[ast.AST], ExpressionHandler]] = {
    ast.Constant: constant,
    ast.Name: name,
    ast.Attribute: attribute,
    ast.Tuple: tuple_display,
    ast.List: list_display,
    ast.Set: set_display,
    ast.Dict: dict_display,
    ast.ListComp: list_comprehension,
    ast.SetComp: set_comprehension,
    ast.DictComp: dict_comprehension,
    ast.GeneratorExp: generator_expression,
    ast.BoolOp: boolean,
    ast.BinOp: binary_expression,
    ast.UnaryOp: unary_expression,
    ast.Compare: comparison,
    ast.Call: call,
    ast.Subscript: subscript,
    ast.Slice: slice_value,
    ast.IfExp: conditional_expression,
    ast.Lambda: lambda_expression,
    ast.JoinedStr: joined_string,
    ast.FormattedValue: formatted_value,
    ast.Starred: starred,
    ast.NamedExpr: named_expression,
}
