# C-1 Session 生命周期 — 设计（Design is Truth）

**迭代**: C-1 · **日期**: 2026-12-15 · **状态**: 实施中
**上游**: `docs/cscode-catchup-iteration-plan.md` §4 C-1 · **门禁**: `Task Approved` 2026-12-14（覆盖整份计划）
**参照**: `github/opencode-dev-12/packages/protocol/src/groups/session.ts`、`schema/src/session.ts` `session-revert.ts` `session-fork.ts` `session-metadata.ts` `session-stats.ts`

## 0. 现状核查（推翻/修正计划中的假设）

| 计划原文 | 核查结果 | 结论 |
|---|---|---|
| 「`GET /session/:id/stats`：消息数 / token / 工具调用数 / 时长」 | OpenCode 的 `session.stats` 是**跨会话聚合统计**（`from/to/project/timezone/tools` → `SessionStats.Info`：sessions/prompts/steps/tokens/cost/tools/activeDays/streak/activity/models），路径在 `/api/experimental/session/stats` | 按真实定义实现，不是单会话统计 |
| fork/revert 按 message 寻址 | CScode `Message.id` 全是 `None`，revert 按事件 `target_seq`；仅 `/messages` 端点用 `sha256(role:content:index)` 合成 ID | **需要事件级 message ID** 作为地基 |
| 「别名层不破坏现有 UI」 | web UI 的 `api.session.*`（7 个调用点，`lib/api.ts:90-96`）**运行时走的就是单数别名路径** + CScode 形状 | 单数路径不能直接改方言 → **方言拆分**（§2.1） |
| OpenCode 响应形状 | 成功 `{"data": …}`，变更 `204 NoContent`；CScode 返回裸对象 / `{"status":"ok"}` | OpenCode 方言路由按真实形状 |
| （差距分析 §4.3）「session_inbox 无独立表，内存队列，重启丢队列」 | **误判**：`core/session_input.py` `InputInbox` 是事件溯源的（`input.queued/processed/cancelled/cleared` 落 EventStore）；内存的是 `core/session_v2.py` 的 steer/queue 结构与 SSE 队列 | 回写差距分析；C-2 不要重做持久化 |
| 会话级模型切换 | `routes/sessions.py:341-352` 只写元数据；`app.py` `create_agent_v2(saved_config)` 不读会话状态 | 本迭代修复 |
| 运行中判定 | `SessionLockManager.try_lock()`（`app.py` chat_stream 用）与 `state.active_agent_tasks` | `session.active` / `SessionBusyError` 的依据 |
| token 用量 | `schema/events.py:164` LLM 事件带 `usage`，但 `app.py` `_llm_event_to_dict` 的 `Finish` 只落 `finish_reason` | 要做 stats 需先把 usage 落进事件 |

## 1. 目标

1. `fork` / `revert.stage|commit|clear` / `active` / `view` / `archived` / `stats` 端点，OpenCode 路径与形状
2. 单数路径 `/api/session/*` 成为完整的 OpenCode 方言（信封、204、错误 tag、参数名）
3. 会话级 `switchModel` 对推理真实生效
4. 为 C-2（inbox 语义）、C-19（未读点）铺路：message ID、`time.viewed`、`parentID`

## 2. 设计

### 2.1 方言拆分（关键决策）

| 路径族 | 方言 | 消费者 |
|---|---|---|
| `/api/sessions/*`（复数）+ 其他既有端点 | **CScode 方言**，永久保留，形状不变 | 现有 web UI（本迭代把 `api.session.*` 从单数别名切到复数）、UAT 脚本 |
| `/api/session/*`（单数）中**存在于 OpenCode `session` 组的端点** | **OpenCode 方言**：`{data: …}` 信封 / 204 / `_tag` 错误 / `sessionID` 参数名 | OpenCode SDK 调用方 |
| `/api/session/*` 中 CScode 独有子资源（inbox、instruction、run-state、reminders…） | CScode 方言（扩展），不变 | — |

机制：新路由器 `server/routes/opencode_session.py`（`oc_session_router`，prefix `/api`）声明 OpenCode 端点；`_register_session_aliases()` 跳过已被它占用的 `(path, method)`，避免同路径两套形状。

