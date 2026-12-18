"""LLM-backed summarizer for session compaction.

The server's Compactor takes a ``Summarizer`` callable. This module builds one
that asks the session's own model for the summary, reusing the agent factory
for routing and credential resolution.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Final, Union

from cscode.app.factory import create_agent_v2
from cscode.core.config import Config
from cscode.core.tool_registry import ToolRegistryV2
from cscode.llm.types import LLMRequest
from cscode.schema.ids import ModelID
from cscode.schema.messages import Message
from cscode.schema.options import GenerationOptions

Summarizer = Callable[[str], Union[str, Awaitable[str]]]

SUMMARY_SYSTEM_PROMPT: Final = (
    "You summarize a coding conversation so that work can continue without the original messages. "
    "Keep every decision and its reason, facts, numbers, file paths, code identifiers, error messages, "
    "open questions and next steps. State who did what. Drop greetings, filler and repeated text. "
    "Write plain text, no preamble."
)
SUMMARY_MAX_TOKENS: Final = 4096


def llm_summarizer(config: Config) -> Summarizer:
    """A summarizer that calls the model configured in ``config``."""
    client = create_agent_v2(config, tool_registry=ToolRegistryV2()).llm_client
    model = ModelID(client.route.model)

    async def summarize(text: str) -> str:
        request = LLMRequest(
            model=model,
            messages=(Message.system(SUMMARY_SYSTEM_PROMPT), Message.user(text)),
            options=GenerationOptions(max_tokens=SUMMARY_MAX_TOKENS),
        )
        response = await client.generate(request)
        return response.content

    return summarize
