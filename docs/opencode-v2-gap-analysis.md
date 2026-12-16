# CScode ↔ OpenCode V2.5.1 差距分析（基线 v1.18.18 → v2.5.1）

**日期**: 2026-12-14
**分析对象**: `github/opencode-dev-12`（OpenCode **v2.5.1**，2026-12-09 发布）
**上一基线**: `github/opencode-dev-10`（OpenCode **v1.18.18**，`docs/opencode-1to1-gap-analysis.md` 所用）
**CScode 版本**: 0.4.0（commit `b2699bb`）
**方法**: codegraph + grep 逐项核查源码。按 AGENTS.md Ratchet，本文所有「已实现 / 半实现」结论均附 `文件:行号 + 行为` 证据；路线图见 `docs/cscode-catchup-iteration-plan.md`。

---

## 0. 一句话结论

这次不是增量迭代，是**大版本重构**：OpenCode 从 v1.18 到 v2.5.1 经历了 V1→V2 重写 + 30 个 release。CScode 在 v1.18 基线上已对齐的部分仍然有效，但 V2 新增了一整层能力（后台 subagent、持久 PTY、自动化、Code Mode、后台服务进程、配对/远程），CScode **44 个 API 分组中约 12 个对齐、5 个半实现、27 个缺失**；32 个内置工具中 **缺 20 个**。规模上 OpenCode 核心 ~355K LOC，CScode 32.5K LOC。

---

## 1. 规模对比（硬数据）

| 维度 | OpenCode v2.5.1 | CScode 0.4.0 | 倍数 |
|---|---|---|---|
| 核心代码（非测试） | core+server+ai+sdk+codemode+protocol+schema+plugin ≈ **355,303** 行 | `src/cscode` **32,506** 行 | ~11× |
| 核心包文件数 | core 720 / server 83 / ai-rs 284 / sdk 30 | `core/` 60 个 py 文件 | — |
| 客户端 | desktop（Rust/Rune）2,458 / cli-rs 1,360 / tui 343 / ui 299 | web 47 个 tsx+ts / tui 10 个 py | — |
| API 端点 | **214** 个 / 44 个 protocol 分组 / 45 个 server handler | **101** 个（`server/app.py` 2,684 行内联 + 4 个 route 文件） | 2.1× |
| 内置工具 | **32** 个（`core/src/tool/plugin/`） | **20** 个（`app/factory.py:115-143`，其中 12 个与 OpenCode 对应） | 1.6× |
| 数据库表 | 77 个 migration，≈35 张在线表 | **15** 张 | 2.3× |
| 插件钩子 | 200+ 事件 + session/tool/permission/config 等 hook 族 | **3 个**：`session.start` `session.end` `tool.call` | — |
| 测试 | core 428 个 test 文件 | 187 个 test 文件 / 2,705 个测试函数 | — |
| 技术栈 | Bun+Effect / Rust（CLI、AI SDK、Desktop Rune）/ OpenTUI | Python（FastAPI、Textual）/ React+Tauri | — |

---

## 2. OpenCode V2 的架构级变化（与 v1.18 的结构差异）

对照 `opencode-dev-10/packages`（v1.18.18）与 `opencode-dev-12/packages`（v2.5.1）的包清单：

