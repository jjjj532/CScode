# CScode 追赶迭代计划 v3（目标基线 OpenCode v2.5.1）

**日期**: 2026-12-14
**依据**: `docs/opencode-v2-gap-analysis.md`（全部差距均有源码证据）
**上一版**: `docs/cscode-iteration-plan.md` v2（基线 v1.18.18，G-1~G-12 已全部交付）
**门禁状态**: 5 项决策全部确认，用户已于 2026-12-14 回复 `Task Approved` → **进入 BUILD（C-0 起）**

**决策记录（用户确认）**：① 继续原技术栈（Python + Tauri + React + Textual）② C-17 托管后台服务纳入 ④ 别名层不破坏现有 UI ⑤ OpenCode 自有云跳过。**本轮目标：用现有技术栈 1:1 复刻 OpenCode v2.5.1 的功能与行为。**

---

## 1. 目标与原则

**目标**：用 CScode 现有技术栈 **1:1 复刻** OpenCode v2.5.1 的功能与行为——端点路径、事件名、工具语义、配置键、CLI 命令集、Desktop/TUI 特性全部对齐；实现语言与运行时不变。

**原则**：
1. **1:1 复刻行为，不迁移语言**：功能、协议、UI 特性、CLI 命令全部对齐 OpenCode；内部保持 Python/FastAPI/SQLite/Tauri/React/Textual，OpenCode 的 Bun/Effect/Rust/Rune 只作为行为规格参考。
2. **半实现优先**：差距分析 §4.5 的 16 项核心层已有，先补协议与语义，性价比最高。
3. **TDD + 真实验证**：每个迭代先写失败测试；验收必须包含真实 LLM 调用和真实 UI 操作（延续 G-1~G-12 与 D-01~D-05 的做法），不接受只看代码下结论。
4. **新增即 experimental**：新端点先落 `/api/experimental/<group>/...`，验证一个迭代后再晋级（对齐 OpenCode 的 Experimental API 规范）。
5. **不破坏现有 UI**：现有 101 个端点保留，新增 OpenCode 风格别名。

---

## 2. 明确不做 / 延后

| 项 | 决定 | 理由 |
|---|---|---|
| Rust 迁移（`cli-rs` `ai-rs`） | **不做** | 技术栈决策；Python 实现等价行为即可 |
| Rune 桌面重写 | **不做**（技术栈决策） | 保留 Tauri+React，但**内置浏览器功能纳入** C-19（用 Tauri webview 标签页 + 现有 BrowserTool 驱动实现同等行为） |
| LaTeX / Mermaid 渲染、主题系统 | **纳入** | 1:1 要求；分别归 C-19（Desktop 渲染）与 C-20（TUI 主题 token） |
| `simulation` `http-recorder` `nav-menus` `data` `identity` `storybook` | **不做** | 录制回放/测试工具与官网站点，非产品功能 |
| OpenCode 自有云（Go / Zen / Console 企业额度） | **跳过** | 无对应后端，无法 1:1 |
| 集群化 Session 执行（OpenCode 自己也未实现） | **跳过** | `AGENTS.md` 明示 "until clustering is implemented" |
| 集群化部署、Windows ARM64 原生包 | **延后** | 平台工程项，不影响功能对齐 |

---

## 3. 路线图总览（4 批 22 个迭代）

| 批次 | 迭代 | 名称 | 优先级 | 复杂度 | 新增端点 / 表 / 工具 |
|---|---|---|---|---|---|
| **A 会话核心** | C-0 | 协议兼容层（路径别名 + 事件名对齐 + experimental 路由） | P0 | M | 0（别名） |
| | C-1 | Session 生命周期：fork / revert / stats / archive | P0 | M | 9 端点 |
| | C-2 | Inbox 持久化与投递语义 | P0 | L | 1 表 + 3 端点 |
| | C-3 | 后台 Subagent + Job 恢复 | P0 | L | 1 表 + 3 工具（subagent / wait / cancel） |
| | C-4 | Shell 转后台 + 持久 PTY | P0 | L | 16 端点 + 5 事件 |
| | C-5 | 上下文韧性：后台压缩 / buffer / 媒体裁剪 | P0 | M | 3 端点 |
| **B 工具生态** | C-6 | MCP 管理端点与断线韧性 | P0 | M | 10 端点 |
| | C-7 | Code Mode（接入现有 sandbox） | P1 | L | 2 工具 + flag |
| | C-8 | Skills / Commands / Instruction entries | P1 | M | 2 表 + 7 端点 |
| | C-9 | Automations（timer / cron / MCP 事件） | P1 | M | 2 表 + 8 端点 + 1 工具 |
| | C-10 | 工具补齐（session-*/cross-session/file-diff/cd/env-secret/classify/mcp-*） | P1 | M | 7 工具 |
| **C 平台** | C-11 | Feature Flags + Experimental API 规范落地 | P1 | S | 1 端点 |
| | C-12 | Plugin v2：hook 族 + transform 注册 + 异步加载 | P1 | L | 4 端点 |
| | C-13 | 权限与策略：per-project auto-accept / managed policy | P1 | M | 2 端点 |
| | C-14 | Artifacts / Blob / Media / Forms | P1 | L | 6 表 + 14 端点 |
| | C-15 | Generate API（text/image/speech/transcription/video/decisions） | P2 | M | 8 端点 + 2 工具 |
| | C-16 | VCS / Worktree / Provider 对齐 | P1 | L | 7 端点 |
| **D 服务端与客户端** | C-17 | 托管后台服务 + 配对与远程访问 | P2 | XL | 3 端点 + 进程模型 |
| | C-18 | Machine / Location / Push / Space / Env-secret / Usage | P2 | L | 27 端点 + 4 表 |
| | C-19 | Desktop 客户端对齐 | P2 | XL | 0（UI） |
| | C-20 | TUI 对齐 + 主题 token + i18n 全覆盖 + Voice | P2 | L | 3 端点 |
| | C-21 | CLI 命令集对齐 | P2 | M | 13 个命令 |

