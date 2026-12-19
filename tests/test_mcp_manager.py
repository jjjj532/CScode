"""C-6: MCPManager — configured servers, tools in the agent's registry, resilience.

The server is a real subprocess (the spec-conformant mock). No LLM is involved:
tools are invoked through the registry directly.
"""

from __future__ import annotations

import asyncio
import os
import sys
import time
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest

from cscode.core.tool_registry import Scope, ToolRegistryV2
from cscode.mcp.client import (
    DEFAULT_CATALOG_TIMEOUT,
    DEFAULT_EXECUTION_TIMEOUT,
    DEFAULT_STARTUP_TIMEOUT,
    MCPClient,
    MCPError,
)
from cscode.mcp.manager import (
    CONNECTED,
    DISABLED,
    FAILED,
    PENDING,
    MCPManager,
    MCPServerEntry,
    MCPServerNotFoundError,
    _timeouts,
)
from cscode.mcp.store import McpToolStore
from cscode.mcp.tool import MCPTool, tool_name
from cscode.storage.db import Database

MOCK_MCP = str(Path(__file__).resolve().parent / "mock_mcp.py")
ALL_TOOLS = ["echo_echo", "echo_fail", "echo_read_file", "echo_where"]


def _local(**extra: object) -> dict[str, object]:
    return {"type": "local", "command": [sys.executable, MOCK_MCP], **extra}


def _never_called(server: str, tool: str, arguments: dict[str, Any]) -> Any:
    raise AssertionError("this tool must not reach an MCP server")


async def _wait_status(manager: MCPManager, name: str, status: str, timeout: float = 5.0) -> bool:
    """True once ``name`` reports ``status``; False when it does not within ``timeout``."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        server = next((item for item in manager.servers() if item["name"] == name), None)
        if server is not None and server["status"]["status"] == status:
            return True
        await asyncio.sleep(0.02)
    return False


def _pid(manager: MCPManager, name: str) -> int:
    entry = manager.entry(name)
    assert entry is not None and entry.client is not None and entry.client.pid is not None
    return entry.client.pid


def _text(result: dict[str, Any]) -> str:
    return "\n".join(
        part.get("text", "") for part in result.get("content", []) if part.get("type") == "text"
    )


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


async def _kill(manager: MCPManager, name: str) -> int:
    """Kill the server process of ``name`` the hard way, as a crash would."""
    pid = _pid(manager, name)
    os.kill(pid, 9)
    assert await _wait_status(manager, name, FAILED)
    return pid


def _names(registry: ToolRegistryV2) -> list[str]:
    return sorted(registry.list_tools(Scope.LOCATION))


async def _settle(registry: ToolRegistryV2, name: str, arguments: dict[str, Any]) -> Any:
    return await registry.materialize().settle(name, arguments)


def _hung_server(pid_file: Path) -> dict[str, object]:
    """A server that starts, tells its pid, and never answers the handshake."""
    script = "import os, sys, time; open(sys.argv[1], 'w').write(str(os.getpid())); time.sleep(60)"
    return {"type": "local", "command": [sys.executable, "-c", script, str(pid_file)]}


async def _wait_for_pid(pid_file: Path, timeout: float = 20.0) -> int:
    """The pid a server wrote to ``pid_file``. Generous: under load an interpreter can be slow to come up."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if pid_file.exists() and pid_file.read_text().strip():
            return int(pid_file.read_text())
        await asyncio.sleep(0.02)
    raise AssertionError(f"{pid_file} was never written: the server did not start")


@pytest.fixture
async def db(tmp_path: Path) -> AsyncIterator[Database]:
    database = Database(db_path=tmp_path / "mcp.db")
    await database.init()
    yield database
    await database.close()


async def _connected(
    db: Database, servers: dict[str, dict[str, object]] | None = None
) -> MCPManager:
    registry = ToolRegistryV2()
    manager = MCPManager(registry, McpToolStore(db), timeout={"startup": 5000})
    await manager.load(servers or {"echo": _local()})
    await manager.start()
    for server in manager.servers():
        assert await _wait_status(manager, server["name"], CONNECTED)
    return manager


# ── configured servers ─────────────────────────────────────────────────────


