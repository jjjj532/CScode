"""The Code Mode interpreter (design §3.2, §3.4, §3.9): running the allowed language."""

import asyncio

import pytest

from cscode.core.codemode.analysis import ALLOWED_EXPRESSIONS, ALLOWED_STATEMENTS
from cscode.core.codemode.diagnostic import DiagnosticKind as Kind
from cscode.core.codemode.interpreter import Interpreter
from cscode.core.codemode.limits import Budget, Limits


async def run(source: str, **limits: int) -> object:
    return await Interpreter(Budget(Limits(**limits))).run(source)


def interpreter(clock=None):  # type: ignore[no-untyped-def]
    return Interpreter(Budget(Limits(max_steps=10**9), clock=clock or (lambda: 0.0)))


# ─── Dispatch ──────────────────────────────────────────────────────


def test_every_allowed_node_has_a_handler_and_nothing_else_does() -> None:
    assert set(interpreter().statement_handlers) == ALLOWED_STATEMENTS
    assert set(interpreter().expression_handlers) == ALLOWED_EXPRESSIONS


# ─── Result and logs ───────────────────────────────────────────────


async def test_an_empty_program_has_no_result() -> None:
    result = await run("")

    assert (result.ok, result.value, result.logs, result.truncated) == (True, None, (), False)


async def test_the_last_top_level_expression_is_the_result() -> None:
    assert (await run("x = 1\nx + 1")).value == 2


async def test_an_assignment_is_not_a_result() -> None:
    assert (await run("x = 1")).value is None


async def test_an_expression_inside_a_function_is_not_a_result() -> None:
    assert (await run("def f():\n    42\nf()\n7")).value == 7


async def test_an_expression_inside_a_top_level_block_is_a_result() -> None:
    assert (await run("x = 1\nif x:\n    x + 1")).value == 2


async def test_a_tuple_result_is_a_list() -> None:
    assert (await run("(1, (2, 3))")).value == [1, [2, 3]]


async def test_print_goes_to_the_logs_and_not_the_result() -> None:
    result = await run("print('a', 1, sep='|', end='!')")

    assert (result.value, result.logs) == (None, ("a|1!",))


async def test_output_over_the_byte_budget_is_truncated_and_reported() -> None:
    result = await run("print('x' * 100)", max_output_bytes=10)

    assert result.truncated
    assert result.warnings[0].kind == Kind.TRUNCATED
    assert len("".join(result.logs).encode()) <= 10


async def test_a_run_leaves_nothing_behind_for_the_next_one() -> None:
    same = Interpreter(Budget(Limits()))

    assert (await same.run("len = 5\nlen")).value == 5
    assert (await same.run("len([1])")).value == 1


# ─── Statements ────────────────────────────────────────────────────

