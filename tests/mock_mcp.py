"""A minimal MCP server for tests, on the real stdio transport.

Messages are newline-delimited JSON-RPC, as the MCP specification requires
("Messages are delimited by newlines, and MUST NOT contain embedded
newlines"). Anything it logs goes to stderr, never stdout.
"""

import json
import os
import sys
import time

AVAILABLE_TOOLS = [
    {
        "name": "read_file",
        "description": "Read a file",
        "inputSchema": {
            "type": "object",
            "properties": {"path": {"type": "string"}},
        },
    },
    {
        "name": "echo",
        "description": "Echo text back",
        "inputSchema": {
            "type": "object",
            "properties": {"text": {"type": "string"}},
        },
    },
    {
        "name": "fail",
        "description": "Always reports an error",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "where",
        "description": "Report the working directory and one environment variable",
        "inputSchema": {"type": "object", "properties": {}},
    },
]


def _send(msg: dict) -> None:
    sys.stdout.write(json.dumps(msg, separators=(",", ":")) + "\n")
    sys.stdout.flush()


def _recv() -> dict | None:
    line = sys.stdin.readline()
    if not line:
        return None
    return json.loads(line)


def _text(text: str) -> dict:
    return {"content": [{"type": "text", "text": text}]}


def main() -> None:
    sys.stderr.write("mock-mcp ready\n")
    sys.stderr.flush()
    while True:
        try:
            msg = _recv()
        except json.JSONDecodeError:
            # Not a spec message; ignore it rather than write anything to stdout.
            continue
        if msg is None:
            break

        method = msg.get("method", "")
        msg_id = msg.get("id")
        if method and method in os.environ.get("MOCK_STALL", "").split(","):
            time.sleep(60)  # MOCK_STALL=tools/list,tools/call: never answers those
            continue

        if method == "initialize":
            _send({
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {
                    "protocolVersion": "2025-06-18",
                    "serverInfo": {"name": "mock-mcp", "version": "1.0", "title": "Mock MCP"},
                    "capabilities": {"tools": {}, "resources": {}},
                },
            })
        elif method == "notifications/initialized":
            pass
        elif method == "ping":
            _send({"jsonrpc": "2.0", "id": msg_id, "result": {}})
        elif method == "tools/list":
            # MOCK_TOOL_FILTER=echo,read_file narrows the list, to test a server whose tools change.
            only = os.environ.get("MOCK_TOOL_FILTER")
            tools = AVAILABLE_TOOLS if not only else [t for t in AVAILABLE_TOOLS if t["name"] in only.split(",")]
            _send({"jsonrpc": "2.0", "id": msg_id, "result": {"tools": tools}})
        elif method == "tools/call":
            params = msg.get("params", {})
            tool_name = params.get("name", "")
            arguments = params.get("arguments", {})
            if tool_name == "echo":
                _send({"jsonrpc": "2.0", "id": msg_id, "result": _text(arguments.get("text", ""))})
            elif tool_name == "read_file":
                _send({"jsonrpc": "2.0", "id": msg_id, "result": _text("file content")})
            elif tool_name == "fail":
                _send({"jsonrpc": "2.0", "id": msg_id, "result": {**_text("it broke"), "isError": True}})
            elif tool_name == "where":
                _send({
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "result": _text(f"cwd={os.getcwd()} marker={os.environ.get('MOCK_MARKER', '')}"),
                })
            else:
                _send({
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "error": {"code": -32601, "message": f"Tool '{tool_name}' not found"},
                })
        elif method == "resources/list":
            _send({
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {
                    "resources": [
                        {"uri": "mock://readme", "name": "readme", "description": "The readme", "mimeType": "text/plain"}
                    ]
                },
            })
        elif method == "resources/templates/list":
            _send({
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {
                    "resourceTemplates": [
                        {"uriTemplate": "mock://files/{path}", "name": "files", "mimeType": "text/plain"}
                    ]
                },
            })
        elif method == "shutdown":
            _send({"jsonrpc": "2.0", "id": msg_id, "result": None})
            break


if __name__ == "__main__":
    main()
