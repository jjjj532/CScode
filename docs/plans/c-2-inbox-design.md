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

---

## 6. C-2a 实施记录（2026-12-17 回写，以本节为准）

**状态**: 已实现并验证，**未提交**（待独立评审）。C-2b 未开始、未批准。

### 6.1 交付

| 范围 | 内容 |
|---|---|
| 存储（`core/session_input.py`） | 事件改为 OpenCode 词汇：`session.inbox.enqueued {id, item: {type, payload, delivery}}` / `delivery.changed` / `cancelled` / `delivered`；`input.processed` 保留为 CScode 内部事件。项带 `type` / `delivery`（默认 `steer`）/ `metadata`。新增 `admitted` 投影：记下每个曾准入的 id，使重试在投递后仍幂等。存量 `input.*` 事件继续可投影，不回写 |
| 幂等准入 | `enqueue(..., item_id=)`：同 id 同类型 → 返回原项、不发事件、忽略新载荷；同 id 不同类型 → `InboxConflictError` → 409 |
| 自动 id | `msg_` + 12 hex：inbox 项 id 即消息 id，为 2b「投递时项变成消息」铺路 |
| 端点（`routes/opencode_session.py`） | `POST /session/{id}/prompt`、`GET /session/{id}/inbox`、`DELETE /session/{id}/inbox/{inboxID}`、`PATCH /session/{id}/inbox/{inboxID}`、`POST /session/{id}/interrupt` |
| `outcome` 修复 | `chat_stream` 在事件流上跟踪 `error`，收尾时记 `mark_run_error` 而不是 `mark_run_complete` |

### 6.2 实施中修正的点

| # | 问题 | 处理 |
|---|---|---|
| 1 | **别名避让按参数名比较有漏洞**：`DELETE /api/session/{sid}/inbox/{id}` 被旧 CScode 单数别名 `/api/session/{session_id}/inbox/{input_id}` 抢先匹配（返回 200 而非 204）。URL 路由本就不关心参数名 | `_route_shape()` 把所有参数通配后比较路径形状。C-0 的避让逻辑由此修正——此前只归一化了 `{sessionID}`，任何参数名不同的同形路由都会漏 |
| 2 | `clear()` 语义 | 不再有批量 `input.cleared`；逐项发 `session.inbox.cancelled`。`commit_revert()` 的 `InputInbox.clear()` 调用不变（评审提醒 2），其测试继续通过 |
| 3 | `GET /api/session/{sessionID}/inbox` 的方言归属 | 该形状被 OpenCode 路由认领后，旧的 CScode 单数别名（`{"pending": …}`）自动下线；UI 用的是复数路径 `/api/sessions/{id}/inbox`，不受影响 |

### 6.3 明确未做（属 C-2b）

- 准入的项**仍不会被投递**：`session.prompt` 的 `resume` 被接受但无效果；`interrupt` 只取消运行中的任务，`?resume=` 无效果。
- 控制项 `compaction` / `move` 未实现（`type` 预留）。
- `synthetic` 类型在存储层可用，但没有端点（OpenCode 的 `session.synthetic` 归 C-3 subagent）。

### 6.4 验收结果

| 验收项 | 结果 | 证据 |
|---|---|---|
| 1. `prompt` 返回 `Session.Inbox.User`；同 id 重发返回同一项且列表只有一条；跨类型 → 409 | ✅ | `test_prompt_*`（路由 3 条）+ 存储层幂等/冲突 3 条 |
| 2. `inbox.list` 最旧在前；`cancel` 204 且 no-op 仍 204 | ✅ | `test_inbox_list_is_oldest_first`、`test_inbox_cancel_is_204_and_a_no_op_when_unavailable` |
| 3. `update {delivery}` → 204 并反映；非 pending → 409 `ConflictError` | ✅ | `test_inbox_update_changes_delivery_of_a_pending_item` |
| 4. 存量会话（旧 `input.*` 事件）仍正确投影 | ✅ | 既有 11 条投影测试原样保留并通过 + `test_legacy_and_new_events_project_together` |
| 5. 失败的运行 `outcome` 为 `failed` | ✅ **真实服务器验证** | `test_session_outcome.py` 2 条；真实 LLM 403 路径实测 `outcome=failed`、`run-state=errored`（不依赖有效订阅） |
| 6. 全量 / 类型 / 风格 / UI | ✅ | `2848 passed`，仅 2 个既有 `test_worktree` 失败；mypy 基线不变；ruff 全绿；Playwright 冒烟 8/8 |

