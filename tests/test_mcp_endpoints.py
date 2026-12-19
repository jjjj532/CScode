"""C-6: OpenCode's MCP endpoints (the ``server.mcp`` protocol group), over a real server process.

The wire shape is OpenCode v2.5.1's: ``{location, data}`` on reads, 204 on
mutations, ``McpServerNotFoundError {server, message}`` for an unknown server
and ``InvalidRequestError`` for a config that does not decode.
"""

from __future__ import annotations

import asyncio
import os
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from cscode.mcp.manager import CONNECTED, DISABLED, FAILED
from cscode.server.app import app
from cscode.server.state import state

MOCK_MCP = str(Path(__file__).resolve().parent / "mock_mcp.py")
NOT_FOUND = {
    "_tag": "McpServerNotFoundError",
    "message": "MCP server not found: ghost",
    "detail": "MCP server not found: ghost",
    "server": "ghost",
}


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("CSCODE_DB_PATH", str(tmp_path / "test.db"))
    # Saving the settings touches the keychain; leave the developer's real API key alone.
    monkeypatch.setattr(
        "cscode.core.keychain.KeychainStore.set_api_key", lambda self, username, key: None
    )
    monkeypatch.setattr(
        "cscode.core.keychain.KeychainStore.delete_api_key", lambda self, username: None
    )
    with TestClient(app) as c:
        yield c


def _local(**extra: object) -> dict[str, object]:
    return {"type": "local", "command": [sys.executable, MOCK_MCP], **extra}


def _servers(client: TestClient) -> list[dict[str, Any]]:
    return client.get("/api/mcp").json()["data"]


def _server(client: TestClient, name: str) -> dict[str, Any] | None:
    return next((server for server in _servers(client) if server["name"] == name), None)


