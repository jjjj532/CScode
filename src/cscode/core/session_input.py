"""Session inbox — event-sourced admission queue (OpenCode ``session.inbox.*``).

Admission is decoupled from execution: a prompt is appended to the session's
event stream and stays pending until a runner delivers it. Event names and the
item shape follow OpenCode v2.5.1 (``schema/src/session-inbox.ts``,
``schema/src/session-event.ts``):

    session.inbox.enqueued          {id, item: {type, payload, delivery}}
    session.inbox.delivery.changed  {id, delivery}
    session.inbox.cancelled         {id}
    session.inbox.delivered         {id}  (leaves the pending set)
    input.processed                 {id}  (CScode-internal: settles the processing slot)

Events written before the rename (``input.queued`` / ``dequeued`` /
``cancelled`` / ``cleared``) are still projected, so existing sessions keep
their queues; nothing rewrites stored events.

Reusing an item ID is idempotent when the item type matches: the first
admission wins and the retried payload is ignored, whether the item is still
pending or already delivered. Reusing it for another item type is a conflict.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field, replace
from typing import Any

from cscode.storage.event_store import Event, EventStore
from cscode.utils.logging import get_logger

logger = get_logger(__name__)

USER = "user"
SYNTHETIC = "synthetic"
ITEM_TYPES = frozenset({USER, SYNTHETIC})
STEER = "steer"
QUEUE = "queue"
DELIVERY_MODES = frozenset({STEER, QUEUE})
# OpenCode: prompts steer by default (delivered before the agent's next model call).
DEFAULT_DELIVERY = STEER


class InboxConflictError(ValueError):
    """An inbox item ID was reused for a different item type."""


@dataclass
class QueuedInput:
    """A single admitted inbox item."""

    id: str
    content: str
    files: tuple[str, ...] = ()
    created_at: float = 0.0
    type: str = USER
    delivery: str = DEFAULT_DELIVERY
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class InputInboxState:
    """Reconstructed state of the inbox from its event stream."""

    pending: tuple[QueuedInput, ...] = ()
    processing_id: str | None = None
    seq: int = 0
    admitted: dict[str, QueuedInput] = field(default_factory=dict)
    """Every item ever admitted, by ID. Kept after delivery so retries stay idempotent."""


def _as_str_list(value: object) -> tuple[str, ...]:
    if isinstance(value, (list, tuple)):
        return tuple(str(v) for v in value)
    return ()


def _as_dict(value: object) -> dict[str, Any]:
    return dict(value) if isinstance(value, dict) else {}


class InputInbox:
    """Event-sourced input queue for a session.

    Uses the same EventStore as the session it belongs to, sharing the
    session's aggregate_id. All mutations append events and rebuild
    state by projection.

    Usage:
        inbox = InputInbox(event_store, aggregate_id)
        inp = await inbox.enqueue("Hello")
        await inbox.update_delivery(inp.id, "queue")
        await inbox.cancel(inp.id)
    """

    def __init__(self, event_store: EventStore, aggregate_id: str) -> None:
        self._event_store = event_store
        self._aggregate_id = aggregate_id
        self._state = InputInboxState()

    @property
    def state(self) -> InputInboxState:
        return self._state

    # ─── Projection ─────────────────────────────────────────────────

    @staticmethod
    def project(events: list[Event]) -> InputInboxState:
        """Reconstruct InputInboxState from a list of events.

        Only processes inbox event types; all other events (session.created,
        prompt.admitted, etc.) are ignored.
        """
        admitted: dict[str, QueuedInput] = {}
        pending: list[QueuedInput] = []
        processing_id: str | None = None
        seq = 0

        for event in events:
            seq = event.seq
            data = event.data
            item_id = str(data.get("id", ""))

            match event.type:
                case "session.inbox.enqueued":
                    item = _as_dict(data.get("item"))
                    payload = _as_dict(item.get("payload"))
                    inp = QueuedInput(
                        id=item_id,
                        content=str(payload.get("text", "")),
                        files=_as_str_list(payload.get("files")),
                        created_at=event.created_at,
                        type=str(item.get("type", USER)),
                        delivery=str(item.get("delivery", DEFAULT_DELIVERY)),
                        metadata=_as_dict(payload.get("metadata")),
                    )
                    admitted[item_id] = inp
                    pending.append(inp)

                case "input.queued":
                    # Written before the rename; a plain FIFO entry, i.e. queued.
                    inp = QueuedInput(
                        id=item_id,
                        content=str(data.get("content", "")),
                        files=_as_str_list(data.get("files")),
                        created_at=event.created_at,
                        type=USER,
                        delivery=QUEUE,
                    )
                    admitted[item_id] = inp
                    pending.append(inp)

                case "session.inbox.delivery.changed":
                    delivery = str(data.get("delivery", DEFAULT_DELIVERY))
                    if item_id in admitted:
                        admitted[item_id] = replace(admitted[item_id], delivery=delivery)
                    pending = [replace(p, delivery=delivery) if p.id == item_id else p for p in pending]

                case "session.inbox.delivered" | "input.dequeued":
                    pending = [p for p in pending if p.id != item_id]
                    processing_id = item_id

                case "input.processed":
                    processing_id = None

                case "session.inbox.cancelled" | "input.cancelled":
                    pending = [p for p in pending if p.id != item_id]

                case "input.cleared":
                    pending = []

                case _:
                    # Non-inbox events are ignored.
                    pass

        return InputInboxState(
            pending=tuple(pending),
            processing_id=processing_id,
            seq=seq,
            admitted=admitted,
        )

    # ─── Persistence ─────────────────────────────────────────────────

    async def reload(self) -> None:
        """Reload state from the event store."""
        events = await self._event_store.read(self._aggregate_id)
        self._state = self.project(events)
        logger.debug(
            "Inbox reloaded: aggregate=%s pending=%d seq=%d",
            self._aggregate_id, len(self._state.pending), self._state.seq,
        )

    # ─── Mutations ───────────────────────────────────────────────────

    async def enqueue(
        self,
        content: str,
        files: list[str] | None = None,
        *,
        item_id: str | None = None,
        delivery: str = DEFAULT_DELIVERY,
        item_type: str = USER,
        metadata: dict[str, Any] | None = None,
    ) -> QueuedInput:
        """Admit a new input.

        Args:
            content: The input text. Must be non-empty after stripping.
            files: Optional list of file paths attached to this input.
            item_id: Caller-chosen ID. Reusing it for the same item type returns
                the original item; for another item type it raises.
            delivery: "steer" (default) or "queue".
            item_type: "user" or "synthetic".
            metadata: Stored on the item; the model does not see it.

        Returns:
            The admitted item (the original one on an idempotent retry).

        Raises:
            ValueError: If content is empty or delivery / item_type is unknown.
            InboxConflictError: If item_id was already admitted as another item type.
        """
        if not content.strip():
            msg = "Input content cannot be empty"
            raise ValueError(msg)
        if delivery not in DELIVERY_MODES:
            msg = f"delivery must be one of {sorted(DELIVERY_MODES)}, got {delivery!r}"
            raise ValueError(msg)
        if item_type not in ITEM_TYPES:
            msg = f"item type must be one of {sorted(ITEM_TYPES)}, got {item_type!r}"
            raise ValueError(msg)

        await self.reload()
        if item_id is not None and item_id in self._state.admitted:
            existing = self._state.admitted[item_id]
            if existing.type != item_type:
                msg = (
                    f"Inbox item {item_id!r} was already admitted as {existing.type!r}, "
                    f"not {item_type!r}"
                )
                raise InboxConflictError(msg)
            return existing

        # Inbox item IDs are message IDs: a delivered user item becomes that message.
        new_id = item_id or f"msg_{uuid.uuid4().hex[:12]}"
        payload: dict[str, Any] = {"text": content}
        if files:
            payload["files"] = list(files)
        if metadata:
            payload["metadata"] = metadata
        item = {"type": item_type, "payload": payload, "delivery": delivery}

        logger.debug(
            "Enqueue input: aggregate=%s id=%s type=%s delivery=%s content_len=%d",
            self._aggregate_id, new_id, item_type, delivery, len(content),
        )
        # Inbox item IDs are unique across every session, so reserve the ID before
        # writing the event and give it back if the write fails.
        owner = await self._event_store.claim_inbox_item(new_id, self._aggregate_id, item_type)
        if owner is not None:
            msg = (
                f"Inbox item {new_id!r} is already used by session {owner[0]!r} "
                f"as a {owner[1]!r} item"
            )
            raise InboxConflictError(msg)
        try:
            await self._event_store.append(self._aggregate_id, [
                {"type": "session.inbox.enqueued", "data": {"id": new_id, "item": item}},
            ])
        except BaseException:
            await self._event_store.release_inbox_item(new_id)
            raise
        await self.reload()
        return self._state.admitted[new_id]

    async def update_delivery(self, input_id: str, delivery: str) -> bool:
        """Change how a still-pending item is delivered.

        Returns False (and appends nothing) when the item is not pending.
        """
        if delivery not in DELIVERY_MODES:
            msg = f"delivery must be one of {sorted(DELIVERY_MODES)}, got {delivery!r}"
            raise ValueError(msg)
        if not any(p.id == input_id for p in self._state.pending):
            logger.debug(
                "Update delivery skipped: aggregate=%s id=%s not pending",
                self._aggregate_id, input_id,
            )
            return False
        await self._event_store.append(self._aggregate_id, [
            {"type": "session.inbox.delivery.changed", "data": {"id": input_id, "delivery": delivery}},
        ])
        await self.reload()
        return True

    async def dequeue(self) -> QueuedInput | None:
        """Deliver the next pending item: it leaves the pending set and becomes the processing item.

        Returns:
            The delivered item, or None if nothing is pending.
        """
        if not self._state.pending:
            logger.debug("Dequeue: aggregate=%s queue empty", self._aggregate_id)
            return None

        inp = self._state.pending[0]
        logger.debug(
            "Deliver input: aggregate=%s id=%s content=%s",
            self._aggregate_id, inp.id, inp.content[:60],
        )
        await self._event_store.append(self._aggregate_id, [
            {"type": "session.inbox.delivered", "data": {"id": inp.id}},
        ])
        await self.reload()
        return inp

    async def mark_processed(self, input_id: str) -> None:
        """Mark a delivered item as fully processed.

        Clears the processing_id slot so the next item can be delivered.

        Args:
            input_id: The ID of the item that finished processing.
        """
        logger.debug(
            "Mark processed: aggregate=%s id=%s",
            self._aggregate_id, input_id,
        )
        await self._event_store.append(self._aggregate_id, [
            {"type": "input.processed", "data": {"id": input_id}},
        ])
        await self.reload()

    async def cancel(self, input_id: str) -> bool:
        """Cancel a pending item by ID.

        Has no effect if the item was already delivered or does not exist.

        Returns:
            True if a pending item was cancelled, False otherwise.
        """
        if not any(p.id == input_id for p in self._state.pending):
            logger.debug(
                "Cancel skipped: aggregate=%s id=%s not in pending",
                self._aggregate_id, input_id,
            )
            return False

        logger.debug(
            "Cancel input: aggregate=%s id=%s",
            self._aggregate_id, input_id,
        )
        await self._event_store.append(self._aggregate_id, [
            {"type": "session.inbox.cancelled", "data": {"id": input_id}},
        ])
        await self.reload()
        return True

    async def clear(self) -> int:
        """Cancel every pending item.

        Returns:
            The number of pending items that were cancelled.
        """
        count = len(self._state.pending)
        if count == 0:
            return 0

        logger.debug(
            "Cancel pending queue: aggregate=%s count=%d",
            self._aggregate_id, count,
        )
        await self._event_store.append(self._aggregate_id, [
            {"type": "session.inbox.cancelled", "data": {"id": inp.id}}
            for inp in self._state.pending
        ])
        await self.reload()
        return count

    def to_info(self, inp: QueuedInput) -> dict[str, Any]:
        """Render a pending item in OpenCode's ``Session.Inbox.User`` shape."""
        payload: dict[str, Any] = {"text": inp.content}
        if inp.files:
            payload["files"] = list(inp.files)
        if inp.metadata:
            payload["metadata"] = dict(inp.metadata)
        return {
            "id": inp.id,
            "sessionID": self._aggregate_id,
            "time": {"created": int(inp.created_at * 1000)},
            "type": inp.type,
            "payload": payload,
            "delivery": inp.delivery,
        }
