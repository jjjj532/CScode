"""C-5: compaction policy, ported from OpenCode core/src/session/compaction.ts (calculateCeiling).

The ceiling is the largest request the model takes while leaving room for its
reply: window minus the configured buffer, or window minus a default reserve.
"""

from __future__ import annotations

import math

import pytest

from cscode.core.compaction import (
    DEFAULT_CONTEXT_WINDOW,
    DEFAULT_KEEP_TOKENS,
    CompactionSettings,
    calculate_ceiling,
    measure_messages,
    parse_buffer,
    settings_from_config,
    should_compact,
)
from cscode.core.config import Config, load_config
from cscode.schema.messages import Message


def test_ceiling_with_a_percentage_buffer() -> None:
    assert calculate_ceiling(100_000, "20%") == 80_000
    # Math.round in the source rounds half up, unlike Python's round.
    assert calculate_ceiling(1001, "12.5%") == 1001 - 125


def test_ceiling_with_a_token_buffer() -> None:
    assert calculate_ceiling(100_000, 5000) == 95_000


def test_a_buffer_that_leaves_no_room_is_ignored() -> None:
    assert calculate_ceiling(100_000, "100%") == calculate_ceiling(100_000)
    assert calculate_ceiling(10_000, 10_000) == calculate_ceiling(10_000)


def test_without_a_buffer_the_reserve_is_15_percent_or_16k_whichever_is_larger() -> None:
    assert calculate_ceiling(128_000) == 128_000 - max(math.floor(128_000 * 0.15), 16_000) == 108_800
    # Below twice RESERVE_MIN the share is kept even when it is smaller than the minimum.
    assert calculate_ceiling(20_000) == 20_000 - 3000
    assert calculate_ceiling(32_000) == 32_000 - 16_000


def test_an_unknown_window_has_no_ceiling() -> None:
    assert calculate_ceiling(0) == math.inf
    assert calculate_ceiling(0, "20%") == math.inf


def test_buffer_is_a_share_from_1_to_99_percent_or_a_token_count() -> None:
    assert parse_buffer("1%") == "1%"
    assert parse_buffer("99.9%") == "99.9%"
    assert parse_buffer(500) == 500
    assert parse_buffer(0) == 0
    for bad in ("0%", "100%", "20", "abc", "-5%"):
        with pytest.raises(ValueError):
            Config.from_dict({"compaction": {"buffer": bad}})
    for bad in (-1, 1.5):
        with pytest.raises(ValueError):
            Config.from_dict({"compaction": {"buffer": bad}})


def test_should_compact_once_the_context_reaches_the_ceiling() -> None:
    settings = CompactionSettings(context_window=1000, buffer="20%")
    assert not should_compact(799, settings)
    assert should_compact(800, settings)
    assert not should_compact(10_000, CompactionSettings(auto=False, context_window=1000))
    assert not should_compact(10_000, CompactionSettings(context_window=0))


def test_settings_defaults_match_opencode() -> None:
    settings = settings_from_config(Config())
    assert settings == CompactionSettings(
        auto=True, background=True, keep_tokens=DEFAULT_KEEP_TOKENS, buffer=None, context_window=DEFAULT_CONTEXT_WINDOW
    )
    assert DEFAULT_KEEP_TOKENS == 15_000


def test_settings_are_read_from_the_config_and_round_trip() -> None:
    config = Config.from_dict(
        {"compaction": {"auto": False, "background": False, "keep_tokens": 7, "buffer": "10%", "context_window": 5000}}
    )
    settings = settings_from_config(config)
    assert (settings.auto, settings.background, settings.keep_tokens, settings.buffer, settings.context_window) == (
        False, False, 7, "10%", 5000,
    )
    again = Config.from_dict(config.to_dict())
    assert settings_from_config(again) == settings


def test_measure_adds_up_every_message() -> None:
    messages = [Message.user("a" * 400), Message.assistant("b" * 400)]
    assert measure_messages(messages) == 200
    assert measure_messages([]) == 0


def test_merging_a_config_layer_over_the_defaults_keeps_unset_keys_unset() -> None:
    """Config.merge hands the whole upper layer to from_dict when the lower one is the default."""
    merged = Config().merge(Config.from_dict({"compaction": {"context_window": 3000, "keep_tokens": 50}}))
    assert settings_from_config(merged) == CompactionSettings(keep_tokens=50, context_window=3000)


def test_settings_are_loaded_from_a_project_config_file(tmp_path: object) -> None:
    from pathlib import Path

    config_dir = Path(str(tmp_path))
    (config_dir / "config.yaml").write_text(
        "compaction:\n  context_window: 3000\n  keep_tokens: 50\n", encoding="utf-8"
    )
    settings = settings_from_config(load_config(config_dirs=[config_dir]))
    assert settings == CompactionSettings(keep_tokens=50, context_window=3000)
    assert settings.ceiling == 3000 - max(math.floor(3000 * 0.15), 0)

