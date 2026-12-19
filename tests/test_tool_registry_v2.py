"""TDD tests for ToolRegistryV2 — scope-aware registration + permission-filtered materialize.

Written FIRST (TDD): tests MUST fail before implementation exists.
"""

from __future__ import annotations

import pytest
from pydantic import BaseModel

from cscode.core.permission_v2 import Rule, RuleEffect, Ruleset
from cscode.tools2.base import Tool, ToolResult

# ─── Fixture tools ────────────────────────────────────────────────

class _ReadInput(BaseModel):
    path: str


class _ReadOutput(BaseModel):
    content: str


class _ReadTool(Tool[_ReadInput, _ReadOutput]):
    name = "read"
    description = "Read a file"
    input_schema = _ReadInput
    output_schema = _ReadOutput

    async def execute(self, input: _ReadInput) -> ToolResult[_ReadOutput]:
        return ToolResult(success=True, data=_ReadOutput(content="file content"))


class _BashInput(BaseModel):
    command: str


class _BashOutput(BaseModel):
    output: str


class _BashTool(Tool[_BashInput, _BashOutput]):
    name = "bash"
    description = "Run a shell command"
    input_schema = _BashInput
    output_schema = _BashOutput

    async def execute(self, input: _BashInput) -> ToolResult[_BashOutput]:
        return ToolResult(success=True, data=_BashOutput(output="ok"))


# ─── These imports MUST fail until ToolRegistryV2 exists ───────────

class TestToolRegistryV2:
    """TDD: will fail on import until ToolRegistryV2 is implemented."""

    def test_import(self) -> None:
        """Test will fail until ToolRegistryV2 exists in core."""
        from cscode.core.tool_registry import Scope, ToolRegistryV2  # noqa: F811
        assert Scope is not None
        assert ToolRegistryV2 is not None


class TestScopeRegistration:
    """Verify scope-aware registration."""

    def test_register_application_scope(self) -> None:
        from cscode.core.tool_registry import Scope, ToolRegistryV2
        reg = ToolRegistryV2()
        reg.register("read", _ReadTool(), Scope.APPLICATION)
        assert "read" in reg.list_tools(Scope.APPLICATION)
        assert "read" not in reg.list_tools(Scope.LOCATION)

    def test_register_location_scope(self) -> None:
        from cscode.core.tool_registry import Scope, ToolRegistryV2
        reg = ToolRegistryV2()
        reg.register("read", _ReadTool(), Scope.LOCATION)
        assert "read" in reg.list_tools(Scope.LOCATION)
        assert "read" not in reg.list_tools(Scope.APPLICATION)

    def test_duplicate_name_raises(self) -> None:
        from cscode.core.tool_registry import Scope, ToolRegistryV2
        reg = ToolRegistryV2()
        reg.register("read", _ReadTool(), Scope.APPLICATION)
        with pytest.raises(ValueError, match="already registered"):
            reg.register("read", _ReadTool(), Scope.LOCATION)

    def test_list_all(self) -> None:
        from cscode.core.tool_registry import Scope, ToolRegistryV2
        reg = ToolRegistryV2()
        reg.register("read", _ReadTool(), Scope.APPLICATION)
        reg.register("bash", _BashTool(), Scope.LOCATION)
        all_tools = reg.list_tools()  # no scope = all
        assert set(all_tools) == {"read", "bash"}


class TestMaterialize:
    """Verify permission-filtered materialize."""

    def test_definition_contains_tool_info(self) -> None:
        from cscode.core.tool_registry import Scope, ToolRegistryV2
        reg = ToolRegistryV2()
        reg.register("read", _ReadTool(), Scope.APPLICATION)
        mat = reg.materialize()
        names = [d.name for d in mat.definitions]
        assert "read" in names

    def test_definition_has_schema(self) -> None:
        from cscode.core.tool_registry import Scope, ToolRegistryV2
        reg = ToolRegistryV2()
        reg.register("read", _ReadTool(), Scope.APPLICATION)
        mat = reg.materialize()
        read_def = next(d for d in mat.definitions if d.name == "read")
        props = read_def.input_schema.get("properties", {})
        assert isinstance(props, dict)
        assert "path" in props

    @pytest.mark.asyncio
    async def test_settle_executes_tool(self) -> None:
        from cscode.core.tool_registry import Scope, ToolRegistryV2
        reg = ToolRegistryV2()
        reg.register("read", _ReadTool(), Scope.APPLICATION)

        mat = reg.materialize()
        result = await mat.settle("read", {"path": "/tmp/x"})

        assert result.success is True
        assert result.data is not None
        assert result.data.content == "file content"

    @pytest.mark.asyncio
    async def test_settle_unknown_tool(self) -> None:
        from cscode.core.tool_registry import Scope, ToolRegistryV2
        reg = ToolRegistryV2()
        reg.register("read", _ReadTool(), Scope.APPLICATION)

        mat = reg.materialize()
        result = await mat.settle("nonexistent", {})

        assert result.success is False
        assert "Unknown tool" in (result.error or "")

    @pytest.mark.asyncio
    async def test_settle_validation_error(self) -> None:
        from cscode.core.tool_registry import Scope, ToolRegistryV2
        reg = ToolRegistryV2()
        reg.register("read", _ReadTool(), Scope.APPLICATION)

        mat = reg.materialize()
        result = await mat.settle("read", {"wrong_key": "x"})

        assert result.success is False
        assert "Invalid arguments" in (result.error or "")