| 变化 | v1.18.18 | v2.5.1 | 含义 |
|---|---|---|---|
| 新增包 | — | `ai` `ai-rs` `cli-rs` `data` `latex` `locale` `merman` `nav-menus` `plugin-browser` `plugins` `process-daemon` `simulation` `theme` `util` | 独立 AI SDK（TS+Rust 双实现）、Rust CLI、**PTY 守护进程**（`process-daemon`，portable-pty + libghostty-vt）、主题系统、浏览器插件、LaTeX/Mermaid 渲染插件；`nav-menus` `data` `identity` `simulation` `http-recorder` 为官网/测试工具 |
| 移除/合并包 | `app` `console` `containers` `docs` `effect-sqlite-node` `enterprise` `function` `llm` `opencode` `sdk-next` `session-ui` `slack` `stats` `storybook` `web` | — | `llm`→`ai`，`opencode`→`core`，`web`/`app`→Rune `desktop` |
| Session 模型 | — | **持久 inbox**：`session.inbox.enqueued` → `session_inbox` 表 → `SessionExecution.wake`；steer/queue 双投递模式；write-ahead execution claim 做重启恢复 | 提示准入与模型执行分离 |
| 作用域 | — | **Location 作用域**：SessionRunner / 工具注册表 / 权限 / 文件系统全部按 Location 隔离 | 支撑多目录、多机器 |
| 工具架构 | — | `Tool.Service.transform` 注册、命名空间、**Code Mode 默认开启**、model tool policy | 工具默认进代码模式而非原生工具列表 |
| 桌面端 | Tauri+React | **Rust/Rune 原生工作区**（WebGPU、自带浏览器） | 完全重写 |
| API 治理 | — | `/api/experimental/<group>` 规范、Feature Flag（`Flag.enabled`，dev 默认开/release 默认关）、SDK 代码生成 | 新端点默认 experimental |
| 客户端连接 | 每进程一个服务 | **托管后台服务**（`cli/src/server-process.ts` + `services/service-*.ts` + `remote-tunnel.ts`）：`opencode service status/get password`，TUI/Desktop/CLI 多客户端附着同一服务，客户端版本不匹配时可替换服务 | 架构核心变化 |

依据：`opencode-dev-12/AGENTS.md`（Session Core / Plugin Loading / Experimental API / Feature Flags 章节）、`packages/core/src/tool/AGENTS.md`。

---

## 3. 现状核查：CScode 已对齐的能力（证据）

> 这一节只列**经源码核实**已实现的能力，不混入待办。

| 能力 | CScode 证据 | 与 V2.5.1 的差距 |
|---|---|---|
| 事件溯源 Session | `core/session.py:312` `SessionV2`，25 个公开方法（create/load/prompt/revert/edit_message/delete_message/set_instruction/retry/…）；`server/app.py:344-363` lifespan 组装 EventStore + SessionCoordinator + Projector + Compactor + TaskTracker + QuestionRegistry | 模型对齐，缺 fork/stats/archive |
| 工具注册表 | `core/tool_registry.py:51-173` `ToolRegistryV2`：APPLICATION/LOCATION 双作用域、`materialize(permissions)` 物化 + Pydantic 校验 | 对齐 V1 的 v2 设计；无 transform 注册/命名空间 |
| 权限系统 | `core/permission_v2.py:43` `ALWAYS`；`server/routes/sessions.py:531-542` `always_allow` 落库 `saved_rules`；deny-by-default | 对齐基础；缺 per-project 自动批准、managed policy |
| Inbox/steer 队列 | `core/session_v2.py`：`admit` / `promote_steers` / `promote_next_queued` / `peek_steers` / `peek_queue` / `has_pending`；HTTP `GET/POST/DELETE /sessions/{id}/inbox` | 半实现（见 §4.5） |
| Revert（核心层） | `core/session.py:530` `SessionV2.revert` | **无 HTTP 端点**（见 §4.5） |
| Compaction | `server/app.py:351` `Compactor`；`POST /sessions/{id}/compact`；`_auto_compact` fire-and-forget | 有；缺 buffer %、媒体裁剪 |
| 后台任务框架 | `core/background_job.py`（通用 async job runner）；`GET /jobs` `GET /jobs/{id}` `POST /jobs/{id}/cancel` | 对齐 `job.*` 2 端点；缺 Job 恢复语义 |
| 插件宿主 | `core/plugin/`（discovery/hooks/host/registry/api）+ `plugins/`（bridge/hooks/lifecycle/loader/manifest/sdk）；钩子 3 个 | 半实现（见 §4.4） |
| MCP | `mcp/`（client/server/auth） | **无 HTTP 管理端点** |
| Skill | `skills/loader.py` + `tools2/skill.py` SkillTool | **无 HTTP 端点** |
| LSP | `lsp/`（client/manager）+ LSPTool + `GET /lsp/diagnostics` | 对齐 |
| 工作区/Worktree | `core/workspace.py` `core/worktree.py`；`/workspaces` CRUD + `/worktrees` GET/POST/DELETE | 对齐 `project.*`；缺 `worktree.refresh` |
| 凭据 | `core/credential.py` + `core/keychain.py`；`/credentials` CRUD + rotate | 对齐 `credential.*`（缺 `activate`） |
| 分享 | `sharing/`（links/manager/serializer）；`/share` CRUD；`shares` 表 | 对齐 |
| 配置 | `/config` GET/POST/PUT + `/config/reference`（`CONFIG_KEY_META`） | 对齐 `config.*`（缺 `config.shells`） |
| 事件流 | `GET /events` + `websocket("/ws")` | 对齐 `event.subscribe` |
| Provider 目录 | `/catalog/providers` `/catalog/models` `/catalog/agents` `/providers/status` | 对齐 `provider.*` `model.*` `agent.*` |
| Provider 实现 | `providers/` 15 个模块（openai/anthropic/gemini/azure/bedrock/vertex/copilot/ollama/openrouter/grok/mistral/nvidia/perplexity/xai/cohere） | 缺 Claude Agent、Copilot Auto tiers、models.dev 目录 |
| PTY | `POST /pty` + PTYTool | 对齐 `pty.create`，其余 6 个缺失 |
| ACP | `acp/server.py:49-86` 含 `fork_session` | fork 仅 ACP 层可达 |
| 企业 | `enterprise/`（audit/policies/remote_config）；`audit_logs` `error_logs` 表 | 对齐基础 |
| OAuth | `auth/`（github/openai_oauth/tokens） | 部分 provider |
| SSE 并发限流 | `server/app.py:493` `_sse_semaphore = Semaphore(5)` | CScode 自有 |
| i18n | `core/i18n.py` en/zh 字典 | 仅 `core/__init__.py`、`server/app.py` 两处使用 |
| 代码沙箱（未接线） | `sandbox/`（interpreter/runner/landlock/limits/diagnostics） | **包外 0 处 import** |