UI 切换：`web/src/lib/api.ts` 的 `session` 块改用 `ENDPOINTS.*Session*`（复数键），删除 `MANUAL_ENDPOINTS` 里的 `*Alias` 条目；`tsc`/`build`/Playwright 冒烟验证行为不变。

### 2.2 事件级 message ID（地基）

- `prompt.admitted` / `text.ended` 事件 `data` 新增 `message_id`（`msg_<12hex>`），在所有追加这两类事件的位置生成（`SessionV2.prompt` / `add_text`、`app.py` 的 `on_event` 持久化与 `_project_events` 调用点）。
- 投影：`Message.id = data["message_id"]`；**存量事件无此字段** → 确定性回退 `msg_` + `sha1(f"{session_id}:{seq}")[:16]`，保证旧会话也有稳定 ID。
- 投影同时维护 `msg_seqs`（已有）→ `messageID → seq` 映射，供 fork 截断与 revert 边界使用。

### 2.3 会话状态扩展（事件溯源）

| 状态 | 事件 | 说明 |
|---|---|---|
| `parent_id` + `fork` 边界 | `session.created` data 增加 `parent_id`、`fork: {sessionID, boundary: {type, messageID}}` | 子会话由 fork 创建时写入 |
| `metadata: dict[str, Json]` | `session.created` / `session.updated` 的 `metadata` | OpenCode `Session.Metadata = Record<string, Json>` |
| `archived_at` | `session.archived` / `session.unarchived` | `time.archived` = 事件时间；重复操作 no-op |
| `viewed_at` | `session.viewed {idle}` | `time.viewed` = 事件时间；payload 的 `idle` 记录观察到的 idle 边界 |
| `time.busy` / `time.idle` / `outcome` | 由 `session.run_started` / `run_stopped|run_errored|run_completed` 投影 | completed→`succeeded`，stopped→`interrupted`，errored→`failed` |
| staged revert | `session.revert.staged {messageID}` / `session.revert.cleared`；commit 复用既有 `session.reverted {target_seq}` | `Session.Info.revert` 暴露 staged 边界 |

`SessionV2` 新增方法：`create(..., parent_id="", fork_boundary=None, metadata=None)`、`set_archived(bool)`、`mark_viewed(idle_ms)`、`fork(before: str | None)`、`stage_revert(message_id)`、`commit_revert()`、`clear_revert()`、`find_message(message_id) -> (index, seq) | None`。

**commit 语义**：`revert(target_seq)` + 取消该会话所有 pending inbox 项（`InputInbox.clear()`）。pending 项必然晚于边界消息，所以「清空 pending」等价于 OpenCode v2.5.1 的「在回退点截断排队/steer 的 prompt」。

### 2.4 模型切换生效

- `chat_stream` / `_handle_chat`：加载会话后若 `state.model` 与全局配置不同，用 `dataclasses.replace(saved_config, model=state.model, provider=state.provider)` 建 agent。
- OpenCode 路由 `POST /api/session/{sessionID}/model {model: "providerID/modelID[#variant]"}`：解析出 provider + model 一起写入（现有 `switch_model` 只写 model、provider 仅打日志）。
- `Session.Info.model` 输出 `"{provider}/{model}"`。

### 2.5 端点（OpenCode 方言）

