# C-2 Inbox 与投递语义 — 设计（Design is Truth）

**迭代**: C-2 · **日期**: 2026-12-16 · **状态**: 设计通过独立评审（`openspec/reports/c1-fix-verification-report.md` §2）；**C-2a 已获 `Task Approved`（2026-12-17）**，C-2b 需单独批准
**上游**: `docs/cscode-catchup-iteration-plan.md` §4 C-2 · **门禁**: `Task Approved` 2026-12-14（覆盖整份计划）
**参照**: `github/opencode-dev-12/packages` — `schema/src/session-inbox.ts`、`protocol/src/groups/session.ts`、`server/src/handlers/event.ts`、`server/src/event-feed.ts`、`core/src/session/inbox.ts`（661 行）、`core/src/session/execution.ts`、根 `AGENTS.md`「Session Core」

## 0. 现状核查（推翻计划的根因判断）

计划把 C-2 定为「Inbox 持久化」。核查后结论：CScode 有**三块互不相连的东西**，缺的不是持久化，而是**投递路径本身**。

| 组件 | 位置 | 实际行为 | 证据 |
|---|---|---|---|
| `InputInbox` | `core/session_input.py:45` | 事件溯源的持久 FIFO（`input.queued/dequeued/processed/cancelled/cleared`）。**没有任何生产代码调用 `dequeue`**——调用方只有 `tests/test_session_input.py`。经 `POST /sessions/{id}/inbox` 入队的项永远躺在 pending 里 | codegraph：`dequeue` 的 4 个调用方全是测试 |
| `SessionInput` / `SessionRunner` | `core/session_v2.py:41-146` | 内存里的 steer/queue 脚手架，有 `DeliveryMode.STEER/QUEUE`。但 `SessionRunner.run()` 调 handler 时**不传入输入**（`await handler()`），出错用 `print`。只被 `tests/test_session_v2.py` 使用 | `session_v2.py:136-142` |
| `chat_stream` | `server/app.py` `_raw_event_stream` | 真正的执行路径：从 HTTP 请求体取消息 → `prompt.admitted` → 跑 agent → SSE。**从不读 inbox**；并发用 `SessionLockManager.try_lock` 直接拒绝第二个请求（`app.py:793`） | 运行期「排队」在 CScode 里不存在 |

其他已核实事实：
- `/api/chat/stream` 是 CScode 特有端点，OpenCode 没有；OpenCode 是 `POST /api/session/:id/prompt`（准入）+ `GET /api/event`（订阅）。
- 失败的运行仍记 `outcome: succeeded`（C-1 登记）：`chat_stream` 在 `error` 事件后照常 `mark_run_complete()`。
- `EventStore.read()` 已改为翻页读满（C-1 评审 F-1），投影不再截断。

## 1. OpenCode 契约（v2.5.1）

**Inbox 项**（`Session.Inbox.Info`）：`{id, sessionID, time: {created}, type, payload, delivery}`
- `type: "user"`：payload = Prompt 字段（+ 可选 `metadata`、`files`）
- `type: "synthetic"`：`{text, description?, metadata?}`
- `type: "compaction"` / `"move"`：控制项（C-2 不实现，预留 type）
- `delivery: "steer" | "queue"`

**端点**

| 方法 路径 | 请求 | 成功 | 错误 |
|---|---|---|---|
| `POST /api/session/:sessionID/prompt` | `{id?, …Prompt, metadata?, delivery?, resume?}`；`id` 重复发送返回原项（幂等）；`resume: false` 只准入不唤醒执行 | `{data: Session.Inbox.User}` | `ConflictError`（id 跨会话/跨类型复用）`InvalidRequestError` `SessionNotFoundError` |
| `GET /api/session/:sessionID/inbox` | — | `{data: [Info]}`（未投递，最旧在前） | `SessionNotFoundError` |
| `DELETE /api/session/:sessionID/inbox/:inboxID` | — | 204；不可用则 no-op | `SessionNotFoundError` |
| `PATCH /api/session/:sessionID/inbox/:inboxID` | `{delivery}` | 204；改为 steer 会唤醒执行 | `ConflictError` `SessionNotFoundError` |
| `POST /api/session/:sessionID/interrupt?resume=` | — | `{interrupted: bool}` | `SessionNotFoundError` |