STATEMENT_CASES = [
    ("starred unpacking", "a, *b = [1, 2, 3]\nb", [2, 3]),
    ("subscript assignment", "d = {}\nd['k'] = 1\nd", {"k": 1}),
    ("annotated assignment", "x: int = 5\nx", 5),
    ("augmented assignment", "x = 1\nx += 2\nx", 3),
    ("augmented assignment keeps the list", "xs = [1]\nxs += [2]\nxs", [1, 2]),
    (
        "if elif else",
        "x = 3\nif x == 1:\n    'one'\nelif x == 3:\n    'three'\nelse:\n    'other'",
        "three",
    ),
    ("else branch", "x = 9\nif x == 1:\n    'one'\nelse:\n    'other'", "other"),
    (
        "for break continue",
        "out = []\nfor i in range(6):\n    if i == 1:\n        continue\n    if i == 4:\n        break\n    out.append(i)\nelse:\n    out.append('else')\nout",
        [0, 2, 3],
    ),
    (
        "for else",
        "out = []\nfor i in range(2):\n    out.append(i)\nelse:\n    out.append('else')\nout",
        [0, 1, "else"],
    ),
    ("for over a dict and a string", "[list({'a': 1}), [c for c in 'ab']]", [["a"], ["a", "b"]]),
    ("while", "i = 0\nwhile i < 3:\n    i += 1\ni", 3),
    (
        "all parameter kinds",
        "def f(a, b=1, *args, c, d=2, **kw):\n    return a + b + c + d + sum(args) + kw['e']\nf(1, 2, 3, c=4, d=5, e=6)",
        21,
    ),
    (
        "closure",
        "def outer():\n    x = 1\n    def inner():\n        return x\n    return inner()\nouter()",
        1,
    ),
    ("recursion", "def fib(n):\n    return n if n < 2 else fib(n - 1) + fib(n - 2)\nfib(10)", 55),
    (
        "defaults are evaluated once at the definition",
        "def f(a, acc=[]):\n    acc.append(a)\n    return acc\nf(1)\nf(2)",
        [1, 2],
    ),
    ("lambda", "f = lambda a, b=2: a * b\nf(3) + f(3, 4)", 18),
    (
        "star-args and double-star-kwargs",
        "def f(*a, **k):\n    return (a, k)\nf(*[1, 2], **{'x': 1})",
        [[1, 2], {"x": 1}],
    ),
    (
        "try else finally",
        "log = []\ntry:\n    log.append('body')\nexcept ValueError:\n    log.append('handler')\nelse:\n    log.append('else')\nfinally:\n    log.append('finally')\nlog",
        ["body", "else", "finally"],
    ),
    (
        "except as with a tuple of types",
        "try:\n    raise KeyError('k')\nexcept (ValueError, KeyError) as e:\n    str(e)",
        "'k'",
    ),
    (
        "bare raise re-raises the exception being handled",
        "try:\n    try:\n        raise ValueError('x')\n    except ValueError:\n        raise\nexcept ValueError as e:\n    str(e)",
        "x",
    ),
    (
        "raise from",
        "try:\n    raise ValueError('b') from KeyError('a')\nexcept ValueError:\n    'ok'",
        "ok",
    ),
    (
        "an error in a handler propagates",
        "try:\n    raise ValueError('a')\nexcept ValueError:\n    raise TypeError('b')",
        None,
    ),
]


@pytest.mark.parametrize(
    ("construct", "source", "expected"),
    STATEMENT_CASES,
    ids=[construct for construct, _, _ in STATEMENT_CASES],
)
async def test_statement(construct: str, source: str, expected: object) -> None:
    result = await run(source)

    if expected is None:
        assert not result.ok
    else:
        assert result.value == expected, result


async def test_finally_runs_on_return() -> None:
    result = await run(
        "def f():\n    try:\n        return 1\n    finally:\n        print('fin')\nf()"
    )

    assert (result.value, result.logs) == (1, ("fin\n",))


async def test_the_handler_variable_is_released_afterwards() -> None:
    result = await run("try:\n    raise ValueError('x')\nexcept ValueError as e:\n    pass\ne")

    assert not result.ok and "NameError" in result.error.message


@pytest.mark.parametrize(
    ("call", "complaint"),
    [
        ("f(1, a=2)", "multiple values for argument 'a'"),
        ("f()", "missing 1 required positional argument: 'a'"),
        ("f(b=1)", "unexpected keyword argument 'b'"),
        ("f(**{1: 2})", "keywords must be strings"),
        ("f(*5)", "is not iterable"),
    ],
)
async def test_argument_errors_read_like_python_s(call: str, complaint: str) -> None:
    result = await run("def f(a):\n    return a\n" + call)

    assert not result.ok
    assert "TypeError" in result.error.message and complaint in result.error.message


async def test_a_stray_break_is_not_caught_and_names_the_problem() -> None:
    result = await run("try:\n    break\nexcept Exception:\n    pass")

    assert not result.ok
    assert "outside loop" in result.error.message


# ─── Expressions ───────────────────────────────────────────────────

