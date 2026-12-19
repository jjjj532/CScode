from __future__ import annotations

import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

import yaml

if TYPE_CHECKING:
    from cscode.storage.db import Database


from cscode.core.errors import ConfigError
from cscode.utils.logging import get_logger

logger = get_logger(__name__)

# ---------------------------------------------------------------------------
# Sub-config dataclasses
# ---------------------------------------------------------------------------


@dataclass
class ExperimentalConfig:
    """Configuration for experimental features."""

    tools_v2: bool = False
    streaming: bool = True
    mcp: bool = False
    all_flags: bool | None = None
    """``experimental.all_flags``: turn on every non-opt-in-only flag when true."""
    flags: dict[str, bool] = field(default_factory=dict)
    """``experimental.<flag>`` settings, keyed by flag name."""

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ExperimentalConfig:
        valid = set(cls.__dataclass_fields__)
        filtered = {k: v for k, v in data.items() if k in valid}
        # Unknown boolean keys are feature flags (experimental.<flag>); keep them instead
        # of dropping them, so a flag can be set from a config file or the saved config.
        unknown_flags = {k: v for k, v in data.items() if k not in valid and isinstance(v, bool)}
        if unknown_flags:
            filtered["flags"] = dict(unknown_flags)
        config = cls(**filtered)
        object.__setattr__(config, "_explicit_fields", set(filtered))
        return config

    def flatten(self) -> dict[str, Any]:
        """Settings in config shape: flags sit next to the fixed keys, as they were read."""
        flat = asdict(self)
        flat.pop("flags", None)
        if flat.get("all_flags") is None:
            flat.pop("all_flags", None)
        flat.update(self.flags)
        return flat

    def to_dict(self) -> dict[str, Any]:
        return self.flatten()

    def merge(self, other: ExperimentalConfig) -> ExperimentalConfig:
        merged = asdict(self)
        other_explicit: set[str] | None = getattr(other, "_explicit_fields", None)
        for k, v in asdict(other).items():
            if other_explicit is not None and k not in other_explicit:
                continue
            if k == "flags":
                # Flags set by one layer must not erase flags set by another.
                merged[k] = {**merged.get(k, {}), **v}
                continue
            merged[k] = v
        return ExperimentalConfig(**merged)


@dataclass
class FormatterConfig:
    """Configuration for code formatters."""

    enabled: bool = True
    line_length: int = 88
    python: str = "ruff"
    javascript: str | None = None
    typescript: str | None = None
    rust: str | None = None
    go: str | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> FormatterConfig:
        valid = set(cls.__dataclass_fields__)
        filtered = {k: v for k, v in data.items() if k in valid}
        config = cls(**filtered)
        object.__setattr__(config, "_explicit_fields", set(filtered))
        return config

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def merge(self, other: FormatterConfig) -> FormatterConfig:
        merged = asdict(self)
        other_explicit: set[str] | None = getattr(other, "_explicit_fields", None)
        for k, v in asdict(other).items():
            if other_explicit is not None and k not in other_explicit:
                continue
            merged[k] = v
        return FormatterConfig(**merged)


@dataclass
class MarkdownConfig:
    """Configuration for markdown rendering."""

    render: bool = True
    line_wrapping: bool = True

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MarkdownConfig:
        valid = set(cls.__dataclass_fields__)
        filtered = {k: v for k, v in data.items() if k in valid}
        config = cls(**filtered)
        object.__setattr__(config, "_explicit_fields", set(filtered))
        return config

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def merge(self, other: MarkdownConfig) -> MarkdownConfig:
        merged = asdict(self)
        other_explicit: set[str] | None = getattr(other, "_explicit_fields", None)
        for k, v in asdict(other).items():
            if other_explicit is not None and k not in other_explicit:
                continue
            merged[k] = v
        return MarkdownConfig(**merged)


