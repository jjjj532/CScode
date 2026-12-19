# C-6 MCP 管理与断线韧性 — 设计（Design is Truth）

**迭代**: C-6a · **日期**: 2026-12-18 · **状态**: 已实现并通过验证，待独立评审（未提交）
**门禁**: 计划级 `Task Approved`（2026-12-14，`docs/cscode-catchup-iteration-plan.md` 的 C-6）
**参照**: `github/opencode-dev-12/packages` — `protocol/src/groups/mcp.ts`、`schema/src/mcp.ts`、`schema/src/location.ts`、`server/src/handlers/mcp.ts`、`core/src/mcp/index.ts`、`core/src/mcp/lifecycle.ts`、`core/src/mcp/resilience.ts`、`core/src/mcp/client.ts`、`core/src/tool/mcp.ts`、`core/src/tool/runtime.ts`；MCP 规范 2025-06-18 §Transports

## 0. 现状核查（动手前用 codegraph / grep 实测）

| 事实 | 证据 | 含义 |
|---|---|---|
| **MCP 工具完全没有接进 agent** | `MCPClient.list_tools` 的调用方只有 `tests/test_mcp.py`；没有任何代码把 MCP 工具注册进 `ToolRegistryV2` | 配置了 MCP server，agent 也用不上 |
| **stdio 传输的分帧方式不符合 MCP 规范** | 旧 `mcp/client.py` 用 `Content-Length: N\r\n\r\n` 头分帧（LSP 的方式）；规范原文：「Messages are delimited by newlines, and MUST NOT contain embedded newlines」 | 客户端**连不上任何真实的 MCP server**。RED 实测：旧客户端对符合规范的 server 握手挂死，40 秒看门狗强杀（退出码 142） |
| 既有测试全部通过，是因为 mock 说同一种方言 | `tests/mock_mcp.py`、`tests/test_mcp.py`、`tests/test_mcp_client_read_loop.py` 都用 `Content-Length` | 测试锁定的是错误的线上格式 |
| 旧客户端握手不校验结果 | 实测：一个只打印 `{"jsonrpc":"2.0","id":1}` 就退出的程序，`connect()` 不报错 | 任何回显 id 的东西都会被当成握手成功 |
| 旧客户端握手失败后不清理 | 实测：握手超时后 `is_connected` 仍为真，server 进程留在系统里 | 孤儿进程 |
| 没有 MCP 的 HTTP 管理端点 | `src/cscode/server` 里 `/api/mcp` 只出现在错误映射表 | 无法列出 / 添加 / 连接 / 断开 |
| **设置界面保存的 MCP server 从来没有生效过** | `SettingsPanel.tsx` 提交 `mcp_servers: [{name, command, args, env, enabled}]`，原样存入数据库；`Config.from_dict` 只认 dataclass 字段，该键被丢弃 | 用户在界面配了 server，不会运行 |
| 服务端配置 `Config` 没有 `mcp` 段 | `core/config.py`；`ConfigV2.mcp` 是 v1 形状的列表 | OpenCode v2.5.1 为 `mcp.servers` + `mcp.timeout` |
| `ToolRegistryV2` 只能注册、不能注销 | `core/tool_registry.py` | 断开 / 移除 server 时无法撤下工具 |
| 启动时不读数据库里的用户配置 | `lifespan` 只创建各 store；`load_config()` 在请求里才调用 | 设置界面保存的 server 重启后也不会加载 |

## 1. OpenCode 契约（v2.5.1，逐条对照参考源）

**配置** `mcp: { timeout?: {startup?, catalog?, execution?}, servers: { <name>: LocalConfig | RemoteConfig } }`。
`LocalConfig = {type: "local", command: string[], cwd?, environment?, disabled?, timeout?, …}`；`RemoteConfig = {type: "remote", url, …}`。
超时单位是毫秒；默认值 startup 30s、catalog 30s、execution 12h（`core/src/mcp/client.ts`）。

**状态** `Mcp.Status = connected | pending | disabled | failed{error} | needs_auth{error}`；`Mcp.Server = {name, status, title?}`（`title` 来自 `serverInfo.title`，未连接时不带）。

**端点**（`protocol/src/groups/mcp.ts`、`server/src/handlers/mcp.ts`）