EXPRESSION_CASES = [
    ("arithmetic", "1 + 2 * 3 - 4 / 2", 5.0),
    ("floor division and modulo", "(7 // 2, 7 % 3)", [3, 1]),
    ("power and shift", "(2 ** 10, 1 << 4)", [1024, 16]),
    ("unary operators", "(~5, -3, +4, not 0)", [-6, -3, 4, True]),
    ("concatenation", "('a' + 'b', [1] + [2])", ["ab", [1, 2]]),
    ("comparison chain", "(1 < 2 < 3, 1 < 2 > 3)", [True, False]),
    ("membership", "(3 in [1, 2, 3], 'k' not in {'a': 1}, 'a' in 'cat')", [True, True, True]),
    ("identity", "a = []\nb = []\n(a is a, a is not b)", [True, True]),
    ("boolean operators return an operand", "(0 or 'x', 1 and 2, '' or None)", ["x", 2, None]),
    ("a builtin is a value", "f = len\nf('abc')", 3),
    ("slice", "'abcdefgh'[2:5]", "cde"),
    ("slice with a step", "'abc'[::-1]", "cba"),
    ("negative index", "[1, 2, 3][-1]", 3),
    ("conditional expression", "'yes' if 1 > 0 else 'no'", "yes"),
    (
        "f-string with conversion and a dynamic width",
        "name = 'x'\nwidth = 5\nf'{name!r:>{width}}'",
        "  'x'",
    ),
    ("f-string with an expression", "f'{1 + 1}={\"a\"!s}'", "2=a"),
    ("starred displays", "a = [1]\nb = [2]\n[*a, *b]", [1, 2]),
    ("dict unpacking", "{**{'a': 1}, 'b': 2}", {"a": 1, "b": 2}),
    ("walrus", "if (n := 2) > 1:\n    pass\nn", 2),
    ("walrus in a comprehension binds outside it", "[(y := i) for i in range(3)]\ny", 2),
    ("list comprehension", "[i * i for i in range(4)]", [0, 1, 4, 9]),
    ("set comprehension", "sorted({i % 2 for i in range(4)})", [0, 1]),
    ("dict comprehension", "{str(i): i * 2 for i in range(2)}", {"0": 0, "1": 2}),
    ("nested comprehension", "[[j for j in range(i)] for i in range(3)]", [[], [0], [0, 1]]),
    ("comprehension with a condition", "[i for i in range(10) if i % 3 == 0]", [0, 3, 6, 9]),
    ("generator expression", "sum(i * i for i in range(4))", 14),
    (
        "sorted with a script key",
        "sorted([{'n': 2}, {'n': 1}], key=lambda item: item['n'])",
        [{"n": 1}, {"n": 2}],
    ),
    ("min and max with a key", "(min([3, 1], key=str), max([3, 1], key=str))", [1, 3]),
    (
        "list.sort with a key",
        "xs = [[2, 'b'], [1, 'a']]\nxs.sort(key=lambda row: row[1])\nxs",
        [[1, "a"], [2, "b"]],
    ),
    ("methods", "('a b'.split(), 'a'.upper(), ','.join(['x', 'y']))", [["a", "b"], "A", "x,y"]),
    ("isinstance", "isinstance(ValueError('a'), Exception)", True),
    ("json", "(json.dumps({'a': [1, 'é']}), json.loads('[1, 2]'))", ['{"a":[1,"é"]}', [1, 2]]),
]


@pytest.mark.parametrize(
    ("construct", "source", "expected"),
    EXPRESSION_CASES,
    ids=[construct for construct, _, _ in EXPRESSION_CASES],
)
async def test_expression(construct: str, source: str, expected: object) -> None:
    result = await run(source)

    assert result.value == expected, result


async def test_a_generator_expression_is_evaluated_eagerly_and_consumed_once() -> None:
    assert (await run("g = (i for i in range(3))\nsum(g) + sum(g)")).value == 3


async def test_a_comprehension_variable_does_not_leak() -> None:
    result = await run("[i for i in range(3)]\ni")

    assert not result.ok and "NameError" in result.error.message


async def test_an_annotation_is_not_evaluated() -> None:
    assert (await run("x: NotDefinedAnywhere = 1\nx")).value == 1


async def test_a_script_may_shadow_a_builtin_in_its_own_scope() -> None:
    assert (await run("def f():\n    len = 'mine'\n    return len\n(len([1]), f())")).value == [
        1,
        "mine",
    ]


