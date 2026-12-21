"""Code Mode builtin functions and the method whitelist (design §3.2, §3.8)."""

import builtins as python_builtins

import pytest

from cscode.core.codemode.builtins import (
    EXCEPTIONS,
    bind_method,
    function_table,
    method_table,
)
from cscode.core.codemode.values import UnknownMember


class FakeHost:
    """Stands in for the running interpreter: records logs, runs callbacks as plain functions."""

    def __init__(self) -> None:
        self.logs: list[str] = []
        self.calls = 0
        self.charges: list[int] = []

    def log(self, text: str) -> None:
        self.logs.append(text)

    def charge(self, count: int) -> None:
        self.charges.append(max(count, 0))

    async def call(self, function, /, *args, **kwargs):  # type: ignore[no-untyped-def]
        self.calls += 1
        return function(*args, **kwargs)


# ─── Function whitelist ─────────────────────────────────────────────


def test_function_whitelist_is_exactly_the_designed_set() -> None:
    assert set(function_table(FakeHost())) == {
        "len",
        "range",
        "enumerate",
        "zip",
        "sorted",
        "reversed",
        "min",
        "max",
        "sum",
        "any",
        "all",
        "abs",
        "round",
        "int",
        "float",
        "str",
        "bool",
        "list",
        "dict",
        "set",
        "tuple",
        "isinstance",
        "print",
        "json",
    }


def test_no_escape_hatch_is_in_the_table() -> None:
    names = set(function_table(FakeHost()))

    assert (
        not {
            "eval",
            "exec",
            "compile",
            "open",
            "input",
            "breakpoint",
            "help",
            "getattr",
            "setattr",
            "delattr",
            "globals",
            "locals",
            "vars",
            "__import__",
            "dir",
            "type",
            "object",
            "super",
            "format",
            "memoryview",
            "bytearray",
            "map",
            "filter",
        }
        & names
    )


def test_pure_builtins_are_the_real_ones() -> None:
    table = function_table(FakeHost())

    for name in (
        "len",
        "enumerate",
        "zip",
        "reversed",
        "any",
        "all",
        "abs",
        "round",
        "int",
        "float",
        "str",
        "bool",
        "list",
        "dict",
        "set",
        "tuple",
        "isinstance",
    ):
        assert table[name] is getattr(python_builtins, name), name


def test_range_is_python_s_range_up_to_a_cap() -> None:
    table = function_table(FakeHost())

    assert list(table["range"](3)) == [0, 1, 2]
    assert list(table["range"](2, 10, 3)) == [2, 5, 8]
    with pytest.raises(ValueError, match="too large"):
        table["range"](10**9)
    with pytest.raises(ValueError, match="too large"):
        table["range"](0, -(10**9), -1)


def test_sum_refuses_to_concatenate_sequences() -> None:
    # sum(list_of_lists, []) is quadratic inside CPython: one call, with no step to stop it.
    table = function_table(FakeHost())

    assert table["sum"]([1, 2], 10) == 13
    with pytest.raises(TypeError, match="list"):
        table["sum"]([[1]] * 1000, [])
    with pytest.raises(TypeError):
        table["sum"](["a", "b"], "")


async def test_print_writes_one_line_to_the_logs() -> None:
    host = FakeHost()

    await function_table(host)["print"](1, "a", None, sep="|")

    assert host.logs == ["1|a|None\n"]


async def test_print_honours_end() -> None:
    host = FakeHost()

    await function_table(host)["print"]("x", end="")

    assert host.logs == ["x"]


async def test_print_refuses_to_write_anywhere_else() -> None:
    with pytest.raises(TypeError):
        await function_table(FakeHost())["print"]("x", file=None)


# ─── Builtins that call back into the script ────────────────────────


async def test_sorted_awaits_the_script_key_for_every_item() -> None:
    host = FakeHost()

    result = await function_table(host)["sorted"](
        [{"n": 2}, {"n": 3}, {"n": 1}], key=lambda i: i["n"]
    )

    assert result == [{"n": 1}, {"n": 2}, {"n": 3}]
    assert host.calls == 3


async def test_sorted_is_stable_and_reverses_without_comparing_items() -> None:
    table = function_table(FakeHost())

    tied = [{"n": 1, "i": "a"}, {"n": 1, "i": "b"}, {"n": 0, "i": "c"}]
    assert await table["sorted"](tied, key=lambda item: item["n"]) == [
        {"n": 0, "i": "c"},
        {"n": 1, "i": "a"},
        {"n": 1, "i": "b"},
    ]
    assert await table["sorted"](tied, key=lambda item: item["n"], reverse=True) == [
        {"n": 1, "i": "a"},
        {"n": 1, "i": "b"},
        {"n": 0, "i": "c"},
    ]


async def test_sorted_without_a_key_is_the_usual_sort() -> None:
    assert await function_table(FakeHost())["sorted"](["b", "a"], reverse=True) == ["b", "a"]