@dataclass
class ToolOutputConfig:
    """Configuration for tool output rendering."""

    max_chars: int = 10000
    truncation_message: str = "[truncated]"

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ToolOutputConfig:
        valid = set(cls.__dataclass_fields__)
        filtered = {k: v for k, v in data.items() if k in valid}
        config = cls(**filtered)
        object.__setattr__(config, "_explicit_fields", set(filtered))
        return config

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def merge(self, other: ToolOutputConfig) -> ToolOutputConfig:
        merged = asdict(self)
        other_explicit: set[str] | None = getattr(other, "_explicit_fields", None)
        for k, v in asdict(other).items():
            if other_explicit is not None and k not in other_explicit:
                continue
            merged[k] = v
        return ToolOutputConfig(**merged)


@dataclass
class LSPConfig:
    """Configuration for Language Server Protocol integration."""

    enabled: bool = True
    diagnostics: bool = True
    code_actions: bool = True

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> LSPConfig:
        valid = set(cls.__dataclass_fields__)
        filtered = {k: v for k, v in data.items() if k in valid}
        config = cls(**filtered)
        object.__setattr__(config, "_explicit_fields", set(filtered))
        return config

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def merge(self, other: LSPConfig) -> LSPConfig:
        merged = asdict(self)
        other_explicit: set[str] | None = getattr(other, "_explicit_fields", None)
        for k, v in asdict(other).items():
            if other_explicit is not None and k not in other_explicit:
                continue
            merged[k] = v
        return LSPConfig(**merged)


@dataclass
class ReferenceConfig:
    """Configuration for reference/documentation search."""

    max_results: int = 5
    include_snippets: bool = True

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ReferenceConfig:
        valid = set(cls.__dataclass_fields__)
        filtered = {k: v for k, v in data.items() if k in valid}
        config = cls(**filtered)
        object.__setattr__(config, "_explicit_fields", set(filtered))
        return config

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def merge(self, other: ReferenceConfig) -> ReferenceConfig:
        merged = asdict(self)
        other_explicit: set[str] | None = getattr(other, "_explicit_fields", None)
        for k, v in asdict(other).items():
            if other_explicit is not None and k not in other_explicit:
                continue
            merged[k] = v
        return ReferenceConfig(**merged)


@dataclass
class CompactionConfig:
    """Automatic context compaction (OpenCode Config.Compaction)."""

    auto: bool = True
    background: bool = True
    keep_tokens: int = 15_000
    buffer: str | int | None = None
    context_window: int = 128_000

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CompactionConfig:
        """Load the section. A value that is not valid is ignored, never an error.

        ``load_config`` runs on every request that needs the configuration, so one
        bad value here must not fail them all. An ignored key is not marked as set,
        which leaves a valid value from a lower layer in place.
        """
        valid = set(cls.__dataclass_fields__)
        filtered: dict[str, Any] = {}
        for key, value in data.items():
            if key not in valid or value is None:
                # None means unset (a config layer that never set the key).
                continue
            try:
                filtered[key] = _checked_compaction_value(key, value)
            except ValueError as e:
                # Deliberate, see the docstring: the default is used for this key.
                logger.warning("Ignoring %s; the default is used instead", e)
        config = cls(**filtered)
        object.__setattr__(config, "_explicit_fields", set(filtered))
        return config

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def merge(self, other: CompactionConfig) -> CompactionConfig:
        merged = asdict(self)
        other_explicit: set[str] | None = getattr(other, "_explicit_fields", None)
        for k, v in asdict(other).items():
            if other_explicit is not None and k not in other_explicit:
                continue
            merged[k] = v
        return CompactionConfig(**merged)


def _checked_compaction_value(key: str, value: Any) -> Any:
    """One value of the ``compaction`` section, checked. Raises ValueError naming the key and the value."""
    # Imported here: core.compaction reads this module at import time.
    from cscode.core.compaction import parse_buffer

    if key == "buffer":
        return parse_buffer(value)
    if key in ("auto", "background"):
        if not isinstance(value, bool):
            msg = f"compaction.{key} must be true or false, got {value!r}"
            raise ValueError(msg)
    elif isinstance(value, bool) or not isinstance(value, int) or value < 0:
        msg = f"compaction.{key} must be a non-negative integer, got {value!r}"
        raise ValueError(msg)
    return value


