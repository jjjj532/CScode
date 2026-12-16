"""OpenCode-compatible error envelope.

OpenCode serves its HTTP API through Effect ``HttpApiBuilder``; the error body
on the wire is the encoded tagged error ``{"_tag": "<Tag>", "message": "..."}``
plus the error class's own fields. Tag names, fields and status codes mirror
``packages/protocol/src/errors.ts`` in OpenCode v2.5.1; request-decoding
failures mirror ``server/src/middleware/schema-error.ts``.

CScode keeps FastAPI's ``detail`` alongside so existing clients, tests and UAT
scripts keep working.

Known deviations (tracked in iteration C-11):
- Validation failures return 422 (FastAPI) where OpenCode returns 400.
- ``RateLimited`` (429) is a CScode extension: OpenCode's protocol declares no
  rate-limit error because it has no rate limiter.
- ``NotFound`` is the generic fallback for resources without an OpenCode
  ``*NotFoundError`` class; OpenCode itself only declares resource-specific ones.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any, Final

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

logger = logging.getLogger(__name__)

_STATUS_TAGS: Final[dict[int, str]] = {
    400: "InvalidRequestError",
    401: "UnauthorizedError",
    403: "ForbiddenError",
    409: "ConflictError",
    422: "InvalidRequestError",
    429: "RateLimited",  # CScode extension, see module docstring
    503: "ServiceUnavailableError",
}
_GENERIC_NOT_FOUND: Final = "NotFound"
_UNKNOWN_ERROR: Final = "UnknownError"
_INTERNAL_SERVER_ERROR_MESSAGE: Final = "Internal server error"

# Longest prefix wins. Each entry: path prefix -> OpenCode *NotFoundError tag.
_NOT_FOUND_BY_PREFIX: Final[tuple[tuple[str, str], ...]] = (
    ("/api/session", "SessionNotFoundError"),
    ("/api/workspaces", "ProjectNotFoundError"),
    ("/api/providers", "ProviderNotFoundError"),
    ("/api/agents", "AgentNotFoundError"),
    ("/api/catalog/agents", "AgentNotFoundError"),
    ("/api/skills", "SkillNotFoundError"),
    ("/api/mcp", "McpServerNotFoundError"),
    ("/api/permission", "PermissionNotFoundError"),
    ("/api/files", "FileNotFoundError"),
)
_SESSION_ID_RE: Final = re.compile(r"^/api/sessions?/(?P<id>[^/]+)")

# FastAPI's loc[0] -> the decode "kind" Effect reports (Params, Headers, Query, Payload).
_DECODE_KINDS: Final[dict[str, str]] = {
    "path": "Params",
    "path_params": "Params",
    "header": "Headers",
    "headers": "Headers",
    "query": "Query",
    "querystring": "Query",
    "body": "Payload",
}

_VALIDATION_STATUS: Final = 422


class ApiError(StarletteHTTPException):
    """HTTP error that names its OpenCode tag and extra fields explicitly.

    Use it when the tag cannot be derived from status + path, e.g.
    ``MessageNotFoundError`` (needs ``messageID``) or ``SessionBusyError``.
    """

    def __init__(self, status_code: int, tag: str, message: str, **fields: object) -> None:
        super().__init__(status_code=status_code, detail=message)
        self.tag = tag
        self.fields = dict(fields)


def forbidden_body(message: str) -> dict[str, str]:
    """Body for a 403 issued by a middleware (it bypasses the exception handlers)."""
    return {"_tag": "ForbiddenError", "message": message}


def _not_found_tag(path: str) -> str:
    for prefix, tag in _NOT_FOUND_BY_PREFIX:
        if path.startswith(prefix):
            return tag
    return _GENERIC_NOT_FOUND


def _tag(status: int, path: str) -> str:
    if status == 404:
        return _not_found_tag(path)
    return _STATUS_TAGS.get(status, _UNKNOWN_ERROR)


def _session_id(path: str) -> str | None:
    match = _SESSION_ID_RE.match(path)
    return match.group("id") if match else None


def _message(detail: object) -> str:
    if isinstance(detail, str):
        return detail
    if detail is None:
        return "Request failed"
    return json.dumps(detail, default=str)


def error_body(exc: StarletteHTTPException, path: str) -> dict[str, Any]:
    explicit = getattr(exc, "tag", None)
    tag = explicit if isinstance(explicit, str) and explicit else _tag(exc.status_code, path)
    detail = getattr(exc, "detail", None)
    body: dict[str, Any] = {"_tag": tag, "message": _message(detail), "detail": detail}
    fields = getattr(exc, "fields", None)
    if isinstance(fields, dict):
        body.update(fields)
    elif tag == "SessionNotFoundError":
        session_id = _session_id(path)
        if session_id is not None:
            body["sessionID"] = session_id
    return body


def validation_body(exc: RequestValidationError) -> dict[str, Any]:
    errors = jsonable_encoder(exc.errors())
    first = errors[0] if errors else {}
    # FastAPI prefixes loc with its source ("body", "query", "path"); keep the field path only.
    loc = tuple(first.get("loc", ()))
    source = str(loc[0]) if loc else ""
    field_parts = [str(part) for part in loc[1:]] or ([str(loc[0])] if loc else [])
    body: dict[str, Any] = {
        "_tag": "InvalidRequestError",
        "message": str(first.get("msg", "Invalid request")),
        "detail": errors,
    }
    kind = _DECODE_KINDS.get(source)
    if kind is not None:
        body["kind"] = kind
    if field_parts:
        body["field"] = ".".join(field_parts)
    return body


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(StarletteHTTPException)
    async def _http_exception(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content=error_body(exc, request.url.path),
            headers=getattr(exc, "headers", None),
        )

    @app.exception_handler(RequestValidationError)
    async def _validation_exception(_request: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse(status_code=_VALIDATION_STATUS, content=validation_body(exc))

    @app.exception_handler(Exception)
    async def _unhandled_exception(request: Request, exc: Exception) -> JSONResponse:
        logger.exception("Unhandled server error on %s", request.url.path)
        return JSONResponse(
            status_code=500,
            content={"_tag": _UNKNOWN_ERROR, "message": _INTERNAL_SERVER_ERROR_MESSAGE},
        )