**依赖链**：
```
C-0 ─┬─ C-1 ─┬─ C-2 ── C-3 ─┬─ C-4
     │       │              ├─ C-10 (wait/cancel)
     │       └─ C-5         └─ C-9 (automation 唤醒走 Job)
     ├─ C-6 ─────────────────── C-9 (MCP 事件触发)
     ├─ C-11 ── C-7 / C-9 / C-15 (experimental 特性需 flag)
     ├─ C-12 ── C-14 (artifact provider 走 plugin)
     └─ C-17 ── C-18 / C-19 / C-21 (多客户端附着托管服务)
```

**建议执行顺序**：C-0 → C-1 → C-2 → C-3 → C-4 → C-5 → C-6 → C-11 → C-7 → C-8 → C-9 → C-10 → C-12 → C-13 → C-14 → C-16 → C-15 → C-17 → C-18 → C-21 → C-19 → C-20。每完成一批（A/B/C/D）开新会话并归档到 `.opencode/loop-state/`。

---

## 4. 迭代详情

### Batch A — 会话核心（P0）

#### C-0 协议兼容层 ｜ ✅ 已完成并推送（5d52e07 + facd0ec）

> 实施记录与验收证据见 `docs/plans/c-0-protocol-compat-design.md` §5。核查修正：`/api/session/*` 单数别名**已存在**（`app.py:2624` `_register_session_aliases`），本迭代只补 OpenCode 参数名（`{sessionID}`）；错误体真实格式是 `{"_tag", "message"}`（Effect HttpApi），不是原计划的 `{error: {code,…}}`；FastAPI 0.138 的 `include_router` 是 live 的，别名须注册到 `api_router`。
> 顺带发现（归 C-1）：`POST /sessions/{id}/model` 只写元数据，`chat_stream` 不读会话模型——**会话级切换模型对推理不生效**。
> 阻塞：千帆 Token Plan 订阅过期，真实 LLM 成功路径未验证。
- **对齐目标**：OpenCode 路径 `/api/session/:sessionID`（单数 + `:param`），experimental 子前缀 `/api/experimental/<group>/...`，错误 envelope。
- **CScode 起点**：`server/app.py` 101 个端点全部 `/api/sessions/{session_id}` 风格；`server/routes/` 仅 4 个文件。
- **任务**：
  1. 新增 `server/routes/compat.py`：挂载一个别名 router，把 OpenCode 单数路径映射到现有 handler（`/api/session` ↔ `/api/sessions`，`/api/config`、`/api/permission`、`/api/skill`、`/api/mcp` 预留）。
  2. 新增 `server/routes/experimental.py`：`APIRouter(prefix="/api/experimental")`，后续所有新端点先落这里。
  3. 事件名对齐：现有 SSE 事件（`step.started` `tool.call` `text.delta` …）统一加 `session.` 前缀并在别名层同时发旧名（一个迭代后删旧名）。
  4. 统一错误响应 `{error: {code, message, data}}`。
- **验收**：`GET /api/session` 与 `GET /api/sessions` 返回同构 JSON；`/api/experimental/ping` 200；现有 2,705 个测试全绿；Playwright 回归 `ui_full_test.py` 不退化。
- **依赖**：无。**复杂度**：M。

#### C-1 Session 生命周期
- **对齐目标**：`session.fork`、`session.revert.stage/commit/clear`、`session.stats`、`session.active`、`session.archived/unarchived`、`session.view`、`session.remove`（`protocol/src/groups/session.ts`）。
- **CScode 起点**：`core/session.py:530` 已有 `SessionV2.revert`；fork 仅 `acp/server.py:86`；HTTP 无 revert/fork/stats。
- **任务**：
  1. `POST /session/:id/fork`：从指定 message 复制事件到新 session，子 session 记 `parent_id`。
  2. revert 三步：`stage`（预览将回退到的 message）→ `commit`（调用现有 `revert()` + **在回退点截断排队/steer 的 inbox**，对齐 v2.5.1 修复）→ `clear`。
  3. `GET /session/stats`：消息数 / token / 工具调用数 / 时长（从 events 表聚合）。
  4. `archived` 元数据 + `session.active`（正在执行的 session 列表，读 `SessionCoordinator`）。
  5. `session.view`：客户端侧「已读」游标（为 C-19 未读点铺路）。
- **验收**：fork 后子 session 历史与父一致且可独立对话（真实 LLM）；revert commit 后 `GET /inbox` 为空、后续 prompt 不含被回退消息；stats 与 sqlite 直查一致。
- **依赖**：C-0。**复杂度**：M。

#### C-2 Inbox 与投递语义 ｜ C-2a 已提交并推送（83ec749）；C-2b 需单独 Task Approved 与真实 LLM

> 设计文档：`docs/plans/c-2-inbox-design.md`。核查结论：CScode 的 `InputInbox` 已是事件溯源的持久队列，但**没有任何生产代码消费它**（`dequeue` 仅测试调用）；真正的执行路径 `chat_stream` 从不读 inbox。所以 C-2 的实质是建「准入与执行分离」的投递路径，范围远超 L，**拆为 C-2a**（inbox 模型 + OpenCode 端点 + outcome 修复，不动执行路径）**与 C-2b**（`SessionExecution` drain 循环 + 事件总线 + `/api/event` + claim 恢复）。验收标准见设计文档 §4。
- **对齐目标**：`session_inbox` 表；`session.inbox.enqueued/delivered/cancelled/delivery.changed` 事件；`inbox.list/cancel/update`；幂等 item ID；steer/queue 优先级规则（`AGENTS.md` Session Core 第 2–5、8 条）。
- **CScode 起点**（C-1 核查修正）：`core/session_input.py:45` `InputInbox` 已是事件溯源的持久队列（`input.queued/processed/cancelled/cleared`），**不要重做持久化**；内存的是 `core/session_v2.py` 的 steer/queue 结构。真实缺口：无 `inbox.update`、无幂等 item ID、steer/queue 投递规则未对齐。
- **任务**：
  1. 新表 `session_inbox(id, session_id, item_id, type, payload, delivery, status, created_at)`，`UNIQUE(session_id, item_id, type)` 实现幂等准入。
  2. `admit()` 改为写表 + 发事件；`SessionCoordinator` drain 时消费。
  3. 实现 delivery 词汇：steer 在安全步边界插入，steered compaction 优先；queue 在 idle 边界投递；新用户输入重置 agent step 配额。
  4. `PATCH /session/:id/inbox/:itemID`（改 delivery）与 `DELETE`（取消，未投递才可取消）。
  5. write-ahead execution claim：`sessions.claimed_at`，启动时恢复被 claim 的 session。
  6. **OpenCode 原生 `GET /api/event`（评审硬约束，不得沿用 C-0 的双写形状）**：帧为 `data: ${JSON.stringify(event)}\n\n`（`server/src/event-feed.ts:43` `frame()`），事件名在 JSON 的 **`type`** 字段且值为 `session.*`，**JSON 内没有 `event` 字段、也没有 SSE `event:` 行**；首帧 `server.connected`（`handlers/event.ts:23-27`，data 带 stream id）；每 15s 发 `: heartbeat\n\n` 注释帧（同文件 `:30`）；`?types=` 服务端过滤（`event.ts:18`）。C-0 的 `event` 双写只属于存量 `/chat/stream`。
