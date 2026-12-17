# C-2a Inbox 数据模型与端点 — 进行中工作审查

**审查人**: 项目质量审查员（独立复核）
**日期**: 2026-12-17
**审查对象**: 未提交工作区（`session_input.py` 模型升级 268 行 / `opencode_session.py` 新端点 92 行 / `app.py` outcome 修复 + 路由归一 / 3 个测试文件 +539 行）
**参照**: `docs/plans/c-2-inbox-design.md`（设计已审查通过）+ `github/opencode-dev-12` 源码

---

## 结论：**Request changes** — 1 项 [Important] 契约违背需修复，其余实现质量高

## 1. 已验证为正确的部分（对照设计与 OpenCode 源码）

| 项 | 证据 |
|---|---|
| 事件模型升级 | `session.inbox.enqueued/delivered/cancelled/delivery.changed` + `input.processed`（CScode 内部结算）；**旧 `input.*` 事件名只读兼容**（投影同时识别，存量会话队列不丢）——探针 + 单测确认 |
| 幂等准入（会话内） | 探针：同 id 重发 → 200 返回原项（text 保留 "hello"，重发文本被忽略），pending 数不变；`admitted` 字典在投递后仍保留（重试幂等跨投递状态）✓ |
| to_info 形状 | `{id, sessionID, time: {created}, type, payload: {text, files?, metadata?}, delivery}` ≡ OpenCode `Session.Inbox.User` ✓ |
| delivery 语义 | steer 默认（OpenCode "Sending defaults to steer" 原文一致）；PATCH 改 delivery → 204 + 列表反映 ✓ 探针 |
| cancel no-op | 不可用项 DELETE → 204（OpenCode "Unavailable items are a no-op"）✓ 探针 |
| PATCH 冲突 | 取消后再 PATCH → 409 ConflictError ✓（测试 :395） |
| **outcome 修复** | `run_error` 从 error 事件收集，`mark_run_error` 替代盲目的 `mark_run_complete()`（app.py:1055-1061）——C-1 登记的「失败仍记 succeeded」正式修复，配 `test_session_outcome.py` ✓ |
| **路由冲突归一** | `_route_shape()` 通配化全部 `{param}`（旧实现只替换 `{sessionID}`——新增 `{inboxID}` vs `{input_id}` 必漏）✓ 我验证了新旧路径族的 claimed 匹配 |
| legacy 兼容 | `POST /api/sessions/{id}/inbox`（CScode 方言）不经改动继续工作——`enqueue` 新参数全部 keyword-only 带默认值 |
| 测试 | 145 passed（含 6 个相关文件）；mypy 触碰文件 0 错；ruff 全绿 |

## 2. 发现

### C2a-1 [Important] 跨会话复用 inbox 项 ID 未按契约返回 409

**位置**: `src/cscode/core/session_input.py` enqueue() — 幂等检查只查**本会话**的 `admitted` 字典。

**触发（实测探针）**:
```
s1: POST /api/session/{s1}/prompt {text, id: "msg_x1"} → 200
s2: POST /api/session/{s2}/prompt {text, id: "msg_x1"} → 200   ← 应为 409 ConflictError
```

**契约**: 设计 §2a-2 与验收 #1 明确「同 id 用于另一会话 → 409」；OpenCode schema 原文（groups/session.ts:386-389）："Reusing it in another session or for another kind of item fails with 409"。OpenCode 靠消息 ID 全局唯一实现；CScode 事件溯源模型下 id 只在聚合内查重。

**影响**: OpenCode SDK 的重试协议依赖 409 侦测误用；跨会话复用会静默创建两个同 id 项，投递后产生两条同 ID 消息（message_id 冲突）。

**测试漏检根因**: `test_opencode_session_routes.py:395` 的 409 断言只覆盖「取消后 PATCH」，无跨会话用例。

**修复方向**: enqueue 前全局查重——`scan_events_by_type("session.inbox.enqueued")` 检查 `data.id`（本地规模可接受），或维护 `inbox_items` 全局索引表；补跨会话回归测试。

### C2a-2 [Moderate] prompt 的 `files` 元素形状与 OpenCode 不符（未登记偏差）

**契约**: OpenCode `Prompt.files = Array(FileAttachment)`——对象 `{data: Base64, mime, source: {type: "inline"|"uri", ...}, name?, description?, mention?}`（schema/prompt.ts:36-40, 12-15）。

**实现**: CScode prompt 端点 `files` 为**字符串列表**（文件路径）；`[str(f) for f in files]`（opencode_session.py:426）会把 SDK 发来的 FileAttachment 对象字符串化存成 `"{'data': ...}"` 垃圾；反向，SDK 解码 CScode 响应中的字符串数组 files 会失败。

**修复或登记**: C-2a 是准入层，附件本就少用——最低动作是设计 §5.3 登记「files 元素形状：路径字符串 vs FileAttachment」；真正对齐需要 inline base64 落盘 + uri source 支持，建议归 C-14（Artifacts/Blob/Media）一起做。

### C2a-3 [Nit] `interrupt` 未接受 `resume` 查询参数

OpenCode `POST .../interrupt?resume=true`（query 可选，groups/session.ts:802-811）。CScode 实现无此参数——FastAPI 忽略未知 query，客户端无感知差异；行为本就属 2b（resume 语义 = 恢复 pending steer），实施 2b 时补齐即可，无需现在动。

## 3. 给 C-2b 的提醒（承接上轮，仍然有效）

1. 事件总线与既有 `WebSocketManager._event_bridge`、`GET /api/events` 的合并/替代关系需在设计补充——避免第三套并存通道。
2. `commit_revert` 的 `InputInbox.clear()` 在事件改名后仍走 `input.cleared` 路径（投影兼容 ✓），2b 引入 delivered 语义后需复核「revert 清空 = 逐项 cancel」的等价性。

## 4. 验证证据

| 项 | 结果 |
|---|---|
| 相关 6 个测试文件 | 145 passed (115.5s) |
| C-2a 探针（幂等/409/update/cancel/no-op） | §1 表逐项；**跨会话 409 缺失为唯一红灯** |
| mypy（3 个触碰文件） | 0 issues |
| ruff | all green |

**修复建议顺序**: C2a-1（~30 min 含回归测试）→ C2a-2 登记（~5 min）→ 提交 C-2a → 进入 2b（需先过 5 个设计决策点门禁 + 建议续费千帆）。
