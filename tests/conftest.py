from __future__ import annotations

import asyncio
import weakref
from collections.abc import Iterator
from typing import Any

import aiosqlite
import pytest
from pydantic import BaseModel

from cscode.tools2 import Tool, ToolRegistry, ToolResult
from cscode.utils.logging import setup_logging

setup_logging("DEBUG")

# ---------------------------------------------------------------------------
# Database hygiene
# ---------------------------------------------------------------------------
# aiosqlite runs a non-daemon worker thread per connection that only stops on
# close()/stop(). When a test fails, pytest keeps the traceback (and with it every
# fixture object) alive until interpreter shutdown, and the interpreter joins
# non-daemon threads BEFORE it finalizes objects, so the connection's __del__
# never runs and the whole pytest process hangs after printing its summary.
# Stopping the connection does not need an event loop, so conftest stops each
# one right after the test that opened it, and sweeps the rest at session end.

_CONNECTIONS: weakref.WeakSet[aiosqlite.Connection] = weakref.WeakSet()
_connect = aiosqlite.connect


def _tracking_connect(*args: Any, **kwargs: Any) -> aiosqlite.Connection:
    connection = _connect(*args, **kwargs)
    _CONNECTIONS.add(connection)
    return connection


aiosqlite.connect = _tracking_connect  # type: ignore[assignment]


def _stop(connection: aiosqlite.Connection) -> None:
    # _running flips to False once a connection is closed or stopped already.
    if getattr(connection, "_running", True):
        connection.stop()


@pytest.fixture(autouse=True)
def _stop_databases_opened_by_the_test() -> Iterator[None]:
    """Stop connections opened during this test once it is over.

    Connections that already existed before the test (session-scoped fixtures)
    are left alone and swept by pytest_sessionfinish.
    """
    before = set(_CONNECTIONS)
    yield
    for connection in set(_CONNECTIONS) - before:
        _stop(connection)


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    for connection in list(_CONNECTIONS):
        _stop(connection)


@pytest.fixture(scope="function")
def event_loop():
    """Create an instance of the default event loop for each test."""
    loop = asyncio.new_event_loop()
    yield loop
    loop.close()


# ---------------------------------------------------------------------------
# Test tools for contract tests
# ---------------------------------------------------------------------------

class _EchoInput(BaseModel):
    message: str = "hello"


class _EchoOutput(BaseModel):
    echo: str


class _EchoTool(Tool[_EchoInput, _EchoOutput]):
    name = "echo"
    description = "Echoes a message back"
    input_schema = _EchoInput
    output_schema = _EchoOutput

    async def execute(self, input: _EchoInput) -> ToolResult[_EchoOutput]:
        return ToolResult(success=True, data=_EchoOutput(echo=input.message))


@pytest.fixture
def tool() -> Tool[_EchoInput, _EchoOutput]:
    return _EchoTool()


@pytest.fixture
def registry_with_tools() -> ToolRegistry:
    r = ToolRegistry()
    r.register(_EchoTool())
    return r
