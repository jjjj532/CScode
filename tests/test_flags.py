"""C-11: feature flag resolution, ported from OpenCode core/src/flag/resolve.ts.

Rules: CSCODE_FLAGS (key / -key, then all) beats experimental.<key> (then
experimental.all_flags) beats the build channel default (on for local and dev,
off otherwise). Opt-in-only flags skip both wildcards and default off on every
channel; local-only flags stay off outside local and dev.
"""

from __future__ import annotations

import pytest

from cscode.core.config import Config
from cscode.core.flag import FlagState, build_channel, resolve, states_for
from cscode.schema.flags import FLAG_REGISTRY, UI_FLAGS, FlagSpec

DEV, RELEASE, LOCAL = "dev", "release", "local"
ON, OFF = FlagState(True, "default"), FlagState(False, "default")


def test_registry_only_lists_flags_with_a_planned_reader() -> None:
    assert list(FLAG_REGISTRY) == ["artifacts", "codemode", "mcp_apps"]
    assert UI_FLAGS == ("mcp_apps",)


def test_defaults_follow_the_build_channel() -> None:
    for channel in (DEV, LOCAL):
        assert all(state == ON for state in resolve(channel=channel).values()), channel
    assert all(state == OFF for state in resolve(channel=RELEASE).values())
    assert all(state == OFF for state in resolve(channel="beta").values())


def test_env_overrides_win_and_report_their_source() -> None:
    states = resolve(channel=RELEASE, overrides="artifacts,-mcp_apps")
    assert states["artifacts"] == FlagState(True, "env")
    assert states["mcp_apps"] == FlagState(False, "env")


def test_all_wildcard_honours_exclusions() -> None:
    states = resolve(channel=RELEASE, overrides="all,-mcp_apps")
    assert states["artifacts"] == FlagState(True, "env")
    assert states["mcp_apps"] == FlagState(False, "env")


def test_config_key_beats_the_channel_default() -> None:
    states = resolve(channel=RELEASE, experimental={"artifacts": True})
    assert states["artifacts"] == FlagState(True, "config")
    assert states["mcp_apps"] == OFF


def test_env_beats_config() -> None:
    states = resolve(channel=RELEASE, experimental={"artifacts": True}, overrides="-artifacts")
    assert states["artifacts"] == FlagState(False, "env")


def test_all_flags_switch() -> None:
    assert resolve(channel=RELEASE, experimental={"all_flags": True})["artifacts"] == FlagState(True, "config")
    # all_flags: false falls through instead of turning flags off ...
    assert resolve(channel=DEV, experimental={"all_flags": False})["artifacts"] == ON
    # ... and an explicit key still beats all_flags.
    assert resolve(channel=RELEASE, experimental={"all_flags": True, "artifacts": False})["artifacts"] == FlagState(
        False, "config"
    )


def test_opt_in_only_flags_need_to_be_named() -> None:
    registry = {**FLAG_REGISTRY, "risky": FlagSpec("risky", "needs an explicit opt-in", opt_in_only=True)}

    assert resolve(channel=DEV, registry=registry)["risky"] == OFF
    assert resolve(channel=DEV, overrides="all", registry=registry)["risky"] == OFF
    assert resolve(channel=DEV, experimental={"all_flags": True}, registry=registry)["risky"] == OFF
    assert resolve(channel=RELEASE, overrides="risky", registry=registry)["risky"] == FlagState(True, "env")
    assert resolve(channel=RELEASE, experimental={"risky": True}, registry=registry)["risky"] == FlagState(
        True, "config"
    )


def test_local_only_flags_stay_off_outside_dev_whatever_else_says() -> None:
    registry = {**FLAG_REGISTRY, "inner": FlagSpec("inner", "only in local and dev builds", local_only=True)}

    assert resolve(channel=DEV, registry=registry)["inner"] == ON
    forced = resolve(channel=RELEASE, overrides="inner", experimental={"inner": True}, registry=registry)
    assert forced["inner"] == OFF


def test_reading_an_unregistered_flag_is_an_error() -> None:
    with pytest.raises(KeyError):
        resolve(channel=DEV)["nope"]


def test_states_for_reads_experimental_from_a_config() -> None:
    config = Config.from_dict({"experimental": {"artifacts": True}})
    states = states_for(config, channel=RELEASE)
    assert states["artifacts"] == FlagState(True, "config")
    assert states_for(config, channel=RELEASE, overrides="-artifacts")["artifacts"] == FlagState(False, "env")


def test_channel_comes_from_the_environment_then_from_the_source_tree(
    monkeypatch: pytest.MonkeyPatch, tmp_path: object
) -> None:
    from pathlib import Path

    root = Path(str(tmp_path))
    monkeypatch.setattr("cscode.core.flag.package_root", lambda: root)
    monkeypatch.delenv("CSCODE_CHANNEL", raising=False)
    assert build_channel() == RELEASE
    (root / ".git").mkdir()
    assert build_channel() == DEV
    monkeypatch.setenv("CSCODE_CHANNEL", "release")
    assert build_channel() == RELEASE