async def test_printing_a_function_shows_its_name_and_nothing_else() -> None:
    result = await run("def f():\n    pass\n[str(f), str(lambda: 1), str(json)]")

    assert result.value == ["<function f>", "<function <lambda>>", "<json>"]


# ─── Globals ───────────────────────────────────────────────────────


async def test_the_session_id_and_bindings_are_globals() -> None:
    async def seven() -> int:
        return 7

    it = Interpreter(
        Budget(Limits()), bindings={"greet": lambda: "hi", "seven": seven}, session_id="s-1"
    )

    result = await it.run("session_id + ' ' + greet()")
    assert result.value == "s-1 hi"
    assert (await it.run("seven() + 1")).value == 8


# ─── Failures ──────────────────────────────────────────────────────

FAILURE_CASES = [
    ("a syntax error", "def f(:", Kind.PARSE_ERROR, "not valid Python", 1),
    (
        "an unsupported construct",
        "a = 1\nimport os",
        Kind.UNSUPPORTED_SYNTAX,
        "import statement",
        2,
    ),
    (
        "an undefined name",
        "nope",
        Kind.EXECUTION_FAILURE,
        "NameError: name 'nope' is not defined",
        1,
    ),
    ("a runtime error", "a = 1\nb = a / 0", Kind.EXECUTION_FAILURE, "ZeroDivisionError", 2),
    ("a raised error", "raise ValueError('x')", Kind.EXECUTION_FAILURE, "ValueError: x", 1),
    ("an index error", "[1, 2][5]", Kind.EXECUTION_FAILURE, "IndexError", 1),
    (
        "an unknown method",
        "x = 5\nx.upper()",
        Kind.EXECUTION_FAILURE,
        "AttributeError: int has no method 'upper' in Code Mode",
        2,
    ),
    (
        "an unknown facade member",
        "json.nope",
        Kind.EXECUTION_FAILURE,
        "AttributeError: json has no member 'nope'",
        1,
    ),
    (
        "str.format",
        "'{}'.format",
        Kind.EXECUTION_FAILURE,
        "str has no method 'format' in Code Mode",
        1,
    ),
    (
        "a method on a class",
        "dict.keys",
        Kind.EXECUTION_FAILURE,
        "type has no method 'keys' in Code Mode",
        1,
    ),
    (
        "an error deep inside a function",
        "def f():\n    return 1 / 0\n\nf()",
        Kind.EXECUTION_FAILURE,
        "ZeroDivisionError",
        2,
    ),
    ("a result that is not plain data", "range(3)", Kind.INVALID_DATA_VALUE, "range", 1),
    ("int dict keys in the result", "{1: 2}", Kind.INVALID_DATA_VALUE, "keyed by int", 1),
    ("a function as the result", "print", Kind.INVALID_DATA_VALUE, "a function", 1),
]


@pytest.mark.parametrize(
    ("case", "source", "kind", "fragment", "line"),
    FAILURE_CASES,
    ids=[case for case, *_ in FAILURE_CASES],
)
async def test_failure(case: str, source: str, kind: Kind, fragment: str, line: int) -> None:
    result = await run(source)

    assert not result.ok
    assert result.error.kind == kind
    assert fragment in result.error.message
    assert result.error.location.line == line


async def test_runtime_errors_are_catchable_with_their_own_class_or_exception() -> None:
    assert (await run("try:\n    1 / 0\nexcept ZeroDivisionError:\n    'caught'")).value == "caught"
    assert (await run("try:\n    nope\nexcept Exception:\n    'caught'")).value == "caught"
    assert (await run("try:\n    int('x')\nexcept ValueError as e:\n    str(e)")).value == (
        "invalid literal for int() with base 10: 'x'"
    )


async def test_a_guarded_error_is_catchable_too() -> None:
    assert (await run("try:\n    'x' * 10**9\nexcept ValueError:\n    'caught'")).value == "caught"


# ─── Budgets: never catchable ──────────────────────────────────────

SWALLOW = "try:\n{}\nexcept Exception:\n    pass"


async def test_a_loop_that_never_awaits_stops_at_the_step_limit() -> None:
    result = await run("while True:\n    pass", max_steps=50)

    assert result.error.kind == Kind.STEP_LIMIT_EXCEEDED