- **验收**：enqueue 后 `pkill -9` 重启服务，未投递项仍在且继续执行；同一 `item_id` 重复 POST 只入队一次；steer 在工具调用结束后立即生效（真实 LLM + 慢工具）；`GET /api/event` 首帧为 `server.connected`、事件帧无 `event` 键、`?types=session.text.delta` 只下发该类型。
- **依赖**：C-1。**复杂度**：L。

#### C-3 后台 Subagent + Job 恢复
- **对齐目标**：`subagent` 工具（v2.3.0 默认后台）、`wait` / `cancel` 工具、`job` 表、`<background-result kind="subagent">`、Running subagent Job 拥有子 session 恢复（`tool/plugin/subagent.ts`、`session/subagent-job.ts`）。
- **CScode 起点**：`core/agent/subagent.py:11` `SubAgentAgent` 类存在；`core/sub_agent.py` 只是 `@tool:` 处理器；`core/background_job.py` 通用 runner 无持久化；注册表无 subagent 工具。
- **任务**：
  1. 新表 `job(id, session_id, kind, status, created_at, updated_at, result_ref)`；`background_job.py` 改为落表。
  2. 新工具 `subagent(agent, description, prompt, model?, sessionID?)`：创建子 session（`parent_id` 指向父）、后台运行、立即返回 `sessionID`。
  3. 子 session idle 时向父 session 投递 synthetic inbox 项 `<background-result>`；可带 `sessionID` 追加指令。
  4. `wait` 工具：阻塞到任一 job 完成 / 用户消息到达；`cancel` 工具：取消 job 并中断子 session。
  5. 启动恢复：扫描 running job，恢复其子 session。
- **验收**：父 session 发起 2 个 subagent 后父可继续对话；子 idle 时父收到 background-result（真实 LLM）；重启后 running 子 session 继续执行；`wait` 在子完成后返回结果。
- **依赖**：C-2。**复杂度**：L。

#### C-4 Shell 转后台 + 持久 PTY
- **对齐目标**：bash 超时转后台（v2.3.1）、`shell.*` 5 端点 + `session.shell.started/ended/exited` 事件、`persistentPty.*` 11 端点（属 session、跨重启保留 scrollback、handoff / connectToken，v2.2.4）。
- **CScode 起点**：`tools2/bash.py:16` 默认 30s，`:41-48` 超时→报错终止；`POST /pty` 单次创建、`PtyTerminal.tsx`。
- **任务**：
  1. BashTool：超时不再 kill，转为 `job(kind="shell")`，输出写文件，完成后向 session 投递结果；`timeout: 0` = 默认 120s。
  2. `shell.create/get/list/output/remove` 端点，输出走 `OUTPUTS_DIR` 文件 + 尾部截断（对齐 "Shell stores combined output in backing file"）。
  3. `persistent_pty` 表（id, session_id, name, scrollback_path）；`persistentPty.create/read/snapshot/handoff/connect/connectToken/update/remove/shutdown/list/get`。
  4. PTYManager 支持 handoff：Tauri 窗口重开时按 token 重连同一 PTY。对齐 `process-daemon`（opencode-pty）规格：owner 连接、`prepare_handoff` 返回 ticket（120s 过期）、owner 断开即停终端、Unix socket 私有认证字节流。
- **验收**：`sleep 300 && echo done` 在 30s 时转后台并立即返回 job id，120s 后父 session 收到 `done`；`GET /shell/:id/output` 实时可读；关闭重开桌面端后终端 scrollback 仍在。
- **依赖**：C-3。**复杂度**：L。

#### C-5 上下文韧性 ｜ C-5a 已评审通过、提交并推送 2026-12-18（8602b7c + 579c869）；C-5b 需真实 provider

> **核查事实（实现时必须面对）**：① 服务器里的 `Compactor` 没有接入摘要器（`app.py` lifespan 中 `Compactor(_db, _event_store, _projector)` 不传 `summarizer`），当前「压缩」只是用占位文本替换旧上下文；② token 口径的 overflow 需要各模型的上下文窗口大小，而 models.dev 目录属 C-16；③ 开发者曾建议与 C-2b 一并暂缓，**用户决定现在做**：摘要器可注入，测试用假摘要器，真实摘要效果与触发时机登记在 spec §4.3 待续费后补验。

- **对齐目标**：后台压缩默认开（v2.3.1）、`compaction.buffer` 百分比（v2.2.5）、媒体/负载恢复（v2.4.6：provider 拒绝过多附件或超大 body 时先裁剪旧内联媒体再压缩）、`session.contextUsage/contextRaw/diff`。
- **CScode 起点**：`server/app.py:351` Compactor；`_auto_compact` fire-and-forget（D-04 时已知与 SSE 竞争资源）；`core/session.py:743` `check_overflow` 基于 `len(messages)` 非 token。
- **任务**：
  1. `check_overflow` 改为 token 估算（`core/token_estimate.py` 已有）+ `buffer` 支持 `"20%"` 字符串。
  2. 后台压缩：接近阈值时预先在后台生成摘要，下次 prompt 直接用；配置 `compaction.background`。
  3. 请求被 provider 以 413/附件超限拒绝时：裁剪最旧内联媒体重试，仍失败再压缩。
  4. `GET /session/:id/context/usage`（分类 token 占比）、`/context/raw`、`/diff`（自上次 prompt 的文件变更）。