| 方法 路径 | 请求 | 成功 | 错误 |
|---|---|---|---|
| `GET /api/session` | query `limit`（默认 50）`search` `archived` `cursor`（不透明 offset 游标）；`directory`/`subpath` 本迭代忽略（登记） | `{data: [Info], cursor: {next?}}` | `InvalidCursorError` `InvalidRequestError` |
| `POST /api/session` | `{id?, parentID?, title?, agent?, model?, location?, metadata?, permissions?}`；`id` 已存在则原样返回 | `{data: Info}` | `SessionNotFoundError`（parentID 不存在） |
| `GET /api/session/active` | — | `{data: {sid: {type: "running"}}}` | — |
| `GET /api/session/{sessionID}` | — | `{data: Info}` | `SessionNotFoundError` |
| `PATCH /api/session/{sessionID}` | `{title?, metadata?, archived?}`（`permissions` 本迭代忽略，登记） | 204 | `SessionNotFoundError` |
| `DELETE /api/session/{sessionID}` | — | 204；连同子会话 | `SessionNotFoundError` |
| `POST /api/session/{sessionID}/model` | `{model: Model.Ref}` | 204 | `SessionNotFoundError` |
| `POST /api/session/{sessionID}/agent` | `{agent}` | 204 | `SessionNotFoundError` |
| `POST /api/session/{sessionID}/fork` | `{before?: messageID}` | `{data: Info}` | `SessionNotFoundError` `MessageNotFoundError` `InvalidRequestError` |
| `POST /api/session/{sessionID}/revert/stage` | `{messageID, files?}` | `{data: Revert}`；`files: true` → 400（文件回退未实现，不静默忽略） | `MessageNotFoundError` `SessionNotFoundError` `SessionBusyError` |
| `POST /api/session/{sessionID}/revert/commit` | — | 204 | `SessionNotFoundError` `SessionBusyError` |
| `DELETE /api/session/{sessionID}/revert` | — | 204 | `SessionNotFoundError` `SessionBusyError` |
| `POST /api/session/{sessionID}/view` | `{idle: 毫秒}` | 204 | `SessionNotFoundError` |
| `GET /api/experimental/session/stats` | query `from` `to` `project` `timezone` `tools`（none/summary/detail） | `{data: SessionStats.Info}` | `InvalidRequestError` |

`Session.Info` 映射（`PublicSessionInfo`）：`id` `parentID?` `fork?` `projectID`（= workspace_id，无则空串… 登记偏差：OpenCode 必填）`agent?` `model?` `cost`（恒 0，无定价数据，登记）`tokens`（从事件 `usage` 聚合；存量事件为 0）`outcome?` `time{created,updated,busy?,idle?,viewed?,archived?}`（毫秒）`title?` `location`（`{type:"local", directory: cwd}`；CScode 无 Location 概念，登记）`metadata?` `revert?`。

为让 `tokens` 可聚合：`_llm_event_to_dict` 的 `Finish` 分支把 `usage`（若有）写入 `complete` 事件并加入 `PERSIST_EVENT_TYPES`。

### 2.6 stats 聚合

从 `events` 表聚合（`created_at` 在 `[from, to)`）：`sessions` = `session.created` 数；`prompts` = `prompt.admitted`；`steps` = `step.started`；`tokens` = 各 `complete.usage` 之和（映射 `prompt_tokens→input` `completion_tokens→output`，其余 0）；`cost` = 0；`tools` = `tool.success`/`tool.failed` 计数（detail 模式按 `data.name` 分组，`durationP50` 无数据省略）；`subagents` = 0（C-3 前）；`activeDays`/`streak`/`activity` 按 `timezone`（默认 UTC）分组；`models` 按 `provider/model` 分组。

## 3. 变更文件

| 文件 | 动作 |
|---|---|
| `src/cscode/core/session.py` | `SessionState` 扩展字段；projector 新事件；`SessionV2` 新方法；`create` 新参数；message_id |
| `src/cscode/server/app.py` | `_register_session_aliases` 跳过 OpenCode 端点；挂载 `oc_session_router`；usage 持久化；会话模型覆盖 |
| `src/cscode/server/routes/opencode_session.py` | 新增：OpenCode 方言路由 + `to_session_info` 映射 |
| `src/cscode/server/session_stats.py` | 新增：stats 聚合 |
| `src/cscode/server/errors.py` | 扩展：`MessageNotFoundError`（sessionID+messageID）、`SessionBusyError`（409）、`InvalidCursorError` |
| `src/cscode/web/src/lib/api.ts` `lib/api/generated/endpoints.ts` | UI 切到复数端点 |
| `tests/test_session_lifecycle.py` `tests/test_opencode_session_routes.py` `tests/test_session_stats.py` | 新增（TDD） |
| `docs/opencode-v2-gap-analysis.md` | 回写：InputInbox 持久化误判 |

## 4. 验收（可实测）

