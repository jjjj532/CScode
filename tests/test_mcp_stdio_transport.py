"""MCPClient against real server processes on the stdio transport.

Every test here launches a server as a subprocess and talks to it over its
real stdin/stdout. One of the servers is built with the official
@modelcontextprotocol/sdk, so the client is checked against the SDK and not
only against a mock written alongside it.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from collections.abc import AsyncIterator
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from cscode.mcp.client import MCPClient, MCPError

TESTS_DIR = Path(__file__).resolve().parent
MOCK_MCP = str(TESTS_DIR / "mock_mcp.py")
OFFICIAL_SDK_SERVER = TESTS_DIR / "mcp_servers" / "official_sdk_server.mjs"


@pytest.fixture
async def mock_client(tmp_path: Path) -> AsyncIterator[MCPClient]:
    client = MCPClient([sys.executable, MOCK_MCP], cwd=str(tmp_path), startup_timeout=5.0)
    await client.connect()
    try:
        yield client
    finally:
        await client.disconnect()


def _official_sdk_node_modules() -> str | None:
    """A node_modules directory holding the official SDK, if one is installed on this machine."""
    npx_cache = Path.home() / ".npm" / "_npx"
    if not npx_cache.is_dir() or not OFFICIAL_SDK_SERVER.is_file():
        return None
    for candidate in sorted(
        npx_cache.glob("*/node_modules/@modelcontextprotocol/sdk/package.json")
    ):
        if (candidate.parent / "dist" / "esm" / "server" / "mcp.js").is_file():
            return str(candidate.parent.parent.parent)
    return None


def _has_node(node: str) -> bool:
    import shutil

    return shutil.which(node) is not None


def _spawned_pids(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """The pids of the processes asyncio is asked to start, so a test can check one is gone."""
    spawned: list[int] = []
    start = asyncio.create_subprocess_exec

    async def recording(*args: object, **kwargs: object) -> asyncio.subprocess.Process:
        process = await start(*args, **kwargs)  # type: ignore[arg-type]
        spawned.append(process.pid)
        return process

    monkeypatch.setattr(asyncio, "create_subprocess_exec", recording)
    return spawned


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def _text(result: dict) -> str:
    return "\n".join(
        part.get("text", "") for part in result.get("content", []) if part.get("type") == "text"
    )


# ── the spec-conformant mock ───────────────────────────────────────────────


async def test_initialize_handshake_reports_the_server(mock_client: MCPClient) -> None:
    assert mock_client.is_connected
    assert mock_client.server_info["name"] == "mock-mcp"
    assert mock_client.server_info["title"] == "Mock MCP"


async def test_list_tools_returns_the_servers_tool_definitions(mock_client: MCPClient) -> None:
    tools = await mock_client.list_tools()
    assert [tool["name"] for tool in tools] == ["read_file", "echo", "fail", "where"]
    assert tools[1]["inputSchema"]["properties"] == {"text": {"type": "string"}}


async def test_call_tool_returns_the_content(mock_client: MCPClient) -> None:
    assert _text(await mock_client.call_tool("echo", {"text": "hello"})) == "hello"


async def test_a_tool_that_reports_an_error_is_a_result_not_an_exception(
    mock_client: MCPClient,
) -> None:
    result = await mock_client.call_tool("fail", {})
    assert result["isError"] is True and _text(result) == "it broke"


async def test_an_unknown_tool_is_a_json_rpc_error(mock_client: MCPClient) -> None:
    with pytest.raises(MCPError, match="not found"):
        await mock_client.call_tool("nonexistent", {})


async def test_resources_and_templates(mock_client: MCPClient) -> None:
    resources = await mock_client.list_resources()
    templates = await mock_client.list_resource_templates()
    assert [resource["uri"] for resource in resources] == ["mock://readme"]
    assert [template["uriTemplate"] for template in templates] == ["mock://files/{path}"]


async def test_cwd_and_environment_reach_the_server(tmp_path: Path) -> None:
    client = MCPClient(
        [sys.executable, MOCK_MCP],
        cwd=str(tmp_path),
        env={"MOCK_MARKER": "set-by-client"},
        startup_timeout=5.0,
    )
    await client.connect()
    try:
        # `env` is merged into the parent environment, so PATH and friends survive.
        assert _text(await client.call_tool("where", {})) == f"cwd={tmp_path} marker=set-by-client"
    finally:
        await client.disconnect()


async def test_discovery_and_execution_time_out_on_their_own(tmp_path: Path) -> None:
    """OpenCode has three timeouts: startup, catalog (discovery) and execution. Each governs its own requests."""
    client = MCPClient(
        [sys.executable, MOCK_MCP],
        cwd=str(tmp_path),
        env={"MOCK_STALL": "tools/list,tools/call"},
        startup_timeout=5.0,
        catalog_timeout=0.3,
        execution_timeout=0.6,
    )
    await client.connect()
    try:
        with pytest.raises(MCPError, match="tools/list' timed out after 0.3s"):
            await client.list_tools()
        with pytest.raises(MCPError, match="tools/call' timed out after 0.6s"):
            await client.call_tool("echo", {"text": "x"})
        # Ping is discovery too, and the connection itself is still usable.
        with pytest.raises(MCPError, match="ping' timed out after 0.3s"):
            await client.ping()
    finally:
        await client.disconnect()


async def test_ping(mock_client: MCPClient) -> None:
    await mock_client.ping()


# ── what the mock exercises implicitly ─────────────────────────────────────


async def test_server_logging_on_stderr_is_not_protocol_traffic(mock_client: MCPClient) -> None:
    """The mock writes "mock-mcp ready" to stderr before answering anything."""
    assert _text(await mock_client.call_tool("echo", {"text": "still works"})) == "still works"


async def test_messages_are_one_json_object_per_line() -> None:
    client = MCPClient(["echo"])
    writer = AsyncMock()
    client._writer = writer

    await client._send({"jsonrpc": "2.0", "id": 1, "method": "ping", "params": {"text": "a\nb"}})

    wire = writer.write.call_args.args[0]
    assert wire.endswith(b"\n") and wire.count(b"\n") == 1
    assert json.loads(wire)["params"] == {"text": "a\nb"}
    writer.drain.assert_awaited()


# ── a server that dies or never answers ────────────────────────────────────


async def test_a_server_that_exits_immediately_fails_the_handshake_instead_of_hanging() -> None:
    client = MCPClient([sys.executable, "-c", "pass"], startup_timeout=30.0)
    with pytest.raises(MCPError):
        await asyncio.wait_for(client.connect(), timeout=10)
    await client.disconnect()


async def test_a_server_that_never_answers_times_out_and_is_not_left_running(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """connect() stops the process it started when the handshake times out.

    This server is slow to come up, past the timeout. Under load an interpreter can
    be, and whether it is up by then must make no difference.
    """
    client = MCPClient([sys.executable, "-c", "import time; time.sleep(60)"], startup_timeout=0.5)
    spawned = _spawned_pids(monkeypatch)

    with pytest.raises(MCPError, match="initialize' timed out after 0.5s"):
        await asyncio.wait_for(client.connect(), timeout=10)

    assert not client.is_connected
    assert len(spawned) == 1
    # disconnect() waits for the process to end, so it is gone by the time connect() raises.
    assert not _alive(spawned[0])


async def test_a_server_that_exits_during_the_handshake_is_not_left_waiting() -> None:
    client = MCPClient(
        [sys.executable, "-c", 'print(\'{"jsonrpc": "2.0", "id": 1}\', flush=True)'],
        startup_timeout=5.0,
    )
    with pytest.raises(MCPError):
        await asyncio.wait_for(client.connect(), timeout=10)
    assert not client.is_connected


async def test_the_owner_is_told_when_the_server_is_killed(tmp_path: Path) -> None:
    reasons: list[str] = []
    client = MCPClient(
        [sys.executable, MOCK_MCP],
        cwd=str(tmp_path),
        startup_timeout=5.0,
        on_disconnect=lambda _client, reason: reasons.append(reason),
    )
    await client.connect()
    assert client.pid is not None
    os.kill(client.pid, 9)

    for _ in range(100):
        await asyncio.sleep(0.05)
        if reasons:
            break
    assert reasons == ["MCP server exited"]
    assert not client.is_connected
    with pytest.raises(MCPError, match="not connected"):
        await client.list_tools()


async def test_a_missing_executable_is_a_clear_error() -> None:
    client = MCPClient(["nonexistent_mcp"])
    with pytest.raises(MCPError, match="Failed to start MCP server"):
        await client.connect()


# ── the official SDK ───────────────────────────────────────────────────────


async def test_talks_to_a_server_built_with_the_official_sdk() -> None:
    node_modules = _official_sdk_node_modules()
    node = os.environ.get("NODE_TEST_NODE") or "node"
    if node_modules is None or not _has_node(node):
        pytest.skip(
            "the official @modelcontextprotocol/sdk (and node) is not installed on this machine"
        )
    client = MCPClient(
        [node, str(OFFICIAL_SDK_SERVER)],
        env={"NODE_MODULES_DIR": node_modules},
        startup_timeout=10.0,
    )
    await client.connect()
    try:
        assert client.server_info["name"] == "official-echo"
        assert "greet" in [tool["name"] for tool in await client.list_tools()]
        assert _text(await client.call_tool("greet", {"name": "cscode"})) == "hello cscode"
        assert (await client.call_tool("fail", {}))["isError"] is True
    finally:
        await client.disconnect()