async def test_start_connects_configured_servers_and_registers_their_tools(db: Database) -> None:
    manager = MCPManager(ToolRegistryV2(), McpToolStore(db), timeout={"startup": 5000})
    await manager.load({"zeta": _local(), "alpha": _local()})
    assert [server["status"]["status"] for server in manager.servers()] == [PENDING, PENDING]
    try:
        await manager.start()
        assert await _wait_status(manager, "zeta", CONNECTED) and await _wait_status(
            manager, "alpha", CONNECTED
        )

        # Listed by name, in OpenCode's Mcp.Server shape.
        assert [server["name"] for server in manager.servers()] == ["alpha", "zeta"]
        assert manager.servers()[0] == {
            "name": "alpha",
            "status": {"status": CONNECTED},
            "title": "Mock MCP",
        }
        assert manager.tool_registry is not None
        assert _names(manager.tool_registry) == sorted(
            [
                f"{server}_{tool}"
                for server in ("alpha", "zeta")
                for tool in ("echo", "fail", "read_file", "where")
            ]
        )
        # The saved list is read back by name.
        assert [tool["name"] for tool in await manager.store.load("alpha")] == [
            "echo",
            "fail",
            "read_file",
            "where",
        ]
    finally:
        await manager.shutdown()


async def test_tools_are_called_through_the_registry(db: Database) -> None:
    manager = await _connected(db)
    try:
        assert manager.tool_registry is not None
        result = await _settle(manager.tool_registry, "echo_echo", {"text": "ping"})
        assert result.success and str(result.data) == "ping"
        assert result.metadata == {"mcp_server": "echo", "mcp_tool": "echo"}
    finally:
        await manager.shutdown()


async def test_a_tool_error_comes_back_as_a_failed_result(db: Database) -> None:
    manager = await _connected(db)
    try:
        assert manager.tool_registry is not None
        result = await _settle(manager.tool_registry, "echo_fail", {})
        assert not result.success and result.error == "it broke"
    finally:
        await manager.shutdown()


async def test_the_llm_sees_the_servers_own_schema(db: Database) -> None:
    manager = await _connected(db)
    try:
        assert manager.tool_registry is not None
        definition = next(
            d for d in manager.tool_registry.materialize().definitions if d.name == "echo_echo"
        )
        assert definition.description == "Echo text back"
        assert definition.input_schema == {
            "type": "object",
            "properties": {"text": {"type": "string"}},
        }
    finally:
        await manager.shutdown()


async def test_a_disabled_server_is_not_started_until_connect_is_called(db: Database) -> None:
    manager = MCPManager(ToolRegistryV2(), McpToolStore(db), timeout={"startup": 5000})
    await manager.load({"off": _local(disabled=True)})
    await manager.start()
    try:
        assert manager.servers() == [{"name": "off", "status": {"status": DISABLED}}]
        assert manager.tool_registry is not None and _names(manager.tool_registry) == []

        # A connect from the API starts it regardless of the flag.
        await manager.connect("off")
        assert await _wait_status(manager, "off", CONNECTED)
    finally:
        await manager.shutdown()


async def test_a_remote_server_is_listed_as_failed_with_an_explicit_error(db: Database) -> None:
    manager = MCPManager(ToolRegistryV2(), McpToolStore(db), timeout={"startup": 5000})
    await manager.load({"cloud": {"type": "remote", "url": "https://example.com/mcp"}})
    await manager.start()
    try:
        (server,) = manager.servers()
        assert server == {
            "name": "cloud",
            "status": {"status": FAILED, "error": "Remote MCP servers are not supported yet"},
        }
        with pytest.raises(MCPError, match="Remote MCP servers"):
            await manager.call_tool("cloud", "anything", {})
    finally:
        await manager.shutdown()


async def test_a_server_that_cannot_start_is_failed_with_the_reason(db: Database) -> None:
    manager = MCPManager(ToolRegistryV2(), McpToolStore(db), timeout={"startup": 5000})
    await manager.load({"broken": {"type": "local", "command": ["nonexistent_mcp"]}})
    await manager.start()
    try:
        await manager.connect("broken")  # the outcome is the status, not an exception
        (server,) = manager.servers()
        assert (
            server["status"]["status"] == FAILED
            and "Failed to start MCP server" in server["status"]["error"]
        )
        with pytest.raises(MCPError, match="not connected") as caught:
            await manager.call_tool("broken", "echo", {})
        assert "Failed to start MCP server" in str(caught.value)
    finally:
        await manager.shutdown()


