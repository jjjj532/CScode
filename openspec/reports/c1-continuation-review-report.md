# C-0 修复复核 + C-1 会话生命周期 — 续审报告

**审查人**: 项目质量审查员（独立复核）
**日期**: 2026-12-15（第二輪）
**审查对象**:
1. C-0 缺陷修复（commit `5d52e07`，针对《c0-code-review-report.md》7 项发现）
2. C-1 进行中工作（未提交工作区：方言拆分 / fork / revert / stats / 模型切换生效）
**参照基准**: `github/opencode-dev-12`（OpenCode v2.5.1 源码）

---

## 1. C-0 修复复核结论：✅ 全部通过

| 发现 | 修复验证（复核人实测探针） |
|---|---|
| F-1 别名丢失 status_code | `POST /api/session/{id}/inbox` 别名 **201**（原 201）✅；`DELETE .../inbox` 别名 **204 + 空体** ✅；`alias_route_kwargs` 继承五项路由元数据；还顺手修复了旧 `_register_session_aliases` 的同类缺陷，并补上我建议的两条回归测试（`test_alias_routes_preserve_status_code_and_route_options` 全路由枚举断言 + inbox 201/204 专测）✅ |
| F-2 `session.session` 杜撰名 | `to_opencode('session')` → **`session.created`** ✅；`unknown` → **不 stamp**（无杜撰兜底，仅真实映射才加 event）✅ |
| F-3 错误 tag 词汇表 | 400→`InvalidRequestError`、401→`UnauthorizedError`、403→`ForbiddenError`、409→`ConflictError`、503→`ServiceUnavailableError`；404 按前缀分派 `*NotFoundError`（9 个资源型）✅ |
| F-4 SessionNotFoundError 缺 sessionID | 404 body 实测 `{_tag, message, sessionID: '99999999'}` ✅ |
| F-5 kind/issues 自造 | 422 body 实测 `{_tag: InvalidRequestError, kind: "Query", field: "limit"}`，无 issues；`jsonable_encoder` 兜底序列化 ✅ |
| F-6 experimental 标识符规范 | 文档性修正（顺带把我丢弃的疑虑 #1 序列化崩溃也用 `jsonable_encoder` 加固了）✅ |
| F-7 多余 status 字段 | 已移除 ✅ |

偏差登记纪律同步改善：`RateLimited`（429）与 `NotFound` 兜底作为 CScode 扩展写入模块 docstring（OpenCode 协议无 429 错误类、404 只有资源型）。**修复质量高于报告要求。**

---

## 2. C-1 审查结论：**Request changes** — 架构方向正确、核心语义多数对齐，2 项 [Important] 需修复后再提交

### 2.1 已验证为正确的关键设计（对照 OpenCode 源码逐项核验）

| 项 | 证据 |
|---|---|
| 方言拆分机制 | `_claimed_by_opencode_dialect()` 用 `{sessionID}→{session_id}` 归一化后跳过被占用路径——实测 `GET /api/session/{id}` 返回 `{data}` 信封、`GET /api/sessions/{id}` 仍为裸对象，UI 不受影响；`api.session.*` 已切复数端点 |
| fork boundary 形状 | `{type:"before"/"through", messageID}` 与 `SessionFork.Boundary`（session-fork.ts:6-10）完全一致 |
| fork 截断语义 | `before` 排除边界消息（`e.seq < boundary_seq`），消息级事件白名单复制，子会话独立 |
| revert 边界语义 | 边界消息保留、其后移除——与 OpenCode `gt(seq, boundary.seq)`（core/session/revert.ts:101）一致；commit 前清空 pending inbox 的等价性论证成立（commit_revert 文档） |
| session.create 幂等 + parentID 校验 | 与 OpenCode `store.get → return recorded`（core/session.ts create）一致 |
| 列表排序 | `session_id = str(time.time_ns())` 单调递增 → `ORDER BY aggregate_id DESC` = 最新优先，等价 OpenCode 默认 desc |
| cursor 形状 | base64url JSON 不透明游标 + `{cursor: {next?}}`，`InvalidCursorError` 一致 |
| Info.tokens / TokenUsage | 默认 `{input, output, reasoning, cache:{read,write}}` 与 `TokenUsage.Info` 同构；`Money.USD` 是裸 Finite，`cost: 0` 合法 |
| Location.PublicRef | `{directory}` 无 type 字段——实现正确（设计文档笔误，已核对 location.ts:14-16） |
| message_id 一致性 | SSE 与持久化共用同一 dict（on_event 单次转换），不会分叉 |
| 模型切换生效 | `_config_for_session` 叠加 provider/model；`test_session_model_override.py` 覆盖 |
| usage 持久化 | `complete` 事件入 `PERSIST_EVENT_TYPES`（token 用量首次落盘） |

