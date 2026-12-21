"""Code Mode's builtin functions and its method whitelist (design §3.2, §3.8).

A script reaches nothing here that was not listed. Attribute access on a value goes
through :func:`bind_method`, which binds a function from :data:`METHODS` to the value;
there is no ``getattr`` and no inheritance lookup.

``str.format`` and ``str.format_map`` are deliberately absent: ``"{0.__class__}"``
walks attributes inside CPython, where the AST check cannot see them.
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable, Iterable, Mapping
from functools import partial
from operator import gt, lt
from types import MethodType
from typing import Any, Final, Protocol, Union, cast

from cscode.core.codemode.values import Facade, UnknownMember

Builtin = Union[Callable[..., object], Facade]
MethodTable = Mapping[type, Mapping[str, Callable[..., object]]]


class Host(Protocol):
    """What the builtins that call back into the script need from the running interpreter."""

    def log(self, text: str) -> None: ...

    def charge(self, count: int) -> None:
        """Steps for data a builtin built in place: what a mutator added to its receiver."""
        ...

    def call(self, function: object, /, *args: object, **kwargs: object) -> Awaitable[object]: ...


_PURE: Final[dict[str, Callable[..., object]]] = {
    "len": len,
    "enumerate": enumerate,
    "zip": zip,
    "reversed": reversed,
    "any": any,
    "all": all,
    "abs": abs,
    "round": round,
    "int": int,
    "float": float,
    "str": str,
    "bool": bool,
    "list": list,
    "dict": dict,
    "set": set,
    "tuple": tuple,
    "isinstance": isinstance,
}
"""The builtins that are Python's own, with no reference to the script."""

EXCEPTIONS: Final[dict[str, type[Exception]]] = {
    "Exception": Exception,
    "ValueError": ValueError,
    "TypeError": TypeError,
    "KeyError": KeyError,
    "IndexError": IndexError,
    "AttributeError": AttributeError,
    "NameError": NameError,
    "ArithmeticError": ArithmeticError,
    "ZeroDivisionError": ZeroDivisionError,
    "OverflowError": OverflowError,
    "LookupError": LookupError,
    "RuntimeError": RuntimeError,
    "StopIteration": StopIteration,
}
"""Names a script may use in ``raise`` and ``except``. Budget errors are not among them."""

METHODS: Final[dict[type, dict[str, Callable[..., object]]]] = {
    str: {
        "upper": str.upper,
        "lower": str.lower,
        "title": str.title,
        "capitalize": str.capitalize,
        "casefold": str.casefold,
        "swapcase": str.swapcase,
        "strip": str.strip,
        "lstrip": str.lstrip,
        "rstrip": str.rstrip,
        "split": str.split,
        "rsplit": str.rsplit,
        "splitlines": str.splitlines,
        "join": str.join,
        "replace": str.replace,
        "startswith": str.startswith,
        "endswith": str.endswith,
        "find": str.find,
        "rfind": str.rfind,
        "index": str.index,
        "rindex": str.rindex,
        "count": str.count,
        "isdigit": str.isdigit,
        "isalpha": str.isalpha,
        "isalnum": str.isalnum,
        "isnumeric": str.isnumeric,
        "isdecimal": str.isdecimal,
        "isspace": str.isspace,
        "islower": str.islower,
        "isupper": str.isupper,
        "istitle": str.istitle,
        "isascii": str.isascii,
        "partition": str.partition,
        "rpartition": str.rpartition,
        "removeprefix": str.removeprefix,
        "removesuffix": str.removesuffix,
    },
    list: {
        "append": list.append,
        "extend": list.extend,
        "insert": list.insert,
        "remove": list.remove,
        "pop": list.pop,
        "clear": list.clear,
        "index": list.index,
        "count": list.count,
        "reverse": list.reverse,
        "copy": list.copy,
    },
    dict: {
        "get": dict.get,
        "keys": dict.keys,
        "values": dict.values,
        "items": dict.items,
        "pop": dict.pop,
        "popitem": dict.popitem,
        "setdefault": dict.setdefault,
        "update": dict.update,
        "clear": dict.clear,
        "copy": dict.copy,
    },
    set: {
        "add": set.add,
        "discard": set.discard,
        "remove": set.remove,
        "pop": set.pop,
        "clear": set.clear,
        "copy": set.copy,
        "union": set.union,
        "intersection": set.intersection,
        "difference": set.difference,
        "symmetric_difference": set.symmetric_difference,
        "issubset": set.issubset,
        "issuperset": set.issuperset,
        "isdisjoint": set.isdisjoint,
        "update": set.update,
        "intersection_update": set.intersection_update,
        "difference_update": set.difference_update,
        "symmetric_difference_update": set.symmetric_difference_update,
    },
    tuple: {"count": tuple.count, "index": tuple.index},
}

_MISSING: Final = object()
"""Marks an omitted ``default`` in :func:`_extreme`."""


def described_names() -> tuple[str, ...]:
    """Every name the instructions should list: the builtins and ``json``'s members, sorted.

    Read off the table itself, so the list cannot drift from what a script can call.
    """
    functions = function_table(cast("Host", None))  # only the keys are read; the host is never used
    names = {name for name, item in functions.items() if not isinstance(item, Facade)}
    return tuple(sorted({*names, "json.dumps", "json.loads"}))


def function_table(host: Host) -> dict[str, Builtin]:
    """The builtin functions for one run: Python's own plus the guarded and the host-bound.

    ``print``, ``sorted``, ``min`` and ``max`` are bound to ``host`` because they write to
    the logs or call script functions; ``range`` and ``sum`` are guarded.
    """
    return {
        **_PURE,
        "range": _range,
        "sum": _sum,
        "print": partial(_print, host),
        "sorted": partial(_sorted, host),
        "min": partial(_extreme, host, lt),
        "max": partial(_extreme, host, gt),
        "json": _JSON,
    }


