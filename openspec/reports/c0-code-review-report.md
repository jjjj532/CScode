# C-0 协议兼容层 — 独立代码审查报告

**审查人**: 项目质量审查员（独立复核，非实现者）
**日期**: 2026-12-15
**审查对象**: 未提交批次 `git status` —— C-0 协议兼容层（compat.py / errors.py / protocol/ / experimental.py + 4 个测试文件 + 3 个修改文件）及配套规划产物（gap-analysis / iteration-plan v3 / spec v1.0）
**参照基准**: `github/opencode-dev-12`（OpenCode v2.5.1 源码，1:1 复刻目标）
**方法**: 通读全部新增代码与测试 → 对照 opencode-dev-12 源码逐项核对 wire 协议 → 亲自复跑全部验证命令 → 实测探针固定证据。每条发现均先做反证尝试，无法命名触发条件的疑虑已丢弃（见 §6）。

---

## 1. 结论（Verdict）

**Request changes** — 工程纪律与测试质量为高水准，但存在 **3 项 [Important] 缺陷**，其中 2 项已实测触发。修复 F-1/F-2/F-3 后 C-0 才达成其设计目标「OpenCode 客户端可直连」。F-4/F-5 建议修复或以「已知偏差」显式登记进设计文档后放行。

| 维度 | 评价 |
|---|---|
| 工程质量 | ★★★★★ TDD 42 测试、设计回写完整、loop-state 纪律到位、pre-existing 与阻塞项诚实登记 |
| 与 OpenCode v2.5.1 保真度 | ★★★☆☆ envelope 形状 / 参数名别名 / 事件名主干 / experimental 落点方向全部正确；错误 tag 词汇表系统性偏差、一个真实事件映射到杜撰名、别名路由状态码丢失 |
| 验证声明真实性 | ★★★★★ 全部声称复核通过（见 §2），无虚报 |

---

## 2. 验证证据（复核人复跑，非采信自报）

| 项 | 开发者声称 | 复核结果 |
|---|---|---|
| 新增测试 | 42 passed | ✅ `pytest tests/test_server_compat.py test_server_errors.py test_event_names.py test_experimental_routes.py` → **42 passed** (2.06s) |
| 全量套件 | 2743 passed, 2 failed (pre-existing) | ✅ **2 failed, 2743 passed, 8 skipped** (309.44s)；失败均为 `test_worktree.py` 两个顺序依赖用例，与登记一致 |
| mypy | 基线 27 错误，改动文件 0 新增 | ✅ `Found 27 errors in 9 files`（均为未触碰文件） |
| ruff | src/ 全绿 | ✅ `All checks passed!` |
| GET 别名同构 | JSON 逐字节相同 | ✅ TestClient 探针确认 |
| OpenAPI 隔离 | — | ✅ schema 75 路径，0 个 sessionID 别名泄漏（include_in_schema=False 生效） |
| `GET /api/experimental/ping` | 200 | ✅（测试覆盖） |

**验证声明无虚报**。以下缺陷是验收用例本身覆盖不足导致的漏检，不是验证造假。

---

## 3. 发现清单

### F-1 [Important] 别名路由丢失装饰器 `status_code`，别名与原路由行为分叉

**位置**: `src/cscode/server/compat.py:116-121` — `target.add_api_route(alias_path, wrapped, methods=[...], include_in_schema=False, name=...)` 未复制原路由的 `status_code`（也未复制 `response_model`/`dependencies`/`tags`，当前代码库无后三者用法，暂无实害）。

**触发（实测）**:
```
POST  /api/sessions/{id}/inbox  → 201（app.py:2056 装饰器 status_code=201，端点返回普通 dict）
POST  /api/session/{sessionID}/inbox → 200          ← 分叉
DELETE /api/sessions/{id}/inbox → 204 + 空体（app.py:2090）
DELETE /api/session/{sessionID}/inbox → 200 + body "null"   ← 分叉
```
同模式受影响: `DELETE /api/share/{shareID}`（app.py:1785，端点隐式返回 None）、`DELETE /api/credentials/{credentialID}`（app.py:2278，同）。

**反证尝试**: `DELETE /api/workspaces/{workspaceID}` 实测别名也返回 204——但那是因为端点显式 `return Response(status_code=204)`（app.py:1324），属实现风格巧合，**不构成通用保证**。