1. `GET /api/session/{id}` 返回 `{data: {...}}`，字段含 `id` `projectID` `time.created`；`GET /api/sessions/{id}` 仍为裸对象（UI 不受影响）
2. fork：`POST .../fork`（无 `before`）后子会话 `parentID` = 父 id，消息与父一致；带 `before` 时只复制该消息之前的消息；子会话可独立追加消息不影响父
3. revert：`stage` 返回 `{data: {messageID}}`；`commit` 后 `GET /api/sessions/{id}/messages` 不含被回退消息，`GET .../inbox` pending 为空；`clear` 后 `Info.revert` 消失；运行中（持锁）时 409 `SessionBusyError`
4. `PATCH {archived: true}` → 204，`Info.time.archived` 出现；`GET /api/session?archived=true` 只返回它；重复 PATCH no-op
5. `POST .../view {idle}` → 204，`Info.time.viewed` 出现
6. `GET /api/session/active`：chat 运行中返回 `{sid: {type:"running"}}`，空闲时不含
7. 模型切换：`POST .../model {model: "p/m"}` 后发起 chat，日志/agent 使用 `p/m`（单测以 mock agent 工厂断言）
8. stats：sqlite 直查计数与响应一致
9. 全量 `pytest`/`mypy`/`ruff`；web `tsc` + `build`；Playwright 冒烟（会话列表/新建/重命名/删除/导出/消息）
10. 真实 LLM 链路：**阻塞**（Token Plan 过期），标注未验证

---

## 5. 实施记录（2026-12-15 回写，以本节为准）

### 5.1 实施中修正的设计点

| # | 原设计 | 实际 | 原因（证据） |
|---|---|---|---|
| 1 | 无 `before` 的 fork 不记 `fork` | 记为 `{type: "through", messageID: 末条}` | OpenCode `Info.fork.boundary` 为必填；「不传 before」语义即复制到最后一条 |
| 2 | commit 时逐个取消边界之后的 inbox 项 | `InputInbox.clear()`（先 `reload()`） | pending 项必然晚于任何已成形消息，「清空 pending」严格等价于「截断边界之后的排队项」；`clear()` 依赖先 `reload()`（新实例 pending 为空） |
| 3 | `models` 按 `session.created` 的模型分组 | 按会话**当前**模型（投影状态） | 会话可 `switchModel`；按创建时模型归因会把切换后的活动算到旧模型上（stats 测试暴露） |
| 4 | stats `from > to` 抛 `ValueError` | 路由捕获 → 400 `InvalidRequestError` | 未捕获会变 500 |
| 5 | `ApiError`（携带明确 tag + 字段） | 新增于 `server/errors.py` | `MessageNotFoundError` 需带 `messageID`、`SessionBusyError` 为 409——按路径分派做不到 |
| 6 | C-0 的 `test_server_compat` 4 条断言 | 按方言拆分更新 | 单数路径按设计改为 OpenCode 方言，「别名与复数路径逐字节相同」不再成立；复数路径的 `{sessionID}` 别名与 CScode 独有子资源仍由 C-0 别名层覆盖 |

### 5.2 UI 切换

`web/src/lib/api.ts` 的 `api.session` 改用复数端点 `ENDPOINTS.*Session*`；`lib/api/generated/endpoints.ts` 与 `scripts/gen_api.py` 的 MANUAL 段删除 7 个 `*Alias` 条目（否则重新生成会把单数路径带回 legacy 调用）。`tests/test_gen_api.py` 幂等性 16 过；`tsc --noEmit` 0 错误；`vite build` 成功；Playwright 真实浏览器冒烟 8/8（侧栏渲染、新建、重命名、选中后消息区、导出下载、删除、刷新、**全程 0 次调用单数路径**）。

### 5.3 登记的偏差（OpenCode 有、CScode 暂无，均在响应中以安全默认值出现）

| 字段 / 参数 | 现状 | 归属 |
|---|---|---|
| `Info.cost`、stats `cost`、`ModelUsage.cost` | 恒 0（无定价数据） | C-16（models.dev） |
| stats `subagents` | 恒 0 | C-3 |
| stats `models` 的逐步模型归因 | 按会话当前模型 | 需逐步记录模型，随 C-3/C-5 |
| `session.create` 的 `location` / `permissions`、`session.list` 的 `directory` / `subpath` | 接受但忽略 | C-18（Location 作用域）、C-13（权限） |
| `Info.location.directory` | 服务器 cwd | C-18 |
| `revert.stage` 的 `files: true` | 400 拒绝（不静默忽略） | C-16（VCS / snapshot） |
| `Info.tokens` | 仅统计 C-1 之后落盘的 `complete.usage`；存量事件为 0 | 存量数据无法补 |

