"""OpenCode-style path-parameter aliases.

OpenCode names path parameters in camelCase (``/api/session/:sessionID``);
CScode uses snake_case (``/api/sessions/{session_id}``). The alias layer keeps
every existing route untouched and adds a second route whose path parameters
carry the OpenCode names, so SDK codegen and hand-written OpenCode clients
resolve against the same URLs.
"""

from __future__ import annotations

import inspect
import re
import types
from collections.abc import Callable, Mapping
from typing import Any, Final

from fastapi import APIRouter
from fastapi.routing import APIRoute

_PARAM_RE: Final = re.compile(r"\{([a-z_]+)((?::[^}]+)?)\}")
_PARAM_RENAMES: Final[dict[str, str]] = {
    "session_id": "sessionID",
    "workspace_id": "workspaceID",
    "cred_id": "credentialID",
    "rule_id": "ruleID",
    "share_id": "shareID",
    "dir_id": "directoryID",
    "request_id": "requestID",
    "job_id": "jobID",
}
_ALIAS_SUFFIX: Final = "__opencode"


def rename_path_params(path: str) -> str:
    def _sub(match: re.Match[str]) -> str:
        return "{" + _PARAM_RENAMES.get(match.group(1), match.group(1)) + match.group(2) + "}"

    return _PARAM_RE.sub(_sub, path)


def _rebind_globals(wrapper: Callable[..., Any], endpoint: Callable[..., Any]) -> Callable[..., Any]:
    # FastAPI resolves string annotations against ``endpoint.__globals__``; the
    # alias must therefore live in the original function's module namespace.
    rebuilt = types.FunctionType(
        wrapper.__code__,
        getattr(endpoint, "__globals__", {}),
        getattr(endpoint, "__name__", "endpoint"),
        wrapper.__defaults__,
        wrapper.__closure__,
    )
    rebuilt.__dict__.update(wrapper.__dict__)
    rebuilt.__kwdefaults__ = wrapper.__kwdefaults__
    rebuilt.__annotations__ = wrapper.__annotations__
    rebuilt.__doc__ = getattr(endpoint, "__doc__", None)
    return rebuilt


def wrap_endpoint(endpoint: Callable[..., Any], renames: Mapping[str, str]) -> Callable[..., Any]:
    """Build a callable whose signature uses the alias names and forwards to ``endpoint``.

    ``renames`` maps alias parameter name -> original parameter name.
    """
    original_sig = inspect.signature(endpoint)
    alias_of = {orig: alias for alias, orig in renames.items()}
    params = [p.replace(name=alias_of[p.name]) if p.name in alias_of else p for p in original_sig.parameters.values()]
    new_sig = original_sig.replace(parameters=params)
    annotations = dict(getattr(endpoint, "__annotations__", {}))
    annotations.update({p.name: p.annotation for p in params if p.name in renames})

    def _remap(kwargs: dict[str, Any]) -> dict[str, Any]:
        return {renames.get(key, key): value for key, value in kwargs.items()}

    # FastAPI decides whether to await the endpoint via iscoroutinefunction(),
    # so the wrapper must keep the original's coroutine-ness.
    async def _async_wrapper(*args: Any, **kwargs: Any) -> Any:
        return await endpoint(*args, **_remap(kwargs))

    def _sync_wrapper(*args: Any, **kwargs: Any) -> Any:
        return endpoint(*args, **_remap(kwargs))

    wrapper: Callable[..., Any] = _async_wrapper if inspect.iscoroutinefunction(endpoint) else _sync_wrapper
    wrapper.__signature__ = new_sig  # type: ignore[attr-defined]
    wrapper.__annotations__ = annotations
    rebuilt = _rebind_globals(wrapper, endpoint)
    rebuilt.__signature__ = new_sig  # type: ignore[attr-defined]
    return rebuilt


def alias_route_kwargs(route: APIRoute) -> dict[str, Any]:
    """Route options an alias must inherit so it behaves like its original.

    ``add_api_route`` defaults ``status_code`` to 200, so an alias registered
    without this turns a decorator's 201/204 into 200.
    """
    return {
        "status_code": route.status_code,
        "response_model": route.response_model,
        "response_class": route.response_class,
        "dependencies": list(route.dependencies),
        "tags": list(route.tags),
    }


def register_opencode_param_aliases(target: APIRouter, *sources: APIRouter) -> None:
    """Add OpenCode-named aliases for every flat route found in ``target`` and ``sources``.

    Aliases are registered on ``target``. FastAPI 0.13x keeps ``include_router``
    live, so anything added to ``target`` before it is included (or while it is
    included) is served; callers should therefore pass the already-mounted
    main router as ``target``.
    """
    flat: list[APIRoute] = []
    for router in (target, *sources):
        flat.extend(r for r in router.routes if isinstance(r, APIRoute))

    # ``route.path`` already contains the owning router's prefix, but
    # ``add_api_route`` prepends ``target.prefix`` again — strip it first or the
    # alias lands under a doubled prefix (/api/api/...).
    prefix = target.prefix
    existing = {(r.path, m) for r in flat for m in (r.methods or set())}
    for route in flat:
        alias_path = rename_path_params(route.path)
        if alias_path == route.path:
            continue
        renames = {alias: orig for orig, alias in _PARAM_RENAMES.items() if "{" + orig in route.path}
        wrapped = wrap_endpoint(route.endpoint, renames)
        for method in sorted(route.methods or set()):
            if (alias_path, method) in existing:
                continue
            target.add_api_route(
                alias_path[len(prefix) :] if prefix and alias_path.startswith(prefix) else alias_path,
                wrapped,
                methods=[method],
                include_in_schema=False,
                name=f"{route.name}{_ALIAS_SUFFIX}",
                **alias_route_kwargs(route),
            )
