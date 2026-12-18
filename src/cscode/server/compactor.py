from __future__ import annotations

import inspect
import time
from collections.abc import Awaitable, Callable, Sequence
from typing import Final, Literal, Union

from cscode.core.compression import serialize_messages
from cscode.core.token_estimate import estimate_tokens
from cscode.schema.events import PersistenceEvent
from cscode.schema.messages import Message
from cscode.server.projector import Projector
from cscode.storage.db import Database
from cscode.storage.event_store import EventStore
from cscode.utils.logging import get_logger

logger = get_logger(__name__)

#: Turns the serialized conversation into a summary. May be async (an LLM call).
Summarizer = Callable[[str], Union[str, Awaitable[str]]]
OnFailure = Literal["fallback", "abort"]

_MESSAGE_EVENT_TYPES: Final = frozenset({"prompt.admitted", "text.ended"})


def _message_text(event: PersistenceEvent) -> str:
    content = event.data.get("content") or event.data.get("prompt")
    return str(content) if content is not None else ""


def _baseline_for(events: Sequence[PersistenceEvent], keep_tokens: int) -> int:
    """Last event seq folded into the snapshot.

    With ``keep_tokens`` the most recent messages worth at least that many tokens
    stay after the baseline. Returns 0 when there is nothing to compact: no
    message would be summarized, which happens when the newest messages alone
    fill the keep budget.
    """
    if not events:
        # Everything was folded by an earlier compaction and nothing new was said.
        return 0
    if keep_tokens <= 0:
        return events[-1].seq
    kept_tokens = 0
    kept_messages = 0
    for event in reversed(events):
        if event.type not in _MESSAGE_EVENT_TYPES:
            continue
        kept_tokens += estimate_tokens(_message_text(event))
        kept_messages += 1
        if kept_tokens >= keep_tokens:
            # The kept tail must leave at least one message behind to summarize.
            return event.seq - 1 if kept_messages < sum(1 for e in events if e.type in _MESSAGE_EVENT_TYPES) else 0
    return 0


class Compactor:
    def __init__(
        self,
        db: Database,
        event_store: EventStore,
        projector: Projector,
        summarizer: Summarizer | None = None,
    ) -> None:
        self._db = db
        self._event_store = event_store
        self._projector = projector
        self._summarizer = summarizer

    async def compact(
        self,
        session_id: str,
        system_prompt: str | None = None,
        *,
        keep_tokens: int = 0,
        on_failure: OnFailure = "fallback",
        summarizer: Summarizer | None = None,
    ) -> int:
        """Fold a session's history into a snapshot. Returns the baseline seq, or 0.

        Args:
            keep_tokens: Leave the most recent messages worth at least this many
                tokens unsummarized. 0 folds everything.
            on_failure: With a summarizer that fails or returns nothing, "fallback"
                writes the fixed text and "abort" leaves the session untouched.
            summarizer: Replaces the summarizer given to the constructor for this call.
        """
        events = await self._event_store.read(session_id)
        if not events:
            return 0

        # Only what was said after the previous compaction is still uncompacted;
        # its snapshot carries over so nothing folded earlier is lost.
        previous = [event for event in events if event.type == "compaction"]
        start_seq = int(previous[-1].data.get("baseline_seq", 0)) if previous else 0
        previous_snapshot = str(previous[-1].data.get("snapshot", "")) if previous else ""
        candidates = [event for event in events if event.seq > start_seq and event.type != "compaction"]

        baseline_seq = _baseline_for(candidates, keep_tokens)
        if baseline_seq <= start_seq:
            logger.debug("Compactor.compact: nothing to compact session=%s", session_id)
            return 0

        span = [event for event in candidates if event.seq <= baseline_seq]
        message_count = sum(1 for event in span if event.type in _MESSAGE_EVENT_TYPES)
        logger.debug("Compactor.compact: baseline_seq=%d message_count=%d", baseline_seq, message_count)

        summary = await self._build_snapshot(
            span,
            message_count,
            system_prompt,
            summarizer if summarizer is not None else self._summarizer,
            on_failure,
        )
        if summary is None:
            return 0
        snapshot = f"{previous_snapshot}\n\n{summary}" if previous_snapshot else str(summary)

        await self._event_store.append(session_id, [
            {
                "type": "compaction",
                "data": {
                    "baseline_seq": baseline_seq,
                    "snapshot": snapshot,
                    "message_count": message_count,
                },
            }
        ])

        now = time.time()
        cursor = await self._db.conn.execute(
            "SELECT COALESCE(MAX(epoch), 0) FROM context_epochs WHERE session_id = ?",
            (session_id,),
        )
        row = await cursor.fetchone()
        next_epoch = (row[0] if row and row[0] else 0) + 1

        await self._db.conn.execute(
            "INSERT INTO context_epochs (session_id, epoch, baseline_seq, snapshot, created_at) VALUES (?, ?, ?, ?, ?)",
            (session_id, next_epoch, baseline_seq, snapshot, now),
        )
        await self._db.conn.commit()

        logger.info("Compactor.compact: done session_id=%s next_epoch=%d baseline_seq=%d", session_id, next_epoch, baseline_seq)
        return baseline_seq

    async def _build_snapshot(
        self,
        events: Sequence[PersistenceEvent],
        message_count: int,
        system_prompt: str | None,
        summarizer: Summarizer | None,
        on_failure: OnFailure,
    ) -> str | None:
        """Build the compaction snapshot, or None when a failed summary must not replace the history.

        On summarizer failure, log and fall back to the compatible fixed text
        (never silently swallow — Ratchet rule) unless the caller asked to abort.
        """
        if summarizer is not None:
            try:
                summary = summarizer(serialize_messages(self._events_to_messages(events)))
                if inspect.isawaitable(summary):
                    summary = await summary
                if summary:
                    return str(summary)
                logger.warning("Compactor: summarizer returned empty summary")
            except Exception:
                logger.exception("Compactor: summarizer failed")
            if on_failure == "abort":
                logger.warning("Compactor: leaving the session uncompacted instead of replacing it with a placeholder")
                return None

        if system_prompt:
            return f"{system_prompt}\n\n[Compacted {message_count} earlier messages]"
        return f"Previous context with {message_count} messages has been compacted."

    def _events_to_messages(self, events: Sequence[PersistenceEvent]) -> list[Message]:
        """Project raw events into text lines for the summarizer.

        Kept loose on purpose: events carry role/content when available;
        otherwise they degrade to ``[type]: data`` lines. The summarizer
        contract only needs readable text, not a full projection.
        """
        messages: list[Message] = []
        for e in events:
            data = getattr(e, "data", None) or {}
            content = data.get("content") if isinstance(data, dict) else None
            role = data.get("role") if isinstance(data, dict) else None
            prompt = data.get("prompt") if isinstance(data, dict) else None
            text = content if isinstance(content, str) and content else prompt if isinstance(prompt, str) else None
            if text is not None:
                fallback_role = "assistant" if getattr(e, "type", "") == "text.ended" else "user"
                messages.append(Message.from_text(role or fallback_role, text))
            else:
                messages.append(Message.user(f"[{getattr(e, 'type', 'event')}]: {str(data)[:200]}"))
        return messages