async def test_the_step_limit_cannot_be_swallowed() -> None:
    result = await run(SWALLOW.format("    while True:\n        pass"), max_steps=50)

    assert result.error.kind == Kind.STEP_LIMIT_EXCEEDED


async def test_the_clock_stops_a_loop_that_never_awaits() -> None:
    now = [0.0]
    budget = Budget(Limits(timeout_ms=1000), clock=lambda: now[0])
    now[0] = 100.0

    result = await Interpreter(budget).run("while True:\n    pass")

    assert result.error.kind == Kind.TIMEOUT_EXCEEDED


async def test_a_slow_await_is_stopped_by_the_timeout() -> None:
    async def slow() -> int:
        await asyncio.sleep(0.3)
        return 1

    budget = Budget(Limits(timeout_ms=40))
    it = Interpreter(budget, bindings={"slow": slow})

    result = await it.run("slow()")

    assert result.error.kind == Kind.TIMEOUT_EXCEEDED
    assert (await Interpreter(Budget(Limits()), bindings={"slow": slow}).run("slow()")).value == 1


async def test_the_timeout_cannot_be_swallowed() -> None:
    async def slow() -> int:
        await asyncio.sleep(0.3)
        return 1

    it = Interpreter(Budget(Limits(timeout_ms=40)), bindings={"slow": slow})

    result = await it.run(SWALLOW.format("    slow()"))

    assert result.error.kind == Kind.TIMEOUT_EXCEEDED


async def test_runaway_recursion_stops_at_the_call_depth_limit() -> None:
    result = await run("def f():\n    return f()\ntry:\n    f()\nexcept Exception:\n    pass")

    assert result.error.kind == Kind.CALL_DEPTH_EXCEEDED


# ─── Resource guards: catchable, and each names the limit ──────────

GUARD_CASES = [
    ("a huge string", "'x' * 10**9"),
    ("a huge list", "[0] * 10**9"),
    ("a huge power", "2 ** (10**7)"),
    ("a huge shift", "1 << (10**7)"),
    ("a huge range", "list(range(10**9))"),
    ("a huge format width", "f'{1:{10**9}}'"),
    # `**` and `<<` have a bit budget; `*` must not be the way around it. Eight squarings
    # from the largest `**` allowed would reach 2.5M bits; the seventh is already refused.
    ("a huge product", "x = 2 ** 10000\nfor _ in range(8):\n    x = x * x\nx % 7"),
]


@pytest.mark.parametrize(("case", "source"), GUARD_CASES, ids=[case for case, _ in GUARD_CASES])
async def test_a_huge_value_is_refused_before_it_is_built(case: str, source: str) -> None:
    result = await run(source)

    assert not result.ok
    assert "ValueError" in result.error.message and "too large" in result.error.message


async def test_an_integer_up_to_the_bit_cap_still_works() -> None:
    # 10001 bits from `**`, then three doublings by `*`: 80001 bits, under the cap of 100000.
    result = await run("x = 2 ** 10000\nx = x * x\nx = x * x\nx = x * x\nx % 7")

    assert result.ok, result.error.message
    assert result.value == 4, "2^80000 mod 7"


async def test_a_bulk_result_is_charged_to_the_step_budget() -> None:
    result = await run("list(range(5000))", max_steps=1000)

    assert result.error.kind == Kind.STEP_LIMIT_EXCEEDED


async def test_string_building_is_charged_to_the_step_budget() -> None:
    result = await run("s = ''\nfor _ in range(1000):\n    s += 'x' * 50\ns", max_steps=20_000)

    assert result.error.kind == Kind.STEP_LIMIT_EXCEEDED


