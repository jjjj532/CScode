"""Code Mode static analysis (design §3.2, §3.9): the AST whitelist and pre-run checks.

The conformance corpus: one example per allowed construct, one per forbidden construct.
"""

import ast

import pytest

from cscode.core.codemode.analysis import (
    ALLOWED_AUX,
    ALLOWED_EXPRESSIONS,
    ALLOWED_STATEMENTS,
    UnsupportedSyntax,
    parse,
)

# ─── Allowed statements: one example per construct ─────────────────

ALLOWED_STATEMENT_CASES = [
    ("assignment", "x = 1"),
    ("annotated assignment", "x: int = 1"),
    ("augmented assignment", "x = 1\nx += 2"),
    ("tuple unpacking", "a, b = 1, 2"),
    ("starred unpacking", "a, *rest = [1, 2, 3]"),
    ("subscript assignment", "d = {}\nd['k'] = 1"),
    ("expression statement", "1 + 1"),
    ("if elif else", "if a:\n    pass\nelif b:\n    pass\nelse:\n    pass"),
    ("for else", "for i in xs:\n    pass\nelse:\n    pass"),
    ("while else break continue", "while a:\n    break\nelse:\n    continue"),
    ("function definition", "def f(a, b=1, *args, c, d=2, **kwargs):\n    return a"),
    ("pass", "pass"),
    (
        "try except as finally",
        "try:\n    pass\nexcept ValueError as e:\n    pass\nexcept ToolError:\n    pass\nfinally:\n    pass",
    ),
    ("raise", "raise ValueError('bad')"),
    ("raise from", "raise ValueError('bad') from None"),
]

# ─── Allowed expressions: one example per construct ────────────────

ALLOWED_EXPRESSION_CASES = [
    ("int literal", "x = 42"),
    ("float literal", "x = 1.5"),
    ("complex literal", "x = 2j"),
    ("string literal", "x = 's'"),
    ("bytes literal", "x = b's'"),
    ("boolean literal", "x = True"),
    ("none literal", "x = None"),
    ("ellipsis literal", "x = ..."),
    ("name", "y = x"),
    ("attribute access", "x = tools.read(path='a')\ny = json.dumps(x)\nz = s.upper()"),
    ("tuple", "x = (1, 2)"),
    ("list", "x = [1, 2]"),
    ("set", "x = {1, 2}"),
    ("dict", "x = {'a': 1}"),
    ("list comprehension", "x = [i for i in xs if i]"),
    ("set comprehension", "x = {i for i in xs}"),
    ("dict comprehension", "x = {i: i for i in xs}"),
    ("generator expression", "x = sum(i for i in xs)"),
    ("nested comprehension", "x = [[j for j in i] for i in xs]"),
    ("boolean operators", "x = a and b or not c"),
    ("arithmetic operators", "x = a + b - c * d / e // f % g ** h"),
    ("bitwise operators", "x = a | b & c ^ d << e >> f"),
    ("unary operators", "x = -a + +b"),
    ("invert operator", "x = ~~c"),
    ("comparison chain", "x = 1 < a <= 2 == b != c >= 3 > 4"),
    ("identity and membership", "x = a is b is not c in d not in e"),
    ("call", "x = f(1, a=2)"),
    ("star-args call", "x = f(*args, **kwargs)"),
    ("subscript", "x = xs[0]"),
    ("slice", "x = xs[1:2]"),
    ("slice with step", "x = xs[::2]"),
    ("conditional expression", "x = a if c else b"),
    ("lambda", "x = lambda a, b=1: a"),
    ("f-string", "x = f'{a!r:>{w}} and {b}'"),
    ("starred in list", "x = [*a, *b]"),
    ("starred in tuple", "x = (*a, 2)"),
    ("starred in set", "x = {*a, 2}"),
    ("dict unpacking", "x = {**a, 'k': 1}"),
    ("walrus", "if (n := len(a)) > 3:\n    x = n"),
]

# Comments and blank lines are not constructs, but a script carries them.
ALLOWED_OTHER_CASES = [
    ("comment", "# note\nx = 1  # trailing"),
]

ALL_ALLOWED_CASES = ALLOWED_STATEMENT_CASES + ALLOWED_EXPRESSION_CASES + ALLOWED_OTHER_CASES

# ─── Forbidden constructs: each rejected before anything runs ──────
# (source, line of the offending node, fragment of the message)

FORBIDDEN_CASES = [
    ("import os", 1, "import"),
    ("from os import path", 1, "import"),
    ("x = 1\nclass A:\n    pass", 2, "class definition"),
    ("with open('x') as f:\n    pass", 1, "with statement"),
    ("def f():\n    global x", 2, "global statement"),
    ("def f():\n    x = 1\n\n    def g():\n        nonlocal x", 5, "nonlocal statement"),
    ("async def f():\n    pass", 1, "async def"),
    # await / async for / async with exist only inside an async def, which is refused first.
    ("async def f():\n    await g()", 1, "async def"),
    ("async def f():\n    async for x in y:\n        pass", 1, "async def"),
    ("async def f():\n    async with x:\n        pass", 1, "async def"),
    ("def f():\n    yield 1", 2, "yield expression"),
    ("def f():\n    yield from xs", 2, "yield from expression"),
    ("del x", 1, "del statement"),
    ("assert x", 1, "assert statement"),
    ("match x:\n    case 1:\n        pass", 1, "match statement"),
    ("@dec\ndef f():\n    pass", 1, "decorator"),
    ("def f(a, /, b):\n    return a", 1, "positional-only"),
    ("f = lambda a, /: a", 1, "positional-only"),
    ("x = a @ b", 1, "@ operator"),
    ("x = [i async for i in y]", 1, "async"),
]