### 5.4 顺带修复的既有问题

- **会话级模型切换对推理不生效**（C-0 发现）：新增 `app._config_for_session()`，`chat_stream` / `_handle_chat` 建 agent 前叠加会话的 provider/model；OpenCode 路由 `POST /session/{id}/model` 解析 `providerID/modelID` 并一起写入（旧端点只写 model、provider 仅打日志）。
- `SessionInfo.tokens` / `session.stats` 的数据来源：`complete` 事件加入 `PERSIST_EVENT_TYPES`，`Finish` 事件携带 `usage` 落盘（之前 token 用量从未持久化）。

### 5.5 `[Pre-existing]` 观察（未改）

- `SessionProjector.project` 对 `tool.success` / `tool.failed` 打 `Unknown event type` 警告并忽略（服务端会持久化这两类事件，核心投影却不认识）。
- `scripts/gen_api.py` 的 MANUAL 段是硬编码在生成器里的，「手工补录」实际要改两处才能保持幂等。
- **运行失败仍记 `outcome: succeeded`**：`chat_stream` 在发出 `error` 事件（如 LLM 403）后仍调用 `mark_run_complete()`（真实服务器实测：事件序 `error → step.ended → session.run_completed`）。OpenCode 会记 `failed`。投影只是如实反映事件，根因在 `app.py` 的收尾逻辑，归 C-2（inbox / 执行语义）。

### 5.6 验收结果

| 验收项 | 结果 | 证据 |
|---|---|---|
| 1. `GET /api/session/{id}` 为 `{data}`，`/api/sessions/{id}` 仍为裸对象 | ✅ | `test_create_and_get_use_data_envelope`、`test_legacy_plural_route_keeps_cscode_shape` |
| 2. fork：`parentID`、历史一致、`before` 截断、子会话独立 | ✅ | `test_fork_*`（路由 3 条 + 核心 4 条） |
| 3. revert：stage / commit 截断 + inbox 清空 / clear / 运行中 409 / `files:true` 400 | ✅ | `test_revert_*`（路由 5 条 + 核心 3 条） |
| 4. `PATCH {archived}` → 204，`time.archived`，列表过滤，重复 no-op | ✅ | `test_patch_archive_*`、`test_list_filters_by_archive_state_and_search` |
| 5. `view` → 204，`time.viewed` | ✅ | `test_view_records_viewed_time` |
| 6. `GET /api/session/active` | ✅ | `test_active_lists_only_running_sessions` |
| 7. 模型切换对推理生效 | ✅（单测） | `test_session_model_override.py`；真实 LLM 链路未验证（阻塞） |
| 8. stats 与 sqlite 直查一致 | ✅ | `test_stats_match_direct_sql_counts` |
| 9. 全量 pytest / mypy / ruff；web tsc + build；Playwright 冒烟 | ✅ | 全量 `2805 passed`，仅 2 个既有 `test_worktree` 失败（HEAD 基线同样失败）；mypy 基线 27 不变、改动文件 0 新增；ruff 全绿；Playwright 8/8 |
| 10. 真实 LLM 链路 | ⛔ 未验证 | Token Plan 订阅过期（用户指示暂不处理）；LLM 调用前的链路（`prompt.admitted` 带 `message_id`、`Info.time.busy/idle`）已在真实服务器验证 |

新增测试 62 个（2743 → 2805）。

---

## 6. 评审修复记录

### 6.1 第 2 轮（`openspec/reports/c1-continuation-review-report.md`，Request changes）

每条先对照 `opencode-dev-12` 源码核实再修。