@dataclass
class McpConfig:
    """The ``mcp`` section: servers keyed by name (OpenCode ``mcp.servers``) and ``mcp.timeout``.

    The values of ``servers`` are OpenCode ``Mcp.ServerConfig`` objects and are kept
    as given. A server that turns out to be misconfigured is reported as ``failed``
    by ``GET /api/mcp``; a mistake here never makes the configuration unloadable,
    which would fail every request that reads it.
    """

    servers: dict[str, Any] = field(default_factory=dict)
    timeout: dict[str, Any] | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> McpConfig:
        servers = data.get("servers")
        if servers is not None and not isinstance(servers, dict):
            logger.warning("Ignoring mcp.servers: it must be an object keyed by server name")
            servers = None
        timeout = data.get("timeout")
        config_obj = cls(
            servers=dict(servers) if isinstance(servers, dict) else {},
            timeout=dict(timeout) if isinstance(timeout, dict) else None,
        )
        object.__setattr__(config_obj, "_explicit_fields", {key for key in ("servers", "timeout") if key in data})
        return config_obj

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _mcp_section(data: dict[str, Any]) -> dict[str, Any] | None:
    """The ``mcp`` section with the servers of the settings screen folded in, or None.

    The settings screen stores what it manages as ``mcp_servers: [{name, command,
    args, env, enabled}]``. Each becomes an ``mcp.servers`` entry in OpenCode's
    shape, under a name an explicit ``mcp.servers`` does not already use. Stored
    that way they used to be dropped on load, so the servers never ran.

    None when there is nothing to fold in: the section is then used exactly as
    written, so one without ``servers`` does not count as naming any.
    """
    legacy = data.get("mcp_servers")
    if not isinstance(legacy, list):
        return None
    mcp = data.get("mcp")
    listed = mcp.get("servers") if isinstance(mcp, dict) else None
    servers: dict[str, Any] = dict(listed) if isinstance(listed, dict) else {}
    for item in legacy:
        if not isinstance(item, dict) or not item.get("name"):
            continue
        servers.setdefault(
            str(item["name"]),
            {
                "type": "local",
                "command": [str(item.get("command") or ""), *[str(arg) for arg in item.get("args") or []]],
                "environment": dict(item.get("env") or {}),
                "disabled": item.get("enabled") is False,
            },
        )
    return {**(mcp if isinstance(mcp, dict) else {}), "servers": servers}


# ---------------------------------------------------------------------------
# Sub-config dispatch map
# ---------------------------------------------------------------------------
_SUB_CONFIG_CLASSES: dict[str, type] = {
    "experimental": ExperimentalConfig,
    "formatter": FormatterConfig,
    "markdown": MarkdownConfig,
    "tool_output": ToolOutputConfig,
    "lsp": LSPConfig,
    "reference": ReferenceConfig,
    "compaction": CompactionConfig,
    "mcp": McpConfig,
}

# ---------------------------------------------------------------------------
# Config key schema reference (P2-10)
# ---------------------------------------------------------------------------

CONFIG_KEY_META: dict[str, dict[str, str]] = {
    "provider": {
        "type": "string",
        "default": "openai",
        "description": "LLM provider name (openai, anthropic, ollama, gemini, azure, openrouter)",
    },
    "model": {
        "type": "string",
        "default": "gpt-4o",
        "description": "Model identifier for the selected provider",
    },
    "api_base": {
        "type": "string",
        "default": "",
        "description": "Custom API base URL for self-hosted or compatible providers",
    },
    "api_key": {
        "type": "string",
        "default": "",
        "description": "Primary API key. Resolved in priority: config → keychain → env var (OPENAI_API_KEY, ANTHROPIC_API_KEY, etc.)",
    },
    "max_tokens": {
        "type": "int",
        "default": "4096",
        "description": "Maximum tokens per LLM response",
    },
    "temperature": {
        "type": "float",
        "default": "0.3",
        "description": "Response randomness (0.0 = deterministic, 2.0 = very random)",
    },
    "top_p": {
        "type": "float",
        "default": "0.3",
        "description": "Nucleus sampling threshold",
    },
    "system_prompt": {
        "type": "string",
        "default": "",
        "description": "Custom system prompt override",
    },
    "theme": {
        "type": "string",
        "default": "catppuccin",
        "description": "UI theme name",
    },
    "tui_cwd": {
        "type": "string",
        "default": "",
        "description": "TUI working directory override (empty = default)",
    },
    "tui_host_attention": {
        "type": "string",
        "default": "",
        "description": "TUI host attention mode (bell, flash, or empty for none)",
    },
    "OPENAI_API_KEY": {
        "type": "string",
        "default": "",
        "description": "OpenAI API key (alternative to api_key with provider=openai)",
    },
    "ANTHROPIC_API_KEY": {
        "type": "string",
        "default": "",
        "description": "Anthropic API key (alternative to api_key with provider=anthropic)",
    },
    "GEMINI_API_KEY": {
        "type": "string",
        "default": "",
        "description": "Google Gemini API key",
    },
    "MODEL": {
        "type": "string",
        "default": "",
        "description": "Model override via environment variable",
    },
    "PROVIDER": {
        "type": "string",
        "default": "",
        "description": "Provider override via environment variable",
    },
}