async def test_a_misconfigured_server_is_reported_failed_instead_of_being_dropped(
    db: Database,
) -> None:
    manager = MCPManager(ToolRegistryV2(), McpToolStore(db), timeout={"startup": 5000})
    await manager.load({"bad": {"type": "local"}, "worse": "not even an object"})
    await manager.start()
    try:
        servers = {server["name"]: server for server in manager.servers()}
        assert servers["bad"] == {
            "name": "bad",
            "status": {
                "status": FAILED,
                "error": "config.command must be a non-empty list of strings",
            },
        }
        assert servers["worse"]["status"]["status"] == FAILED
        assert "config must be an object" in servers["worse"]["status"]["error"]
    finally:
        await manager.shutdown()


# ── resilience ──────────────────────────────────────────────────────────────


async def test_a_dropped_server_keeps_its_tools_and_reconnects_on_the_next_call(
    db: Database,
) -> None:
    manager = await _connected(db)
    try:
        assert manager.tool_registry is not None
        await _kill(manager, "echo")

        # OpenCode v2.4.5: the tools stay listed while the server is down, with the reason.
        server = manager.servers()[0]
        assert server["status"]["status"] == FAILED and "exited" in server["status"]["error"]
        assert _names(manager.tool_registry) == ALL_TOOLS

        result = await _settle(manager.tool_registry, "echo_echo", {"text": "again"})
        assert result.success and str(result.data) == "again"
        assert await _wait_status(manager, "echo", CONNECTED)
    finally:
        await manager.shutdown()


async def test_a_call_fails_with_the_reason_when_the_server_cannot_be_brought_back(
    db: Database,
) -> None:
    manager = await _connected(db)
    try:
        assert manager.tool_registry is not None
        await _kill(manager, "echo")
        # The command disappears, so the reconnect on the next call cannot succeed.
        entry = manager.entry("echo")
        assert entry is not None
        entry.config["command"] = ["nonexistent_mcp"]

        result = await _settle(manager.tool_registry, "echo_echo", {"text": "lost"})
        assert not result.success
        assert "MCP server 'echo'" in (result.error or "") and "Failed to start MCP server" in (
            result.error or ""
        )
    finally:
        await manager.shutdown()


async def test_a_reconnect_picks_up_a_changed_tool_list(db: Database) -> None:
    manager = await _connected(db)
    try:
        assert manager.tool_registry is not None
        await _kill(manager, "echo")
        entry = manager.entry("echo")
        assert entry is not None
        entry.config["environment"] = {"MOCK_TOOL_FILTER": "echo"}

        await manager.connect("echo")
        assert await _wait_status(manager, "echo", CONNECTED)
        assert _names(manager.tool_registry) == ["echo_echo"]
        assert [tool["name"] for tool in await manager.store.load("echo")] == ["echo"]
    finally:
        await manager.shutdown()


async def test_disconnect_removes_the_tools_and_connect_brings_them_back(db: Database) -> None:
    manager = await _connected(db)
    try:
        assert manager.tool_registry is not None
        first_pid = _pid(manager, "echo")

        await manager.disconnect("echo")
        assert manager.servers() == [{"name": "echo", "status": {"status": DISABLED}}]
        assert _names(manager.tool_registry) == []
        with pytest.raises(MCPError, match="disabled"):
            await manager.call_tool("echo", "echo", {})

        await manager.connect("echo")
        assert await _wait_status(manager, "echo", CONNECTED)
        assert _names(manager.tool_registry) == ALL_TOOLS
        # connect restarts: it is a new process, not the one that was disconnected.
        assert _pid(manager, "echo") != first_pid
    finally:
        await manager.shutdown()


# ── runtime add and remove ──────────────────────────────────────────────────