**CScode 多出（OpenCode 无对应）**：事件同步 `core/sync.py`（`/sync/events` `/sync/push`）、`TaskTracker` 验证报告（`/sessions/{id}/verification-report`）、`PlanTool`、`BrowserTool`、`LSPTool`、`TruncateTool`/`OutputStoreTool`、`context_epochs` 表。

---

## 4. 真实差距

### 4.1 端点分组对照（OpenCode 44 组）

| OpenCode 分组（端点数） | CScode 对应 | 状态 |
|---|---|---|
| session（45） | `/sessions/*` ≈35 + `/chat` `/chat/stream` | **半实现**：缺 fork / command / skill / synthetic / shell / wait / revert.* / contextUsage / contextRaw / diff / inbox.update / generate / log / interrupt / background / form.* / environment / view / stats / active / archive |
| integration（12） | `POST /integration/token` | 缺失 11 |
| persistent-pty（11） | 无 | 缺失 |
| mcp（10） | 无端点（模块存在） | 缺失 |
| push（9） | 无 | 缺失 |
| permission（8） | `/permission-rules` CRUD + `/permission/request` | 基本对齐 |
| machine（8） | 无 | 缺失 |
| generate（8） | 无 | 缺失 |
| automation（8） | 无 | 缺失 |
| pty（7） | `POST /pty` | 半实现 |
| artifact（7） | 无（`app.py:98` `_collect_new_artifacts` 仅扫 /tmp 文件） | 缺失 |
| vcs（6） | 无端点（`git/` 有 diff/review/snapshot） | 缺失 |
| fs（6） | `/files/list` `/files/search` `/files/read` `/files/attach` | 半实现：缺 write / watch / unwatch |
| blob（6） | 无 | 缺失 |
| space（5） | 无 | 缺失 |
| shell（5） | 无端点（BashTool 内联执行） | 缺失 |
| credential（5） | `/credentials` CRUD + rotate | 基本对齐（缺 activate） |
| worktree（4） | `/worktrees` GET/POST/DELETE | 基本对齐（缺 refresh） |
| plugin（4） | 无端点（PluginHost 存在） | 缺失 |
| server（3） | `/health` `/version` | 半实现：缺 pair / connect |
| env-secret（3） | 无 | 缺失 |
| debug（3） | 无 | 缺失 |
| config（3） | `/config` + `/config/reference` | 基本对齐 |
| websearch（2） | 无端点（WebSearchTool 存在） | 缺失 |
| voice（2） | 无 | 缺失 |
| skill（2） | 无端点（SkillTool 存在） | 缺失 |
| provider（2） | `/catalog/providers` `/providers/status` | 对齐 |
| project（2） | `/workspaces` | 对齐 |
| model（2） | `/catalog/models` | 对齐 |
| location（2） | 无 | 缺失 |
| job（2） | `/jobs` `/jobs/{id}/cancel` | 对齐 |
| agent（2） | `/catalog/agents` + `POST /sessions/{id}/agent` | 对齐 |
| usage / rpc / reference / migration / media / form / flag / command（各 1） | 无（`storage/data_migration.py` 存在但无端点） | 缺失 |
| message（1） | `/sessions/{id}/messages` | 对齐 |
| event（1） | `/events` + `/ws` | 对齐 |