@dataclass
class Config:
    provider: str = "openai"
    model: str = "gpt-4o"
    api_base: str | None = None
    api_key: str | None = None
    max_tokens: int = 4096
    temperature: float = 0.3
    top_p: float = 0.3
    system_prompt: str | None = None
    theme: str = "catppuccin"
    tui_cwd: str = ""
    tui_host_attention: str = ""

    # Sub-config modules
    experimental: ExperimentalConfig | None = None
    formatter: FormatterConfig | None = None
    markdown: MarkdownConfig | None = None
    tool_output: ToolOutputConfig | None = None
    lsp: LSPConfig | None = None
    reference: ReferenceConfig | None = None
    compaction: CompactionConfig | None = None
    mcp: McpConfig | None = None

    def __post_init__(self) -> None:
        if not 0.0 <= self.temperature <= 2.0:
            raise ConfigError(f"temperature must be 0.0-2.0, got {self.temperature}")
        if self.max_tokens < 1:
            raise ConfigError(f"max_tokens must be >= 1, got {self.max_tokens}")
        # Convert any sub-config dict values (from asdict/merge) to dataclass instances
        for _key, _cls in _SUB_CONFIG_CLASSES.items():
            _val = getattr(self, _key, None)
            if isinstance(_val, dict):
                object.__setattr__(self, _key, _cls.from_dict(_val))  # type: ignore[attr-defined]

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Config:
        valid_keys = cls.__dataclass_fields__.keys()
        mcp_section = _mcp_section(data)
        if mcp_section is not None:
            data = {**data, "mcp": mcp_section}
        filtered: dict[str, Any] = {}
        for k, v in data.items():
            if k not in valid_keys:
                continue
            # Treat empty string as None for string fields
            if isinstance(v, str) and not v:
                continue
            # Sub-config dicts: instantiate the sub-dataclass; skip non-dict values (e.g. env var strings)
            if k in _SUB_CONFIG_CLASSES:
                if isinstance(v, dict):
                    filtered[k] = _SUB_CONFIG_CLASSES[k].from_dict(v)  # type: ignore[attr-defined]
            else:
                filtered[k] = v
        config = cls(**filtered)
        # Track which fields were explicitly provided so merge() only overrides
        # those and never clobbers lower-priority values with dataclass defaults
        # (e.g. env CSCODE_MODEL set but temperature unset must not reset DB's 0.55 to 0.3).
        object.__setattr__(config, "_explicit_fields", set(filtered))
        return config

    @classmethod
    def from_yaml(cls, path: Path | str) -> Config:
        path_str = str(path)
        logger.info("Loading config from YAML: %s", path_str)
        with open(path) as f:
            data = yaml.safe_load(f)
        result = cls.from_dict(data or {})
        logger.debug("Config loaded from %s: provider=%s model=%s", path_str, result.provider, result.model)
        return result

    @classmethod
    def from_env(cls) -> Config | None:
        env_map: dict[str, str] = {}
        prefix = "CSCODE_"
        for key, val in os.environ.items():
            if key.startswith(prefix) and val:
                config_key = key[len(prefix) :].lower()
                if config_key in cls.__dataclass_fields__:
                    env_map[config_key] = val
        if not env_map:
            return None
        config = cls.from_dict(env_map)
        logger.debug("Config loaded from env: provider=%s model=%s", config.provider, config.model)
        return config

    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        if self.experimental is not None:
            # asdict would nest the flags under a "flags" key; the config shape is flat.
            result["experimental"] = self.experimental.flatten()
        result.pop("api_key", None)
        return {
            k: v
            for k, v in result.items()
            if v is not None and (not isinstance(v, str) or v)
        }

    def to_yaml(self, path: Path | str) -> None:
        with open(path, "w") as f:
            yaml.dump(self.to_dict(), f, default_flow_style=False)

    def merge(self, other: Config) -> Config:
        merged = asdict(self)
        other_explicit: set[str] | None = getattr(other, "_explicit_fields", None)
        for k, v in asdict(other).items():
            if other_explicit is not None and k not in other_explicit:
                continue
            if v is None:
                continue
            if isinstance(v, str) and not v:
                continue
            # Deep-merge sub-configs
            if k in _SUB_CONFIG_CLASSES and isinstance(v, dict) and merged.get(k) is not None:
                base_sub = merged[k]
                if isinstance(base_sub, dict):
                    other_sub = getattr(other, k, None)
                    sub_explicit: set[str] | None = getattr(other_sub, "_explicit_fields", None) if other_sub is not None else None
                    base_sub_cls = _SUB_CONFIG_CLASSES[k]
                    # Flags from different layers add up instead of replacing each other.
                    if isinstance(v.get("flags"), dict) and isinstance(base_sub.get("flags"), dict):
                        v = {**v, "flags": {**base_sub["flags"], **v["flags"]}}
                    if sub_explicit is not None:
                        merged[k] = base_sub_cls(
                            **{**base_sub, **{sk: sv for sk, sv in v.items() if sk in sub_explicit}}
                        )
                    else:
                        merged[k] = base_sub_cls(**{**base_sub, **v})
                else:
                    # should not happen after asdict, but guard
                    merged[k] = v
            else:
                merged[k] = v
        return Config(**merged)