| 方法 路径 | 请求 | 成功 | 说明 |
|---|---|---|---|
| `GET /api/mcp` | — | `{location: {directory}, data: [Mcp.Server]}` | `Location.response` 信封；按名字排序 |
| `PUT /api/experimental/mcp/{server}` | `{config: ServerConfig}` | 204 | 记录配置并**后台**连接，立即返回；失败只体现在状态里 |
| `DELETE /api/experimental/mcp/{server}` | — | 204 | 停止并移出运行时集合，直到重启；配置变更不会把它加回来 |
| `POST /api/experimental/mcp/{server}/connect` | — | 204 | 启动或重启；结果看状态 |
| `POST /api/experimental/mcp/{server}/disconnect` | — | 204 | 停止并撤下工具，直到再次连接 |
| `GET /api/mcp/resource` | — | `{location, data: {resources[], templates[]}}` | 已连接 server 的资源与模板；列不出资源的 server 不贡献内容 |

未找到：`McpServerNotFoundError {_tag, server, message}`，404，message 为 `MCP server not found: <name>`。
配置无法解码：`InvalidRequestError`，400。

**韧性**（`core/src/mcp/lifecycle.ts`、`resilience.ts`）

- `Disabled` 不保留工具：断开即撤下。`Failed` 保留工具：掉线不撤，下次调用时重连。
- 失败后的自动重试有退避：1s、2s、4s… 封顶 10s（冷启动另有 2s、8s… 共 6 次的调度）。
- 新 session 直接使用各 server **已保存的工具列表**。
- `mcp.status.changed` 等事件（需事件总线）。

**工具命名**（`core/src/tool/runtime.ts`）：`effectiveName = normalizedName(server) + "_" + normalizedName(tool)`，其中 `normalizedName` 把 `[^a-zA-Z0-9_-]` 替换为 `_`。**纯前缀**，没有去重逻辑。

**工具结果**（`core/src/tool/mcp.ts`）：`isError: true` → 失败，文本部分作为错误信息（为空时为 "MCP tool returned an error"）；成功 → 文本部分用换行拼接。

## 2. 范围

### C-6a（本轮，已实现）

1. **传输层按规范重写**（`mcp/client.py`）：按换行分隔的 JSON-RPC；握手校验 `InitializeResult`；握手失败自己清理进程；三段超时；掉线通知；server 发来的请求以 `-32601` 回应。
2. **`MCPManager`**（`mcp/manager.py`）：运行时 server 集合——加载、后台连接、增删、连接/断开、状态与错误、工具同步、资源目录、配置变更 reconcile、重试退避。
3. **工具列表持久化**（迁移 15：`mcp_tools` 表）。
4. **懒重连 + 退避**。
5. **MCP 工具注册进共享注册表**（`Scope.LOCATION`）；`ToolRegistryV2` 新增 `unregister` 与 `get`。
6. **配置** `Config.mcp`（`servers` + `timeout`）。
7. **端点**：上表 6 个。
8. **设置界面桥接**：读取时把 `mcp_servers` 折算成 `mcp.servers`；启动时也读数据库配置；保存设置后实时 reconcile。
9. **远程 server**：配置被接受并列出，状态为 `failed`、错误为「Remote MCP servers are not supported yet」。

### C-6b（顺延）

远程 server（Streamable HTTP、OAuth、`needs_auth`、跨目录连接池 `pool`）、客户端托管的 MCP（`mcp.client` / `mcp.clientToken`）、MCP Apps（`mcp.app.*`，受 `mcp_apps` flag 门控，默认关）、`mcp-resource` / `mcp-events` 工具、`mcp.status.changed` / `mcp.resources.changed` 事件（需要 C-2b 的事件总线）、后台定时重试与冷启动专用的退避调度、已保存列表的缓存键与 TTL。

## 3. 设计细节（as built）

### 3.1 传输（`mcp/client.py`）

- `_send`：一行一条消息，紧凑分隔符保证消息体内没有换行。
- `_read_loop`：逐行读；空行与非 JSON 行忽略；响应按 id 交给等待中的 future；通知记日志；带 `method` 和 `id` 的（server → client 的请求）回 `-32601`。
- `connect()`：`initialize` 的结果必须是带字符串 `protocolVersion` 的对象，否则报「did not answer the MCP initialize request」。任何失败（含取消）都先 `disconnect()` 再抛。
- 客户端请求的协议版本是 `2025-06-18`；server 回别的版本也接受（本客户端用到的方法在各修订里相同）。实测官方 SDK 1.24.3 构建的 server 协商结果就是 `2025-06-18`。
- 超时按方法分三类：`initialize` → startup；`tools/call` → execution；其余（`tools/list`、`resources/list`、`ping`…）→ catalog。
- 进程退出（EOF）→ 读循环结束、待处理请求以 `MCPError` 失败、通知 `on_disconnect(client, reason)`。

### 3.2 `MCPManager`