**汇总**：对齐/基本对齐 **12** 组 · 半实现 **5** 组 · 缺失 **27** 组。

路径风格：OpenCode 为 `/api/session/:sessionID`（单数，experimental 在 `/api/experimental/…`），CScode 为 `/api/sessions/{session_id}`。同为 `/api` 前缀，**可做兼容别名层而不破坏现有端点**。

### 4.2 工具对照（OpenCode 32 个内置）

| OpenCode 工具 | CScode | 状态 |
|---|---|---|
| read / write / edit / patch | ReadTool / WriteTool / EditTool / ApplyPatchTool | ✅ |
| glob / grep | GlobTool / GrepTool | ✅ |
| shell | BashTool（`tools2/bash.py:41-48` 超时→报错并终止） | ✅ 语义不同：V2.3.1 超时转后台继续跑 |
| webfetch / websearch / question / skill | WebFetchTool / WebSearchTool / QuestionTool / SkillTool | ✅ |
| todo | TodoWriteTool + TaskTool | ✅（CScode 默认开，V2 为 opt-in flag） |
| **subagent** | `core/agent/subagent.py:11` `SubAgentAgent` 类存在；`core/sub_agent.py:11` `SubAgentOrchestrator` 仅处理 `@tool:` 提及 | **缺失**：注册表无 subagent 工具，LLM 无法派生子会话 |
| **codemode（execute + tool search）** | `sandbox/runner.py:34` `SandboxRunner.run(script)` 是进程级脚本沙箱（G-4 交付，landlock/seatbelt），包外 0 处 import；**与 codemode 不等价**——OpenCode 是带工具树的 JS 子集解释器（`packages/codemode` 17 文件） | **缺失**：V2 默认工具模式；sandbox 可复用为隔离层 |
| **wait** | 无 | 缺失：等待后台 job |
| **cancel** | 无 | 缺失 |
| **cd** | 无 | 缺失：切换 session 工作目录 |
| **session-interrupt / session-search / cross-session** | 无 | 缺失 |
| **file-diff** | 无 | 缺失 |
| **env-secret** | 无 | 缺失：向用户请求掩码 secret |
| **machine** | 无 | 缺失：远程机器文件（`gpu:~/x`） |
| **automation / artifact** | 无 | 缺失 |
| **image-generate / video-generate / classify** | 无 | 缺失 |
| **mcp-resource / mcp-events / codemode-worker / codemode-agents / opencode** | 无 | 缺失 |
| lsp / browser / plan / pty / truncate / output_store / ls | LSPTool / BrowserTool / PlanTool / PTYTool / TruncateTool / OutputStoreTool / LsTool | CScode 多出 |

### 4.3 数据层对照