**影响**: 破坏设计文档验收 #1「同构」承诺；OpenCode SDK 按状态码分叉（2xx created vs ok）行为出错。验收记录 §5.2 只用 GET 200 端点做同构验证，未覆盖非 200 路由——漏检根因。

**修复方向**: `add_api_route(..., status_code=route.status_code)`（最低修复）；补一条覆盖非 200 状态码路由的别名同构回归测试（枚举 `status_code != 200` 的带参路由逐一断言别名状态码与响应体一致——这类测试同时能防御未来新增 `dependencies`/`response_model` 时的同类丢失）。

---

### F-2 [Important] `type: 'session'` 映射到 OpenCode 不存在的 `session.session` 事件名

**位置**: `src/cscode/server/protocol/event_names.py:54`（兜底 `session.` + 原名拼接）+ `src/cscode/server/app.py:751`（新会话 chat/stream **首条事件** `{'type': 'session', 'session_id': ...}`）。

**触发（实测）**: `to_opencode('session')` → `'session.session'`。每次新会话流的第一条事件 `event` 字段即为该杜撰名。OpenCode v2.5.1 事件词汇表（`packages/schema/src/session-event.ts`，58 个 `session.*` 事件，已逐一提取比对）中不存在 `session.session`；对应概念是 **`session.created`**。

**同根因**: `type: 'unknown'`（app.py:237 未匹配 LLM 事件的兜底）→ `session.unknown`，同为杜撰名，无消费者，归并本项处理。

**影响**: event_names 模块的核心交付就是映射正确性；`EVENT_NAMES` 表 12 项主干映射全部正确（已对照词汇表逐项核验），但流上真实会发出的两个类型落到了兜底分支产出假名。

**修复方向**: `EVENT_NAMES` 增加 `"session": "session.created"`；`unknown` 建议映射到 `session.error` 或直接不 stamp（保留 `type` 无 `event`），并在测试中补这两个流上实际存在的类型。

---

### F-3 [Important] 通用错误 tag 词汇表与 OpenCode 真实协议系统性不符

**位置**: `src/cscode/server/errors.py:33-42` `_STATUS_TAGS`。

**OpenCode 实证**（`github/opencode-dev-12/packages/protocol/src/errors.ts`，行号为该文件）:

| 状态码 | CScode 当前 tag | OpenCode 真实 tag | 证据 |
|---|---|---|---|
| 400 | `BadRequest` | `InvalidRequestError`（httpApiStatus 400） | errors.ts:16-24 |
| 401 | `Unauthorized` | `UnauthorizedError` | errors.ts:58 附近 |
| 403 | `Forbidden` | `ForbiddenError` | errors.ts:271-272 |
| 404 | `NotFound` | **无通用 tag**，按资源 `*NotFoundError`（各带资源 ID 字段） | errors.ts:83-392 全部为资源型 |
| 409 | `Conflict` | `ConflictError` | errors.ts:47-55 |
| 429 | `RateLimited` | **协议错误类中无对应**（杜撰） | 全文件无 429/RateLimit |
| 503 | `ServiceUnavailable` | `ServiceUnavailableError` | errors.ts:66-74 |

**完全正确的 tag（3 个）**: `SessionNotFoundError`、`InvalidRequestError`、`UnknownError`。线上 body 形状 `{"_tag", "message"}` 的判断正确（`request-site.ts:42`、`schema-error.ts:35` 等多处实证），形状对了，**名字错了**。

**根因**: 设计文档 §2.3 声称「线上格式（Effect HttpApi，官方文档证实）」——只从 Effect 文档验证了 envelope 形状，tag 名未对照 opencode-dev-12 源码。这是本次审查方法论的教训：**复刻保真度必须对照目标源码，不能对照框架文档**。

**修复方向**: `_STATUS_TAGS` 全部改为 `*Error` 后缀形式（`UnauthorizedError`/`ForbiddenError`/`ConflictError`/`ServiceUnavailableError`/`InvalidRequestError`）；404 通用兜底可与 F-4 合并成资源分派的起点；`RateLimited` 直接删除或登记为 CScode 自有扩展。

---

### F-4 [Moderate] `SessionNotFoundError` 缺 `sessionID` 字段

**位置**: `src/cscode/server/errors.py:59-67`（error_body 不含 sessionID）。