**事件**：`session.inbox.enqueued {…InboxRef, item}`、`session.inbox.delivered {InboxRef}`、`session.inbox.cancelled {InboxRef}`、`session.inbox.delivery.changed {InboxRef, delivery}`（`InboxRef` = sessionID + inbox item id）。

**投递规则**（根 AGENTS.md「Session Core」+ `core/session/inbox.ts:67-76, 298-302, 517-528`）：
- steer 在**步边界**（一次模型调用结束、下一次开始前）投递，可在工作中插入；steered compaction 优先于 steered prompt
- queue 只在**空闲边界**投递，每次边界**恰好一个**排队项，然后 runner 重新评估
- 新用户输入被提升时重置所选 agent 的 step 配额（一批 steer 只重置一次）
- inbox 项在入队与投递之间可被取消或修改

**执行模型**：`SessionExecution` 进程全局、按 session ID；准入只发 `session.inbox.enqueued` 并调度 `wake()`；write-ahead execution claim 标记「忙」，重启后恢复被 claim 的会话。

**`GET /api/event`**（C-0 评审已登记的硬约束）：首帧 `server.connected {stream}`；事件帧 `data: {"type": "session.<verb>", …}\n\n`——事件名在 `type` 字段，**无 `event` 字段、无 SSE `event:` 行**；每 15s `: heartbeat\n\n`；`?types=` 服务端过滤。

## 2. 设计

范围远超计划估的「L」，拆成两个可独立交付的迭代。**先 2a 后 2b**；2a 单独可用（API 与数据模型对齐），2b 才改变执行模型。

### C-2a — Inbox 数据模型与端点（不动执行路径）

1. **统一 inbox 存储**：`InputInbox` 升级为 OpenCode 形状——项带 `type` / `delivery` / 可选调用方 `id`。事件改名对齐：`session.inbox.enqueued` / `cancelled` / `delivery.changed` / `delivered`（取代 `input.queued/cancelled/cleared/dequeued/processed`）。**存量事件**：投影同时识别旧事件名（只读迁移，不回写）。`enqueue` / `cancel` / `clear` / `reload` 的方法名保持不变——`commit_revert()`（`core/session.py`）依赖 `InputInbox.clear()`，`commit_revert` 的测试必须继续通过（评审提醒 2）。
2. **幂等准入**：`UNIQUE(session, item_id, type)` 语义在投影里实现——同 id 同类型重复入队返回原项；跨会话/跨类型复用 → 409 `ConflictError`。
3. **OpenCode 方言端点**：`session.prompt`、`inbox.list`、`inbox.cancel`、`inbox.update`、`session.interrupt` 挂在 `oc_session_router`。
4. **兼容**：既有 `/api/sessions/{id}/inbox`（CScode 方言）继续可用，底层同一存储；`clear_inbox` 映射为逐项 cancel。
5. **`outcome` 语义修复**：`error` 事件后不再 `mark_run_complete()`，改记 `failed`（C-1 登记的既有问题，归此处）。
6. 清理：`core/session_v2.py` 的 `SessionInput` / `SessionRunner` 脚手架若 2b 不复用则删除（其测试一并迁移）——**实施时再定**，不在 2a 删。

### C-2b — 投递路径（准入与执行分离）

1. **`SessionExecution`**（新模块 `core/execution_v2.py` 或扩展 `core/execution.py`——实施前用 codegraph 核查现有 `core/execution.py` / `core/runner.py` / `core/coordinator.py` 可复用多少）：
   - 进程内按 session ID 的 drain 循环：`wake(session_id)` 幂等；空闲则启动，忙则只合并唤醒
   - 每轮：取边界（steer 优先 → 空闲时一个 queue 项）→ 对每个提升的 user 项追加 `prompt.admitted` 与 `session.inbox.delivered` → 模型调用（复用现有 agent 运行与 `on_event`）→ 步边界再取 steer
   - 步配额：提升新输入时重置