def _wait_status(client: TestClient, name: str, status: str, timeout: float = 5.0) -> bool:
    """True once ``name`` reports ``status``. Servers connect in the background, so this polls."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        server = _server(client, name)
        if server is not None and server["status"]["status"] == status:
            return True
        client.portal.call(asyncio.sleep, 0.05)
    return False


def _wait_gone(client: TestClient, name: str, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if _server(client, name) is None:
            return True
        client.portal.call(asyncio.sleep, 0.05)
    return False


def _tool_names(client: TestClient) -> list[str]:
    return sorted(client.get("/api/tools").json()["tools"])


# ── reading ─────────────────────────────────────────────────────────────────


def test_list_answers_in_the_location_envelope(client: TestClient) -> None:
    assert client.get("/api/mcp").json() == {"location": {"directory": os.getcwd()}, "data": []}


def test_the_resource_catalog_answers_in_the_location_envelope(client: TestClient) -> None:
    client.put("/api/experimental/mcp/echo", json={"config": _local()})
    assert _wait_status(client, "echo", CONNECTED)

    body = client.get("/api/mcp/resource").json()
    assert body["location"] == {"directory": os.getcwd()}
    assert [resource["uri"] for resource in body["data"]["resources"]] == ["mock://readme"]
    assert [template["uriTemplate"] for template in body["data"]["templates"]] == [
        "mock://files/{path}"
    ]


# ── adding, connecting, disconnecting, removing ─────────────────────────────


def test_add_connects_in_the_background_then_lists_and_removes_a_server(client: TestClient) -> None:
    response = client.put("/api/experimental/mcp/echo", json={"config": _local()})
    assert response.status_code == 204 and response.content == b""
    # Like OpenCode's mcp.add, the server is connected after the response, not before it.
    assert _wait_status(client, "echo", CONNECTED)

    assert _servers(client) == [
        {"name": "echo", "status": {"status": CONNECTED}, "title": "Mock MCP"}
    ]
    # The tools are in the registry the agent is built from, next to the built-in tools.
    names = _tool_names(client)
    assert {"echo_echo", "echo_fail", "echo_read_file", "echo_where"} <= set(names)
    assert {"read", "bash"} <= set(names)
    assert state.tool_registry is not None
    assert "echo_echo" in [
        definition.name for definition in state.tool_registry.materialize().definitions
    ]

    assert client.delete("/api/experimental/mcp/echo").status_code == 204
    assert _servers(client) == []
    assert not [name for name in _tool_names(client) if name.startswith("echo_")]


def test_connect_and_disconnect(client: TestClient) -> None:
    client.put("/api/experimental/mcp/echo", json={"config": _local()})
    assert _wait_status(client, "echo", CONNECTED)

    assert client.post("/api/experimental/mcp/echo/disconnect").status_code == 204
    assert _server(client, "echo") == {"name": "echo", "status": {"status": DISABLED}}
    assert not [name for name in _tool_names(client) if name.startswith("echo_")]

    assert client.post("/api/experimental/mcp/echo/connect").status_code == 204
    assert _wait_status(client, "echo", CONNECTED)
    assert "echo_echo" in _tool_names(client)


def test_a_server_that_cannot_start_is_still_a_204_and_reports_why(client: TestClient) -> None:
    response = client.put(
        "/api/experimental/mcp/broken", json={"config": {"type": "local", "command": ["nope"]}}
    )
    assert response.status_code == 204

    server = _server(client, "broken")
    assert server is not None and server["status"]["status"] == FAILED
    assert "Failed to start MCP server" in server["status"]["error"]
    # Trying again is not an HTTP error either.
    assert client.post("/api/experimental/mcp/broken/connect").status_code == 204


def test_adding_a_remote_server_is_accepted_and_listed_as_not_supported(client: TestClient) -> None:
    response = client.put(
        "/api/experimental/mcp/cloud", json={"config": {"type": "remote", "url": "https://x.test"}}
    )
    assert response.status_code == 204
    assert _server(client, "cloud") == {
        "name": "cloud",
        "status": {"status": FAILED, "error": "Remote MCP servers are not supported yet"},
    }


def test_a_server_added_with_disabled_is_listed_without_being_started(client: TestClient) -> None:
    client.put("/api/experimental/mcp/off", json={"config": _local(disabled=True)})
    assert _server(client, "off") == {"name": "off", "status": {"status": DISABLED}}
    assert not [name for name in _tool_names(client) if name.startswith("off_")]


# ── errors ──────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"config": None},
        {"config": {}},
        {"config": {"type": "local"}},
        {"config": {"type": "local", "command": "not-a-list"}},
        {"config": {"type": "local", "command": []}},
        {"config": {"type": "bogus"}},
        {"config": {"type": "remote"}},
    ],
)
def test_a_config_that_is_not_a_server_config_is_an_invalid_request(
    client: TestClient, body: dict[str, Any]
) -> None:
    response = client.put("/api/experimental/mcp/bad", json=body)
    assert response.status_code == 400, body
    error = response.json()
    assert (
        error["_tag"] == "InvalidRequestError"
        and error["kind"] == "Payload"
        and error["field"] == "config"
    )
    assert error["message"]
    assert _servers(client) == []


@pytest.mark.parametrize("method", ("delete", "connect", "disconnect"))
def test_an_unknown_server_is_mcp_server_not_found(client: TestClient, method: str) -> None:
    if method == "delete":
        response = client.delete("/api/experimental/mcp/ghost")
    else:
        response = client.post(f"/api/experimental/mcp/ghost/{method}")
    assert response.status_code == 404
    assert response.json() == NOT_FOUND


# ── where servers come from ─────────────────────────────────────────────────


def test_configured_servers_are_connected_at_startup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from cscode.core.config import Config

    monkeypatch.setenv("CSCODE_DB_PATH", str(tmp_path / "startup.db"))
    monkeypatch.setattr(
        "cscode.core.config.load_config",
        lambda *a, **k: Config(mcp={"servers": {"from-config": _local()}}),
    )
    with TestClient(app) as second:
        assert _wait_status(second, "from-config", CONNECTED)
        # A hyphen is allowed in a name, so it is kept: normalizedName only replaces what is not [a-zA-Z0-9_-].
        assert "from-config_echo" in _tool_names(second)


def test_servers_saved_by_the_settings_screen_start_and_follow_what_is_saved(
    client: TestClient,
) -> None:
    saved = [
        {"name": "ui", "command": sys.executable, "args": [MOCK_MCP], "env": {}, "enabled": True}
    ]

    # The settings screen sends its own shape; the servers used to be stored and never run.
    assert client.post("/api/config", json={"mcp_servers": saved}).status_code == 200
    assert _wait_status(client, "ui", CONNECTED)
    assert "ui_echo" in _tool_names(client)

    # Saving the same servers again restarts nothing.
    first = _tool_names(client)
    assert client.put("/api/config", json={"mcp_servers": saved}).status_code == 200
    assert _server(client, "ui") == {
        "name": "ui",
        "status": {"status": CONNECTED},
        "title": "Mock MCP",
    }
    assert _tool_names(client) == first

    # Taking the server out of the settings takes it out of the runtime, without a restart.
    assert client.put("/api/config", json={"mcp_servers": []}).status_code == 200
    assert _wait_gone(client, "ui")
    assert not [name for name in _tool_names(client) if name.startswith("ui_")]


def test_a_server_that_is_disabled_in_the_settings_is_not_started(client: TestClient) -> None:
    saved = [
        {"name": "off", "command": sys.executable, "args": [MOCK_MCP], "env": {}, "enabled": False}
    ]
    assert client.post("/api/config", json={"mcp_servers": saved}).status_code == 200
    assert _server(client, "off") == {"name": "off", "status": {"status": DISABLED}}
    assert not [name for name in _tool_names(client) if name.startswith("off_")]
