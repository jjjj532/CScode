"""Unit tests for MCPClient._read_loop — the newline-delimited JSON-RPC reader.

The wire format is the one the MCP specification defines for stdio: one
JSON-RPC message per line. An earlier version of these tests asserted
Content-Length framing, which is the LSP wire format and not MCP's.
"""

from __future__ import annotations

import asyncio
import json
from unittest.mock import AsyncMock

import pytest

from cscode.mcp.client import MCPClient, MCPError


def _line(data: dict) -> bytes:
    return (json.dumps(data) + "\n").encode("utf-8")


@pytest.fixture
def mock_reader() -> AsyncMock:
    reader = AsyncMock(spec=asyncio.StreamReader)
    # By default: closed stdout → the loop ends immediately.
    reader.readline.return_value = b""
    return reader


@pytest.fixture
def client(mock_reader: AsyncMock) -> MCPClient:
    cl = MCPClient(["echo", "test"])
    cl._reader = mock_reader
    return cl


async def _run_read_loop(client: MCPClient) -> asyncio.Task[None]:
    """Run _read_loop as a background task."""
    task = asyncio.create_task(client._read_loop())
    await asyncio.sleep(0)  # let the task start
    return task


def _pending(client: MCPClient, request_id: int) -> asyncio.Future:
    future: asyncio.Future = asyncio.get_running_loop().create_future()
    client._pending[request_id] = future
    return future


# ---------------------------------------------------------------------------
# Happy path
# ---------------------------------------------------------------------------


async def test_read_loop_resolves_pending_future(client: MCPClient, mock_reader: AsyncMock) -> None:
    """A well-formed JSON-RPC response resolves the matching pending future."""
    mock_reader.readline.side_effect = [_line({"jsonrpc": "2.0", "id": 1, "result": {"hello": "world"}}), b""]
    future = _pending(client, 1)

    await client._read_loop()

    assert future.result() == {"hello": "world"}


async def test_read_loop_handles_error_response(client: MCPClient, mock_reader: AsyncMock) -> None:
    """A JSON-RPC error response sets an exception on the pending future."""
    mock_reader.readline.side_effect = [
        _line({"jsonrpc": "2.0", "id": 1, "error": {"code": -32601, "message": "Method not found"}}),
        b"",
    ]
    future = _pending(client, 1)

    await client._read_loop()

    with pytest.raises(MCPError, match="Method not found"):
        future.result()


async def test_read_loop_unknown_id_ignored(client: MCPClient, mock_reader: AsyncMock) -> None:
    """A response whose id has no pending future is dropped without error."""
    mock_reader.readline.side_effect = [_line({"jsonrpc": "2.0", "id": 99, "result": {}}), b""]

    await client._read_loop()  # must not raise


async def test_read_loop_multiple_messages(client: MCPClient, mock_reader: AsyncMock) -> None:
    """Several messages in a row each resolve their own future."""
    mock_reader.readline.side_effect = [
        _line({"jsonrpc": "2.0", "id": 1, "result": {"n": 1}}),
        _line({"jsonrpc": "2.0", "id": 2, "result": {"n": 2}}),
        b"",
    ]
    first, second = _pending(client, 1), _pending(client, 2)

    await client._read_loop()

    assert (first.result(), second.result()) == ({"n": 1}, {"n": 2})


# ---------------------------------------------------------------------------
# Malformed and non-protocol input
# ---------------------------------------------------------------------------


async def test_read_loop_ignores_a_line_that_is_not_json(client: MCPClient, mock_reader: AsyncMock) -> None:
    """Garbage on stdout is skipped; the next real message still arrives."""
    mock_reader.readline.side_effect = [b"Content-Length: 42\r\n", b"not json at all\n", _line({"jsonrpc": "2.0", "id": 1, "result": "ok"}), b""]
    future = _pending(client, 1)

    await client._read_loop()

    assert future.result() == "ok"


async def test_read_loop_ignores_blank_lines(client: MCPClient, mock_reader: AsyncMock) -> None:
    mock_reader.readline.side_effect = [b"\n", b"  \n", _line({"jsonrpc": "2.0", "id": 1, "result": {}}), b""]
    future = _pending(client, 1)

    await client._read_loop()

    assert future.result() == {}


async def test_read_loop_ignores_server_notifications(client: MCPClient, mock_reader: AsyncMock) -> None:
    """A notification (no id) is logged and never resolved as a response."""
    mock_reader.readline.side_effect = [_line({"jsonrpc": "2.0", "method": "notifications/progress", "params": {}}), b""]

    await client._read_loop()  # must not raise


async def test_read_loop_answers_unsupported_server_requests_with_an_error(
    client: MCPClient, mock_reader: AsyncMock
) -> None:
    """A server-to-client request is refused explicitly instead of left waiting."""
    writer = AsyncMock()
    client._writer = writer
    mock_reader.readline.side_effect = [_line({"jsonrpc": "2.0", "id": 7, "method": "roots/list"}), b""]

    await client._read_loop()

    sent = json.loads(writer.write.call_args.args[0])
    assert sent["id"] == 7 and sent["error"]["code"] == -32601
    writer.drain.assert_awaited()


# ---------------------------------------------------------------------------
# End of stream
# ---------------------------------------------------------------------------


async def test_read_loop_stdin_closed_exits(client: MCPClient, mock_reader: AsyncMock) -> None:
    """When the server closes stdout the loop returns instead of raising."""
    mock_reader.readline.return_value = b""

    await client._read_loop()  # must return without raising

    assert not client.is_connected


async def test_read_loop_eof_fails_pending_requests(client: MCPClient, mock_reader: AsyncMock) -> None:
    """Requests still waiting when the server dies fail instead of hanging."""
    mock_reader.readline.return_value = b""
    future = _pending(client, 1)

    await client._read_loop()

    with pytest.raises(MCPError, match="exited"):
        future.result()
    assert client._pending == {}


async def test_read_loop_reports_the_drop_to_the_owner(client: MCPClient, mock_reader: AsyncMock) -> None:
    reasons: list[str] = []
    client._on_disconnect = lambda _client, reason: reasons.append(reason)
    mock_reader.readline.return_value = b""

    await client._read_loop()

    assert reasons == ["MCP server exited"]


async def test_read_loop_survives_a_broken_drop_callback(client: MCPClient, mock_reader: AsyncMock) -> None:
    def explode(_client: MCPClient, reason: str) -> None:
        raise RuntimeError("callback bug")

    client._on_disconnect = explode
    mock_reader.readline.return_value = b""

    await client._read_loop()  # must not raise


async def test_read_loop_cancelled_propagates(client: MCPClient, mock_reader: AsyncMock) -> None:
    """Cancellation (from disconnect) propagates."""
    async def never_answer() -> bytes:
        await asyncio.Event().wait()
        return b""

    mock_reader.readline.side_effect = never_answer
    task = await _run_read_loop(client)
    await asyncio.sleep(0.01)

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


async def test_read_loop_reader_is_none(client: MCPClient) -> None:
    client._reader = None
    await client._read_loop()  # no-op