2. **事件总线**：进程内 publish/subscribe（按 session、按 type 过滤），`chat_stream` 与 `/api/event` 都从总线订阅；`on_event` 既落 EventStore 也发总线。**不新建第三套事件通道**（评审提醒 1）：现有两条——`GET /api/events`（EventStore 回放式 SSE，用 `event:` 行）与 `WebSocketManager._event_bridge`（把 `EventStore.subscribe` 转发到 `/api/ws`）——都从 EventStore 读。总线成为唯一发布点后，这两条改为总线的订阅者（WS bridge 保留「转发全部事件、不提前 break」的既有约束）；`/api/events` 保留为 CScode 扩展。实施前用 codegraph 核查 `_event_bridge` 的调用链。
3. **`GET /api/event`**：OpenCode 帧格式（见 §1）。
4. **`session.prompt` 接通执行**：`resume != false` 时 `wake()`。
5. **`/api/chat/stream` 的归宿**：改为「准入 + 订阅总线」的薄客户端，保留 legacy `type` 字段与 `event` 双写（UI 不改）；「Session is already processing」的拒绝语义改为排队（queue 项在空闲边界投递）。
6. **write-ahead claim 与恢复**：`sessions` 表或事件记录 claim；启动时恢复被 claim 的会话。

## 3. 变更文件（预估，2a）

| 文件 | 动作 |
|---|---|
| `src/cscode/core/session_input.py` | 项模型扩展（type / delivery / id 幂等）、事件改名、旧事件只读兼容 |
| `src/cscode/server/routes/opencode_session.py` | 新增 `prompt` / `inbox.*` / `interrupt` |
| `src/cscode/server/app.py` | 既有 inbox 端点适配；`outcome` 修复 |
| `tests/test_session_input.py` 等 | 更新 + 新增 |

## 4. 验收（可实测）

**C-2a**
1. `POST /api/session/{id}/prompt` 返回 `{data: {id, sessionID, type: "user", delivery, …}}`；同 `id` 重发返回同一项且 `inbox.list` 只有一条；同 `id` 用于另一会话 → 409
2. `inbox.list` 最旧在前；`inbox.cancel` → 204 且列表移除；不可用项 no-op 仍 204
3. `inbox.update {delivery: "steer"}` → 204，列表反映新值；发出 `session.inbox.delivery.changed` 事件
4. 存量会话（旧 `input.*` 事件）`inbox.list` 正确显示
5. 失败的运行 `outcome` 为 `failed`（真实服务器 + LLM 403 即可复现，无需有效订阅）
6. 全量 pytest / mypy / ruff；UI 冒烟不退化

**C-2b**
1. enqueue 后 `kill -9` 重启服务，未投递项仍在且（`resume` 时）继续执行
2. 运行中 `prompt {delivery: "steer"}` 在下一个步边界生效（真实 LLM + 慢工具）；`queue` 项在工作结束后投递，一次一个
3. `GET /api/event`：首帧 `server.connected`、帧内 `type` 为 `session.*`、无 `event` 键、`?types=` 过滤生效、15s 心跳
4. 两个并发 `/api/chat/stream` 同一会话：第二个作为 queue 项在第一个结束后执行，不再被拒

## 5. 风险与决策点（用户已于 2026-12-17 全部按下列建议确认）

**门禁范围**：本次批准覆盖 **C-2a**；C-2b 改变执行模型，待单独 `Task Approved`。

| # | 事项 | 建议 |
|---|---|---|
| 1 | 是否接受把 C-2 拆成 2a / 2b 两次交付 | 接受——2b 改执行模型，单独评审更安全 |
| 2 | `/api/chat/stream` 在 2b 的归宿 | 保留为薄客户端（UI 不动），不删除 |
| 3 | `core/session_v2.py` 脚手架 | 2b 实施时决定复用或删除 |
| 4 | compaction / move 控制项 | C-2 不实现（分别归 C-5、C-18），`type` 预留 |
| 5 | 真实 LLM 验收 | **用户决定（2026-12-17）：Token Plan 暂不续费，依赖真实 LLM 的验收暂缓**，逐项登记在 spec §4.3。后果：2b 可以实施并用单测 / 假 LLM 验收，但「steer 步边界」「重启后继续执行」的真实链路在续费前**不能宣称完成** |