def method_table(host: Host) -> dict[type, dict[str, Callable[..., object]]]:
    """The method whitelist for one run: :data:`METHODS` plus the host-bound ones.

    ``list.sort`` calls script functions and ``list.extend``, ``dict.update`` and
    set's four ``*_update`` methods charge what they build: they return ``None``,
    so the growth of their receiver is the only place their cost can be seen.
    """
    return {
        **METHODS,
        list: {**METHODS[list], "sort": partial(_list_sort, host), "extend": partial(_extend, host)},
        dict: {**METHODS[dict], "update": partial(_dict_update, host)},
        set: {
            **METHODS[set],
            "update": partial(_update, host),
            "intersection_update": partial(_shrink, host, set.intersection_update),
            "difference_update": partial(_shrink, host, set.difference_update),
            "symmetric_difference_update": partial(_symmetric_update, host),
        },
    }


def bind_method(value: object, name: str, methods: MethodTable = METHODS) -> Callable[..., object]:
    """The whitelisted method ``name`` bound to ``value``.

    Raises:
        UnknownMember: when the value's type is not in the table, or the name is not
            listed for it.
    """
    table = methods.get(type(value))
    if table is None or name not in table:
        raise UnknownMember(
            f"{type(value).__name__} has no method {name!r} in Code Mode", owner=None, name=name
        )
    return MethodType(table[name], value)


async def _print(host: Host, *values: object, sep: str = " ", end: str = "\n") -> None:
    host.log(sep.join(str(value) for value in values) + end)


async def _sorted(
    host: Host, iterable: Iterable[object], *, key: object = None, reverse: bool = False
) -> list[object]:
    items = list(iterable)
    if key is None:
        return cast("list[object]", sorted(cast("list[Any]", items), reverse=reverse))
    # Sort indices by key so equal keys keep their order and the items are never compared.
    keys: list[Any] = [await host.call(key, item) for item in items]
    order = sorted(range(len(items)), key=keys.__getitem__, reverse=reverse)
    return [items[index] for index in order]


async def _list_sort(
    host: Host, items: list[object], *, key: object = None, reverse: bool = False
) -> None:
    items[:] = await _sorted(host, items, key=key, reverse=reverse)


# The in-place bulk methods return None, so the growth of their receiver is the
# only measure of what they built; it is charged like any bulk result would be.
async def _extend(host: Host, items: list[object], iterable: Iterable[object]) -> None:
    before = len(items)
    items.extend(iterable)
    host.charge(len(items) - before)


async def _dict_update(
    host: Host, target: dict[object, object], other: object = (), **kwargs: object
) -> None:
    before = len(target)
    # `other` is whatever dict.update accepts: a mapping, pairs, or nothing.
    target.update(cast("Any", other), **kwargs)
    host.charge(len(target) - before)


async def _update(host: Host, target: set[object], *others: Iterable[object]) -> None:
    before = len(target)
    target.update(*others)
    host.charge(len(target) - before)


async def _shrink(
    host: Host,
    update: Callable[..., None],
    target: set[object],
    *others: Iterable[object]
) -> None:
    # intersection_update and difference_update only remove members; what they
    # walk was charged where it was built, and the clock stops a long walk.
    before = len(target)
    update(target, *others)
    host.charge(len(target) - before)


async def _symmetric_update(host: Host, target: set[object], other: Iterable[object]) -> None:
    before = len(target)
    target.symmetric_difference_update(other)
    host.charge(len(target) - before)


async def _extreme(
    host: Host,
    better: Callable[[Any, Any], bool],
    iterable: Iterable[object],
    *,
    key: object = None,
    default: object = _MISSING,
) -> object:
    """``min`` when ``better`` is ``lt``, ``max`` when it is ``gt``. Ties keep the first item."""
    items = list(iterable)
    if not items:
        if default is _MISSING:
            # Intentional: Python's own message, so the script sees what it would outside Code Mode.
            raise ValueError(f"{'min' if better is lt else 'max'}() arg is an empty sequence")
        return default
    if key is None:
        return (min if better is lt else max)(cast("list[Any]", items))
    best, best_key = 0, await host.call(key, items[0])
    for index in range(1, len(items)):
        candidate = await host.call(key, items[index])
        if better(candidate, best_key):
            best, best_key = index, candidate
    return items[best]


def _dumps(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


_JSON: Final = Facade("json", {"dumps": _dumps, "loads": json.loads})

MAX_RANGE: Final = 10_000_000
"""Longest ``range`` a script may build. A longer one would let one C-level consumer such
as ``sum()`` or ``list()`` hold the event loop for a long time inside a single step."""


def _range(start: int, /, stop: int | None = None, step: int = 1) -> range:
    """Python's ``range``, refused when it is longer than :data:`MAX_RANGE`."""
    result = range(start) if stop is None else range(start, stop, step)
    if len(result) > MAX_RANGE:
        raise ValueError(f"range of {len(result)} items is too large for Code Mode")
    return result


def _sum(iterable: Iterable[object], start: object = 0) -> object:
    """Python's ``sum``, without its way to concatenate sequences: that is quadratic inside
    CPython, in one step that no budget can interrupt."""
    if isinstance(start, (str, bytes, list, tuple, dict, set)):
        kind = type(start).__name__
        raise TypeError(f"sum() can't sum {kind}s in Code Mode; build the result in a loop")
    return cast("Callable[..., object]", sum)(iterable, start)