- **验收**：长对话到 80% 阈值时后台已生成摘要，下一 prompt 无可感知停顿（对比前后耗时）；发送 10 张大图触发 413 后自动裁剪成功；`context/usage` 各分类之和等于总 token。
- **依赖**：C-1。**复杂度**：M。

---

### Batch B — 工具生态

#### C-6 MCP 管理端点与断线韧性 ｜ C-6a 已评审通过、提交并推送 2026-12-19（186f659 + d2ed0c5，报告 5a84e46）；C-6b 未获批

> **实施修正（2026-12-18）**：动手前核查发现旧 `MCPClient` 用 LSP 的 `Content-Length` 分帧，**从未连上过任何真实 MCP server**，且 MCP 工具从未注册进 agent 的工具链——这两项是 C-6a 的主体，设计见 `docs/plans/c-6-mcp-design.md`。C-6a 交付：规范传输层（对官方 SDK 构建的 server 实测通过）、`MCPManager`、6 个端点（`mcp.list/add/remove/connect/disconnect/resource.catalog`）、工具列表持久化与懒重连、设置界面保存的 server 生效。顺延到 C-6b：远程 server 与连接池、客户端托管的 MCP、MCP Apps、`mcp-resource` / `mcp-events` 工具、状态事件。

> **评审提醒（C-11）**：MCP Apps 的 experimental 端点受 `mcp_apps` flag 门控且**默认关**（OpenCode：off unless `mcp_apps` is on），上线时默认不可达是预期行为。读取 flag 统一经 `cscode.core.flag.states_for()`，不要直接读环境变量。
- **对齐目标**：`mcp.list/add/remove/connect/disconnect/resource.catalog/clientToken/client` + experimental `mcp.app.resource/call`（v2.5.0）；断线保留工具、下次调用重连、新 session 用保存的工具列表启动（v2.4.5）；跨目录连接池 `pool: false` 可关（v2.5.0）。
- **CScode 起点**：`mcp/`（client/server/auth）模块存在；**0 个 HTTP 端点**；断线即丢工具。
- **任务**：
  1. `mcp_servers` 配置表 + `PUT /mcp`（add）、`DELETE /mcp`、`GET /mcp`（含 status 与保存的工具列表）、`POST /mcp/connect|disconnect`。
  2. 工具列表落库；断线时保留注册，调用时懒重连。
  3. 远程 server 连接池：同配置跨 workspace 共享一个连接。
  4. `GET /mcp/resource/catalog`；`mcp-resource` / `mcp-events` 工具。
  5. `mcp.status.changed` / `mcp.resources.changed` 事件。
- **验收**：kill 一个 stdio MCP server 后其工具仍出现在 `GET /tools`，重启 server 后下次调用成功；两个 workspace 配置同一远程 server 只建 1 条连接（日志验证）。
- **依赖**：C-0。**复杂度**：M。

#### C-7 Code Mode
- **对齐目标**：`execute` 工具 + tool search（`packages/codemode`、`tool/runtime.ts` `defaultCodeMode`、`tool/model-policy.ts`）；默认开启，`codemode: false` 保持原生工具。
- **CScode 起点**：`sandbox/runner.py:34` `SandboxRunner.run(script)` 是 G-4 交付的进程级脚本沙箱（landlock/seatbelt），有测试但包外 0 处 import。它与 OpenCode codemode **不等价**：后者是带工具树的 JS 子集解释器（`packages/codemode`，含预算与诊断代数）。
- **任务**：
  1. 新建 `core/codemode/`：受限 JS 子集解释器（可用 Python 实现，或嵌入 QuickJS），暴露工具树供脚本调用；`sandbox/` 作为执行隔离层复用（这是 sandbox 第一次接线）。
  2. 注册 `execute` 工具：LLM 写脚本调用其他工具，输出有界。
  3. tool search：脚本内按名查工具 schema（支持非 ASCII 词匹配，v2.5.0 修复）。
  4. model tool policy 表：按模型决定哪些工具直出、哪些进 Code Mode。
  5. flag `codemode`：**默认 on**（用户决策 3，对齐 OpenCode 默认；落地时不做 off 过渡）；flag 保留供关闭。
  6. `codemode_repl` 会话状态表（REPL 变量跨调用保留）。
- **验收**：默认配置（on）下 prompt「列出 /tmp 并读取第一个文件」只产生 1 次 `execute` 调用；landlock/limits 生效（写沙箱外路径被拒）；flag off 时行为与现在一致；现有工具链真实 LLM 回归通过。
- **依赖**：C-11。**复杂度**：L。

#### C-8 Skills / Commands / Instruction entries
- **对齐目标**：`skill.list/file`、`session.command`、`session.skill`、`command.list`、`config.commands`、keyed instruction entries（`instruction_blob/entry/state` 三表 + `session.instructions.entry.put/list/remove`，v2.2.0）。
- **CScode 起点**：`skills/loader.py` + SkillTool（无端点）；`core/session.py:646` `set_instruction`（单条、改即破坏 prompt cache）；无 custom command。
- **任务**：
  1. `GET /skill`（project / user / global 三层发现）、`GET /skill/file`；`skill.updated` 事件。
  2. `config.commands`：自定义命令（template + agent + model），`GET /command`，`POST /session/:id/command`。
  3. `POST /session/:id/skill`：激活 skill 注入上下文。
  4. instruction entries：三表落地，`PUT/GET/DELETE /session/:id/instructions/entry`；每条 entry 作为小增量追加到下一步而非重写 system prompt。
- **验收**：放一个 skill 到 `.cscode/skills/foo/SKILL.md` 后 `GET /skill` 出现且 LLM 可用 SkillTool 加载；定义 `/review` 命令后 `POST command` 走指定 agent；连续 put 3 条 entry 后 provider 侧 prompt cache 命中（对比 usage 的 cached tokens）。
- **依赖**：C-1。**复杂度**：M。

