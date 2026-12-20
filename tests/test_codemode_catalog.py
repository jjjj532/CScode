"""The Code Mode catalog and instructions (design §3.5, §3.9): signatures from input schemas."""

import pytest

from cscode.core.codemode.catalog import instructions, listing, signature, tool_expression
from cscode.schema.tool import ToolDefinition

# ─── Signatures ────────────────────────────────────────────────────

SIGNATURE_CASES = [
    (
        "one required string",
        {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]},
        "read(path: str)",
    ),
    (
        "defaults follow the type",
        {
            "type": "object",
            "properties": {
                "command": {"type": "string"},
                "timeout": {"default": 30000, "type": "integer"},
                "task_id": {"default": "", "type": "string"},
            },
            "required": ["command"],
        },
        "bash(command: str, timeout: int = 30000, task_id: str = '')",
    ),
    (
        "nullable through anyOf",
        {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "content": {"type": "string"},
                "cwd": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None},
            },
            "required": ["path", "content"],
        },
        "write(path: str, content: str, cwd: str | None = None)",
    ),
    (
        "an enum is a Literal",
        {
            "type": "object",
            "properties": {
                "action": {
                    "enum": ["open", "click"],
                    "type": "string",
                },
                "url": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None},
            },
            "required": ["action"],
        },
        "browser(action: Literal['open', 'click'], url: str | None = None)",
    ),
    (
        "a number that may be null",
        {
            "type": "object",
            "properties": {
                "seconds": {"anyOf": [{"type": "number"}, {"type": "null"}], "default": None}
            },
        },
        "webfetch(seconds: float | None = None)",
    ),
    (
        "a typed list with a default",
        {
            "type": "object",
            "properties": {
                "question": {"type": "string"},
                "options": {"default": [], "items": {"type": "string"}, "type": "array"},
            },
            "required": ["question"],
        },
        "question(question: str, options: list[str] = [])",
    ),
    (
        "a reference to a definition, in a parameter and in list items",
        {
            "type": "object",
            "$defs": {
                "Action": {"enum": ["save", "get"], "type": "string"},
                "Item": {"type": "object", "properties": {"text": {"type": "string"}}},
            },
            "properties": {
                "action": {"$ref": "#/$defs/Action"},
                "todos": {"items": {"$ref": "#/$defs/Item"}, "type": "array"},
            },
            "required": ["action", "todos"],
        },
        "store(action: Literal['save', 'get'], todos: list[dict])",
    ),
    (
        "no type at all",
        {"type": "object", "properties": {"data": {"default": None}}, "required": ["data"]},
        "free(data: Any)",
    ),
    (
        "an object with typed values, and a boolean",
        {
            "type": "object",
            "properties": {
                "env": {
                    "additionalProperties": {"type": "string"},
                    "type": "object",
                },
                "flag": {"default": True, "type": "boolean"},
            },
        },
        "shell(env: dict[str, str] = ..., flag: bool = True)",
    ),
    (
        "required parameters come first whatever the schema order",
        {
            "type": "object",
            "properties": {"a": {"type": "integer"}, "b": {"type": "string"}},
            "required": ["b"],
        },
        "f(b: str, a: int = ...)",
    ),
    (
        "no parameters",
        {"type": "object", "properties": {}},
        "now()",
    ),
]


@pytest.mark.parametrize(
    ("case", "schema", "expected"),
    SIGNATURE_CASES,
    ids=[case for case, _, _ in SIGNATURE_CASES],
)
def test_signature(case: str, schema: dict[str, object], expected: str) -> None:
    # Each case names its tool: `read(path: str)` is tool "read" with this schema.
    name = expected.split("(", 1)[0]
    definition = ToolDefinition(name=name, description="", input_schema=schema)

    assert f"{name}({signature(definition)})" == expected


def test_a_long_default_is_just_as_well_left_out() -> None:
    definition = ToolDefinition(
        name="x",
        description="",
        input_schema={
            "type": "object",
            "properties": {
                "tone": {"default": "You are a helpful assistant, always.", "type": "string"}
            },
        },
    )

    assert signature(definition) == "tone: str = ..."


def test_an_optional_parameter_without_a_default_says_so() -> None:
    definition = ToolDefinition(
        name="x",
        description="",
        input_schema={"type": "object", "properties": {"path": {"type": "string"}}},
    )

    assert signature(definition) == "path: str = ..."


