"""The Code Mode policy (design §3.6): which tools a script reaches and which stay native calls.

``partition`` sorts one materialization's definitions three ways, and nothing else decides:
the catalog (``catalog.py``) lists what goes through ``tools``, and the wiring offers the
native calls plus ``execute``.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from cscode.schema.tool import ToolDefinition

HIDDEN: Final[frozenset[str]] = frozenset({"glob", "grep"})
"""Search tools a script does without, as in the reference, where scripts search through the
shell. Hidden only while ``bash`` is itself callable: a user who denied ``bash`` keeps a way
to search."""

DIRECT: Final[frozenset[str]] = frozenset({"execute", "question", "todowrite", "task", "pty"})
"""Tools that stay native calls and are not callable through ``tools``."""


@dataclass(frozen=True, slots=True)
class Partition:
    """How one materialization's definitions split under the policy."""

    hidden: tuple[str, ...]
    """Dropped: neither offered nor callable."""
    direct: tuple[str, ...]
    """Still offered as native calls, in definition order."""
    via_tools: tuple[ToolDefinition, ...]
    """Callable from a script through ``tools``, in definition order."""


def partition(definitions: Sequence[ToolDefinition]) -> Partition:
    """Apply the policy to the definitions the model was offered (permissions already applied)."""
    names = {definition.name for definition in definitions}
    hidden = HIDDEN & names if "bash" in names else frozenset()
    return Partition(
        hidden=tuple(sorted(hidden)),
        direct=tuple(d.name for d in definitions if d.name in DIRECT),
        via_tools=tuple(d for d in definitions if d.name not in DIRECT and d.name not in hidden),
    )
