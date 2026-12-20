"""The Code Mode catalog and instructions (design §3.5).

The catalog lists, one line each, the tools a script can call through ``tools``, with a
signature generated from the tool's JSON Schema. C-7a lists them all; pruning by budget
and ``search(...)`` belong to C-7b.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from typing import Final

from cscode.core.codemode.builtins import EXCEPTIONS, described_names
from cscode.schema.tool import ToolDefinition

_SCHEMA_TYPES: Final[dict[str, str]] = {
    "string": "str",
    "integer": "int",
    "number": "float",
    "boolean": "bool",
    "null": "None",
}
_LONG_DEFAULT: Final = 30
"""Past this a default is shown as ``...``: the type is the useful part, not the literal."""
_SENTENCE_END: Final = re.compile(r"\.\s|\n")

_HEADER: Final = "\n".join(
    (
        "# Code Mode",
        "",
        "`execute` runs Python in a confined Code Mode runtime: it orchestrates tool calls and",
        "composes their results.",
        "- Send plain Python exactly as written: no code fence, JSON or other wrapper.",
        "- `session_id` is the calling session's ID. Each call is a fresh program; nothing carries",
        "  over from earlier calls.",
        "- No imports, files, network or timers. Every external action goes through `tools`.",
        "- The tools listed below cannot be called directly: they only work inside `execute`.",
        "  Never guess a name or an argument; use the signature as listed.",
        "- A failed tool raises `ToolError`; catch it with `except ToolError as e:`.",
        "- Send independent calls together with",
        "  `all_settled([lambda: tools.a(...), lambda: tools.b(...)])`; do dependent steps in order.",
        "- The last top-level expression is the result. Return one value: a dict, a list or a string.",
        '- A name with a hyphen is called with brackets: `tools["server_tool-name"](...)`.',
    )
)


def tool_expression(name: str) -> str:
    """``tools.read``, or ``tools["server_tool-name"]`` when the name is not an identifier."""
    return f"tools.{name}" if name.isidentifier() else f'tools["{name}"]'


def signature(definition: ToolDefinition) -> str:
    """A tool's parameters as Python sees them: ``path: str, offset: int = 0``.

    Required parameters come first, whatever order the schema lists them in.
    """
    schema = definition.input_schema
    properties = _mapping(schema.get("properties"))
    required = schema.get("required")
    required_names = set(required) if isinstance(required, list) else set()

    def parameter(name: str, spec: object) -> str:
        annotation = _annotation(_mapping(spec), schema)
        if name in required_names:
            return f"{name}: {annotation}"
        return f"{name}: {annotation} = {_default(_mapping(spec))}"

    ordered = [n for n in properties if n in required_names]
    ordered += [n for n in properties if n not in required_names]
    return ", ".join(parameter(name, properties[name]) for name in ordered)


def listing(definition: ToolDefinition) -> str:
    """One catalog line: the expression, the signature, then the first sentence said about it."""
    line = f"- {tool_expression(definition.name)}({signature(definition)})"
    sentence = _first_sentence(definition.description)
    return f"{line} // {sentence}" if sentence else line


def instructions(via_tools: Sequence[ToolDefinition], *, direct: Iterable[str]) -> str:
    """The text appended to the system prompt while Code Mode is on.

    Empty when no tool can be called through ``tools``: then Code Mode has nothing to offer.
    """
    if not via_tools:
        return ""
    native = ", ".join(direct)
    paragraphs = [
        _HEADER,
        "Tools to call through `tools`:\n" + "\n".join(listing(tool) for tool in via_tools),
        f"Builtins: {', '.join(described_names())}.\n"
        f"Exceptions: {', '.join(sorted({*EXCEPTIONS, 'ToolError'}))}.",
        f"Still called directly as tools, never inside `execute`: {native}." if native else "",
    ]
    return "\n\n".join(paragraph for paragraph in paragraphs if paragraph) + "\n"


def _mapping(value: object) -> dict[str, object]:
    return value if isinstance(value, dict) else {}


def _annotation(schema: dict[str, object], root: dict[str, object]) -> str:
    """A JSON Schema fragment as a Python annotation, as far as it can be read."""
    if "$ref" in schema:
        reference = str(schema["$ref"])
        prefix = "#/$defs/"
        if reference.startswith(prefix):
            return _annotation(
                _mapping(_mapping(root.get("$defs")).get(reference[len(prefix) :])), root
            )
        return "Any"
    if "enum" in schema:
        values = schema["enum"]
        if isinstance(values, list):
            return "Literal[" + ", ".join(repr(value) for value in values) + "]"
    if "anyOf" in schema:
        variants = schema["anyOf"]
        if isinstance(variants, list):
            parts = list(
                dict.fromkeys(_annotation(_mapping(variant), root) for variant in variants)
            )
            if "None" in parts:
                parts.remove("None")
                parts.append("None")
            return " | ".join(parts) or "Any"
    kind = schema.get("type")
    if isinstance(kind, list):
        return " | ".join(dict.fromkeys(_SCHEMA_TYPES.get(str(k), "Any") for k in kind))
    if kind == "array":
        return f"list[{_annotation(_mapping(schema.get('items')), root)}]"
    if kind == "object":
        values = schema.get("additionalProperties")
        if isinstance(values, dict):
            return f"dict[str, {_annotation(values, root)}]"
        return "dict"
    return _SCHEMA_TYPES.get(str(kind), "Any") if isinstance(kind, str) else "Any"


def _default(parameter: dict[str, object]) -> str:
    if "default" not in parameter:
        return "..."
    text = repr(parameter["default"])
    return text if len(text) <= _LONG_DEFAULT else "..."


def _first_sentence(description: str) -> str:
    text = description.strip()
    if not text:
        return ""
    match = _SENTENCE_END.search(text)
    head = text if match is None else text[: match.start() + 1]
    return " ".join(head.split())