class TestMaterializeWithPermissions:
    """Verify permission-filtered materialize."""

    def test_empty_permissions_returns_all_tools(self) -> None:
        """An empty permissions list means NO filtering (all tools allowed).

        Regression: P0-1 — `load_permission_rules()` returned [] when no
        rules existed, and materialize(permissions=[]) denied ALL tools,
        so the LLM received zero tool definitions and tool calls never
        executed. Empty list must behave like None (no filtering).
        """
        from cscode.core.tool_registry import Scope, ToolRegistryV2
        reg = ToolRegistryV2()
        reg.register("read", _ReadTool(), Scope.APPLICATION)
        reg.register("bash", _BashTool(), Scope.LOCATION)

        mat = reg.materialize(permissions=[])
        names = [d.name for d in mat.definitions]
        assert "read" in names
        assert "bash" in names

    def test_allow_all_returns_all_tools(self) -> None:
        from cscode.core.tool_registry import Scope, ToolRegistryV2
        reg = ToolRegistryV2()
        reg.register("read", _ReadTool(), Scope.APPLICATION)
        reg.register("bash", _BashTool(), Scope.LOCATION)

        ruleset = Ruleset(name="allow-all", rules=[
            Rule(action="*", resource="*", effect=RuleEffect.ALLOW),
        ])
        mat = reg.materialize(permissions=[ruleset])
        names = [d.name for d in mat.definitions]
        assert "read" in names
        assert "bash" in names

    def test_deny_all_excludes_all_tools(self) -> None:
        from cscode.core.tool_registry import Scope, ToolRegistryV2
        reg = ToolRegistryV2()
        reg.register("read", _ReadTool(), Scope.APPLICATION)

        ruleset = Ruleset(name="deny-all", rules=[
            Rule(action="*", resource="*", effect=RuleEffect.DENY),
        ])
        mat = reg.materialize(permissions=[ruleset])
        assert mat.definitions == []

    def test_selective_deny_filters_one_tool(self) -> None:
        from cscode.core.tool_registry import Scope, ToolRegistryV2
        reg = ToolRegistryV2()
        reg.register("read", _ReadTool(), Scope.APPLICATION)
        reg.register("bash", _BashTool(), Scope.LOCATION)

        ruleset = Ruleset(name="no-bash", rules=[
            Rule(action="*", resource="*", effect=RuleEffect.ALLOW),
            Rule(action="bash", resource="*", effect=RuleEffect.DENY),
        ])
        mat = reg.materialize(permissions=[ruleset])
        names = [d.name for d in mat.definitions]
        assert "read" in names
        assert "bash" not in names

    @pytest.mark.asyncio
    async def test_settle_denied_tool_returns_no_permission(self) -> None:
        from cscode.core.tool_registry import Scope, ToolRegistryV2
        reg = ToolRegistryV2()
        reg.register("bash", _BashTool(), Scope.APPLICATION)

        ruleset = Ruleset(name="deny-bash", rules=[
            Rule(action="bash", resource="*", effect=RuleEffect.DENY),
        ])
        mat = reg.materialize(permissions=[ruleset])
        result = await mat.settle("bash", {"command": "ls"})
        assert result.success is False
        assert "not permitted" in (result.error or "").lower()


class TestUnregisterAndGet:
    """C-6: tools that come and go at runtime, as an MCP server's do."""

    def test_get_returns_the_tool_from_either_scope(self) -> None:
        from cscode.core.tool_registry import Scope, ToolRegistryV2
        reg = ToolRegistryV2()
        assert reg.get("read") is None
        read, bash = _ReadTool(), _BashTool()
        reg.register("read", read, Scope.APPLICATION)
        reg.register("bash", bash, Scope.LOCATION)
        assert reg.get("read") is read
        assert reg.get("bash") is bash

    @pytest.mark.parametrize("scope", ["application", "location"])
    def test_unregister_removes_the_tool_and_frees_its_name(self, scope: str) -> None:
        from cscode.core.tool_registry import Scope, ToolRegistryV2

        reg = ToolRegistryV2()
        reg.register("read", _ReadTool(), Scope(scope))
        assert reg.unregister("read") is True
        assert reg.list_tools() == []
        assert reg.get("read") is None
        reg.register("read", _ReadTool(), scope)
        assert reg.list_tools() == ["read"]

    def test_unregistering_an_unknown_tool_is_false(self) -> None:
        from cscode.core.tool_registry import ToolRegistryV2

        assert ToolRegistryV2().unregister("ghost") is False

    async def test_an_earlier_materialization_still_runs_a_tool_that_was_taken_out(self) -> None:
        """An agent keeps the tools it was built with; taking one out must not break that agent."""
        from cscode.core.tool_registry import Scope, ToolRegistryV2

        reg = ToolRegistryV2()
        reg.register("read", _ReadTool(), Scope.LOCATION)
        earlier = reg.materialize()
        reg.unregister("read")

        assert reg.materialize().definitions == []
        result = await earlier.settle("read", {"path": "x"})
        assert result.success
