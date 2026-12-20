"""Wiring Code Mode into the agent (design §3.7; acceptance §4.1 and §4.2)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

from pydantic import BaseModel

from cscode.app.agent import AgentV2
from cscode.app.factory import create_agent_v2, create_tool_registry
from cscode.core.codemode.wiring import CodeMode
from cscode.core.config import Config
from cscode.core.permission_v2 import Rule, RuleEffect, Ruleset
from cscode.core.tool_registry import ToolRegistryV2
from cscode.llm.client import LLMClient
from cscode.llm.route import AuthInfo, AuthScheme, EndpointInfo, ProtocolID, Route
from cscode.llm.types import LLMEvent, LLMRequest
from cscode.schema.events import Finish, Pending, TextDelta, TextEnded, ToolCallEnded
from cscode.schema.ids import ToolCallID
from cscode.schema.messages import MessageRole
from cscode.tools2.base import Tool, ToolResult

# ─── A client that answers from a script ──────────────────────────


class ScriptedClient(LLMClient):
    """Yields one prepared batch of events per request and records every request."""

    def __init__(self, batches: list[list[LLMEvent]]) -> None:
        self._batches = batches
        self.requests: list[LLMRequest] = []
        super().__init__(
            route=Route(
                id="mock/test",
                provider="mock",
                model="test-model",
                protocol=ProtocolID.OPENAI_CHAT,
                endpoint=EndpointInfo(url="https://mock.test"),
                auth=AuthInfo(scheme=AuthScheme.NONE, value=""),
            )
        )

    async def stream(self, request: LLMRequest) -> AsyncIterator[LLMEvent]:
        self.requests.append(request)
        for event in self._batches[len(self.requests) - 1]:
            yield event


def text(answer: str) -> list[LLMEvent]:
    return [
        Pending(),
        TextDelta(text=answer),
        TextEnded(full_text=answer),
        Finish(finish_reason="stop"),
    ]


def calling(name: str, args: dict[str, object]) -> list[LLMEvent]:
    return [
        Pending(),
        ToolCallEnded(tool_call_id=ToolCallID("call_1"), name=name, args=args),
        Finish(finish_reason="tool_use"),
    ]


# ─── Tools ─────────────────────────────────────────────────────────


class _Input(BaseModel):
    message: str = ""


class _Output(BaseModel):
    echo: str = ""


class _EchoTool(Tool[_Input, _Output]):
    name = "echo"
    description = "Echoes its message."
    input_schema = _Input
    output_schema = _Output

    async def execute(self, input: _Input) -> ToolResult[_Output]:
        return ToolResult(success=True, data=_Output(echo=input.message))


class _NativeTool(Tool[_Input, _Output]):
    """Spelled like a tool that stays a native call."""

    name = "question"
    description = "Asks the user."
    input_schema = _Input
    output_schema = _Output

    async def execute(self, input: _Input) -> ToolResult[_Output]:
        return ToolResult(success=True, data=_Output(echo=f"asked: {input.message}"))


def registry(*tools: Tool[Any, Any]) -> ToolRegistryV2:
    reg = ToolRegistryV2()
    for tool in tools or (_EchoTool(), _NativeTool()):
        reg.register_tool(tool)
    return reg


def names(request: LLMRequest) -> list[str]:
    return [definition.name for definition in request.tools]


def system_text(request: LLMRequest) -> str | None:
    for message in request.messages:
        if message.role == MessageRole.SYSTEM:
            return str(message.parts[0].text)
    return None


# ─── Acceptance §4.1: flag off is exactly what there is now ────────


async def test_flag_off_offers_the_definitions_unchanged() -> None:
    reg = registry()
    client = ScriptedClient([text("ok")])
    agent = AgentV2(llm_client=client, tool_registry=reg)

    await agent.run("hello")

    assert client.requests[0].tools == tuple(reg.materialize().definitions)
    assert system_text(client.requests[0]) is None
    assert agent.code_mode is False


async def test_flag_off_keeps_the_system_prompt_to_itself() -> None:
    client = ScriptedClient([text("ok")])
    agent = AgentV2(llm_client=client, tool_registry=registry(), system_prompt="Be brief.")

    await agent.run("hello")

    assert system_text(client.requests[0]) == "Be brief."


# ─── Acceptance §4.2: flag on offers native calls and execute ──────


async def test_flag_on_offers_only_the_native_tools_and_execute() -> None:
    client = ScriptedClient([text("ok")])
    agent = AgentV2(llm_client=client, tool_registry=registry(), codemode=True)

    await agent.run("hello")

    assert names(client.requests[0]) == ["question", "execute"]
    assert agent.code_mode is True


async def test_flag_on_appends_the_instructions_to_the_system_prompt() -> None:
    client = ScriptedClient([text("ok")])
    agent = AgentV2(
        llm_client=client, tool_registry=registry(), system_prompt="Be brief.", codemode=True
    )

    await agent.run("hello")

    prompt = system_text(client.requests[0])
    assert prompt is not None and prompt.startswith("Be brief.\n\n# Code Mode\n")
    assert "- tools.echo(message: str = '') // Echoes its message." in prompt
    assert "never inside `execute`: question." in prompt


async def test_execute_runs_a_script_against_the_same_settle() -> None:
    client = ScriptedClient(
        [calling("execute", {"code": "tools.echo(message='hi')['echo']"}), text("Done")]
    )

    agent = AgentV2(llm_client=client, tool_registry=registry(), codemode=True)
    result = await agent.run("echo hi")

    assert result == "Done"
    tool_message = client.requests[1].messages[-1]
    assert tool_message.role == MessageRole.TOOL
    assert tool_message.parts[0].result == "hi"


async def test_a_native_call_still_runs_unchanged_under_code_mode() -> None:
    client = ScriptedClient([calling("question", {"message": "why"}), text("Done")])

    agent = AgentV2(llm_client=client, tool_registry=registry(), codemode=True)
    await agent.run("ask")

    assert client.requests[1].messages[-1].parts[0].result == "echo='asked: why'"


async def test_the_script_sees_the_session_it_runs_in() -> None:
    session = SimpleNamespace(
        session_id="s-7",
        state=SimpleNamespace(messages=[]),
        add_text=AsyncMock(),
        add_tool_call=AsyncMock(),
    )
    client = ScriptedClient([calling("execute", {"code": "session_id"}), text("Done")])

    agent = AgentV2(llm_client=client, tool_registry=registry(), codemode=True)
    await agent.run("who am I", session=session)

    assert client.requests[1].messages[-1].parts[0].result == "s-7"


# ─── When Code Mode has nothing to offer, it changes nothing ───────


async def test_a_denied_execute_leaves_everything_as_it_was() -> None:
    permissions = [Ruleset(name="only-echo", rules=[Rule(action="echo", effect=RuleEffect.ALLOW)])]
    reg = registry()
    client = ScriptedClient([text("ok")])

    agent = AgentV2(llm_client=client, tool_registry=reg, permissions=permissions, codemode=True)
    await agent.run("hello")

    assert client.requests[0].tools == tuple(reg.materialize(permissions).definitions)
    assert agent.code_mode is False


async def test_with_nothing_callable_through_tools_nothing_changes() -> None:
    reg = registry(_NativeTool())
    client = ScriptedClient([text("ok")])

    agent = AgentV2(llm_client=client, tool_registry=reg, codemode=True)
    await agent.run("hello")

    assert names(client.requests[0]) == ["question"]
    assert agent.code_mode is False


async def test_a_premade_code_mode_hands_out_definitions_and_a_settle() -> None:
    reg = registry()
    materialized = reg.materialize()
    code_mode = CodeMode(materialized, known=reg.list_tools())

    definitions, settle = code_mode.settle_for("s-9")
    result = await settle("execute", {"code": "session_id + ' ' + tools.echo(message='a')['echo']"})

    assert [definition.name for definition in definitions] == ["question", "execute"]
    assert str(result.data) == "s-9 a"


# ─── The factory reads the flag ────────────────────────────────────


async def test_create_agent_v2_follows_the_flag(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setenv("CSCODE_CHANNEL", "release")
    config = Config(provider="openai", model="gpt-4o", api_key="test-key")

    monkeypatch.setenv("CSCODE_FLAGS", "codemode")
    assert create_agent_v2(config, tool_registry=registry()).code_mode is True

    monkeypatch.setenv("CSCODE_FLAGS", "-codemode")
    assert create_agent_v2(config, tool_registry=registry()).code_mode is False

    monkeypatch.delenv("CSCODE_FLAGS")
    assert create_agent_v2(config, tool_registry=registry()).code_mode is False, "off in a release"


async def test_create_agent_v2_reads_the_flag_from_the_config_file(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setenv("CSCODE_CHANNEL", "release")
    monkeypatch.delenv("CSCODE_FLAGS", raising=False)
    config = Config.from_dict(
        {
            "provider": "openai",
            "model": "gpt-4o",
            "api_key": "test-key",
            "experimental": {"codemode": True},
        }
    )

    assert create_agent_v2(config, tool_registry=registry()).code_mode is True


def test_the_real_registry_gets_code_mode_with_bash_available() -> None:
    """The standard tools under the policy: search tools hidden, four native calls in
    registration order, the rest listed with a signature."""
    reg = create_tool_registry()
    code_mode = CodeMode(reg.materialize(), known=reg.list_tools())

    assert code_mode.applied
    assert code_mode.hidden == ("glob", "grep")
    assert code_mode.direct == ("todowrite", "question", "pty", "task")
    assert "tools.read(path: str)" in code_mode.instructions


async def test_hidden_and_native_tools_cannot_be_called_from_a_script() -> None:
    reg = create_tool_registry()
    _, settle = CodeMode(reg.materialize(), known=reg.list_tools()).settle_for()

    hidden = await settle("execute", {"code": "tools.glob(pattern='*.py')"})
    native = await settle("execute", {"code": "tools.question(question='why')"})

    assert not hidden.success and "`glob` is not available in Code Mode" in (hidden.error or "")
    assert not native.success and "`question` is called directly as a tool" in (native.error or "")
