"""Feature flag registry (OpenCode ``schema/src/config/flag.ts``).

Flags default to on in local and dev builds and off in releases, except for
opt-in-only flags, which must be named explicitly in ``experimental.<key>`` or
``CSCODE_FLAGS``. Read a flag with ``cscode.core.flag.resolve``.

Only register a flag that something actually reads: add it in the same change
that implements the behaviour behind it, and delete it once the behaviour ships
for everyone.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

WILDCARD: Final = "all"
"""The CSCODE_FLAGS entry that turns on every flag except opt-in-only ones."""


@dataclass(frozen=True, slots=True)
class FlagSpec:
    key: str
    description: str
    opt_in_only: bool = False
    """Off by default in every build, including local and dev; ``all`` does not turn it on."""
    local_only: bool = False
    """Off outside local and dev builds, whatever the environment or config say."""


FLAG_REGISTRY: Final[dict[str, FlagSpec]] = {
    "artifacts": FlagSpec("artifacts", "Enable experimental artifacts backed by pluggable providers."),
    "codemode": FlagSpec(
        "codemode",
        "Offer tool calls from Python scripts through the `execute` tool (Code Mode).",
    ),
    "mcp_apps": FlagSpec(
        "mcp_apps",
        "Expose MCP Apps (the io.modelcontextprotocol/ui extension): their resources and calls.",
    ),
}

UI_FLAGS: Final[tuple[str, ...]] = ("mcp_apps",)
"""Flags reported to clients by GET /api/experimental/flag."""