| OpenCode 在线表 | CScode 对应表 | 状态 |
|---|---|---|
| session_v2 / session_message / session_part | sessions / messages | 对齐（CScode 消息非 part 级） |
| session_inbox | 无独立表，但 `InputInbox`（`core/session_input.py:45`）是**事件溯源**的：`input.queued/processed/cancelled/cleared` 与会话同聚合落 EventStore | 半实现：已持久化；缺幂等 item ID、`inbox.update`、steer/queue 优先级规则（C-1 核查修正，原判断「内存队列、重启丢队列」有误） |
| instruction_blob / instruction_entry / instruction_state | 无（instruction 存事件） | 缺失 keyed instruction entries |
| event / event_sequence | events / event_sequences | 对齐 |
| permission | saved_rules | 对齐 |
| credential | credentials | 对齐 |
| project / worktree | workspaces | 对齐 |
| session_share | shares | 对齐 |
| job | 无表（`background_job.py` 内存） | 缺失：无恢复 |
| todo | 无表（TaskTool `_TASK_STORE` 内存 dict，`tools2/task.py:43`） | 缺失：重启丢 |
| automation / schedule | 无 | 缺失 |
| artifact / blob / blob_ref / blob_v2 / blob_ref_v2 | 无 | 缺失 |
| machine / space / env_secret / kv / account / account_state / control_account / codemode_repl_* | 无 | 缺失 |

### 4.4 插件钩子对照

| OpenCode | CScode |
|---|---|
| `session.http.request` hook 可直接返回 `event.response`（v2.4.4，自定义网关/mock/拦截） | 无 |
| `permission.asked` / `permission.replied` | 无 |
| 工具 `Tool.Service.transform` 注册、命名空间、注册优先级与 dispose | 无（`register()` 仅按 name 去重，`tool_registry.py:66-81`） |
| `event.subscribe` 按类型过滤（v2.2.0） | 无 |
| keyed session instructions：`ctx.session.instructions.entry.put/list/remove`（不破坏 prompt cache） | 无 |
| GUI 插件：主题、代码块渲染、设置/菜单组件（v2.2.6） | 无 |
| `plugin.use` policy（校验 npm 实际安装源，v2.5.0） | 无 |
| 插件异步加载：服务端从不等待 `Plugin.awaitActivation`，客户端监听 `*.updated` | `app/factory.py:174-186` `build_full_tool_registry` 同步 `await host.discover/activate` |
| 钩子数 | **3**（`session.start` `session.end` `tool.call`） |

### 4.5 半实现项（文件:行号 + 行为）

| # | 项 | 证据 | 当前行为 | V2.5.1 行为 |
|---|---|---|---|---|
| 1 | Session revert | `core/session.py:530` | 核心层有 `revert()`，HTTP 层无端点，UI 无法触达 | `session.revert.stage/commit/clear` + revert 处截断排队 steer（v2.5.1） |
| 2 | Session fork | `acp/server.py:49-86` | 仅 ACP `fork_session` | `session.fork` HTTP + 从边界处 instruction state 起步（保留 prompt cache） |
| 3 | Inbox 语义 | `core/session_input.py:45` `InputInbox`（事件溯源，已持久化）；`core/session_v2.py` 内存 steer/queue 结构 | 持久队列已有；无 `inbox.update`；无幂等 item ID；steer 优先级规则未对齐 | `session_inbox` 表、幂等准入、cancel/update、steer 优先级规则 |
| 4 | Bash 超时 | `tools2/bash.py:16` 默认 30s；`:41-48` | `asyncio.wait_for` 超时 → 返回 `Command timed out` 错误，进程被终止 | v2.3.1：超时转后台继续跑并回报；`timeout: 0` = 默认 120s |
| 5 | 后台 Shell 可观测 | BashTool 内联；`core/background_job.py` 通用 runner | 有 `/jobs` 但 shell 不是 job，无法查实时输出/停止 | `shell.*` 5 端点 + `session.shell.started/ended/exited` 事件 |
| 6 | 持久 PTY | `POST /pty` + PTYManager | 单次创建，重启即丢 | `persistentPty.*` 11 端点：属 session、跨重启保留 scrollback、handoff/connectToken |
| 7 | MCP 管理 | `mcp/`（client/server/auth） | 模块可用，无 add/remove/connect/status/resource catalog 端点；断线即丢工具 | v2.4.5 断线保留工具并在下次调用重连；v2.5.0 跨目录连接池 |
| 8 | Skill/Command 端点 | `skills/loader.py`、`tools2/skill.py` | 有工具无端点；无 custom command（`config.commands`） | `skill.list/file`、`session.command`、`session.skill`、`command.list` |
| 9 | Code Mode | `sandbox/runner.py:34` `SandboxRunner.run` | 进程级脚本沙箱，有 `tests/test_sandbox.py`，但包外 0 处 import；无工具桥接解释器 | 默认开启；`execute` + tool search；model tool policy 决定直出工具。**注意：sandbox ≠ codemode，需新建解释器层** |
| 10 | Subagent | `core/agent/subagent.py:11` | 类存在、有 SUBAGENT 模式，但注册表无工具 | v2.3.0 默认后台；idle 时 `<background-result>`；可 follow-up |
| 11 | 插件钩子 | `core/plugin/hooks.py` | 3 个钩子 | session/tool/permission/config/http hook 族 + transform 注册 |
| 12 | i18n | `core/i18n.py` | en/zh 硬编码字典，仅 2 处使用 | `locale` 包，全端 + `GET/POST /locale` |
| 13 | Provider 目录 | `providers/` 15 模块 + `/catalog/*` | 静态目录 | models.dev 目录；Claude Agent（v2.2.3）；Copilot Auto tiers（v2.5.0）；Vertex ADC；config-only provider 显示模型（v2.4.1） |
| 14 | 权限自动化 | `server/routes/sessions.py:531-542` | `always_allow` 落全局 allow-all | per-project auto-accept（v2.0.28）；managed policy 可禁远程访问（v2.4.6） |
| 15 | Compaction | `server/app.py:351` Compactor + `_auto_compact` | 有自动压缩 | 后台压缩默认（v2.3.1）；`compaction.buffer` 百分比（v2.2.5）；媒体裁剪恢复（v2.4.6） |
| 16 | Worktree | `/worktrees` GET/POST/DELETE | 3 端点 | 缺 `worktree.refresh`；CLI `run -w`（v2.2.6）；UI worktree picker + base branch |

