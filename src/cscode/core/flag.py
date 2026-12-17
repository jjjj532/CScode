"""Feature flag resolution, ported from OpenCode ``core/src/flag/resolve.ts``.

Resolution, highest priority first:

1. ``CSCODE_FLAGS``: a comma-separated list such as ``artifacts,-mcp_apps``; a
   leading ``-`` turns a flag off and ``all`` turns on every flag except
   opt-in-only ones and those disabled in the same list (``all,-mcp_apps``).
2. ``experimental.<key>``, then ``experimental.all_flags: true``.
   ``all_flags: false`` falls through rather than turning flags off.
3. On for local and dev builds, off for every other channel.

Opt-in-only flags skip both wildcards and default to off on every channel.
Local-only flags are off outside local and dev builds, whatever the environment
or config say.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal

from cscode.core.config import Config
from cscode.schema.flags import FLAG_REGISTRY, WILDCARD, FlagSpec

FlagSource = Literal["env", "config", "default"]

FLAGS_ENV: Final = "CSCODE_FLAGS"
CHANNEL_ENV: Final = "CSCODE_CHANNEL"
_ON_BY_DEFAULT: Final[frozenset[str]] = frozenset({"local", "dev"})


@dataclass(frozen=True, slots=True)
class FlagState:
    enabled: bool
    """Where ``enabled`` came from, highest priority first."""
    source: FlagSource


class FlagStates(dict[str, FlagState]):
    """Resolved flags. Reading an unregistered flag is a KeyError, never a silent False."""

    def __getitem__(self, key: str) -> FlagState:
        try:
            return super().__getitem__(key)
        except KeyError:
            msg = f"Unknown feature flag {key!r}; registered flags: {sorted(self)}"
            raise KeyError(msg) from None


def _parse_overrides(overrides: str | None) -> dict[str, bool]:
    parsed: dict[str, bool] = {}
    for item in (overrides or "").split(","):
        item = item.strip()
        if item:
            parsed[item[1:] if item.startswith("-") else item] = not item.startswith("-")
    return parsed


def resolve(
    *,
    channel: str,
    experimental: Mapping[str, object] | None = None,
    overrides: str | None = None,
    registry: Mapping[str, FlagSpec] = FLAG_REGISTRY,
) -> FlagStates:
    """Resolve every flag in ``registry`` for one build channel."""
    env = _parse_overrides(overrides)
    all_on = env.get(WILDCARD) is True
    experimental = experimental or {}
    all_flags = experimental.get("all_flags") is True
    on_by_default = channel in _ON_BY_DEFAULT

    states = FlagStates()
    for key, spec in registry.items():
        if spec.local_only and not on_by_default:
            states[key] = FlagState(False, "default")
            continue
        override = env.get(key)
        if override is None and all_on and not spec.opt_in_only:
            override = True
        configured = experimental.get(key)
        if configured is None and all_flags and not spec.opt_in_only:
            configured = True
        if override is not None:
            states[key] = FlagState(override, "env")
        elif isinstance(configured, bool):
            states[key] = FlagState(configured, "config")
        else:
            states[key] = FlagState(not spec.opt_in_only and on_by_default, "default")
    return states


def package_root() -> Path:
    """The ``cscode`` package directory."""
    return Path(__file__).resolve().parent.parent


def build_channel() -> str:
    """``CSCODE_CHANNEL`` when set; otherwise ``dev`` for a source checkout and ``release`` for an install."""
    explicit = os.environ.get(CHANNEL_ENV, "").strip().lower()
    if explicit:
        return explicit
    # src layout puts the package two levels below the repository root; a flat layout
    # has the repository root as the package directory itself.
    package_dir = package_root()
    return "dev" if any((parent / ".git").exists() for parent in (package_dir, *package_dir.parents[:3])) else "release"


def _experimental_settings(config: Config | None) -> dict[str, object]:
    experimental = config.experimental if config is not None else None
    if experimental is None:
        return {}
    settings: dict[str, object] = dict(experimental.flags)
    if experimental.all_flags is not None:
        settings["all_flags"] = experimental.all_flags
    return settings


def states_for(
    config: Config | None = None,
    *,
    channel: str | None = None,
    overrides: str | None = None,
    registry: Mapping[str, FlagSpec] = FLAG_REGISTRY,
) -> FlagStates:
    """Resolve the flags for a loaded config, the current build channel and ``CSCODE_FLAGS``."""
    return resolve(
        channel=channel or build_channel(),
        experimental=_experimental_settings(config),
        overrides=os.environ.get(FLAGS_ENV) if overrides is None else overrides,
        registry=registry,
    )
