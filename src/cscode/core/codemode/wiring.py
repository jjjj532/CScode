"""Wiring Code Mode into one materialization (design §3.7).

``AgentV2`` builds a :class:`CodeMode` right after ``ToolRegistryV2.materialize``. When it
applies, the agent offers the native calls plus ``execute`` and appends the instructions to
the system prompt; when it does not, nothing changes. ``execute`` obeys the permission
rules like any other tool, so a ruleset that does not allow it keeps Code Mode off.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from cscode.core.codemode.catalog import instructions
from cscode.core.codemode.limits import Limits
from cscode.core.codemode.policy import partition
from cscode.core.codemode.tools import Settle
from cscode.core.permission_v2 import PermissionV2, Ruleset
from cscode.core.tool_registry import Materialization
from cscode.schema.tool import ToolDefinition
from cscode.tools2.base import ToolResult
from cscode.tools2.codemode.execute import ExecuteTool
from cscode.tools2.registry import ToolRegistry


class CodeMode:
    """What one materialization becomes under the policy.

    Attributes:
        hidden: Dropped tools.
        direct: The native calls, in definition order.
        instructions: The text for the system prompt.
        applied: Whether to offer ``execute`` at all: at least one tool must be callable
            through ``tools``, and the rules must allow ``execute``.
    """

    def __init__(
        self,
        materialization: Materialization,
        *,
        known: Iterable[str],
        permissions: list[Ruleset] | None = None,
        limits: Limits | None = None,
    ) -> None:
        parts = partition(materialization.definitions)
        self.hidden = parts.hidden
        self.direct = parts.direct
        self.instructions = instructions(parts.via_tools, direct=parts.direct)
        # No rules means everything is allowed, as in materialize(); with rules, `execute`
        # has to be allowed like any other tool.
        self.applied = bool(parts.via_tools) and (
            not permissions or PermissionV2.is_allowed("execute", "*", permissions)
        )
        if not self.applied:
            return
        self._native = [d for d in materialization.definitions if d.name in parts.direct]
        self._known = tuple(known)
        self._available = [definition.name for definition in parts.via_tools]
        self._settle = materialization.settle
        self._limits = limits if limits is not None else Limits()

    def settle_for(self, session_id: str = "") -> tuple[list[ToolDefinition], Settle]:
        """The definitions to offer and the settle to run them with, for one run of the agent.

        ``session_id`` is the session the run belongs to; it becomes a global of every
        script, so a run gets its own settle.
        """
        if not self.applied:
            msg = "Code Mode does not apply to this materialization"
            raise RuntimeError(msg)
        registry = ToolRegistry()
        registry.register(
            ExecuteTool(
                settle=self._settle,
                known=self._known,
                available=self._available,
                hidden=self.hidden,
                direct=self.direct,
                limits=self._limits,
                session_id=session_id,
            )
        )
        execute_definitions, run_execute = registry.materialize()
        native_settle = self._settle

        async def settle(name: str, raw_args: dict[str, object]) -> ToolResult[Any]:
            # Both settles are untyped at their source; the annotation is the contract here.
            result: ToolResult[Any] = await (
                run_execute(name, raw_args) if name == "execute" else native_settle(name, raw_args)
            )
            return result

        return self._native + execute_definitions, settle