async def test_add_connects_in_the_background_and_replaces_an_existing_server(db: Database) -> None:
    manager = await _connected(db)
    try:
        assert manager.tool_registry is not None
        await manager.add("calc", _local(environment={"MOCK_TOOL_FILTER": "echo"}))
        assert await _wait_status(manager, "calc", CONNECTED)
        assert "calc_echo" in _names(manager.tool_registry) and "calc_fail" not in _names(
            manager.tool_registry
        )

        replaced_pid = _pid(manager, "calc")
        await manager.add("calc", _local(environment={"MOCK_TOOL_FILTER": "echo,fail"}))
        assert await _wait_status(manager, "calc", CONNECTED)
        assert sorted(
            name for name in _names(manager.tool_registry) if name.startswith("calc_")
        ) == [
            "calc_echo",
            "calc_fail",
        ]
        assert _pid(manager, "calc") != replaced_pid
        for _ in range(100):
            if not _alive(replaced_pid):
                break
            await asyncio.sleep(0.05)
        assert not _alive(replaced_pid)
    finally:
        await manager.shutdown()


async def test_add_refuses_a_config_that_is_not_a_server_config(db: Database) -> None:
    manager = await _connected(db)
    try:
        for bad in (None, {}, {"type": "local"}, {"type": "bogus"}, {"type": "remote"}):
            with pytest.raises(ValueError):
                await manager.add("bad", bad)
        assert [server["name"] for server in manager.servers()] == ["echo"]
    finally:
        await manager.shutdown()


async def test_add_of_a_remote_server_is_listed_as_failed_without_an_attempt(db: Database) -> None:
    manager = await _connected(db)
    try:
        await manager.add("cloud", {"type": "remote", "url": "https://example.com/mcp"})
        assert [server for server in manager.servers() if server["name"] == "cloud"] == [
            {
                "name": "cloud",
                "status": {"status": FAILED, "error": "Remote MCP servers are not supported yet"},
            }
        ]
    finally:
        await manager.shutdown()


async def test_add_honors_the_disabled_flag(db: Database) -> None:
    manager = await _connected(db)
    try:
        await manager.add("off", _local(disabled=True))
        await asyncio.sleep(0.2)
        assert [server for server in manager.servers() if server["name"] == "off"] == [
            {"name": "off", "status": {"status": DISABLED}}
        ]
        assert manager.tool_registry is not None
        assert not [name for name in _names(manager.tool_registry) if name.startswith("off_")]
    finally:
        await manager.shutdown()


async def test_remove_stops_the_server_and_takes_it_out(db: Database) -> None:
    manager = await _connected(db)
    try:
        assert manager.tool_registry is not None
        pid = _pid(manager, "echo")
        await manager.remove("echo")
        assert manager.servers() == [] and _names(manager.tool_registry) == []
        with pytest.raises(MCPServerNotFoundError) as caught:
            await manager.call_tool("echo", "echo", {})
        assert caught.value.server == "echo" and str(caught.value) == "MCP server not found: echo"
        with pytest.raises(MCPServerNotFoundError):
            await manager.remove("echo")
        for _ in range(100):
            if not _alive(pid):
                break
            await asyncio.sleep(0.05)
        assert not _alive(pid)
    finally:
        await manager.shutdown()


async def test_remove_while_the_server_is_stopping_cancels_the_attempt(tmp_path: Path) -> None:
    pid_file = tmp_path / "hung.pid"
    manager = MCPManager(ToolRegistryV2(), None, timeout={"startup": 30000})
    await manager.add("hung", _hung_server(pid_file))
    pid = await _wait_for_pid(pid_file)

    await manager.remove("hung")

    assert manager.servers() == []
    for _ in range(100):
        if not _alive(pid):
            break
        await asyncio.sleep(0.05)
    assert not _alive(pid)
    await manager.shutdown()


async def test_shutdown_while_a_server_is_stopping_leaves_no_process_behind(tmp_path: Path) -> None:
    pid_file = tmp_path / "hung.pid"
    manager = MCPManager(ToolRegistryV2(), None, timeout={"startup": 30000})
    await manager.add("hung", _hung_server(pid_file))
    pid = await _wait_for_pid(pid_file)

    started = time.monotonic()
    await manager.shutdown()

    assert time.monotonic() - started < 10
    for _ in range(100):
        if not _alive(pid):
            break
        await asyncio.sleep(0.05)
    assert not _alive(pid)


async def test_shutdown_stops_every_server_and_takes_the_tools_out(db: Database) -> None:
    manager = await _connected(db)
    assert manager.tool_registry is not None
    pid = _pid(manager, "echo")

    await manager.shutdown()

    assert _names(manager.tool_registry) == []
    for _ in range(100):
        if not _alive(pid):
            break
        await asyncio.sleep(0.05)
    assert not _alive(pid)


