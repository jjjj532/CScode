"""OpenCode-dialect session routes (singular ``/api/session/*``).

Every endpoint of OpenCode's ``session`` protocol group is served here in its
wire shape (OpenCode v2.5.1 ``protocol/src/groups/session.ts``): success bodies
are ``{"data": ...}``, mutations return 204, errors use the tagged envelope and
the path parameter is ``sessionID``. The plural ``/api/sessions/*`` family
stays the CScode dialect for the legacy web UI; CScode-only sub-resources keep
their singular aliases.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import json
import os
from typing import Any, Literal

from fastapi import APIRouter, Request, Response

from cscode.core.compaction import settings_from_config
from cscode.core.session import SessionLockManager, SessionState, SessionV2
from cscode.core.session_input import DELIVERY_MODES, STEER, InboxConflictError, InputInbox
from cscode.schema.ids import SessionID
from cscode.server.context_usage import TOP_ITEMS_DEFAULT, TOP_ITEMS_MAX, context_usage, tool_texts
from cscode.server.errors import ApiError
from cscode.server.session_stats import compute_session_stats
from cscode.server.state import state
from cscode.server.system_prompt import build_system_prompt

oc_session_router = APIRouter(prefix="/api", tags=["opencode-session"])

_NO_CONTENT = 204
_PAGE_SIZE = 100


def _ms(seconds: float) -> int | None:
    return int(seconds * 1000) if seconds > 0 else None


def to_session_info(st: SessionState) -> dict[str, Any]:
    """Map CScode session state onto OpenCode ``Session.Info`` (public shape)."""
    info: dict[str, Any] = {
        "id": str(st.session_id),
        "projectID": st.workspace_id,
        "agent": st.agent or None,
        "model": f"{st.provider}/{st.model}" if st.model else None,
        "cost": 0,
        "tokens": dict(st.tokens),
        "time": {
            "created": _ms(st.created_at) or 0,
            "updated": _ms(st.updated_at) or 0,
        },
        "title": st.title or None,
        "location": {"directory": os.getcwd()},
        "metadata": st.metadata or None,
    }
    if st.parent_id:
        info["parentID"] = st.parent_id
    if st.fork is not None:
        info["fork"] = st.fork
    if st.outcome:
        info["outcome"] = st.outcome
    if st.revert is not None:
        info["revert"] = st.revert
    for key, value in (
        ("busy", st.busy_at),
        ("idle", st.idle_at),
        ("viewed", st.viewed_at),
        ("archived", st.archived_at),
    ):
        stamp = _ms(value)
        if stamp is not None:
            info["time"][key] = stamp
    return info


def _session_not_found(session_id: str) -> ApiError:
    return ApiError(404, "SessionNotFoundError", f"Session not found: {session_id}", sessionID=session_id)


def _message_not_found(session_id: str, message_id: str) -> ApiError:
    return ApiError(
        404, "MessageNotFoundError", f"Message not found: {message_id}", sessionID=session_id, messageID=message_id
    )


def _session_busy(session_id: str) -> ApiError:
    return ApiError(409, "SessionBusyError", f"Session is busy: {session_id}", sessionID=session_id)


async def _load(session_id: str) -> SessionV2:
    if state.event_store is None:
        raise ApiError(503, "ServiceUnavailableError", "Server not initialized")
    session = await SessionV2.load(state.event_store, SessionID(session_id))
    if session.state.seq == 0 or session.state.status == "deleted":
        raise _session_not_found(session_id)
    return session


async def _info(session_id: str) -> dict[str, Any]:
    return to_session_info((await _load(session_id)).state)


def _require_idle(session_id: str) -> None:
    if SessionLockManager.is_locked(session_id):
        raise _session_busy(session_id)


def _no_content() -> Response:
    return Response(status_code=_NO_CONTENT)


def _encode_cursor(offset: int) -> str:
    return base64.urlsafe_b64encode(json.dumps({"o": offset}).encode()).decode().rstrip("=")


def _decode_cursor(cursor: str) -> int:
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        offset = int(json.loads(base64.urlsafe_b64decode(padded))["o"])
    except (ValueError, KeyError, TypeError, binascii.Error) as e:
        raise ApiError(400, "InvalidCursorError", f"Invalid cursor: {cursor!r}") from e
    if offset < 0:
        raise ApiError(400, "InvalidCursorError", f"Invalid cursor: {cursor!r}")
    return offset


def _parse_model_ref(ref: str) -> tuple[str, str]:
    provider, _, model = ref.partition("/")
    if not model:
        raise ApiError(400, "InvalidRequestError", f"model must be 'providerID/modelID', got {ref!r}")
    return provider, model.split("#", 1)[0]


async def _ordered_session_ids(limit: int, offset: int, order: Literal["asc", "desc"] = "desc") -> list[str]:
    if state.db is None:
        raise ApiError(503, "ServiceUnavailableError", "Server not initialized")
    direction = "ASC" if order == "asc" else "DESC"
    cursor = await state.db.conn.execute(
        f"SELECT aggregate_id FROM event_sequences ORDER BY aggregate_id {direction} LIMIT ? OFFSET ?",
        (limit, offset),
    )
    return [str(row["aggregate_id"]) for row in await cursor.fetchall()]


async def _descendants(session_id: str) -> list[SessionV2]:
    """Every session below ``session_id`` in the fork tree (children, grandchildren, ...)."""
    if state.event_store is None:
        return []
    created = await state.event_store.scan_events_by_type("session.created")
    children_of: dict[str, list[str]] = {}
    for event in created:
        parent = str(event.data.get("parent_id", ""))
        if parent:
            children_of.setdefault(parent, []).append(str(event.aggregate_id))
    ordered: list[str] = []
    frontier = [session_id]
    while frontier:
        parent = frontier.pop(0)
        for child in children_of.get(parent, []):
            ordered.append(child)
            frontier.append(child)
    descendants: list[SessionV2] = []
    for child_id in ordered:
        loaded = await SessionV2.load(state.event_store, SessionID(child_id))
        if loaded.state.seq:
            descendants.append(loaded)
    return descendants


async def _interrupt_and_wait(session_ids: list[str]) -> str | None:
    """Stop running chats like POST /sessions/{id}/stop does, then wait for their locks.

    Returns the first session that is still busy, or ``None`` when all went idle.
    """
    for sid in session_ids:
        task = state.active_agent_tasks.get(sid)
        if task is not None and not task.done():
            task.cancel()
            try:
                await asyncio.wait_for(task, timeout=5.0)
            except (asyncio.CancelledError, asyncio.TimeoutError):
                pass
    for _ in range(20):
        busy = next((sid for sid in session_ids if SessionLockManager.is_locked(sid)), None)
        if busy is None:
            return None
        await asyncio.sleep(0.1)
    return next(sid for sid in session_ids if SessionLockManager.is_locked(sid))


# ── list / create / active ────────────────────────────────────────────────


@oc_session_router.get("/session")
async def list_sessions(
    limit: int = 50,
    search: str | None = None,
    archived: bool | None = None,
    order: Literal["asc", "desc"] = "desc",
    cursor: str | None = None,
) -> dict[str, Any]:
    offset = _decode_cursor(cursor) if cursor else 0
    needle = (search or "").lower()
    matched: list[dict[str, Any]] = []
    scanned = offset
    while len(matched) <= limit:
        ids = await _ordered_session_ids(_PAGE_SIZE, scanned, order)
        if not ids:
            break
        for sid in ids:
            scanned += 1
            try:
                info = await _info(sid)
            except ApiError:
                continue
            if archived is not None and (info["time"].get("archived") is not None) != archived:
                continue
            if needle and needle not in str(info.get("title") or "").lower():
                continue
            matched.append(info)
            if len(matched) > limit:
                break
    has_next = len(matched) > limit
    return {
        "data": matched[:limit],
        "cursor": {"next": _encode_cursor(scanned - 1)} if has_next else {},
    }


@oc_session_router.post("/session")
async def create_session(body: dict[str, Any]) -> dict[str, Any]:
    if state.event_store is None:
        raise ApiError(503, "ServiceUnavailableError", "Server not initialized")
    requested = str(body.get("id") or "")
    if requested:
        existing = await SessionV2.load(state.event_store, SessionID(requested))
        if existing.state.seq and existing.state.status != "deleted":
            return {"data": to_session_info(existing.state)}
    parent_id = str(body.get("parentID") or "")
    parent_state: SessionState | None = None
    if parent_id:
        parent_state = (await _load(parent_id)).state
    from cscode.core.config import load_config

    defaults = load_config()
    provider, model = _parse_model_ref(str(body.get("model") or f"{defaults.provider}/{defaults.model}"))
    metadata = body.get("metadata")
    session = await SessionV2.create(
        state.event_store,
        model=model or defaults.model,
        provider=provider or defaults.provider,
        title=str(body.get("title") or ""),
        agent=str(body.get("agent") or "auto"),
        workspace_id=parent_state.workspace_id if parent_state is not None else "",
        parent_id=parent_id,
        metadata=metadata if isinstance(metadata, dict) else (dict(parent_state.metadata) if parent_state else None),
        session_id=SessionID(requested) if requested else None,
    )
    return {"data": to_session_info(session.state)}


@oc_session_router.get("/session/active")
async def active_sessions() -> dict[str, Any]:
    return {"data": {sid: {"type": "running"} for sid in SessionLockManager.locked_ids()}}


# ── get / update / delete / switch ────────────────────────────────────────


@oc_session_router.get("/session/{sessionID}")
async def get_session(sessionID: str) -> dict[str, Any]:
    return {"data": await _info(sessionID)}


@oc_session_router.patch("/session/{sessionID}")
async def update_session(sessionID: str, body: dict[str, Any]) -> Response:
    session = await _load(sessionID)
    if "archived" in body:
        archived = body["archived"]
        if not isinstance(archived, bool):
            raise ApiError(400, "InvalidRequestError", "archived must be a boolean", field="archived")
        await session.set_archived(archived)
    title = body.get("title")
    metadata = body.get("metadata")
    if title is not None or metadata is not None:
        if metadata is not None and not isinstance(metadata, dict):
            raise ApiError(400, "InvalidRequestError", "metadata must be an object", field="metadata")
        await session.update_metadata(
            title=str(title) if title is not None else None,
            metadata=metadata if isinstance(metadata, dict) else None,
        )
    return _no_content()


@oc_session_router.delete("/session/{sessionID}")
async def remove_session(sessionID: str) -> Response:
    session = await _load(sessionID)
    tree = [session, *await _descendants(sessionID)]
    still_busy = await _interrupt_and_wait([str(s.session_id) for s in tree])
    if still_busy is not None:
        raise _session_busy(still_busy)
    for member in reversed(tree):
        if member.state.status != "deleted":
            await member.delete()
    return _no_content()


@oc_session_router.post("/session/{sessionID}/model")
async def switch_model(sessionID: str, body: dict[str, Any]) -> Response:
    session = await _load(sessionID)
    ref = str(body.get("model") or "")
    provider, model = _parse_model_ref(ref)
    await session.update_metadata(model=model, provider=provider)
    return _no_content()


@oc_session_router.post("/session/{sessionID}/agent")
async def switch_agent(sessionID: str, body: dict[str, Any]) -> Response:
    session = await _load(sessionID)
    agent = str(body.get("agent") or "")
    if not agent:
        raise ApiError(400, "InvalidRequestError", "agent is required", field="agent")
    await session.update_metadata(agent=agent)
    return _no_content()


@oc_session_router.post("/session/{sessionID}/view")
async def view_session(sessionID: str, body: dict[str, Any]) -> Response:
    session = await _load(sessionID)
    idle = body.get("idle")
    if isinstance(idle, bool) or not isinstance(idle, (int, float)):
        raise ApiError(400, "InvalidRequestError", "idle must be a unix timestamp in ms", field="idle")
    await session.mark_viewed(float(idle))
    return _no_content()


# ── fork / revert ─────────────────────────────────────────────────────────


@oc_session_router.post("/session/{sessionID}/fork")
async def fork_session(sessionID: str, body: dict[str, Any]) -> dict[str, Any]:
    session = await _load(sessionID)
    before = body.get("before")
    if before is not None and not isinstance(before, str):
        raise ApiError(400, "InvalidRequestError", "before must be a message ID", field="before")
    try:
        child = await session.fork(before=before if isinstance(before, str) else None)
    except LookupError:
        raise _message_not_found(sessionID, str(before)) from None
    return {"data": to_session_info(child.state)}


@oc_session_router.post("/session/{sessionID}/revert/stage")
async def stage_revert(sessionID: str, body: dict[str, Any], _request: Request) -> dict[str, Any]:
    session = await _load(sessionID)
    _require_idle(sessionID)
    message_id = str(body.get("messageID") or "")
    if not message_id:
        raise ApiError(400, "InvalidRequestError", "messageID is required", field="messageID")
    if body.get("files") is True:
        raise ApiError(
            400,
            "InvalidRequestError",
            "Applying file changes during revert is not supported yet",
            field="files",
        )
    try:
        staged = await session.stage_revert(message_id)
    except LookupError:
        raise _message_not_found(sessionID, message_id) from None
    return {"data": staged}


@oc_session_router.post("/session/{sessionID}/revert/commit")
async def commit_revert(sessionID: str) -> Response:
    session = await _load(sessionID)
    _require_idle(sessionID)
    if session.state.revert is None:
        raise ApiError(400, "InvalidRequestError", "No staged revert to commit", field="messageID")
    await session.commit_revert()
    return _no_content()


@oc_session_router.delete("/session/{sessionID}/revert")
async def clear_revert(sessionID: str) -> Response:
    session = await _load(sessionID)
    _require_idle(sessionID)
    await session.clear_revert()
    return _no_content()


# ── prompt admission and inbox (C-2a) ─────────────────────────────────────
# Admission only: nothing delivers these items until C-2b wires the drain loop.
# `resume` is accepted and has no effect yet.


def _inbox(session_id: str) -> InputInbox:
    if state.event_store is None:
        raise ApiError(503, "ServiceUnavailableError", "Server not initialized")
    return InputInbox(state.event_store, session_id)


@oc_session_router.post("/session/{sessionID}/prompt")
async def prompt(sessionID: str, body: dict[str, Any]) -> dict[str, Any]:
    await _load(sessionID)
    text = body.get("text")
    if not isinstance(text, str) or not text.strip():
        raise ApiError(400, "InvalidRequestError", "text is required", field="text")
    delivery = body.get("delivery", STEER)
    if delivery not in DELIVERY_MODES:
        raise ApiError(400, "InvalidRequestError", "delivery must be 'steer' or 'queue'", field="delivery")
    files = body.get("files")
    if files is not None and (not isinstance(files, list) or not all(isinstance(f, str) for f in files)):
        # OpenCode sends FileAttachment objects here. Stringifying them would store
        # garbage, and real attachment support belongs with blob storage (C-14).
        raise ApiError(
            400,
            "InvalidRequestError",
            "files must be a list of file paths; inline attachments are not supported yet",
            field="files",
        )
    metadata = body.get("metadata")
    if metadata is not None and not isinstance(metadata, dict):
        raise ApiError(400, "InvalidRequestError", "metadata must be an object", field="metadata")
    item_id = body.get("id")
    if item_id is not None and not isinstance(item_id, str):
        raise ApiError(400, "InvalidRequestError", "id must be a string", field="id")

    inbox = _inbox(sessionID)
    try:
        item = await inbox.enqueue(
            text,
            [str(f) for f in files] if files else None,
            item_id=item_id,
            delivery=delivery,
            metadata=metadata,
        )
    except InboxConflictError as e:
        raise ApiError(409, "ConflictError", str(e)) from e
    return {"data": inbox.to_info(item)}


@oc_session_router.get("/session/{sessionID}/inbox")
async def list_inbox(sessionID: str) -> dict[str, Any]:
    await _load(sessionID)
    inbox = _inbox(sessionID)
    await inbox.reload()
    return {"data": [inbox.to_info(item) for item in inbox.state.pending]}


@oc_session_router.delete("/session/{sessionID}/inbox/{inboxID}")
async def cancel_inbox_item(sessionID: str, inboxID: str) -> Response:
    await _load(sessionID)
    inbox = _inbox(sessionID)
    await inbox.reload()
    # Unavailable items are a no-op, as in OpenCode.
    await inbox.cancel(inboxID)
    return _no_content()


@oc_session_router.patch("/session/{sessionID}/inbox/{inboxID}")
async def update_inbox_item(sessionID: str, inboxID: str, body: dict[str, Any]) -> Response:
    await _load(sessionID)
    delivery = body.get("delivery")
    if delivery not in DELIVERY_MODES:
        raise ApiError(400, "InvalidRequestError", "delivery must be 'steer' or 'queue'", field="delivery")
    inbox = _inbox(sessionID)
    await inbox.reload()
    if not await inbox.update_delivery(inboxID, delivery):
        raise ApiError(
            409,
            "ConflictError",
            f"Pending input cannot change to {delivery}",
            inboxID=inboxID,
        )
    return _no_content()


@oc_session_router.post("/session/{sessionID}/interrupt")
async def interrupt_session(sessionID: str, resume: bool | None = None) -> dict[str, Any]:
    """Stop the session's agent if it runs in this process. Response is not enveloped.

    ``resume`` asks execution to pick up pending steers after the interrupt. It is
    part of OpenCode's contract and only takes effect once delivery is decoupled
    from the request (C-2b).
    """
    await _load(sessionID)
    task = state.active_agent_tasks.get(sessionID)
    interrupted = task is not None and not task.done()
    if interrupted:
        await _interrupt_and_wait([sessionID])
    return {"interrupted": interrupted}


# ── context usage (experimental) ─────────────────────────────────────────


async def _saved_config() -> Any:
    from cscode.core.config import ConfigStore, load_config

    saved = await ConfigStore(state.db).get() if state.db is not None else None
    return load_config(db_config=saved)


@oc_session_router.get("/experimental/session/{sessionID}/context/usage")
async def session_context_usage(sessionID: str, request: Request) -> dict[str, Any]:
    """Token occupancy of the session's active context, as estimates (OpenCode SessionContextUsage.Info)."""
    session = await _load(sessionID)
    if state.event_store is None or state.tool_registry is None:
        raise ApiError(503, "ServiceUnavailableError", "Server not initialized")

    def _flag(name: str) -> bool:
        raw = request.query_params.get(name)
        if raw is None or raw.lower() in ("true", "false"):
            return raw is not None and raw.lower() == "true"
        raise ApiError(400, "InvalidRequestError", f"{name} must be true or false", field=name)

    raw_top = request.query_params.get("topItems")
    top_items = TOP_ITEMS_DEFAULT
    if raw_top is not None:
        if not raw_top.isdigit() or not 1 <= int(raw_top) <= TOP_ITEMS_MAX:
            raise ApiError(
                400,
                "InvalidRequestError",
                f"topItems must be an integer from 1 to {TOP_ITEMS_MAX}",
                field="topItems",
            )
        top_items = int(raw_top)

    usage = await context_usage(
        session,
        event_store=state.event_store,
        settings=settings_from_config(await _saved_config()),
        system_prompt=build_system_prompt().content,
        tools=tool_texts(state.tool_registry),
        top_items=top_items,
        include_text=_flag("includeText"),
    )
    return {"data": usage}


# ── stats (experimental, aggregates every session) ────────────────────────


@oc_session_router.get("/experimental/session/stats")
async def session_stats(
    request: Request,
    tools: str = "summary",
) -> dict[str, Any]:
    if state.db is None or state.event_store is None:
        raise ApiError(503, "ServiceUnavailableError", "Server not initialized")
    if tools not in ("none", "summary", "detail"):
        raise ApiError(400, "InvalidRequestError", "tools must be none, summary or detail", field="tools")

    def _number(name: str) -> float | None:
        raw = request.query_params.get(name)
        if raw is None:
            return None
        try:
            return float(raw)
        except ValueError:
            raise ApiError(400, "InvalidRequestError", f"{name} must be a number", field=name) from None

    try:
        stats = await compute_session_stats(
            state.db,
            from_ms=_number("from"),
            to_ms=_number("to"),
            timezone=request.query_params.get("timezone") or "UTC",
            tools_mode=tools,
        )
    except ValueError as e:
        # An impossible range (from after to) or an unknown timezone is a client error.
        raise ApiError(400, "InvalidRequestError", str(e), field="from") from e
    return {"data": stats}