#### C-9 Automations
- **对齐目标**：`automation.create/list/get/update/pause/resume/run/delete`、`automation` + `schedule` 表、timer / cron / MCP 事件触发（v2.4.0）、`config.automations` 总开关、`automation` 工具。
- **CScode 起点**：无任何代码（grep `automation` 仅命中浏览器工具描述）。
- **任务**：
  1. 两表：`automation(id, name, prompt|script|shell, trigger, schedule, session_id, enabled, last_run_at)`、`schedule(automation_id, next_run_at)`。
  2. 调度器：asyncio 定时扫描 `schedule`，到点创建/唤醒 session 投递 prompt；cron 解析用 `croniter`；MCP 事件经 C-6 的 `mcp-events` 触发。
  3. 8 个端点 + `POST /automation/:id/run`（Run now，不动 schedule）。
  4. `timezone` 配置键（IANA）。
  5. `automation` 工具（LLM 可创建/列出）。
- **验收**：创建「每 1 分钟」automation 后 90s 内目标 session 收到 prompt 并产生 assistant 回复（真实 LLM）；pause 后不再触发；`config.automations=false` 时调度器不启动；超时 automation 记为失败（v2.5.1 `automation_timeout` 迁移）。
- **依赖**：C-3、C-6。**复杂度**：M。

#### C-10 工具补齐
- **对齐目标**：`session-search`、`session-interrupt`、`cross-session`、`file-diff`、`cd`、`env-secret`、`classify`、`mcp-resource`、`mcp-events`（后两者在 C-6b）。
- **CScode 起点**：全部缺失。
- **任务**：
  1. `session-search`：跨 session 全文检索（messages 表 FTS5）。
  2. `session-interrupt` / `cross-session`：读/发其他 session、中断其他 session。
  3. `file-diff`：两文件或与 git 基线的 diff。
  4. `cd`：切换 session cwd（更新 `sessions.cwd`，影响 BashTool/相对路径）。
  5. `env-secret`：工具向用户请求掩码输入，值只进环境不进上下文（配合 C-18 的 `env_secret` 表，先做会话级）。
  6. `classify`：小模型分类/打分工具。
- **验收**：每个工具有单测 + 至少 1 个真实 LLM 调用链验证；`cd` 后 BashTool `pwd` 返回新目录；`env-secret` 的值不出现在任何 message 记录中（sqlite 直查）。
- **依赖**：C-3。**复杂度**：M。

---

### Batch C — 平台

#### C-11 Feature Flags + Experimental API 规范落地 ｜ 已评审通过、提交并推送（3715005）

> 设计与实施记录：`docs/plans/c-11-feature-flags-design.md`。环境变量为 `CSCODE_FLAGS`；渠道由 `CSCODE_CHANNEL` 或源码检出判定。
- **对齐目标**：`packages/schema/src/config/flag.ts`、`Flag.enabled("<key>")`、`OPENCODE_FLAGS=all,-key`、`experimental.<key>: true`；dev 默认开 / release 默认关 / `optInOnly` 需显式开；`GET /experimental/flag`。
- **CScode 起点**：无（grep `flag` 仅命中 `git worktree` 参数名）。
- **任务**：`schema/flags.py` 注册表（key + description + optInOnly）；`core/flag.py` `enabled()`；`Config.experimental: dict`；环境变量 `CSCODE_FLAGS`；端点；pytest 中默认全开。
- **验收**：未注册 key 报错；`experimental.codemode: true` 打开而默认关；`CSCODE_FLAGS=all` 不打开 optInOnly；现有测试不受影响。
- **依赖**：C-0。**复杂度**：S。

#### C-12 Plugin v2
- **对齐目标**：`session.http.request`（可设 `event.response` 直接应答模型 HTTP，v2.4.4）、`permission.asked/replied`、`event.subscribe` 类型过滤、`Tool.Service.transform` 注册（最新有效注册胜出、`update`/`remove`、`dispose` 幂等）、命名空间 `<ns>_<tool>`、异步加载（服务端永不等待）、`plugin.list/gui/check/update`、`plugin.use` policy。
- **CScode 起点**：钩子 3 个；`tool_registry.py:66-81` 仅按 name 去重；`app/factory.py:174-186` `build_full_tool_registry` 同步等待 `discover/activate`。
- **任务**：
  1. hook 注册表泛化：按 `name` 注册、支持 `providerID` 作用域；新增 `session.http.request`（LLM 请求出站前触发，hook 可返回自定义响应）、`permission.asked/replied`、`tool.transform`。
  2. 注册表改为 transform 重放模型：`register()` 返回 `dispose`；同名后注册覆盖前者，dispose 后回退。
  3. 插件异步加载：lifespan 不 `await` 插件就绪；`plugin.updated` 事件；客户端按需刷新。
  4. 4 个端点；`plugin.use` 等价 policy（校验实际安装源）。
- **验收**：注册一个 `session.http.request` 插件把模型响应替换为固定文本（真实启动、不经真实 LLM）；两个插件注册同名工具后者生效、dispose 后前者恢复；插件 sleep 5s 时 `/api/health` 立即 200。
- **依赖**：C-11。**复杂度**：L。

#### C-13 权限与策略
- **对齐目标**：per-project auto-accept（v2.0.28）、`config.policies`、managed policy（`managed-policy.ts`，v2.4.6 可禁配对/远程）、`config.permissions` 规则集。
- **CScode 起点**：`server/routes/sessions.py:531-542` `always_allow` 只会落全局 allow-all；`enterprise/policies.py` 存在但未接入权限判定。
- **任务**：`workspaces.auto_accept` 字段；策略链 = managed → project → user → session，deny 优先；`policies` 配置键；managed 文件路径（macOS `/Library/Application Support/…`、Windows `ProgramData`）。
- **验收**：project A 开 auto-accept、B 不开，B 的写操作仍弹权限；managed 文件 deny `server.pair` 后配对端点 403（C-17 后生效，先做策略求值单测）。
- **依赖**：C-1。**复杂度**：M。