### 4.6 完全缺失项（无任何代码）

- **automations**：timer / cron / MCP 事件驱动的定时任务（v2.4.0），8 端点 + `automation` `schedule` 表 + `/automation`
- **托管后台服务**：`cli/src/server-process.ts` + `services/service-registration.ts` `server-connection.ts` `remote-tunnel.ts` 等价物（注意 `process-daemon` 是 PTY 守护进程，归持久 PTY）、`cs service status` / 多客户端附着同一服务
- **CLI 命令集**：OpenCode 20 个顶层命令（`run` `serve` `service` `pair` `auth` `mcp` `models` `default` `machine` `stats` `upgrade` `uninstall` `reload` `debug` `api` `acp` `session` `plugin` `mini`），CScode 13 个（`cli.py`：version/chat/agent/review/tui/config/server/web/desktop/migration/plugin），缺 run/service/pair/auth/mcp/models/default/machine/stats/upgrade/uninstall/reload/debug/api/acp/session/mini
- **内置浏览器**：`plugin-browser`（20 文件），桌面端内持久 profile、可导入 Chrome/Edge/Firefox/Safari 登录态与扩展、agent 可驱动同一浏览器（v2.4.0）
- **LaTeX / Mermaid 渲染**：`latex` `merman` 包作为 server/TUI 的 markdown 插件（被 `server` `tui` 依赖）
- **配对与远程**：`server.pair/connect`、pairing 链接、远程隧道、loopback vs 远程策略
- **machine / location**：远程机器（`machine.link` `file.ticket`）、Location 作用域与 idle unload
- **push 通知**：9 端点（设备注册、session 绑定、settings）
- **generate API**：text / image / speech / transcription / video / decisions
- **artifact 系统**：publish / update / view / providers（v2.2.4）
- **blob / media**：内容寻址存储、`media.get`、session media blobs
- **forms**：`session.form.*` + MCP elicitation 表单（v2.1.4）
- **env-secret**：3 端点 + `env_secret` 表
- **feature flags**：`Flag.enabled` / `OPENCODE_FLAGS` / `experimental.<key>`
- **experimental API 规范**：`/api/experimental/…` 命名与晋级流程
- **space**：write / sync / subscribe / reset
- **vcs 端点**：init / get / base / status / branch.list / diff
- **usage limits**：`usage.limits`、free-limit 恢复 UI
- **voice**：`voice.models` `voice.session`
- **debug / reference / rpc / migration 端点**

### 4.7 客户端对比

