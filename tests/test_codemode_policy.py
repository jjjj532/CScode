"""The Code Mode policy (design §3.6): hidden tools, native calls, and what goes through `tools`."""

from cscode.core.codemode.policy import DIRECT, HIDDEN, partition
from cscode.schema.tool import ToolDefinition


def tools(*names: str) -> list[ToolDefinition]:
    return [ToolDefinition(name=name, description="", input_schema={}) for name in names]


def test_the_sets_are_the_designed_ones() -> None:
    assert HIDDEN == frozenset({"glob", "grep"})
    assert DIRECT == frozenset({"execute", "question", "todowrite", "task", "pty"})


def test_with_bash_available_search_tools_are_hidden_and_the_rest_go_through_tools() -> None:
    result = partition(tools("read", "glob", "question", "grep", "bash", "write", "pty", "task"))

    assert result.hidden == ("glob", "grep")
    assert result.direct == ("question", "pty", "task"), "native calls keep their order"
    assert [tool.name for tool in result.via_tools] == ["read", "bash", "write"]


def test_without_bash_the_search_tools_stay_callable() -> None:
    # A user who denied bash must still be able to search.
    result = partition(tools("read", "glob", "grep"))

    assert result.hidden == ()
    assert [tool.name for tool in result.via_tools] == ["read", "glob", "grep"]


def test_execute_itself_is_a_native_call_and_never_in_the_catalog() -> None:
    result = partition(tools("execute", "read"))

    assert result.direct == ("execute",)
    assert [tool.name for tool in result.via_tools] == ["read"]


def test_any_other_tool_goes_through_tools() -> None:
    # MCP tools included, whatever their server names look like.
    result = partition(tools("github-mcp_search-repos", "lsp", "webfetch"))

    assert result.hidden == ()
    assert result.direct == ()
    assert [tool.name for tool in result.via_tools] == [
        "github-mcp_search-repos",
        "lsp",
        "webfetch",
    ]
