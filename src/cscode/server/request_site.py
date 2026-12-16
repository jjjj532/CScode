"""Cross-site request defense, ported from OpenCode ``server/src/request-site.ts`` and ``cors.ts``.

The API is called by scripts and native clients, not opened as a page from
other sites. Browsers label every request with ``Sec-Fetch-Site``; another
site may only call the API from an allowed CORS origin. Clients that send no
Sec-Fetch headers (CLI, TUI, SDK, tests) and same-origin requests pass.

Why this matters here: ``localhost_only`` inspects the TCP peer, which for a
browser on this machine is 127.0.0.1, so on its own it never stopped a page on
evil.com from driving the local agent.

Deviation from OpenCode: it also trusts ``https://*.opencode.ai`` because that
is its own site. CScode has no first-party site, so extra origins come from
the ``CSCODE_CORS_ORIGINS`` environment variable (comma-separated) instead.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from typing import Final
from urllib.parse import urlsplit

CROSS_SITE_MESSAGE: Final = "Cross-site requests to the API are not allowed"
_CORS_ENV: Final = "CSCODE_CORS_ORIGINS"
_LOOPBACK_PREFIXES: Final[tuple[str, ...]] = ("http://localhost:", "http://127.0.0.1:")
_RENDERER_ORIGINS: Final[frozenset[str]] = frozenset(
    {"tauri://localhost", "http://tauri.localhost", "https://tauri.localhost", "oc://renderer"}
)
_CROSS_SITE_VALUES: Final[frozenset[str]] = frozenset({"cross-site", "same-site"})
_STATIC_ALLOWLIST: Final[str] = (
    r"https?://(?:localhost|127\.0\.0\.1)(?::\d+)?"
    r"|tauri://localhost|https?://tauri\.localhost|oc://renderer"
)


def configured_origins() -> frozenset[str]:
    raw = os.environ.get(_CORS_ENV, "")
    return frozenset(origin.strip() for origin in raw.split(",") if origin.strip())


def allow_origin_regex() -> str:
    """Regex for Starlette's CORSMiddleware covering exactly the allowed origins."""
    extra = "|".join(re.escape(origin) for origin in sorted(configured_origins()))
    return f"^(?:{_STATIC_ALLOWLIST}|{extra})$" if extra else f"^(?:{_STATIC_ALLOWLIST})$"


def is_allowed_cors_origin(origin: str | None) -> bool:
    if not origin:
        return True
    if origin.startswith(_LOOPBACK_PREFIXES):
        return True
    return origin in _RENDERER_ORIGINS or origin in configured_origins()


def is_allowed_request_origin(origin: str | None, host: str | None) -> bool:
    if not origin:
        return True
    if host and _same_host(origin, host):
        return True
    return is_allowed_cors_origin(origin)


def _same_host(origin: str, host: str) -> bool:
    try:
        return urlsplit(origin).netloc == host
    except ValueError:
        return False


def _pathname(path: str) -> str:
    raw = path.split("?", 1)[0].split("#", 1)[0]
    return re.sub(r"/+", "/", raw).lower()


def rejected(headers: Mapping[str, str], path: str, host: str | None) -> bool:
    """Whether a request to ``path`` must be refused (same rules as OpenCode)."""
    if headers.get("sec-fetch-site") not in _CROSS_SITE_VALUES:
        return False
    pathname = _pathname(path)
    if pathname != "/api" and not pathname.startswith("/api/"):
        return False
    if headers.get("sec-fetch-mode") == "navigate":
        return True
    origin = headers.get("origin")
    return origin is not None and not is_allowed_request_origin(origin, host)