每个 server 的每次启动尝试是一个独立的后台任务；同一 server 同时只有一个尝试在进行。

- `load(servers)`：按配置装入，不连接。配置非法的以 `failed` + 原因装入（并标记 `misconfigured`）；远程的以 `failed` + 「不支持」装入；`disabled: true` 的以 `disabled` 装入；其余先加载已保存的工具列表。
- `start()`：把 `pending` 的逐个放到后台连接，不阻塞。
- `add(name, config)`：校验（不合规则 `ValueError` → 400），替换旧的同名 server，后台连接。
- `remove` / `disconnect` / `connect`：见 §1。`connect` 不受退避限制。
- `call_tool`：未连接时先重连；若上一次失败还在退避期内则立刻失败并说明何时重试（向上取整到整秒）；配置非法与远程分别报各自的原因。
- `reload(servers)`：与上一次配置比较——变了或新增的替换并启动，离开配置的停止，其余不动。运行时添加的保留，运行时移除的不被加回（对齐参考实现的 `overrides`）。
- **状态 `connected` 最后才置**：此时工具已在注册表里。（实施中测试抓到过「显示已连接但工具不可用」的窗口。）
- 掉线（非主动）→ 状态 `failed` + 原因，工具保留。主动停止、或被替换的 client 的掉线通知不生效。
- 启动中途被移除 / 关闭：取消尝试，不留进程。
- `resource_catalog()`：遍历快照；列不出资源的 server 跳过。

### 3.3 MCP 工具（`mcp/tool.py`）

`MCPTool(Tool[MCPToolInput, MCPOutput])`：入参模型允许任意字段，server 给的 JSON Schema 原样放进 `ToolDefinition`；`execute` → `manager.call_tool`；文本部分用换行拼接，非文本部分以 JSON 保留；`isError` 视为失败；`MCPError`（连不上、协议错误）转为失败结果而不是异常。

名字冲突（撞上内置工具或另一个 server 的工具）：先到者保留名字，后者跳过并记警告，状态里可看到 server 是连接成功的。

### 3.4 存储

迁移 15：`mcp_tools (server TEXT, name TEXT, definition_json TEXT, updated_at REAL, PRIMARY KEY (server, name))`。连接成功时整表替换式写入（DELETE + INSERT + 一次 commit，同一事务）。

### 3.5 配置与设置界面

- `McpConfig {servers, timeout}`；`from_dict` **不抛异常**——`load_config()` 在每个请求里被调用，抛异常会让所有请求 500。`mcp.servers` 不是对象时忽略并记警告；某个 server 不是对象则原样保留，由 manager 报成 `failed`。
- `Config.from_dict` 在有 `mcp_servers`（设置界面的形状）时把它折算进 `mcp.servers`：`{name, command, args, env, enabled}` → `{type: "local", command: [command, *args], environment: env, disabled: !enabled}`；同名时显式的 `mcp.servers` 优先。没有需要折算的内容时 `mcp` 段原样透传——**不带 `servers` 的 `mcp` 段不算显式清空**（实施中测试抓到过这个缺陷）。
- 启动：`_mcp_config_from_config()` 读 YAML + 数据库；读不了就记异常、不加载任何 server，不让服务起不来。
- `POST` / `PUT /api/config` 保存成功后调用 `_apply_mcp_config()` → `manager.reload(...)`，无需重启。

## 4. 变更文件

| 文件 | 动作 |
|---|---|
| `src/cscode/mcp/client.py` | 重写：规范分帧、握手校验与自清理、三段超时、掉线通知 |
| `src/cscode/mcp/manager.py` `tool.py` `store.py` | 新增 |
| `src/cscode/core/tool_registry.py` | 修改：`unregister`、`get` |
| `src/cscode/core/config.py` | 修改：`McpConfig`、设置界面桥接 |
| `src/cscode/storage/db.py` | 修改：迁移 15 |
| `src/cscode/server/state.py` | 修改：`mcp_manager` |
| `src/cscode/server/routes/opencode_mcp.py` | 新增：6 个端点 |
| `src/cscode/server/routes/__init__.py` `src/cscode/server/app.py` | 修改：路由、lifespan、保存设置后生效 |
| `tests/mock_mcp.py` | 重写：符合规范的 server（`MOCK_TOOL_FILTER`、`MOCK_STALL` 开关） |
| `tests/mcp_servers/official_sdk_server.mjs` | 新增：官方 SDK 构建的 server（交叉验证） |
| `tests/test_mcp.py` `tests/test_mcp_client_read_loop.py` | 重写：按规范格式 |
| `tests/test_mcp_stdio_transport.py` `tests/test_mcp_manager.py` `tests/test_mcp_endpoints.py` `tests/test_mcp_config.py` `tests/test_mcp_store.py` | 新增 |
| `tests/test_tool_registry_v2.py` | 修改：`TestUnregisterAndGet` |