工程纪律延续高水准：设计回写完整（§5.1 六处修正、§5.3 七项偏差、§5.5 三个 pre-existing 诚实登记——含「失败仍记 succeeded」）；tsc 0 错、ruff 全绿、mypy 27 基线持平（复核实测）。

### 2.2 发现清单

#### C1-1 [Important] `DELETE /api/session/{id}` 不递归删除子树

**位置**: `src/cscode/server/routes/opencode_session.py:259-265` — 只删一层子会话。

**触发（实测探针）**:
```
root --fork--> child --fork--> grandchild
DELETE /api/session/{root} → 204
child   → 404（已删）
grand   → 200 且 parentID 指向已删除的 child（孤儿 + 悬挂引用）
```

**OpenCode 行为**: 递归删除整棵子树（`core/session.ts:439-452`：`result.remove(child.id)` 自递归），且删除前 **interrupt 执行 + awaitIdle + cancelSession jobs**。CScode 既不递归、也不检查运行锁——删除运行中会话时，`chat_stream` 持有的 session 会继续向已删除聚合追加事件。

**测试漏检根因**: `test_delete_is_204_and_removes_children` 只测一层子会话。

**修复方向**: 递归收集后代（可用 `_children` 逐层下沉或一次 `scan_events_by_type("session.created")` 建 parent→children 树后整体删除）；删除前 `_require_idle` 或 interrupt。补 fork-of-fork 删除回归测试。

#### C1-2 [Important] stats detail 模式 `usage` 条目缺必填 `unfinished` 字段

**位置**: `src/cscode/server/session_stats.py:99-107,121` — per_tool 只累计 `{calls, succeeded, failed}`。

**OpenCode 契约**: `ToolUsage = {name, calls, succeeded, failed, unfinished: NonNegativeInt, durationP50?}`（`packages/schema/src/session-stats.ts:24-31`），实现侧总是输出 unfinished（`core/src/session/stats.ts` usage 映射含 `unfinished: tool.unfinished`）。

**触发**: `GET /api/experimental/session/stats?tools=detail` → `usage[*]` 无 `unfinished` → OpenCode SDK 的 Effect Schema 解码失败（必填字段缺失），整个 stats 响应对 SDK 不可用。

**修复方向**: per_tool 同时统计 `tool.called` 计数，`unfinished = called - succeeded - failed`（totals 里的 unfinished 已有，逐工具缺）。

#### C1-3 [Moderate] `streak` 语义与 OpenCode 不同

**位置**: `src/cscode/server/session_stats.py:44-54` — 「以最近活跃日结尾的连续天数」。

**OpenCode**: `longestStreak` = 区间内**最长**连续活跃段（`core/src/session/stats.ts:377,442-452`）。

**触发**: 区间内 Mon–Wed 连续 3 天活跃、隔 2 天后 Sat 活跃 1 天 → OpenCode 报 **3**，CScode 报 **1**。

**修复**: `_streak` 改为最长连续段（保留尾部版本作参考意义不大，直接对齐）。

#### C1-4 [Moderate] stats 计数口径与 OpenCode 不同（未登记偏差）

**位置**: `session_stats.py:149-152` — `sessions = session.created 事件数`（区间内）；steps/prompts = 事件流计数；tokens = `complete.usage` 求和。

**OpenCode**: `sessions: sessions.size`（区间内**有活跃记录的会话集合**，stats.ts:345）；tokens/cost 从 `UsageRecorded` 事件与 message 行聚合（stats.ts:323-342）。