| # | 结论 | 处理 | 证据 / 测试 |
|---|---|---|---|
| C1-1 删除不递归、不检查运行中 | **fixed** | `_descendants()` 用一次 `session.created` 扫描建 parent→children 树后 BFS；删除前 `_interrupt_and_wait()` 按 `/sessions/{id}/stop` 的方式取消运行任务并等待锁释放，仍忙则 409 `SessionBusyError`；叶子优先删除 | `test_delete_removes_the_whole_fork_tree`（fork 的 fork）、`test_delete_of_busy_descendant_is_rejected` |
| C1-2 detail `usage` 缺 `unfinished` | **fixed** | 逐工具输出 `unfinished`。实现时发现 `tool.called` **每次调用发 2 条**（args 开始 + 结束），不能数事件，按 `(会话, tool_call_id)` 集合差计算；只按 id 会让不同会话的同名 id 互相抵消 | `test_detail_usage_has_unfinished_and_counts_calls_by_id` |
| C1-3 `streak` 语义 | **fixed** | 改为区间内最长连续活跃段 | `test_streak_is_the_longest_run_of_active_days` |
| C1-4 `sessions` 口径 | **fixed**（选择对齐而非登记） | 改为区间内有事件的 distinct 聚合数 | `test_sessions_counts_distinct_sessions_active_in_range` |
| C1-5 缺 `order` | **fixed** | `order: asc \| desc`，默认 desc；非法值 422 | `test_list_order_parameter` |
| C1-6 `models` 逐会话全量重放 | **fixed** | 从 `session.created` / `session.updated` 事件按 seq 折叠出当前 provider/model，不再 `SessionV2.load`；`compute_session_stats` 去掉 `event_store` 参数。注意 `update_metadata(model=…)` 可只带 model，需按字段分别维护 | 既有 stats 测试 |

### 6.2 第 3 轮（`openspec/reports/foundation-security-review-addendum.md`，地基 + 安全专项）

| # | 结论 | 处理 | 证据 / 测试 |
|---|---|---|---|
| F-1 `read()` 默认 limit=1000 静默截断 | **fixed** | 在 `EventStore.read()` 内部翻页直到取尽，`limit` 仅为页大小——33 个调用点无一传显式 `limit`，改一处即覆盖全部投影路径 | `tests/test_event_store_read.py`（2500 事件、`after_seq`、1001 事件的会话投影） |
| F-2 无跨站请求防御、CORS 全开带凭据 | **fixed（安全红线）** | 新增 `server/request_site.py`，逐条移植 OpenCode `request-site.ts` + `cors.ts`：`Sec-Fetch-Site` 为 cross-site/same-site 且（navigate 模式 或 Origin 不在白名单）时拒绝 `/api/*`；无 Sec-Fetch 头的 CLI/TUI/SDK 与同源请求放行。作为**最外层**中间件注册。CORS 从 `["*"]` + credentials 改为白名单正则（loopback / tauri renderer / `oc://renderer` / 配置项）。**驳回一项**：OpenCode 额外信任 `https://*.opencode.ai`（它自己的站点），CScode 没有第一方站点，照搬等于让 opencode.ai 的页面驱动本地 agent，改为 `CSCODE_CORS_ORIGINS` 环境变量 | `tests/test_request_site.py` 14 条；真实服务器 8 项探针（三种攻击形态 403 且未创建会话；桌面端同源 / 无头客户端 200；CORS 不回显 evil.com）；Playwright 冒烟 8/8 |
| F-3 `localhost_only` 的 403 是旧形状 | **fixed** | `errors.forbidden_body()`，两处中间件共用 | `test_forbidden_body_helper_matches_opencode_shape` |

移植前的兼容性核查（决定「严格移植不会打断现有客户端」）：桌面端窗口直接加载 `http://127.0.0.1:{port}`（`desktop/src-tauri/src/lib.rs:520-524`）且 UI 用相对路径 → 同源；vite dev 经代理 → 同源。实测证实。

### 6.3 修复过程中新发现的既有问题（未改，登记）

- **失败的异步测试会让 pytest 进程退不出去**：aiosqlite 的工作线程是非 daemon 的，靠 `Connection.__del__` 在事件循环存活时安排关闭；用例失败时 pytest 保留 traceback → 帧 → 局部变量 → 连接，活到解释器关闭时已无事件循环。本迭代新增的 3 个 fixture 已改为 teardown 里 `await db.close()`；既有的 `test_acp_server.py` `test_permissions_api.py` `test_permission_tristate.py` `test_sharing.py` 等同样不关连接，失败时会挂住整个测试进程（之前被误判为「测试超时」）。