## 5. 验收与证据（不依赖 LLM）

| # | 验收 | 证据 |
|---|---|---|
| 1 | 旧客户端连不上符合规范的 server（RED） | 旧客户端对改写后的 mock 握手挂死，40s 看门狗 SIGALRM（退出码 142）；重写后同一组测试 5 个通过 |
| 2 | 对**官方 SDK**（`@modelcontextprotocol/sdk` 1.24.3）构建的 server：握手、`tools/list`、`tools/call` | `test_mcp_stdio_transport.py::test_talks_to_a_server_built_with_the_official_sdk`（实跑通过，非跳过）；实测协商协议版本 `2025-06-18` |
| 3 | 非 MCP 程序被拒绝；握手失败不留进程 | `…did_not_answer_the_mcp_initialize_request`；`…is_not_left_running` |
| 4 | stderr 不影响协议；三段超时各管各的 | `test_server_logging_on_stderr…`、`test_discovery_and_execution_time_out_on_their_own` |
| 5 | `PUT` → 204，`GET /api/mcp` 显示 `connected`，工具以 `<name>_<tool>` 出现在 `GET /api/tools` | `test_mcp_endpoints.py`；真实服务进程冒烟第 4–5 步 |
| 6 | **kill server 进程后工具仍在**，状态 `failed` 带原因；下次调用自动重连成功 | `test_a_dropped_server_keeps_its_tools_and_reconnects_on_the_next_call`；冒烟第 7–8 步 |
| 7 | `disconnect` 撤下工具，`connect` 恢复（新进程），`remove` 停进程，未知 server → 404 `McpServerNotFoundError{server}` | `test_mcp_endpoints.py`；冒烟第 10–15 步 |
| 8 | 工具列表持久化：新进程在 server 连上之前就能列出工具 | `test_saved_tools_are_listed_by_a_new_process_before_the_server_connects` |
| 9 | `GET /api/mcp/resource` 返回 `{location, data: {resources, templates}}` | 端点测试；冒烟第 6 步 |
| 10 | 远程 server 列出为 `failed` 且原因明确 | `test_a_remote_server_is_listed_as_failed_with_an_explicit_error` |
| 11 | 设置界面保存的 server 启动、随保存增删、无需重启 | `test_servers_saved_by_the_settings_screen_start_and_follow_what_is_saved` |
| 12 | 失败后不在每次调用时重试；`connect` 不受退避限制；server 自己的 `timeout` 生效 | `test_a_server_that_just_failed_is_not_retried_on_every_call` 等 |
| 13 | 启动中途被移除 / 关闭不留进程 | `test_remove_while_the_server_is_stopping_cancels_the_attempt` 等 |
| 14 | 配置非法的 server 报成 `failed` 并保留原因，而不是「远程不支持」 | `test_a_misconfigured_server_keeps_its_reason_when_a_start_is_asked_for` |
| 15 | 全量 pytest / mypy / ruff | 见 §5.1 |

### 5.1 验证记录（2026-12-18）

- MCP 相关与注册表：8 个测试文件 130 个通过（manager、端点、配置、存储、stdio 传输、读循环、`test_mcp`、注册表）。
- 相关既有测试：配置 / 注册表 / 数据库 / 路由等 28 个文件 339 个通过。
- 真实服务进程冒烟：16 项通过（YAML 配置启动加载、增 / 列 / 资源目录、kill 进程后 `failed` 且工具保留、400 / 404、connect / disconnect / remove、停服无残留进程）。
- `ruff check src/`：干净。`mypy src/`：27 errors in 9 files，与基线一致，都在未触碰的文件里。
- 全量 `pytest tests/`：**2998 passed, 2 failed, 8 skipped**（8 分 22 秒）。2 个失败是 `tests/test_worktree.py` 既有的顺序相关失败（`test_remove_nonexistent_raises`、`test_non_git_repo_raises`）：单独运行该文件 18 个全过，与 C-5a 时记录的基线相同。
- 第一次全量运行是 2995 passed / 5 failed：多出的 3 个在 `tests/test_version.py`，是本轮引入的回归——重写客户端时把 `clientInfo.version` 的字面量换成了 `__version__`，而版本一致性检查对源码做静态扫描。恢复为字面量之后，才有了上面这次全量结果。