FORBIDDEN_ACCESS_CASES = [
    ("x.__class__", 1, "__class__"),
    ("x._private", 1, "_private"),
    ("a.b.__dict__", 1, "__dict__"),
    ("x.y = 1", 1, "attribute"),
]

FORBIDDEN_CALL_CASES = [
    ("open('f')", "open"),
    ("eval('1')", "eval"),
    ("exec('x = 1')", "exec"),
    ("__import__('os')", "__import__"),
    ("getattr(x, 'y')", "getattr"),
    ("globals()", "globals"),
    ("vars(x)", "vars"),
    ("compile('1', 's', 'eval')", "compile"),
]


# ─── Allowed ───────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("construct", "source"),
    ALL_ALLOWED_CASES,
    ids=[construct for construct, _ in ALL_ALLOWED_CASES],
)
def test_allows_every_construct_in_the_language(construct: str, source: str) -> None:
    assert isinstance(parse(source), ast.Module)


def test_parse_returns_the_module_without_running_it(capsys: pytest.CaptureFixture[str]) -> None:
    module = parse("x = print('side effect')\ny = x")

    assert [type(node).__name__ for node in module.body] == ["Assign", "Assign"]
    assert capsys.readouterr().out == ""


def test_empty_source_is_an_empty_program() -> None:
    assert parse("  \n# only a comment\n").body == []


def test_every_whitelisted_node_type_has_an_example() -> None:
    produced = {
        type(node) for _, source in ALL_ALLOWED_CASES for node in ast.walk(ast.parse(source))
    }

    assert ALLOWED_STATEMENTS <= produced
    assert ALLOWED_EXPRESSIONS <= produced
    assert ALLOWED_AUX <= produced


def test_async_and_yield_nodes_are_outside_the_language() -> None:
    # await / async for / async with can only be written inside an async def, which is
    # refused first; the whitelist itself is the proof that none of them could run.
    assert not {ast.AsyncFunctionDef, ast.AsyncFor, ast.AsyncWith} & ALLOWED_STATEMENTS
    assert not {ast.Await, ast.Yield, ast.YieldFrom} & ALLOWED_EXPRESSIONS


def test_forbidden_names_are_only_rejected_as_a_call_callee() -> None:
    # A keyword or attribute spelled like a builtin is the script's own identifier.
    parse("f(open=1, eval=2)")
    parse("x.open()")
    parse("open = 'read-only'")


def test_local_identifiers_may_start_with_an_underscore() -> None:
    parse("_ = 1\nfor _ in range(3):\n    pass\n__dunder = 2")


# ─── Forbidden ─────────────────────────────────────────────────────


@pytest.mark.parametrize(("source", "line", "fragment"), FORBIDDEN_CASES)
def test_rejects_constructs_outside_the_language(source: str, line: int, fragment: str) -> None:
    with pytest.raises(UnsupportedSyntax) as excinfo:
        parse(source)

    error = excinfo.value
    assert error.kind == "UnsupportedSyntax"
    assert error.line == line
    assert fragment in error.message
    assert fragment in str(error)


@pytest.mark.parametrize(("source", "line", "fragment"), FORBIDDEN_ACCESS_CASES)
def test_rejects_underscore_and_stored_attributes(source: str, line: int, fragment: str) -> None:
    with pytest.raises(UnsupportedSyntax) as excinfo:
        parse(source)

    assert excinfo.value.line == line
    assert fragment in excinfo.value.message


@pytest.mark.parametrize(("source", "name"), FORBIDDEN_CALL_CASES)
def test_rejects_calls_to_builtin_escape_hatches(source: str, name: str) -> None:
    with pytest.raises(UnsupportedSyntax) as excinfo:
        parse("x = 1\n" + source)

    error = excinfo.value
    assert error.kind == "UnsupportedSyntax"
    assert error.line == 2
    assert name in error.message
    assert error.suggestions, "the model needs to be told what to use instead"


def test_syntax_error_is_reported_as_a_parse_error() -> None:
    with pytest.raises(UnsupportedSyntax) as excinfo:
        parse("def f(:\n    pass")

    error = excinfo.value
    assert error.kind == "ParseError"
    assert error.line == 1


def test_a_code_fence_is_a_parse_error_that_says_so() -> None:
    with pytest.raises(UnsupportedSyntax) as excinfo:
        parse("```python\nx = 1\n```")

    error = excinfo.value
    assert error.kind == "ParseError"
    assert any("fence" in suggestion for suggestion in error.suggestions)


def test_a_forbidden_construct_inside_a_nested_position_is_still_found() -> None:
    with pytest.raises(UnsupportedSyntax) as excinfo:
        parse("x = f'{a.__class__}'")

    assert excinfo.value.line == 1


# ─── Diagnostic shape ──────────────────────────────────────────────


def test_error_carries_its_location_and_converts_to_a_diagnostic() -> None:
    from cscode.core.codemode.diagnostic import DiagnosticKind, Location

    with pytest.raises(UnsupportedSyntax) as excinfo:
        parse("a = 1\nimport os")

    diagnostic = excinfo.value.diagnostic()
    assert diagnostic.kind == DiagnosticKind.UNSUPPORTED_SYNTAX
    assert diagnostic.location == Location(line=2, column=1)
    assert diagnostic.message == "import statement is not available in Code Mode"
    assert diagnostic.suggestions


def test_str_names_the_line_and_the_construct() -> None:
    with pytest.raises(UnsupportedSyntax) as excinfo:
        parse("a = 1\nclass A:\n    pass")

    assert str(excinfo.value) == "line 2: class definition is not available in Code Mode"