真实服务器 15 项探针另覆盖：非法 `delivery` → 400、缺 `text` → 400、未知会话 → 404、跨站 `prompt` → 403、既有 `/api/sessions/{id}/inbox` 与 OpenCode 视图读写同一存储、事件按 `enqueued → enqueued → delivery.changed → cancelled → enqueued` 落盘。

新增测试 19 个（2829 → 2848）。

### 6.5 评审记录（`openspec/reports/c2a-review-report.md`，Request changes：1 Important + 1 Moderate + 1 Nit）

每条先对照 OpenCode 源码与设计验收核实，再修。

| # | 结论 | 处理 | 证据 / 测试 |
|---|---|---|---|
| C2a-1 跨会话复用 inbox 项 ID 未返回 409 | **fixed** | 契约原文（`groups/session.ts` `session.prompt` 的 `id` 注释）与设计验收 #1 都要求跨会话 409，实现只在会话内查重。**未采用报告建议的「每次扫事件」**（O(N) 且在每次带 id 的 prompt 热路径上）：迁移 14 新增 `inbox_items` 索引表，`item_id` 为主键；`EventStore.claim_inbox_item()` 借主键约束做**原子认领**，`enqueue` 先认领再写事件，写失败则 `release_inbox_item()` 补偿。索引是派生的：每次启动 `_backfill_inbox_items()` 从事件重建（`session.inbox.enqueued` / 存量 `input.queued` / `prompt.admitted` 的 `message_id`），所以迁移前就存在的会话同样受约束 | `test_id_reused_in_another_session_conflicts`、`test_claim_is_released_when_the_event_cannot_be_appended`、`test_index_is_backfilled_from_events_written_before_the_index`、路由 `test_prompt_id_reused_in_another_session_is_409` |
| C2a-2 `files` 元素形状不符 | **fixed + 登记** | 原实现 `[str(f) for f in files]` 会把 SDK 发来的 `FileAttachment` 对象字符串化存成垃圾。现改为**明确拒绝**非字符串元素（400 `InvalidRequestError`，`field: files`），而不是静默存错或静默忽略。**登记偏差**：CScode 的 `files` 只接受路径字符串；OpenCode 的 `FileAttachment`（inline base64 / uri）需要落盘与 blob 存储，归 C-14 | `test_prompt_rejects_attachment_objects_instead_of_storing_them`；真实探针：对象 → 400，路径字符串 → 200 且原样保留 |
| C2a-3 `interrupt` 缺 `resume` 查询参数 | **fixed** | 声明 `resume: bool \| None`，文档注明生效时点为 C-2b——不再依赖 FastAPI 忽略未知参数 | `test_interrupt_accepts_the_resume_query_parameter` |

**给 C-2b 的澄清**（评审提醒 2 的表述已过时）：`commit_revert()` 调用的 `InputInbox.clear()` 在 C-2a 之后**不再写 `input.cleared`**，而是逐项写 `session.inbox.cancelled`（§6.2 #2），所以「revert 清空 = 逐项 cancel」现在就是字面事实，2b 引入 delivered 语义后只需复核等价性。

#### 修复后的验证

| 项 | 结果 |
|---|---|
| 全量 pytest | `2855 passed, 2 failed, 8 skipped`（709s，进程干净退出）；2 败为既有 `test_worktree`；本轮新增 7 个测试 |
| mypy / ruff | 基线 27 不变；`src/` 全绿（`tests/test_session_input.py:36` 有 1 处既有的未使用变量，不在门槛内，未动） |
| 真实服务器 10 项探针 | 跨会话复用 → 409 `ConflictError`；所属会话重试 → 200 原文；另一会话 inbox 未受影响；附件对象 → 400；路径字符串 → 200；`interrupt?resume=true` → 200；**重启后复用仍 409**（迁移与启动回填生效）；`inbox_items` 行与 `idx_events_type` 均存在 |