## 6. 与 OpenCode 的偏差（均已登记）

| # | 偏差 | 原因 |
|---|---|---|
| 1 | 没有后台定时重试，也没有冷启动专用的退避调度；只有一套退避（1s→10s） | 重试由工具调用或显式 `connect` 触发；C-6b |
| 2 | 工具结果以单一字符串交给模型；非文本内容以 JSON 保留；不解析 `structuredContent` | CScode 的工具结果通道是字符串（`str(result.data)`） |
| 3 | 名字冲突：先到者保留，后者跳过 | 参考实现把它作为 registry 的编辑错误上报，没有对应通道 |
| 4 | `GET /api/mcp` 的排序是普通字典序，不是 `localeCompare` | ASCII 名字下一致；大小写混排时可能不同 |
| 5 | `location.directory` 恒为服务进程的 cwd | CScode 没有多 location |
| 6 | 请求体不是 JSON 对象时返回 422（FastAPI）而不是 400 | C-0 已登记的偏差；`config` 缺失或非法已是 400 |
| 7 | 全局 `mcp.timeout` 只在启动时读取一次；每个 server 的 `timeout` 随配置变更生效 | 简化 |
| 8 | 服务器配置里的 `protocol`、`codemode`、`pool`、`identity`、`oauth` 等字段被接受但不生效 | 属于 C-6b 的范围 |

## 7. 待真实 LLM 的验收（已登记到 spec §4.3）

模型在真实对话中**选择并调用**一个 MCP 工具、看到结果后继续——本轮只能证明工具已在 agent 实际使用的注册表里、并且经注册表调用成功，不能证明模型会用。

## 8. 独立评审（2026-12-18，新会话复核）

逐行对照参照源：protocol 组 6 端点（路径/payload/204/`McpServerNotFoundError`）、`Mcp.Server`/`Resource`/`ResourceTemplate`/`ResourceCatalog` schema、`lifecycle.offline` 状态形状、`normalizedName`/`effectiveName` 工具命名、三段超时默认值（30s/30s/12h）、退避 1s→10s 封顶、设置界面桥接——除下述发现外全部一致；§6 登记的 8 项偏差与实现相符。

| # | 发现 | 处理 |
|---|---|---|
| 1 | **[Important]** `MCPServerEntry.to_server()` 把 `Mcp.Status` tagged union 摊平成顶层字符串 + `error` 字段；OpenCode 的线上形状是**嵌套对象**（`core/src/mcp/index.ts:159/1341/1573` `status: {status: "pending"}`，`lifecycle.ts:186-198`）——按 schema 解码的 OpenCode 客户端会拒绝摊平形状。属未登记偏差 | TDD：先把 manager/endpoints 两个测试文件约 30 处断言改为嵌套形状（RED，40 failed），再修 `to_server` 为 `{"name", "status": {"status", "error"?}, "title"?}`（GREEN，130 passed） |
| 2 | 观察（不修）：server 在 `tools/list` 成功与 `entry.client = client` 之间的极窄窗口内死亡时，状态短暂停在 `pending`（掉线回调因 `entry.client` 尚未赋值而早退，`client.is_connected` 检查不再覆盖）；`retry_at` 已为 0，下一次调用立即重连，自愈 | 记录于本节，不构成缺陷 |

评审验证：MCP 相关 8 文件 130 passed（嵌套形状修复后）；官方 SDK 交叉验证实跑 PASSED；`ruff check src/` 及全部触及文件干净；mypy 触及模块 0 issue。全量套件另跑（排除既有顺序失败的 `tests/test_worktree.py`）。

## 9. 评审后：一个依赖启动速度的测试（2026-12-19）

提交并推送之后的一次全量运行（机器负载高，全程 17 分钟）暴露了 `test_once_the_backoff_is_over_the_next_call_tries_again` 的随机失败：它与另外两个同类测试都在握手窗口（0.3–0.5 秒）内等 server 写出 pid 文件，而负载高时解释器启动更慢——握手先超时，客户端按设计清理了进程，pid 文件于是永远不会出现。**产品行为是对的，是测试的隐含假设不成立。**

处置：先用人为的 1.5 秒启动延迟做确定性复现（RED），再改测试（GREEN），最后去掉延迟。退避类测试不再等待 pid 文件（它们只需要第一次尝试失败）；传输层的「握手超时不留进程」改用显式的慢启动 server，并通过监视 `asyncio.create_subprocess_exec` 取 pid 来验证进程已消失；需要 server 确实起来的两个测试把等待放宽到 20 秒。实现代码没有改动。