def load_config(
    config_dirs: list[Path] | None = None,
    cli_overrides: dict[str, Any] | None = None,
    db_config: dict[str, Any] | None = None,
) -> Config:
    logger.debug("load_config: cli_overrides=%s db_config=%s", cli_overrides, "present" if db_config else "none")
    """Load config from multiple sources, in order of priority (lowest to highest):
    1. Default values
    2. YAML config files
    3. Database (user saved config)
    4. Environment variables - runtime override (launchctl/launchd env)
    5. CLI overrides
    """
    config = Config()

    if config_dirs is None:
        config_dirs = [
            Path.home() / ".config" / "cscode",
            Path.cwd() / ".cscode",
        ]

    for config_dir in config_dirs:
        yaml_path = config_dir / "config.yaml"
        if yaml_path.exists():
            config = config.merge(Config.from_yaml(yaml_path))

    if db_config:
        config = config.merge(Config.from_dict(db_config))

    env_config = Config.from_env()
    if env_config is not None:
        config = config.merge(env_config)

    if cli_overrides:
        config = config.merge(Config.from_dict(cli_overrides))

    logger.info("Config loaded: provider=%s model=%s api_base=%s", config.provider, config.model, config.api_base or "default")
    return config


class ConfigStore:
    """Store and retrieve config from SQLite."""

    def __init__(self, db: Database):
        self.db = db

    async def get(self) -> dict[str, Any] | None:
        row = await self.db.fetchone(
            "SELECT data FROM config WHERE key = 'user_config'"
        )
        if row and row["data"]:
            import json
            data = json.loads(row["data"])
            logger.debug("Config loaded from DB: %s keys", list(data.keys()))
            return data  # type: ignore[no-any-return]
        logger.debug("No saved config found in DB")
        return None

    async def save(self, data: dict[str, Any]) -> None:
        import json
        logger.info("Config saved to DB: %s keys", list(data.keys()))
        data_json = json.dumps(data, default=str)
        await self.db.execute(
            """
            INSERT INTO config (key, data) VALUES ('user_config', ?)
            ON CONFLICT(key) DO UPDATE SET data = excluded.data
            """,
            (data_json,),
        )