> **候选增项（2026-12-23 登记，未获批）：目录级写保护。** 来自 C-7a 收尾时对 spec §4.2「沙箱外写入被拒」的澄清：那一条假定的是子进程沙箱的目录限制，CScode 不接那套沙箱（设计决策 D6），而原生的写工具今天也没有目录限制。
> - **CScode 起点**：三个会写文件的工具 `tools2/write.py`、`edit.py`、`apply_patch.py` 都不限制路径，进程用户能写的地方都能写（`write` 还会自动创建父目录）；权限过滤只按工具名（`core/tool_registry.py:130`），不看写到哪个目录。两个相关的实现都存在但都没接线：`core/external_directory.py` 的 `ExternalDirectoryStore.is_approved()` 只被 server 的查询端点调用（`server/app.py:2057-2104`），没有工具在写之前问它；`core/fs_protected.py` 的 `ProtectedPaths` 包外 0 处 import。Code Mode 的 `tools.write` 走同一个 `settle`，所以情况相同，没有更差。
> - **对齐目标**：参考实现的写工具（`core/src/tool/plugin/write.ts`）——相对路径在当前目录内解析，目录内的绝对路径直接接受，目录外的绝对路径先过一次单独的 `external_directory` 审批（`core/src/file-access.ts`），再过编辑权限。
> - **候选范围**（需设计后定）：可写根 = 项目目录 + 已审批的外部目录；三个写工具在落盘前检查，越界则拒绝并给出可操作的提示（如何审批该目录）；原生调用与 Code Mode 的 `tools.write` 同一条规则。
> - **验收草案**：项目目录内的写入照常；目录外未审批的写入被拒且提示明确；经现有审批端点加入后可写；Code Mode 的 `tools.write` 与原生 `write` 行为一致。
> - **设计时要回答**：`bash` / `pty` 等能间接写文件的工具不在范围内，如何向用户说明；与 `ProtectedPaths`（关键文件保护）的关系；越界是直接报错，还是走现有的权限询问。
> - **门禁**：未获批。这是改变工具行为的安全相关功能，实现前需先确认需求、出设计，再批准任务清单。

#### C-14 Artifacts / Blob / Media / Forms
- **对齐目标**：`artifacts.providers/list/create/get/update/delete/view` + `artifact_publish` 权限提示（v2.2.4/v2.5.0）；`blob.*` 6 端点 + `blob_v2/blob_ref_v2` 内容寻址；`media.get` + session media blobs（v2.2.0/v2.4.6）；`session.form.list/create/get/reply/cancel` + MCP elicitation（v2.1.4）。
- **CScode 起点**：`app.py:98` `_collect_new_artifacts` 仅按扩展名扫 `/tmp`；无 blob/media/form；有 Question 系统（`core/question` 相关）可复用应答通道。
- **任务**：
  1. 六表：`artifact`、`blob`、`blob_ref`、`media`、`form`、`form_response`（对齐 OpenCode 迁移命名）。
  2. artifact provider 接口（local 内置 + 插件提供），publish 走权限 `artifact_publish`。
  3. `blob.create(content)` 按 sha256 去重；`media.get` 带范围请求。
  4. 表单系统：结构化字段（text/number/choice/multiselect/boolean/url），MCP elicitation 映射到表单；`session.form.*` 事件。
- **验收**：LLM 发布一个 HTML 目录后 `artifacts.view` 可访问；同一文件 `blob.create` 两次只存一份；MCP server 发 elicitation 时 Desktop 弹表单而非超时（真实 MCP server）。
- **依赖**：C-12。**复杂度**：L。

#### C-15 Generate API
- **对齐目标**：`generate.text/textLegacy/image/speech/transcription/video.create/video.get/decisions` + `image-generate` `video-generate` 工具（v2.2.1/v2.4.0）。
- **CScode 起点**：无。
- **任务**：8 端点（experimental）；provider 能力声明（`models.dev` 的 `tool_call`/`image`/`video` 字段，复用 C-16 的目录）；video job 接 C-3 的 Job 系统，完成后落 workspace；工具经 flag 门控。
- **验收**：配置支持图像的 provider 后 `generate.image` 返回 PNG；video 创建后立即返回 job id，完成后 `GET /generate/video/:id` 可下载；不支持的 provider 返回明确 not-found 而非 500。
- **依赖**：C-3、C-11、C-16。**复杂度**：M。

#### C-16 VCS / Worktree / Provider 对齐
- **对齐目标**：`vcs.init/get/base/status/branch.list/diff`；`worktree.refresh`；CLI `cs run -w`（v2.2.6）；models.dev 模型目录；Claude Agent provider（v2.2.3）；Copilot Auto tiers（v2.5.0）；Vertex ADC（v2.0.26）；config-only provider 显示模型（v2.4.1）；prompt cache TTL 按 provider/model（v2.2.0）；provider 上报 cost（v2.2.0）。
- **CScode 起点**：`git/`（diff/review/snapshot）无端点；`/worktrees` 缺 `refresh`；`providers/` 15 模块为静态目录，`models.dev` 引用 0 处。
- **任务**：
  1. `core/vcs.py` 抽象（git 优先，预留 jj）；6 端点；`worktree.refresh`。
  2. CLI `cs run -w [--worktree=name]`、`--archived`。
  3. models.dev 拉取 + 缓存（`GET /provider`、`GET /model` 带能力字段）。
  4. 新增 Claude Agent provider（复用本机 Claude Code 登录）；Copilot `Auto` 变体；Vertex ADC。
  5. `providers[].cache_ttl` 配置；`usage.cost` 记录到 `events`。
- **验收**：`GET /vcs/branch` 列出分支；`cs run -w` 在新 worktree 中执行且 session 的 cwd 为该 worktree；models.dev 离线时用缓存且 `/model` 仍返回；Copilot 账号下 `Auto` 出现在 `/model`。
- **依赖**：C-0。**复杂度**：L。

---

### Batch D — 服务端与客户端