# ── configuration changes while running (OpenCode's reconcile) ─────────────


async def test_reload_starts_new_servers_and_replaces_changed_ones_without_touching_the_rest(
    db: Database,
) -> None:
    a, b = _local(), _local()
    manager = await _connected(db, {"a": a, "b": b})
    try:
        assert manager.tool_registry is not None
        pid_a, pid_b = _pid(manager, "a"), _pid(manager, "b")

        await manager.reload(
            {"a": a, "b": _local(environment={"MOCK_TOOL_FILTER": "echo"}), "c": _local()}
        )
        assert await _wait_status(manager, "c", CONNECTED) and await _wait_status(
            manager, "b", CONNECTED
        )

        # a did not change: it was not restarted. b did: it was. c is new.
        assert _pid(manager, "a") == pid_a
        assert _pid(manager, "b") != pid_b
        assert "b_echo" in _names(manager.tool_registry) and "b_fail" not in _names(
            manager.tool_registry
        )
        assert len(_names(manager.tool_registry)) == 9

        # Saving the same configuration again restarts nothing.
        pid_after = _pid(manager, "b")
        await manager.reload(
            {"a": a, "b": _local(environment={"MOCK_TOOL_FILTER": "echo"}), "c": _local()}
        )
        assert _pid(manager, "a") == pid_a and _pid(manager, "b") == pid_after

        # A server that left the configuration is stopped.
        await manager.reload({"a": _local()})
        assert [server["name"] for server in manager.servers()] == ["a"]
        assert _pid(manager, "a") == pid_a
    finally:
        await manager.shutdown()


async def test_a_server_removed_at_runtime_is_not_brought_back_by_a_configuration_change(
    db: Database,
) -> None:
    manager = await _connected(db)
    try:
        await manager.remove("echo")
        await manager.reload({"echo": _local()})
        assert manager.servers() == []

        # Adding it back by hand lifts the removal.
        await manager.add("echo", _local())
        assert await _wait_status(manager, "echo", CONNECTED)
        await manager.reload({"echo": _local()})
        assert [server["status"]["status"] for server in manager.servers()] == [CONNECTED]
    finally:
        await manager.shutdown()


async def test_a_server_added_at_runtime_survives_a_configuration_change(db: Database) -> None:
    manager = await _connected(db, {"cfg": _local()})
    try:
        await manager.add("runtime", _local())
        assert await _wait_status(manager, "runtime", CONNECTED)

        await manager.reload({"cfg": _local()})
        assert [server["name"] for server in manager.servers()] == ["cfg", "runtime"]
    finally:
        await manager.shutdown()


# ── the saved tool list ─────────────────────────────────────────────────────


async def test_saved_tools_are_listed_by_a_new_process_before_the_server_connects(
    tmp_path: Path,
) -> None:
    registry = ToolRegistryV2()
    first_db = Database(db_path=tmp_path / "mcp.db")
    await first_db.init()
    first = MCPManager(registry, McpToolStore(first_db), timeout={"startup": 5000})
    await first.load({"echo": _local()})
    await first.start()
    try:
        assert await _wait_status(first, "echo", CONNECTED)
    finally:
        await first.shutdown()
        await first_db.close()

    reopened = Database(db_path=tmp_path / "mcp.db")
    await reopened.init()
    try:
        fresh_registry = ToolRegistryV2()
        fresh = MCPManager(fresh_registry, McpToolStore(reopened), timeout={"startup": 5000})
        await fresh.load({"echo": _local()})  # not started yet
        assert fresh.servers() == [{"name": "echo", "status": {"status": PENDING}}]
        assert _names(fresh_registry) == ALL_TOOLS

        await fresh.start()
        assert await _wait_status(fresh, "echo", CONNECTED)
        assert _names(fresh_registry) == ALL_TOOLS
        await fresh.shutdown()
    finally:
        await reopened.close()


# ── resources ───────────────────────────────────────────────────────────────