# ─── Lines ─────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("name", "expression"),
    [
        ("read", "tools.read"),
        ("my_server_tool", "tools.my_server_tool"),
        ("a-b_c", 'tools["a-b_c"]'),
    ],
)
def test_tool_expression(name: str, expression: str) -> None:
    assert tool_expression(name) == expression


def test_a_listing_is_the_expression_the_signature_and_the_first_sentence() -> None:
    definition = ToolDefinition(
        name="read",
        description="Reads a file from disk. Returns its content.\nUse offsets for large files.",
        input_schema={
            "type": "object",
            "properties": {"path": {"type": "string"}},
            "required": ["path"],
        },
    )

    assert listing(definition) == "- tools.read(path: str) // Reads a file from disk."


def test_a_description_without_a_full_stop_is_kept() -> None:
    definition = ToolDefinition(
        name="now", description="Returns the time\nand the zone", input_schema={}
    )

    assert listing(definition) == "- tools.now() // Returns the time"


def test_a_tool_without_a_description_has_no_comment() -> None:
    definition = ToolDefinition(name="now", description="", input_schema={})

    assert listing(definition) == "- tools.now()"


# ─── Instructions ───────────────────────────────────────────────────

VIA_TOOLS = [
    ToolDefinition(
        name="read",
        description="Reads a file.",
        input_schema={
            "type": "object",
            "properties": {"path": {"type": "string"}},
            "required": ["path"],
        },
    ),
    ToolDefinition(
        name="github-mcp_search-repos",
        description="Search repositories.",
        input_schema={
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "limit": {"default": 10, "type": "integer"},
            },
            "required": ["query"],
        },
    ),
]


def test_instructions_are_the_header_the_catalog_and_the_native_tools() -> None:
    text = instructions(VIA_TOOLS, direct=["question", "todowrite"])

    assert text == (
        "# Code Mode\n"
        "\n"
        "`execute` runs Python in a confined Code Mode runtime: it orchestrates tool calls and\n"
        "composes their results.\n"
        "- Send plain Python exactly as written: no code fence, JSON or other wrapper.\n"
        "- `session_id` is the calling session's ID. Each call is a fresh program; nothing carries\n"
        "  over from earlier calls.\n"
        "- No imports, files, network or timers. Every external action goes through `tools`.\n"
        "- The tools listed below cannot be called directly: they only work inside `execute`.\n"
        "  Never guess a name or an argument; use the signature as listed.\n"
        "- A failed tool raises `ToolError`; catch it with `except ToolError as e:`.\n"
        "- Send independent calls together with\n"
        "  `all_settled([lambda: tools.a(...), lambda: tools.b(...)])`; do dependent steps in order.\n"
        "- The last top-level expression is the result. Return one value: a dict, a list or a string.\n"
        '- A name with a hyphen is called with brackets: `tools["server_tool-name"](...)`.\n'
        "\n"
        "Tools to call through `tools`:\n"
        "- tools.read(path: str) // Reads a file.\n"
        '- tools["github-mcp_search-repos"](query: str, limit: int = 10) // Search repositories.\n'
        "\n"
        "Builtins: abs, all, any, bool, dict, enumerate, float, int, isinstance, json.dumps, "
        "json.loads, len, list, max, min, print, range, reversed, round, set, sorted, str, sum, "
        "tuple, zip.\n"
        "Exceptions: ArithmeticError, AttributeError, Exception, IndexError, KeyError, "
        "LookupError, NameError, OverflowError, RuntimeError, StopIteration, ToolError, "
        "TypeError, ValueError, ZeroDivisionError.\n"
        "\n"
        "Still called directly as tools, never inside `execute`: question, todowrite.\n"
    )


def test_without_tools_the_instructions_are_empty() -> None:
    assert instructions([], direct=["question"]) == ""


def test_every_real_tool_gets_a_well_formed_line() -> None:
    import inspect

    import cscode.tools2 as tools2
    from cscode.tools2.base import Tool

    classes = [
        obj
        for obj in vars(tools2).values()
        if inspect.isclass(obj) and issubclass(obj, Tool) and getattr(obj, "name", "")
    ]
    assert len(classes) >= 15

    for cls in classes:
        line = listing(cls().to_definition())

        assert line.startswith(("- tools.", '- tools["')), line
        assert ") //" in line or line.endswith(")"), line