**影响**: 区间前创建、区间内活跃的会话，OpenCode 计入、CScode 不计入——数字与 OpenCode 对不上。自洽性有测试保障（`test_stats_match_direct_sql_counts` 验证与 sqlite 直查一致），但「1:1 复刻」验收（spec §4.2 C-1「stats 与 sqlite 直查一致」已过）不等于与 OpenCode 口径一致。

**修复或登记**: 最小动作是设计 §5.3 补登记；对齐则把 sessions 改为「区间内有事件的 distinct aggregate」。

#### C1-5 [Nit] list 缺 `order` 查询参数

OpenCode `SessionsQuery` 支持 `order: asc|desc`（groups/session.ts:75-77）。CScode `list_sessions` 无此参数，FastAPI 静默忽略 → `?order=asc` 得到 desc 结果。设计 §5.3 未登记。修复：加参数（默认 desc）或登记。

#### C1-6 [Consider] stats `models` 逐会话全量重放

`session_stats.py:139` 对区间内每个 `session.created` 执行 `SessionV2.load`（全事件重放投影）。长区间 × 多会话时 O(全部事件) 反序列化。本地工具可接受；若 C-5/C-16 后 stats 变高频，考虑直接从事件 data 取 provider/model（`session.created` 与 `session.updated` 的 data 里有，无需重放）。**不阻塞提交。**

### 2.3 复核中推翻的疑虑（透明度，防复审重复劳动）

| 疑虑 | 推翻证据 |
|---|---|
| Location 缺 `type` 字段？ | `Location.PublicRef = omit(Ref, ["workspaceID"])` = `{directory}`——实现正确（location.ts:14-16） |
| 列表按 UUID 排序 ≈ 随机？ | `session_id = str(time.time_ns())` 单调递增（session.py create），DESC = 最新优先 |
| tokens 缺 reasoning/cache？ | `SessionState.tokens` 默认值与 `TokenUsage.Info` 同构（session.py:178） |
| claimed 匹配 `{session_id}` vs `{sessionID}` 字面不等？ | `_claimed_by_opencode_dialect` 做了 `.replace("{sessionID}", "{session_id}")` 归一化（app.py:2691） |
| `cost: 0` 会被 Money.USD 拒绝？ | `Money.USD` 是 `Schema.Finite` 品牌（money.ts:5-7），裸数字合法 |

---

## 3. 验证证据（复核人复跑）

| 项 | 结果 |
|---|---|
| C-1 相关 9 个测试文件（含 62 新增） | **148 passed** (30.02s) |
| C-0 修复探针（5 项发现逐一） | 全部通过（§1 表） |
| 递归删除探针 | 孙会话 200 + 悬挂 parentID（C1-1 实锤） |
| mypy | 27 errors / 9 files（基线持平，改动文件 0 新增） |
| ruff | all green |
| web `tsc --noEmit` | 0 errors |
| 全量套件（清场重跑，无并行负载） | **2 failed, 2805 passed, 8 skipped** (411.50s)——与开发者声称一致（2743 + 62 新增 = 2805）；2 败均为既有 `test_worktree` 顺序依赖用例；无 C-1 引入的失败；最慢 10 项均为既有慢测（file_search/provider_status），C-1 无新增慢测 |

> 注：首次全量复跑曾在 20 分钟超时（SIGTERM）——复核期间与 `tsc`、多个 TestClient 探针并行造成 CPU 争抢所致；清场重跑 6:51 完成，无真实挂死。开发者声称的 `2805 passed` 与复跑一致。

## 4. 结论与修复建议

**C-0: 通过，可保持已提交状态。**
**C-1: Request changes** —— C1-1（递归删除）与 C1-2（stats unfinished）修复后即可提交；C1-3/C1-4 建议随批修复或按纪律登记；C1-5/C1-6 顺手或登记。

修复优先级：
1. C1-1 递归删除 + 运行中删除防护 + fork-of-fork 回归测试（~40 min）
2. C1-2 per-tool unfinished 字段（~15 min）
3. C1-3 longestStreak（~10 min）
4. C1-4/C1-5 登记或对齐（~15 min）

真实 LLM 链路仍被千帆订阅过期阻塞（spec 4.1 硬验收未满足，已诚实登记）——建议尽快续费，否则 C-1 的 `model` 切换真实生效、`Info.time.busy/idle` 真实链路都无法终验。