async def test_resource_catalog_lists_resources_and_templates(db: Database) -> None:
    manager = await _connected(db)
    try:
        assert await manager.resource_catalog() == {
            "resources": [
                {
                    "server": "echo",
                    "name": "readme",
                    "uri": "mock://readme",
                    "description": "The readme",
                    "mimeType": "text/plain",
                }
            ],
            "templates": [
                {
                    "server": "echo",
                    "name": "files",
                    "uriTemplate": "mock://files/{path}",
                    "mimeType": "text/plain",
                }
            ],
        }
    finally:
        await manager.shutdown()


async def test_resource_catalog_skips_a_server_that_offers_no_resources(db: Database) -> None:
    manager = await _connected(db, {"live": _local()})
    try:
        entry = manager.entry("live")
        assert entry is not None
        real_client = entry.client

        class NoResources:
            is_connected = True

            async def list_resources(self) -> list[dict[str, Any]]:
                raise MCPError("Method not found")

            async def list_resource_templates(self) -> list[dict[str, Any]]:
                raise MCPError("Method not found")

        # A server without the resources capability answers "Method not found".
        entry.client = NoResources()  # type: ignore[assignment]
        try:
            assert await manager.resource_catalog() == {"resources": [], "templates": []}
        finally:
            entry.client = real_client  # the shutdown below stops the real process
    finally:
        await manager.shutdown()


# ── retries and timeouts ────────────────────────────────────────────────────


async def test_a_server_that_just_failed_is_not_retried_on_every_call(tmp_path: Path) -> None:
    """Like OpenCode's retry backoff: a hung server must not cost a full timeout on each call."""
    pid_file = tmp_path / "hung.pid"
    manager = MCPManager(ToolRegistryV2(), None, timeout={"startup": 500})
    await manager.load({"hung": _hung_server(pid_file)})
    await manager.start()
    try:
        assert await _wait_status(manager, "hung", FAILED, timeout=10)

        # Inside the backoff the call fails at once and says when a retry is due.
        started = time.monotonic()
        with pytest.raises(MCPError, match=r"retrying in 1s"):
            await manager.call_tool("hung", "echo", {})
        assert time.monotonic() - started < 0.4

        # A connect asked for is not held back: it tries again right away, and a
        # second failure in a row backs off for longer.
        await manager.connect("hung")
        entry = manager.entry("hung")
        assert entry is not None and entry.failures == 2 and entry.status == FAILED
        assert 1.0 < entry.retry_at - time.monotonic() <= 2.0
    finally:
        await manager.shutdown()


async def test_once_the_backoff_is_over_the_next_call_tries_again(tmp_path: Path) -> None:
    pid_file = tmp_path / "hung.pid"
    manager = MCPManager(ToolRegistryV2(), None, timeout={"startup": 300})
    await manager.load({"hung": _hung_server(pid_file)})
    await manager.start()
    try:
        assert await _wait_status(manager, "hung", FAILED, timeout=10)
        await asyncio.sleep(1.05)

        with pytest.raises(MCPError, match="not connected: MCP request 'initialize' timed out"):
            await manager.call_tool("hung", "echo", {})
        entry = manager.entry("hung")
        assert entry is not None and entry.failures == 2
    finally:
        await manager.shutdown()


async def test_a_server_with_its_own_startup_timeout_fails_within_it(tmp_path: Path) -> None:
    pid_file = tmp_path / "hung.pid"
    manager = MCPManager(ToolRegistryV2(), None)  # OpenCode's default: 30s to start
    await manager.load({"hung": {**_hung_server(pid_file), "timeout": {"startup": 300}}})
    started = time.monotonic()
    await manager.start()
    try:
        assert await _wait_status(manager, "hung", FAILED, timeout=15)
        assert time.monotonic() - started < 10
    finally:
        await manager.shutdown()


def test_timeouts_come_from_mcp_timeout_and_the_server_itself_wins() -> None:
    defaults = {"startup": 1000, "catalog": 2000, "execution": 3000}
    assert _timeouts({}, defaults) == (1.0, 2.0, 3.0)
    assert _timeouts({"timeout": {"startup": 500}}, defaults) == (0.5, 2.0, 3.0)
    # What is missing, or not a positive number of milliseconds, is OpenCode's default.
    assert _timeouts({"timeout": {"startup": 0, "catalog": "soon", "execution": True}}, None) == (
        DEFAULT_STARTUP_TIMEOUT,
        DEFAULT_CATALOG_TIMEOUT,
        DEFAULT_EXECUTION_TIMEOUT,
    )


