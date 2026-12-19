// An MCP server built with the official @modelcontextprotocol/sdk on the stdio
// transport. It exists to check CScode's client against the real SDK rather than
// against a mock written by the same authors as the client.
//
// NODE_MODULES_DIR must point at a node_modules directory that contains
// @modelcontextprotocol/sdk (and zod); the test skips when it cannot find one.
import { createRequire } from "node:module";
import { pathToFileURL } from "node:url";
import { join } from "node:path";

const require = createRequire(join(process.env.NODE_MODULES_DIR, "/"));
const sdk = await import(pathToFileURL(require.resolve("@modelcontextprotocol/sdk/server/mcp.js")).href);
const { StdioServerTransport } = await import(
  pathToFileURL(require.resolve("@modelcontextprotocol/sdk/server/stdio.js")).href
);
const { z } = await import(pathToFileURL(require.resolve("zod")).href);

const server = new sdk.McpServer({ name: "official-echo", version: "1.0.0" });
server.tool("greet", { name: z.string() }, async ({ name }) => ({
  content: [{ type: "text", text: `hello ${name}` }],
}));
server.tool("fail", async () => ({ content: [{ type: "text", text: "nope" }], isError: true }));

await server.connect(new StdioServerTransport());