async def test_min_and_max_accept_a_key() -> None:
    table = function_table(FakeHost())
    items = [{"n": 2}, {"n": 3}, {"n": 1}]

    assert await table["min"](items, key=lambda item: item["n"]) == {"n": 1}
    assert await table["max"](items, key=lambda item: item["n"]) == {"n": 3}
    assert await table["min"]([3, 1, 2]) == 1


async def test_min_of_nothing_returns_the_default() -> None:
    assert (
        await function_table(FakeHost())["min"]([], key=lambda item: item, default="none") == "none"
    )


# ─── json ───────────────────────────────────────────────────────────


def test_json_dumps_compactly_and_loads_back() -> None:
    json = function_table(FakeHost())["json"]

    text = json.member("dumps")({"a": [1, "é"]})
    assert text == '{"a":[1,"é"]}'
    assert json.member("loads")(text) == {"a": [1, "é"]}


# ─── Method whitelist ───────────────────────────────────────────────

METHOD_NAMES = {
    str: {
        "upper",
        "lower",
        "title",
        "capitalize",
        "casefold",
        "swapcase",
        "strip",
        "lstrip",
        "rstrip",
        "split",
        "rsplit",
        "splitlines",
        "join",
        "replace",
        "startswith",
        "endswith",
        "find",
        "rfind",
        "index",
        "rindex",
        "count",
        "isdigit",
        "isalpha",
        "isalnum",
        "isnumeric",
        "isdecimal",
        "isspace",
        "islower",
        "isupper",
        "istitle",
        "isascii",
        "partition",
        "rpartition",
        "removeprefix",
        "removesuffix",
    },  # fmt: skip
    list: {
        "append",
        "extend",
        "insert",
        "remove",
        "pop",
        "clear",
        "index",
        "count",
        "sort",
        "reverse",
        "copy",
    },
    dict: {
        "get",
        "keys",
        "values",
        "items",
        "pop",
        "popitem",
        "setdefault",
        "update",
        "clear",
        "copy",
    },
    set: {
        "add",
        "discard",
        "remove",
        "pop",
        "clear",
        "copy",
        "union",
        "intersection",
        "difference",
        "symmetric_difference",
        "issubset",
        "issuperset",
        "isdisjoint",
        "update",
        "intersection_update",
        "difference_update",
        "symmetric_difference_update",
    },  # fmt: skip
    tuple: {"count", "index"},
}


def test_method_whitelist_is_exactly_the_designed_table() -> None:
    table = method_table(FakeHost())

    assert set(table) == set(METHOD_NAMES)
    for value_type, names in METHOD_NAMES.items():
        assert set(table[value_type]) == names, value_type.__name__


def test_str_methods_exclude_the_escapes_and_the_unbounded_paddings() -> None:
    # "{0.__class__.__init__.__globals__}".format(x) walks attributes inside CPython,
    # where the AST check cannot see them. f-strings are parsed as Attribute nodes and are safe.
    # zfill/ljust/rjust/center/expandtabs build a string of any width in one step.
    assert not {
        "format",
        "format_map",
        "maketrans",
        "encode",
        "zfill",
        "rjust",
        "ljust",
        "center",
        "expandtabs",
    } & set(method_table(FakeHost())[str])


def test_methods_are_the_real_ones() -> None:
    table = method_table(FakeHost())

    assert table[str]["upper"] is str.upper
    assert table[dict]["keys"] is dict.keys
    assert table[set]["add"] is set.add


def test_bind_method_binds_a_whitelisted_method_without_getattr() -> None:
    assert bind_method("abc", "upper")() == "ABC"
    assert bind_method({"a": 1}, "get")("b", 0) == 0
    assert bind_method([3, 1], "count")(3) == 1


@pytest.mark.parametrize("value", [1, 1.5, None, True, dict, len, range(3), (b"a").upper()])
def test_bind_method_refuses_types_outside_the_table(value: object) -> None:
    with pytest.raises(UnknownMember) as excinfo:
        bind_method(value, "anything")

    assert type(value).__name__ in excinfo.value.message
    assert "'anything'" in excinfo.value.message


def test_bind_method_refuses_a_name_outside_the_table() -> None:
    with pytest.raises(UnknownMember) as excinfo:
        bind_method("x", "format")

    assert excinfo.value.message == "str has no method 'format' in Code Mode"


def test_exception_names_are_the_common_ones_and_all_catchable() -> None:
    assert set(EXCEPTIONS) == {
        "Exception",
        "ValueError",
        "TypeError",
        "KeyError",
        "IndexError",
        "AttributeError",
        "NameError",
        "ArithmeticError",
        "ZeroDivisionError",
        "OverflowError",
        "LookupError",
        "RuntimeError",
        "StopIteration",
    }
    assert all(issubclass(cls, Exception) for cls in EXCEPTIONS.values())