**OpenCode 实证**: errors.ts:156-163 — `SessionNotFoundError {sessionID: String, message: String}`，404；`packages/server/test/session-import.test.ts:135` 断言响应体 `{_tag: "SessionNotFoundError", sessionID: clone}`。同型: `MessageNotFoundError` 带 `sessionID` + `messageID`（errors.ts:165-174）。

**影响**: SDK 依赖该字段定位出错会话。

**修复方向**: 404 且 path 命中 session 前缀时，从请求路径提取 sessionID 注入 body（路径中本就有该值，零成本）。

---

### F-5 [Moderate] 校验错误体的 `kind`/`issues` 结构为自造，与 OpenCode 不符且未登记偏差

**位置**: `src/cscode/server/errors.py:78-85` — `kind: "validation"` + `issues: [{field, message}]`。

**OpenCode 实证**: `packages/server/src/middleware/schema-error.ts:44` → `new InvalidRequestError({message: reason, kind: error.kind})`；`kind` 的取值是 Effect 解码来源（同文件 :28 注释: "Params, Headers, Query or Payload"）；`InvalidRequestError` 定义含可选单字段 `field`（errors.ts:16-24），**无 issues 数组**。

**已登记偏差**: 状态码 422 vs 400（设计文档 §2.3 明示、C-11 跟踪）——✅ 诚实。**未登记偏差**: `kind` 值语义（"validation" vs 解码来源）与 `issues` 结构自造。

**修复方向**: `kind` 按解码来源赋值（body→`"Payload"`、query→`"Query"`、path→`"Params"`）；或最低限度在设计文档「已知偏差」节补记字段结构差异，纳入 C-11 一并治理。

---

### F-6 [Nit] experimental 模块声明的标识符规范与 OpenCode 实际不符

**位置**: `src/cscode/server/routes/experimental.py:4-6` —「标识符 `experimental.<group>.<method>`」。

**OpenCode 实际**: group 标识符是 `server.experimental`（`packages/protocol/src/groups/experimental.ts:14` 注释），端点标识符**不带** experimental 前缀——`session.stats` 挂在 `/api/experimental/session/stats`（`groups/session.ts:166`）但标识符仍是 `session.stats`。保证措辞 OpenCode 用 "without compatibility guarantees"，CScode 是 "may change without compatibility guarantees"。

**影响**: 无运行时后果；但 C-11 将按 flag 强制此规范，先修正约定描述避免以错误规范实现。

---

### F-7 [Nit] 错误 envelope 多出 `status` 字段

**位置**: `src/cscode/server/errors.py:64` — body 含 `"status": <int>`。OpenCode 所有错误类均无 status 字段（HTTP 状态码即信源）。与保留的 `detail` 同属兼容性冗余——`detail` 已在设计文档登记，`status` 未登记。建议一并写入「已知偏差」，或评估移除（风险低：现有测试断言的是 `detail`/`_tag`/`message`）。

---

### 给 C-2 的硬约束（非缺陷，防返工提醒）

OpenCode 的 `/api/event` SSE **原生帧格式**与 C-0 的双写形状不同，C-2 落地时必须切换：

- 帧序列化: `data: ${JSON.stringify(event)}\n\n`（`packages/server/src/event-feed.ts:43` `frame()`）——事件名在 JSON 的 **`type` 字段**且值为 `session.*`；**JSON 内没有 `event` 字段，也没有 SSE `event:` 行**
- 首帧: `server.connected`（`packages/server/src/handlers/event.ts:23-27`，data 带 stream id）
- 心跳: 每 15s 发 `: heartbeat\n\n` 注释帧（同文件 :30）
- 订阅过滤: `?types=` 服务端过滤（event.ts:18 `feed.subscribe(ctx.query.types)`）

若 C-2 沿用「`event` 字段双写」形状，两套 SSE 方言并存，OpenCode 客户端依旧无法直连——C-0 的过渡策略只适用于存量 `/chat/stream`。

---

## 4. [Pre-existing]（开发者已登记，本次独立复核确认）

