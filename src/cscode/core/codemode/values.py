"""What may cross a script boundary as plain data (design §3.3, §3.8).

Tool results enter the script, tool arguments leave it and the final result goes back to
the model, all as plain data: None, booleans, numbers, strings, lists and dicts with
string keys. Nothing else crosses; it is refused with a diagnostic instead of being
stringified behind the model's back.
"""

from __future__ import annotations

import json
import math
from collections.abc import Callable, Iterator, Mapping, MappingView
from typing import Final, NoReturn, Union

from cscode.core.codemode.diagnostic import Diagnostic, DiagnosticError, DiagnosticKind

MAX_DEPTH: Final = 256
"""How deeply a value may nest, the same as the reference's ``maxValueDepth``."""

PlainValue = Union[None, bool, int, float, str, list["PlainValue"], dict[str, "PlainValue"]]

_PLAIN_ONLY: Final = (
    "Only None, booleans, numbers, strings, lists and dicts with string keys can cross."
)


class NotPlainData(DiagnosticError):
    """A value that cannot cross a script boundary. Carries the diagnostic that says why."""


def to_plain(value: object, *, kind: DiagnosticKind, where: str) -> PlainValue:
    """Validate ``value`` as plain data, rebuilding containers and tuples as lists.

    ``kind`` and ``where`` say which boundary refused the value, for the diagnostic.
    Raises:
        NotPlainData: for anything that is not plain data, nested past ``MAX_DEPTH``.
    """

    def refuse(what: str, *suggestions: str) -> NoReturn:
        raise NotPlainData(
            Diagnostic(
                kind=kind,
                message=f"{where}: {what} is not plain data",
                suggestions=suggestions or (_PLAIN_ONLY,),
            )
        )

    def convert(item: object, depth: int) -> PlainValue:
        if depth > MAX_DEPTH:
            refuse(
                f"a value nested more than {MAX_DEPTH} levels deep",
                "Return a smaller or shallower value.",
            )
        if item is None or isinstance(item, (bool, int, str)):
            return item
        if isinstance(item, float):
            if not math.isfinite(item):
                name = "nan" if math.isnan(item) else "infinity"
                refuse(f"the float {name}", "NaN and infinity are not plain data.")
            return item
        if isinstance(item, (list, tuple)):
            return [convert(element, depth + 1) for element in item]
        if isinstance(item, dict):
            converted: dict[str, PlainValue] = {}
            for key, element in item.items():
                if not isinstance(key, str):
                    refuse(
                        f"a dict keyed by {type(key).__name__}",
                        "Use strings as dict keys, for example str(key).",
                    )
                converted[key] = convert(element, depth + 1)
            return converted
        what, hint = _describe(item)
        refuse(what, *hint)
        raise AssertionError("unreachable")

    return convert(value, 0)


def format_json(value: PlainValue) -> str:
    """A value as text for the model: compact JSON, or the string itself.

    Indentation would add tokens on every later step without helping the model.
    """
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def _describe(value: object) -> tuple[str, tuple[str, ...]]:
    """Name a refused value and say what to do instead."""
    if isinstance(value, (Iterator, MappingView, range)):
        return f"a lazy {type(value).__name__}", ("Wrap it in list() first.",)
    if isinstance(value, (set, frozenset)):
        return f"a {type(value).__name__}", ("Turn it into a list with sorted(s) or list(s).",)
    if isinstance(value, (bytes, bytearray)):
        return f"a {type(value).__name__}", ("Decode it to text first.",)
    if callable(value):
        return "a function", ()
    return f"a {type(value).__name__}", ()


class UnknownMember(Exception):
    """A member the script reached for on a value that does not have it.

    ``owner`` is the facade's label when the value was a facade such as ``tools``.
    """

    message: str
    owner: str | None
    name: str

    def __init__(self, message: str, *, owner: str | None, name: str) -> None:
        super().__init__(message)
        self.message = message
        self.owner = owner
        self.name = name


class Facade:
    """A namespace whose members come from an explicit table, looked up by name.

    ``tools`` and ``json`` are facades. Member access never uses ``getattr``.
    """

    __slots__ = ("label", "_members")

    def __init__(self, label: str, members: Mapping[str, Callable[..., object]]) -> None:
        self.label = label
        self._members = members

    def member(self, name: str) -> Callable[..., object]:
        try:
            return self._members[name]
        except KeyError:
            raise UnknownMember(
                f"{self.label} has no member {name!r}", owner=self.label, name=name
            ) from None

    @property
    def members(self) -> Mapping[str, Callable[..., object]]:
        """The member table, for the runtime to enumerate; a script only ever uses ``member``."""
        return self._members

    def __getitem__(self, name: str) -> Callable[..., object]:
        """``tools["server_tool-name"]``: the only Python for a member that is not an identifier."""
        return self.member(name)

    def __repr__(self) -> str:
        return f"<{self.label}>"