# Data that already exists (a tool result, say) must not be copyable for free either:
# every copy below is O(N) inside what would otherwise be one or two steps.
BIG = list(range(5000))
WIDE = {str(index): index for index in range(5000)}
COPY_CASES = [
    ("a slice", "big[:]", {"big": BIG}),
    ("starred unpacking", "a, *b = big", {"big": BIG}),
    ("star-args to a script function", "def f(*args):\n    return 1\nf(*big)", {"big": BIG}),
    (
        "double-star-kwargs to a script function",
        "def f(**kw):\n    return 1\nf(**wide)",
        {"wide": WIDE},
    ),
    ("an f-string of a large value", "f'{big}'", {"big": BIG}),
    ("a repr conversion in an f-string", "f'{big!r}'", {"big": BIG}),
    ("a slice assignment", "xs = []\nxs[0:0] = big", {"big": BIG}),
    ("a slice assignment that doubles", "xs = list(range(8))\nfor _ in range(20):\n    xs[len(xs):] = xs\nlen(xs)", {}),
]


@pytest.mark.parametrize(
    ("case", "source", "data"),
    COPY_CASES,
    ids=[case for case, _, _ in COPY_CASES],
)
async def test_copying_large_data_is_charged_to_the_step_budget(
    case: str, source: str, data: dict[str, object]
) -> None:
    result = await Interpreter(Budget(Limits(max_steps=1000)), bindings=data).run(source)

    assert result.error.kind == Kind.STEP_LIMIT_EXCEEDED, source


# In-place bulk methods return None, so nothing about the call itself is O(1):
# what they build is charged by how much the receiver grew. Without this a script
# doubles a list for free, once per statement, faster than any budget can notice.
SET = set(range(5000))
HALF = list(range(2500))
NEW = [str(index) for index in range(2500)]
"""Disjoint from ``SET``: symmetric_difference_update with it grows the set."""

GROWTH_CASES = [
    ("list.extend of a big list", "a = []\na.extend(big)\nlen(a)", {"big": BIG}),
    ("list.extend doubling", "a = []\na.extend(big)\na.extend(a)\nlen(a)", {"big": BIG}),
    ("dict.update of a big dict", "d = {}\nd.update(wide)\nlen(d)", {"wide": WIDE}),
    ("set.update of a big list", "s = set()\ns.update(big)\nlen(s)", {"big": BIG}),
    (
        "set.symmetric_difference_update",
        "s.symmetric_difference_update(new)\nlen(s)",
        {"s": SET, "new": NEW},
    ),
]


@pytest.mark.parametrize(
    ("case", "source", "data"),
    GROWTH_CASES,
    ids=[case for case, _, _ in GROWTH_CASES],
)
async def test_in_place_bulk_methods_charge_their_growth(
    case: str, source: str, data: dict[str, object]
) -> None:
    result = await Interpreter(Budget(Limits(max_steps=1000)), bindings=data).run(source)

    assert result.error.kind == Kind.STEP_LIMIT_EXCEEDED, source


async def test_shrinking_in_place_operations_are_not_charged_again() -> None:
    # What they remove was charged when it was built; their running time is one
    # pass over what they were given, stopped by the clock like any other loop.
    result = await Interpreter(
        Budget(Limits(max_steps=1000)), bindings={"s": SET, "half": HALF}
    ).run("s.difference_update(half)\ns.intersection_update(half)\nlen(s)")

    assert result.ok, result.error.message


async def test_deep_but_ordinary_nesting_is_fine() -> None:
    assert (await run("[" * 150 + "1" + "]" * 150)).ok


def test_the_clock_is_read_at_every_step() -> None:
    reads = []
    budget = Budget(Limits(), clock=lambda: reads.append(1) or 0.0)
    for _ in range(7):
        budget.step()

    assert len(reads) == 8, "once when the budget was made, then once per step"


async def test_a_loop_of_slow_steps_stops_at_the_time_limit_not_a_thousand_steps_later() -> None:
    # Each read of the clock advances it by a fifth of the limit. With the clock read every
    # step the loop stops after a handful of steps; read every 1024, it would run 1024 of them.
    now = [0.0]

    def ticking() -> float:
        now[0] += 0.2
        return now[0]

    budget = Budget(Limits(timeout_ms=1000, max_steps=10**9), clock=ticking)

    result = await Interpreter(budget).run("while True:\n    pass")

    assert result.error.kind == Kind.TIMEOUT_EXCEEDED
    assert budget.steps <= 8, f"{budget.steps} steps ran before the limit was noticed"
