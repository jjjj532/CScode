"""C-11: experimental.<flag> and experimental.all_flags must survive the config layer.

ExperimentalConfig.from_dict used to drop every key that was not one of its three
fixed fields, so a flag could never be set from a config file or the saved config.
"""

from __future__ import annotations

from cscode.core.config import Config


def test_unknown_boolean_keys_become_flags_and_survive_a_round_trip() -> None:
    config = Config.from_dict({"experimental": {"artifacts": True, "streaming": False}})
    assert config.experimental is not None
    assert config.experimental.flags == {"artifacts": True}
    assert config.experimental.streaming is False

    dumped = config.to_dict()["experimental"]
    assert dumped["artifacts"] is True
    assert dumped["streaming"] is False
    assert "flags" not in dumped

    again = Config.from_dict(config.to_dict())
    assert again.experimental is not None and again.experimental.flags == {"artifacts": True}


def test_all_flags_round_trips_without_leaking_a_none() -> None:
    config = Config.from_dict({"experimental": {"all_flags": True}})
    assert config.experimental is not None and config.experimental.all_flags is True
    assert config.to_dict()["experimental"]["all_flags"] is True

    untouched = Config.from_dict({"experimental": {"streaming": True}})
    assert untouched.experimental is not None and untouched.experimental.all_flags is None
    assert "all_flags" not in untouched.to_dict()["experimental"]


def test_merging_two_config_layers_keeps_the_flags_of_both() -> None:
    base = Config.from_dict({"experimental": {"artifacts": True}})
    overlay = Config.from_dict({"experimental": {"mcp_apps": True}})
    merged = base.merge(overlay)
    assert merged.experimental is not None
    assert merged.experimental.flags == {"artifacts": True, "mcp_apps": True}

    later = merged.merge(Config.from_dict({"experimental": {"artifacts": False}}))
    assert later.experimental is not None
    assert later.experimental.flags == {"artifacts": False, "mcp_apps": True}


def test_non_boolean_unknown_keys_are_ignored_rather_than_stored() -> None:
    config = Config.from_dict({"experimental": {"artifacts": "yes"}})
    assert config.experimental is not None and config.experimental.flags == {}