#### C-17 后台服务进程 + 配对与远程访问
- **对齐目标**：托管后台服务（`cli/src/server-process.ts` + `services/service-registration.ts` `server-connection.ts` `service-config.ts` `remote-tunnel.ts`）：`opencode service status` / `service get password`；客户端版本不匹配时可替换服务（`--server` 显式指定时只警告）；`server.info/pair/connect`；pairing 链接 + 远程隧道；loopback vs 远程策略（v2.0.29/v2.4.4/v2.4.6）。
- **CScode 起点**：Tauri `desktop/src-tauri/src/lib.rs` 每次启动拉起一个 Python 后端；CLI/TUI 各起各的；无配对。
- **任务**：
  1. `cs service start/status/stop/get password`：单例后台进程，pid + 端口 + 本地凭据落 `~/.cscode/service.json`；`OPENCODE_CHANNEL` 等价的 `CSCODE_CHANNEL` 记录安装渠道。
  2. CLI / TUI / Tauri 改为优先附着已运行的 service；隐式连接遇版本不匹配时替换服务（保留旧服务的 session 接管），`--server` 显式指定时仅警告。
  3. `POST /server/pair` 生成 pairing 链接/二维码；`GET /server/connect`；首次远程配对确认 `--yes`。
  4. 远程隧道（复用 OpenTunnel 或 SSH 隧道）；managed policy 可整体禁用。
- **验收**：同时开 Desktop + TUI + CLI 三端，`/api/health` 来自同一进程（pid 一致）；手机扫码配对后可发 prompt；managed deny 后配对 403。
- **依赖**：C-13。**复杂度**：XL。**已确认纳入**。

#### C-18 Machine / Location / Push / Space / Env-secret / Usage
- **对齐目标**：`machine.link/list/add/remove/update/file.ticket/file.read/file.list`；`location.get/reload` + idle unload（v2.1.2）；`push.*` 9 端点；`space.*` 5 端点；`env-secret` 3 端点 + 表；`usage.limits`。
- **CScode 起点**：全部缺失（`location` 命中仅为文件位置词）。
- **任务**：四表 `machine` `space` `env_secret` `push_device`；Location 作用域抽象（SessionRunner / 工具 / 权限按 location 隔离，为多目录多机器铺路）；push provider 接口（APNs/FCM/WebPush 可插拔）；usage 聚合。
- **验收**：登记第二台机器后 `machine.file.read gpu:~/x` 可读；location 空闲超时后 unload 且下次访问重建；`secret.set` 后工具 `$VAR` 可读但 API 不回显。
- **依赖**：C-17。**复杂度**：L。

#### C-19 Desktop 客户端对齐
- **对齐目标**（差距分析 §4.7）：**内置浏览器**（v2.4.0：桌面内持久 profile、导入 Chrome/Edge/Firefox/Safari 登录态与历史、安装 Chromium 扩展、标签跨重启保留、agent 可读取并驱动同一浏览器）、**LaTeX 公式 + Mermaid 图表渲染**（flowchart/gantt/gitgraph/sequence，对齐 `latex` `merman` 包能力）、session tabs + 未读点（v2.2.7）、Question UI（v2.4.5）、Automations 面板 + Run now（v2.4.3）、worktree picker + base branch（v2.2.2–2.2.5）、Jump to message（v2.3.0）、按 turn 变更文件 + diff（v2.0.30）、附件 `@mention` pill（v2.4.6）、Home 搜索 + Command Palette + `cscode://session/<id>` 深链（v2.4.4/v2.5.0）、Esc 收回最后一条（v2.4.2）、Pop-out 设置、model picker 跟随其他客户端（v2.5.1）。
- **CScode 起点**：`web/src` 47 文件；单会话视图；无 tabs/未读/搜索。
- **任务**：按上述特性逐项实现，每项独立 PR；内置浏览器用 Tauri 多 webview 标签页 + 现有 `BrowserTool`（Playwright）共享同一 user-data-dir，实现「聊天链接在已登录态打开」与「agent 驱动同一浏览器」；公式用 KaTeX、图表用 mermaid；Playwright 用例进 `tests/e2e/`，必须用真实鼠标坐标点击（不可用 DOM click 绕过遮挡，吸取滚动条遮挡教训）。
- **验收**：每项特性有 Playwright 用例 + 截图；`ui_full_test.py` 从 62 项扩到 ≥90 项全绿；长会话（200 条消息）滚动 60fps。
- **依赖**：C-1、C-5、C-9、C-17。**复杂度**：XL。

#### C-20 TUI 对齐 + i18n 全覆盖 + Voice
- **对齐目标**：TUI 主题 token 体系（`theme` 包：语义角色 token、内置明暗默认值、自定义主题回退，`AGENTS.md` TUI Theme Tokens 章节）、verbosity 折叠（v2.3.0）、todo 列表（v2.1.0）、`/goal`（v2.2.1）、`/copy`（v2.0.32）、`/diff`（v2.0.30）、`/highlights`（v2.0.28）、`locale` 包全端（`GET/POST /locale` 已有端点但仅 2 处使用）；`voice.models/session`（v2.1.3）。
- **CScode 起点**：Textual TUI 10 文件；`core/i18n.py` en/zh 字典。
- **任务**：TUI 特性逐项；i18n 抽取全部 UI 字符串到 `locale/`（web 用 `i18next` 风格、TUI 用同一字典）；voice 2 端点（experimental）。
- **验收**：切 zh 后 Desktop 与 TUI 全部文案为中文（Playwright + TUI 快照）；`/goal` 在 reviewer 确认前持续执行；verbosity=low 时工具调用折叠为 1 行。
- **依赖**：C-3、C-19。**复杂度**：L。