| 面 | OpenCode V2.5.1 | CScode 0.4.0 |
|---|---|---|
| 桌面架构 | Rust/Rune 原生 + WebGPU + **内置浏览器**（v2.4.0，`plugin-browser`，可导入 Chrome/Edge/Firefox/Safari 登录态与扩展） | Tauri + React（`web/src` 47 文件；chat 5 / sidebar 3 / markdown 2 / ui 12 组件） |
| Markdown 渲染 | LaTeX（`latex` 包：inline/layout/parser/render）+ Mermaid（`merman` 包：flowchart/gantt/gitgraph/sequence，66 文件） | 基础 markdown + 代码高亮（`components/markdown/` 2 文件），无公式/图表 |
| 会话 UI | session tabs + 未读点（v2.2.7）、Jump to message（v2.3.0）、按 turn 显示变更文件 + diff（v2.0.30）、Question UI 点击/数字键应答（v2.4.5）、Esc 收回最后一条消息（v2.4.2） | 单会话视图；消息流 + SSE；无 tabs/未读/jump |
| 新建会话 | worktree picker + base branch（v2.2.2/2.2.4/2.2.5） | 无 |
| 附件 | `@filename` pill、缩略图、`Alt+Click` 提及（v2.4.6）、音频/视频读取（v2.4.6） | `/files/attach` + 拖放上传 |
| 自动化面板 | Automations 侧栏 + Run now（v2.4.3/2.4.5） | 无 |
| 主题 | 35+ 主题 + WCAG 2.2 校准（v2.4.3）、GUI 插件主题 | 6 套 CSS 变量主题 |
| 设置 | Pop-out 独立窗口、Extensions 更新、Providers 账号管理、Pairing（v2.4.4/2.0.29） | 设置面板（Provider/API 配置 14 个输入） |
| 搜索 | Home 跨服务端搜索 session 标题（v2.5.0）、Command Palette 跳转 session ID、`opencode://session/<id>` 深链（v2.4.4） | 无 |
| TUI | OpenTUI/Solid；verbosity 折叠（v2.3.0）、todo 列表（v2.1.0）、`/goal` `/copy` `/diff` `/highlights`、新外观（v2.4.0） | Textual，10 文件 |
| 终端 | 持久终端属 session、跨重启保留（v2.2.4）、Windows 持久 PTY（v2.1.0） | `PtyTerminal.tsx` + `POST /pty` |
| 通知 | Windows 任务栏进度/闪烁（v2.4.0）、push 通知 | 无 |

---

## 5. 差距汇总

| 级别 | 数量 | 项 |
|---|---|---|
| **对齐** | 12 组 | job / message / event / provider / model / agent / project / config / credential / worktree / permission / 分享 |
| **半实现**（核心层有、协议层缺） | 16 项 | revert · fork · inbox 持久化 · bash 超时 · 后台 shell · 持久 PTY · MCP 管理 · skill/command 端点 · Code Mode · subagent · 插件钩子 · i18n · provider 目录 · 权限策略 · compaction · worktree |
| **缺失**（核心能力） | 20 项 | automations · 托管后台服务 · CLI 命令集（缺 13 个）· 配对/远程 · machine/location · push · generate · artifact · blob/media · forms · env-secret · feature flags · experimental API 规范 · space · vcs 端点 · usage limits · voice · 内置浏览器 · LaTeX/Mermaid · debug/reference/rpc/migration 端点 |
| **缺失**（工具） | 20 个 | subagent · codemode（execute/worker/agents）· wait · cancel · cd · session-interrupt · session-search · cross-session · file-diff · env-secret · machine · automation · artifact · image/video-generate · classify · mcp-resource · mcp-events · opencode 自控 |
| **缺失**（客户端） | — | 见 §4.7 |
| **CScode 多出** | 7 项 | 事件同步 · 验证报告 · PlanTool · BrowserTool · LSPTool · 输出存储 · context epochs |

**对追赶策略的直接含义**：半实现的 16 项是性价比最高的——核心层已有，缺的是协议/接线/语义补全；缺失的 9 项核心能力需要新表、新端点、新进程模型；客户端对齐依赖前面的协议先到位。详见 `docs/cscode-catchup-iteration-plan.md`。