1. **会话级模型切换对推理不生效** — `routes/sessions.py:341-352` 只写元数据，`create_agent_v2` 用全局配置。已排 C-1。✅ 确认登记属实。
2. **test_worktree.py 2 个顺序依赖失败** — 本次全量复跑同样 2 败、用例名一致，与 HEAD 基线声称吻合。✅
3. **mypy 基线 27 错误/9 文件** — 复跑结果一致，均为未触碰文件。✅
4. **千帆 Token Plan 订阅过期** — 真实 LLM 成功路径（`text.delta`/`tool.*` 的 `event` 双写实流验证）未验证，仅单测覆盖。**阻塞后续所有迭代的 spec 4.1 硬验收（每迭代至少 1 条真实 LLM 链路）**，需用户续费。✅ 登记属实。
5. **repo 卫生（新增发现，非代码缺陷）**: `.trae-tmp/` 未在 `.gitignore`；`openspec/reports/` 下 3 份 8-9 月旧报告（final-verification / scrollbar-fix-verify / ui-playwright-test）为未跟踪文件且与本迭代无关——提交 C-0 前应分拣，避免无关文件混入 diff。

---

## 5. 流程合规性（SDD / Ratchet 视角）

| 项 | 状态 |
|---|---|
| 门禁 `Task Approved` | ✅ 2026-12-14（loop-state 双文件一致） |
| 设计落盘（No Design, No Code） | ✅ `docs/plans/c-0-protocol-compat-design.md`，含 §0 现状核查（推翻计划 2 处假设，符合 Ratchet「先核查后规划」） |
| 设计即真相（实施修正回写） | ✅ §5.1 五处修正全部带证据（FastAPI live-include / 双前缀 / async 包装 / 422 映射 / 直接 yield 出口） |
| TDD | ✅ 42 测试，含对抗性用例（async/sync 包装、独立小 app 探针、幂等性、双前缀防御）——测试设计质量高于项目均值 |
| metrics 追加 | ✅ `.opencode/loop-state/metrics.md` 已有 C-0 行 |
| 规划产物质量 | ✅ gap-analysis 全部结论带 `文件:行号` 证据；本次抽查 4 项关键论断（端点数 101、SubAgentOrchestrator 仅解析 @tool:、sandbox 包外 0 生产 import、插件钩子 3 个）全部属实 |

**规划产物抽查明细**: 实测 flat 路由 100 + experimental ping = 101 ✅；`core/sub_agent.py:70` `if "@tool:" not in text` ✅；`sandbox/` 仅自包内与测试引用 ✅；`plugins/sdk.py:68-75` 仅 session_start/session_end（+tool.call）✅。

---

## 6. 主动丢弃的疑虑（透明度记录，防复审重复劳动)

按「先证伪再上报」纪律，以下疑虑因无法命名具体触发条件而**不作为发现**:

1. **`validation_body` 原始 errors 直接进 JSONResponse 可能序列化崩溃**（pydantic v2 `value_error` 的 ctx 可含异常对象，`json.dumps` 无 default 兜底）——server 代码无自定义 validator（grep 0 命中），探针 4 个 422 场景全部正常返回。无触发路径，丢弃。若未来引入带 `field_validator` 的请求模型，需回访此处（届时用 `jsonable_encoder` 或 `default=str` 兜底）。
2. **`compat.py:69` 注解更新条件疑似永假**（`p.name in alias_of` 在改名后永远为 False）——字符串注解按 `__globals__` 求值且已正确 rebind，全部路径参数均为内建类型，无运行时影响。属死代码级问题，随 F-1 修 status_code 时顺手看一眼即可，不单列。

---

## 7. 修复优先级建议（供开发人员排期）

| # | 项 | 工作量估计 | 备注 |
|---|---|---|---|
| 1 | F-1 status_code 复制 + 非 200 别名同构回归测试 | ~30 min | 别名层核心承诺 |
| 2 | F-2 `"session"→"session.created"` + `unknown` 处理 + 测试 | ~10 min | 一行表项 |
| 3 | F-3+F-4 tag 词汇表 `*Error` 化 + sessionID 注入 | ~1 h | 与 OpenCode 源码逐一对齐 |
| 4 | F-5 kind 语义对齐（或登记偏差） | ~15 min | 登记 vs 修复二选一，别悬空 |
| 5 | F-6/F-7 Nit | ~10 min | 或登记「已知偏差」 |
| 6 | repo 卫生（.gitignore + 旧报告分拣） | ~10 min | 提交前完成 |

修复后建议：跑一次全量 + 我方报告的 3 个探针场景（POST inbox 别名 201 / DELETE inbox 别名 204 / to_opencode('session')）作为回归证据，即可提交 C-0 并进入 C-1。
