"""Compaction policy, ported from OpenCode ``core/src/session/compaction.ts``.

The ceiling is the largest request the model takes while leaving room for its
reply: the context window minus the configured buffer, or minus a default
reserve. Automatic compaction runs once the active context reaches it.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Final, Union

from cscode.core.config import Config
from cscode.core.token_estimate import estimate_tokens
from cscode.schema.messages import Message

RESERVE_MIN: Final = 16_000
RESERVE_SHARE: Final = 0.15
DEFAULT_KEEP_TOKENS: Final = 15_000
#: CScode has no model catalogue yet (C-16 brings models.dev), so the window is
#: configured per installation instead of read per model.
DEFAULT_CONTEXT_WINDOW: Final = 128_000

Buffer = Union[str, int]
_PERCENT: Final = re.compile(r"[1-9]\d?(\.\d+)?%")


def parse_buffer(value: object) -> Buffer:
    """Validate ``compaction.buffer``: a share of the window (``"20%"``) or a token count."""
    if isinstance(value, bool):
        raise ValueError(f"compaction.buffer must be a share like \"20%\" or a token count, got {value!r}")
    if isinstance(value, int) and value >= 0:
        return value
    if isinstance(value, str) and _PERCENT.fullmatch(value):
        return value
    msg = f"compaction.buffer must be a share from 1% to 99% or a token count, got {value!r}"
    raise ValueError(msg)


def calculate_ceiling(window: int, buffer: Buffer | None = None) -> float:
    """Largest request the model takes while leaving room for its reply.

    An unknown window (``<= 0``) has no ceiling: only a provider rejection can
    limit the request. A buffer that leaves no room, such as one set for a
    larger model, is ignored.
    """
    if window <= 0:
        return math.inf
    if isinstance(buffer, str):
        # The source rounds half up (Math.round), unlike Python's round.
        tokens: float | None = math.floor(window * float(buffer[:-1]) / 100 + 0.5)
    else:
        tokens = buffer
    if tokens is not None and tokens < window:
        return float(window - tokens)
    return float(window - max(math.floor(window * RESERVE_SHARE), RESERVE_MIN if window >= 2 * RESERVE_MIN else 0))


@dataclass(frozen=True)
class CompactionSettings:
    auto: bool = True
    """Compact automatically once the context reaches the ceiling."""
    background: bool = True
    """Compact between runs; when false, compact right before the next prompt instead."""
    keep_tokens: int = DEFAULT_KEEP_TOKENS
    """Leave the most recent messages worth at least this many tokens unsummarized."""
    buffer: Buffer | None = None
    context_window: int = DEFAULT_CONTEXT_WINDOW
    """The model's context window in tokens; 0 when unknown."""

    @property
    def ceiling(self) -> float:
        return calculate_ceiling(self.context_window, self.buffer)


def settings_from_config(config: Config | None) -> CompactionSettings:
    compaction = config.compaction if config is not None else None
    if compaction is None:
        return CompactionSettings()
    return CompactionSettings(
        auto=compaction.auto,
        background=compaction.background,
        keep_tokens=compaction.keep_tokens,
        buffer=compaction.buffer,
        context_window=compaction.context_window,
    )


def measure_messages(messages: Iterable[Message]) -> int:
    return sum(estimate_tokens(message.content) for message in messages)


def should_compact(measured: int, settings: CompactionSettings) -> bool:
    return settings.auto and measured >= settings.ceiling