#### C-21 CLI 命令集对齐
- **对齐目标**：OpenCode CLI 20 个顶层命令（`packages/cli/src/commands/handlers/`）：`run`（`--continue` `--session` `--fork` `--replay` `--model` `--agent` `--message` `--worktree` `--format` `--file` `--title` `--archived` `--thinking`）、`serve`（`--hostname` `--port`）、`service`、`pair`（`--remote` `--yes`）、`auth login`（无浏览器环境的 headless 流程）、`mcp`、`models`、`default`、`machine`、`stats`（`--days` `--year` `--all` `--project` `--models` `--tools` `--cost` `--full` `--limit` `--json`）、`upgrade`、`uninstall`、`reload`、`debug`、`api`（任意端点调用）、`acp`、`session export/import`、`plugin`（`--name` `--replace`）、`mini`。
- **CScode 起点**：`src/cscode/cli.py` 13 个命令（version / chat / agent / review / tui / config / server / web / desktop / migration / plugin），缺 13 个。
- **任务**：补齐 `run` `service` `pair` `auth` `mcp` `models` `default` `machine` `stats` `upgrade` `uninstall` `reload` `debug` `api` `acp` `session` `mini`；参数名与 OpenCode 一致；`run` 的 `--format json` 输出结构对齐；`server` 保留为 `serve` 的别名。
- **验收**：`cs run --message "..." --format json` 输出与 OpenCode 同参数输出字段一致（diff）；`cs stats --json` 聚合值与 sqlite 直查一致；`cs run -w` 在新 worktree 执行；`cs auth login` 在无 `DISPLAY`/非交互环境打印 URL 不崩溃。
- **依赖**：C-16、C-17。**复杂度**：M。

---

## 5. 验证策略（每个迭代通用）

| 层 | 要求 |
|---|---|
| 单元 | TDD：先红后绿；`pytest tests/ && mypy src/ && ruff check src/` 全绿 |
| 集成 | 真实 LLM（kimi-k2.6 @ 千帆）至少 1 条链路；涉及 MCP 的用真实 stdio server |
| 协议 | 新端点附 curl 示例与 OpenCode 对应端点的响应结构 diff（字段名一致） |
| UI | Playwright 真实鼠标坐标；截图存 `/tmp/ui-test/` |
| 回归 | 现有 2,705 个测试与 `ui_full_test.py` 不退化 |
| 归档 | 迭代报告写 `openspec/reports/`，loop-state 写 `.opencode/loop-state/`，metrics 追加一行 |

---

## 6. 风险

| 风险 | 影响 | 对策 |
|---|---|---|
| C-2/C-3 改 Session 核心，牵一发动全身 | 高 | 先在 feature flag 后落地；保留旧路径一个迭代 |
| C-17 改启动模型（Tauri `lib.rs`） | 高 | 放最后；先做 `cs service` CLI 再改 Tauri 附着逻辑 |
| C-7 Code Mode 直接默认 on，弱模型可能退化 | 中 | 用户决策：不做 off 过渡；flag 保留可随时关闭；C-7 验收含真实 LLM 工具链回归（kimi-k2.6），退化则以 flag 回退 |
| OpenCode 持续迭代（v2.5.1 之后仍有 release） | 中 | 每批次开始前重新 diff `packages/protocol/src/groups` 与 `CHANGELOG.md`，只吸收增量 |
| 规模差距 11×，1:1 范围大、周期长 | 高 | 22 个迭代各自独立可交付、按 A→B→C→D 推进；§2 排除官网/测试工具/自有云；每批次结束重估剩余范围 |

---

## 7. 决策记录

| # | 事项 | 决定 | 状态 |
|---|---|---|---|
| 1 | 技术栈 | 继续 Python + Tauri + React + Textual；Bun/Effect/Rust/Rune 只作行为规格 | ✅ 用户确认 2026-12-14 |
| 2 | C-17 托管后台服务 | 纳入本轮，排 Batch D | ✅ 用户确认 |
| 3 | Code Mode 默认值 | **直接默认 on**（不做 off 过渡） | ✅ 用户确认 2026-12-14 |
| 4 | 路径策略 | 别名层，不破坏现有 UI | ✅ 用户确认 |
| 5 | OpenCode 自有云（Go / Zen / Console） | 跳过 | ✅ 用户确认 |
| — | 本轮目标 | **用现有技术栈 1:1 复刻 OpenCode v2.5.1 的功能与行为** | ✅ 用户明确 |
| — | 门禁 | `Task Approved` 2026-12-14 | ✅ 可执行 |
| 6 | 目录级写保护 | 登记为 C-13 的候选增项，不并入 C-7；只登记，实现前另走门禁 | ✅ 用户确认 2026-12-23 |
| 7 | spec §4.2 的 C-7 行 | 「沙箱外写入被拒」改写为与实现相符的表述（C-7 不接子进程沙箱，见 C-7 设计决策 D6） | ✅ 用户确认 2026-12-23 |

### 7.1 Code Mode 是什么（决策 3 的背景）

**现状（原生工具模式）**：每个工具（read / write / grep / glob / shell / …）作为独立的 function 定义发给模型，模型每步只能调一个或几个工具，20 个工具 = 20 份 schema 占 prompt。

**Code Mode**（Cloudflare 提出的概念，OpenCode V2 默认开启）：只给模型一个 `execute` 工具，模型写一段 JS 风格脚本，在脚本里像调函数一样调多个工具、写循环和条件。脚本跑在 OpenCode 自带的受限解释器（`psychoscript`）里——**不能直接访问网络/文件系统/进程，只能通过宿主提供的工具**，宿主限制执行时间、工具调用次数和输出大小。按模型策略决定哪些工具仍直出（`tool/model-policy.ts`）。

**好处**：prompt 里的工具 schema 大幅减少（省 token、prompt cache 更稳）；一步完成「列目录 → 逐个读 → 汇总」这类多工具任务；对强模型效果更好。
**代价**：弱一些的模型写脚本调工具的准确率可能不如直接 function calling；行为与原生模式不同，需要重新验证所有工具链。

**建议**：既然目标是 1:1 复刻，**默认值跟随 OpenCode = on**，但 C-7 落地时先用 flag off 跑一个迭代的真实 LLM A/B（kimi-k2.6 等当前在用的模型），确认不退化后切 on；flag 保留供关闭。

### 7.2 门禁

5 项决策全部确认，`Task Approved` 已给出（2026-12-14）。执行从 C-0 开始；每完成一个批次开新会话（上下文卫生），断点靠 `.opencode/loop-state/` 恢复。
