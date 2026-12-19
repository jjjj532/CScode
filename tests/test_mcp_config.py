"""C-6: ``mcp.servers`` in the configuration, and the ``mcp_servers`` of the settings screen.

The settings screen stores ``mcp_servers: [{name, command, args, env, enabled}]``.
``Config.from_dict`` folds those into OpenCode's ``mcp.servers`` shape; they
used to be dropped on load, so a server configured there never ran.
"""

from __future__ import annotations

from typing import Any

import pytest

from cscode.core.config import Config

SETTINGS_SCREEN_SERVERS: list[dict[str, Any]] = [
    {
        "name": "docs",
        "command": "npx",
        "args": ["-y", "@mcp/docs"],
        "env": {"TOKEN": "t"},
        "enabled": True,
    },
    {"name": "off", "command": "uvx", "args": [], "env": {}, "enabled": False},
]
DOCS = {
    "type": "local",
    "command": ["npx", "-y", "@mcp/docs"],
    "environment": {"TOKEN": "t"},
    "disabled": False,
}
OFF = {"type": "local", "command": ["uvx"], "environment": {}, "disabled": True}


def _servers(config: Config) -> dict[str, Any]:
    assert config.mcp is not None
    return config.mcp.servers


def test_servers_in_opencode_shape_load_as_given() -> None:
    servers = {
        "docs": {
            "type": "local",
            "command": ["npx", "docs"],
            "environment": {"A": "1"},
            "disabled": True,
        }
    }

    config = Config.from_dict({"mcp": {"servers": servers}})

    assert _servers(config) == servers
    assert config.to_dict()["mcp"] == {"servers": servers, "timeout": None}


def test_servers_of_the_settings_screen_become_mcp_servers() -> None:
    config = Config.from_dict({"mcp_servers": SETTINGS_SCREEN_SERVERS})
    assert _servers(config) == {"docs": DOCS, "off": OFF}


def test_an_explicit_mcp_server_wins_over_one_of_the_settings_screen_with_the_same_name() -> None:
    explicit = {"type": "local", "command": ["other"]}
    config = Config.from_dict(
        {"mcp": {"servers": {"docs": explicit}}, "mcp_servers": SETTINGS_SCREEN_SERVERS}
    )
    assert _servers(config) == {"docs": explicit, "off": OFF}


def test_entries_of_the_settings_screen_without_a_name_are_ignored() -> None:
    config = Config.from_dict(
        {"mcp_servers": [{"command": "x"}, "junk", None, {"name": "ok", "command": "x"}]}
    )
    assert _servers(config) == {
        "ok": {"type": "local", "command": ["x"], "environment": {}, "disabled": False}
    }


def test_a_mcp_section_that_is_not_an_object_is_left_alone() -> None:
    # An older shape put a list under `mcp`. It is not this one, and it does not fail the load.
    assert Config.from_dict({"mcp": [{"name": "x", "command": "y"}]}).mcp is None


def test_a_configuration_mistake_never_makes_the_configuration_unloadable(
    capsys: pytest.CaptureFixture[str],
) -> None:
    # `load_config` is called on every request that needs the configuration: an exception
    # here would fail all of them.
    config = Config.from_dict({"mcp": {"servers": ["not", "keyed"]}})
    assert config.mcp is not None and config.mcp.servers == {}

    # A server that is not an object is kept as it is: GET /api/mcp reports it as failed.
    assert _servers(Config.from_dict({"mcp": {"servers": {"bad": "nope"}}})) == {"bad": "nope"}


def test_a_layer_replaces_the_servers_it_names_and_keeps_the_rest_when_it_names_none() -> None:
    a = {"type": "local", "command": ["a"]}
    b = {"type": "local", "command": ["b"]}
    base = Config.from_dict({"mcp": {"servers": {"a": a}}})

    with_other_mcp_keys = Config.from_dict({"mcp": {"timeout": {"startup": 5000}}})
    merged = base.merge(with_other_mcp_keys)
    assert _servers(merged) == {"a": a}
    assert merged.mcp is not None and merged.mcp.timeout == {"startup": 5000}

    naming_servers = Config.from_dict({"mcp": {"servers": {"b": b}}})
    assert _servers(base.merge(naming_servers)) == {"b": b}


def test_mcp_timeout_loads_and_survives_a_round_trip() -> None:
    timeout = {"startup": 5000, "execution": 600000}
    config = Config.from_dict({"mcp": {"timeout": timeout}})
    assert config.mcp is not None and config.mcp.timeout == timeout
    assert Config.from_dict(config.to_dict()).mcp == config.mcp


def test_a_layer_that_does_not_mention_mcp_keeps_the_servers_of_the_layer_below() -> None:
    base = Config.from_dict({"mcp_servers": SETTINGS_SCREEN_SERVERS})
    assert _servers(base.merge(Config.from_dict({"model": "some-model"}))) == {
        "docs": DOCS,
        "off": OFF,
    }


def test_an_environment_variable_for_mcp_does_not_fail_the_configuration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CSCODE_MCP", "not-an-object")
    from_env = Config.from_env()
    assert from_env is not None and from_env.mcp is None