# ── failure reporting ───────────────────────────────────────────────────────


async def test_a_misconfigured_server_keeps_its_reason_when_a_start_is_asked_for(
    db: Database,
) -> None:
    manager = MCPManager(ToolRegistryV2(), McpToolStore(db), timeout={"startup": 5000})
    await manager.load({"bad": {"type": "local"}})
    await manager.start()
    try:
        reason = "config.command must be a non-empty list of strings"
        await manager.connect("bad")
        assert manager.servers() == [{"name": "bad", "status": {"status": FAILED, "error": reason}}]
        with pytest.raises(MCPError, match="cannot start: " + reason):
            await manager.call_tool("bad", "echo", {})
    finally:
        await manager.shutdown()


async def test_a_bug_while_a_server_starts_is_reported_and_does_not_leave_it_pending(
    db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def explode(self: MCPClient) -> list[dict[str, Any]]:
        raise RuntimeError("boom")

    monkeypatch.setattr(MCPClient, "list_tools", explode)
    manager = MCPManager(ToolRegistryV2(), McpToolStore(db), timeout={"startup": 5000})
    await manager.load({"echo": _local()})
    await manager.start()
    try:
        assert await _wait_status(manager, "echo", FAILED)
        assert manager.servers() == [
            {"name": "echo", "status": {"status": FAILED, "error": "RuntimeError: boom"}}
        ]
    finally:
        await manager.shutdown()


async def test_a_null_environment_variable_is_not_passed_to_the_server(db: Database) -> None:
    manager = MCPManager(ToolRegistryV2(), McpToolStore(db), timeout={"startup": 5000})
    await manager.load({"echo": _local(environment={"MOCK_MARKER": None, "OTHER": "x"})})
    await manager.start()
    try:
        assert await _wait_status(manager, "echo", CONNECTED)
        # Not the text "None": the variable is left out, so the server inherits the parent's.
        assert _text(await manager.call_tool("echo", "where", {})) == f"cwd={os.getcwd()} marker="
    finally:
        await manager.shutdown()


# ── names ───────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("server", "tool", "expected"),
    [
        ("echo", "echo", "echo_echo"),
        ("my.server", "echo", "my_server_echo"),
        ("echo", "echo_loud", "echo_echo_loud"),
        ("my.server", "do it now", "my_server_do_it_now"),
    ],
)
def test_tool_names_are_the_server_and_the_tool_normalized_and_joined(
    server: str, tool: str, expected: str
) -> None:
    assert tool_name(server, tool) == expected


async def test_a_tool_whose_name_another_tool_already_has_is_skipped() -> None:
    registry = ToolRegistryV2()
    owner = MCPTool("someone", {"name": "echo", "inputSchema": {"type": "object"}}, _never_called)
    registry.register("echo_echo", owner, Scope.APPLICATION)
    manager = MCPManager(registry, None, timeout={"startup": 5000})
    await manager.load({"echo": _local()})
    await manager.start()
    try:
        assert await _wait_status(manager, "echo", CONNECTED)
        # The built-in owner keeps the name; the server's other tools are registered.
        assert registry.get("echo_echo") is owner
        assert _names(registry) == ["echo_fail", "echo_read_file", "echo_where"]
        entry = manager.entry("echo")
        assert entry is not None and entry.registered == {
            "echo_fail",
            "echo_read_file",
            "echo_where",
        }
    finally:
        await manager.shutdown()


def test_two_servers_cannot_own_the_same_name_the_first_one_keeps_it() -> None:
    registry = ToolRegistryV2()
    manager = MCPManager(registry, None)
    first = MCPServerEntry(
        name="a", config={"type": "local", "command": ["x"]}, tools=[{"name": "b_c"}]
    )
    second = MCPServerEntry(
        name="a_b", config={"type": "local", "command": ["x"]}, tools=[{"name": "c"}]
    )

    manager._sync_registry(first)
    manager._sync_registry(second)

    assert registry.get("a_b_c") is not None
    assert first.registered == {"a_b_c"} and second.registered == set()
    # Taking the first server away hands the name to nobody: the second is not retried.
    manager._unregister(first)
    assert registry.get("a_b_c") is None
