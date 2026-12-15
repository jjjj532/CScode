# C-0 协议兼容层 — 设计（Design is Truth）

**迭代**: C-0 · **日期**: 2026-12-14 · **状态**: 实施中
**上游**: `docs/cscode-catchup-iteration-plan.md` §4 C-0 · `docs/opencode-v2-gap-analysis.md`
**门禁**: `Task Approved` 2026-12-14

## 0. 现状核查（推翻计划中的两处假设）

| 计划原文 | 核查结果 | 结论 |
|---|---|---|
| 「新增 `compat.py`：把 `/api/session` 映射到 `/api/sessions`」 | **已存在**：`server/app.py:2624-2655` `_register_session_aliases()` 为所有 `/api/sessions/*` 路由生成 `/api/session/*` 别名 | 不重做；只补参数名对齐 |
| 「统一错误响应 `{error: {code, message, data}}`」 | **格式猜错**。OpenCode 走 Effect `HttpApiBuilder`，官方文档确认错误体是 `{"_tag": "<ErrorTag>", "message": "..."}` | 按真实格式实现 |
| `/api/experimental` 路由 | server/ 下 `experimental` 0 处命中 | 确认缺失，新建 |
| SSE 事件名 | 现有 22 种 `type` 无前缀（`step.started` `text.delta` `tool.call_delta` `reasoning`…）；OpenCode 全为 `session.<verb>`（`session.step.started` `session.text.delta` `session.tool.input.delta` `session.reasoning.delta`…） | 建映射表，双写过渡 |

## 1. 目标

在不破坏现有 101 个端点、web UI、UAT 脚本、2,705 个测试的前提下，建立三块后续所有迭代复用的基础设施：

1. **OpenCode 参数名别名**：`/api/session/{sessionID}/...`（OpenCode SDK 代码生成依赖参数名）
2. **experimental 路由器**：`/api/experimental/<group>/...`（后续新端点默认落点）
3. **错误 envelope**：OpenCode 线上格式 `{"_tag", "message", ...}` + 保留 `detail`
4. **事件名映射模块**：legacy ↔ OpenCode 双向表，`/chat/stream` 双写 `event` 字段

## 2. 设计

### 2.1 参数名别名（`server/compat.py` 新模块）

- 函数 `register_opencode_param_aliases(router)`：遍历已注册路由，路径参数名按下表重命名，生成新别名路由：
  `session_id→sessionID` `workspace_id→workspaceID` `cred_id→credentialID` `rule_id→ruleID` `share_id→shareID` `dir_id→directoryID` `request_id→requestID` `job_id→jobID`
- 参数名变了，原 endpoint 函数签名对不上 → 用 `inspect.signature` 构造**包装函数**：新签名把 `sessionID` 映射回 `session_id` 调用原函数；`__signature__` / `__annotations__` 复制原函数，保证 FastAPI 的 OpenAPI 生成与依赖注入正常。
- 别名 `include_in_schema=False`（OpenCode 自己的 OpenAPI 由 `/openapi.json` 另行对齐，C-11 处理）。
- 原 `_register_session_aliases()` 保留不动（已生成 `{session_id}` 版本的单数别名）。

### 2.2 experimental 路由器（`server/routes/experimental.py` 新模块）

- `experimental_router = APIRouter(prefix="/api/experimental")`，挂到 `app`。
- 首个端点 `GET /api/experimental/ping` → `{"pong": true, "experimental": true}`。
- 规则（写入模块 docstring，C-11 以 flag 强制）：标识符 `experimental.<group>.<method>`，描述含 "Experimental: may change without compatibility guarantees."

### 2.3 错误 envelope（`server/errors.py` 新模块 + `app.py` 注册 handler）

线上格式（Effect HttpApi，官方文档证实）：`{"_tag": "<Tag>", "message": "...", ...extra}`。

```json
{"_tag": "SessionNotFoundError", "message": "Session not found", "detail": "Session not found"}
```

| 来源 | `_tag` | 状态码 | extra |
|---|---|---|---|
| `HTTPException(404)` 且路径以 `/api/session` 开头 | `SessionNotFoundError` | 404 | — |
| `HTTPException(400)` | `BadRequest` | 400 | — |
| `HTTPException(401)` | `Unauthorized` | 401 | — |
| `HTTPException(403)` | `Forbidden` | 403 | — |
| `HTTPException(404)` 其他 | `NotFound` | 404 | — |
| `HTTPException(409)` | `Conflict` | 409 | — |
| `HTTPException(429)` | `RateLimited` | 429 | — |
| `HTTPException(503)` | `ServiceUnavailable` | 503 | — |
| `HTTPException(5xx)` 其他 | `UnknownError` | 原码 | — |
| `RequestValidationError` | `InvalidRequestError` | **422（保持）** | `kind: "validation"`, `issues: [{field, message}]` |
| 未捕获 `Exception` | `UnknownError` | 500 | — |

- **兼容**：所有响应保留 `detail`（FastAPI 原样），现有 4 处测试读 `["detail"]`、web `lib/api.ts:46-48` 只看 `res.ok` 均不受影响；0 处精确相等断言。
- **已知偏差（记录，不在 C-0 改）**：校验错误 OpenCode 为 400 `InvalidRequestError`，CScode 现为 422 且 6 个测试断言 422 → 保持 422，仅 `_tag` 对齐；状态码对齐留待 C-11 API 治理统一处理。
- SSE 流式响应中已开始的错误不经过 handler（流已 200），不在范围。

### 2.4 事件名映射（`server/protocol/event_names.py` 新模块）

| legacy `type` | OpenCode 名 |
|---|---|
| `step.started` | `session.step.started` |
| `step.ended` | `session.step.ended` |
| `text.delta` | `session.text.delta` |
| `text.ended` | `session.text.ended` |
| `tool.called` | `session.tool.called` |
| `tool.call_delta` | `session.tool.input.delta` |
| `tool.success` | `session.tool.success` |
| `tool.failed` | `session.tool.failed` |
| `reasoning` | `session.reasoning.delta`（按 `data.status` 细分 `started`/`ended`/`delta`） |
| `prompt.admitted` | `session.inbox.enqueued`（C-2 inbox 落地后语义一致） |
| `complete` | `session.idle` |
| `error` | `session.execution.failed` |
| `status` | `session.status` |
| 其他 | 原样加 `session.` 前缀兜底 |

- `to_opencode(type: str, data: Mapping) -> str` 纯函数；`EVENT_NAMES` 表导出供 `/api/event`、WS 复用。
- **双写策略**：`/api/chat/stream` 每条事件保留 `type`（legacy，UI `applyEvent` 与 UAT 脚本依赖）并新增 `event` 字段 = OpenCode 名。**不改 `type`**。
- 旧名删除时点：C-1/C-2 落地 `session.prompt` + `GET /api/event`（OpenCode 原生格式 SSE）且 UI 切换后，再评估下线 `/chat/stream` 的 legacy 名。

## 3. 变更文件

| 文件 | 动作 |
|---|---|
| `src/cscode/server/compat.py` | 新增：参数名别名注册 |
| `src/cscode/server/errors.py` | 新增：`error_body()` + handler 注册函数 |
| `src/cscode/server/protocol/__init__.py` `event_names.py` | 新增：事件名映射 |
| `src/cscode/server/routes/experimental.py` | 新增：experimental 路由器 |
| `src/cscode/server/app.py` | 修改：挂载 router、注册 handler、调用别名注册、`/chat/stream` 加 `event` 字段 |
| `src/cscode/server/routes/__init__.py` | 修改：导出 `experimental_router` |
| `tests/test_server_compat.py` `tests/test_server_errors.py` `tests/test_event_names.py` `tests/test_experimental_routes.py` | 新增（TDD 先红） |

## 4. 验收（可实测）

1. `GET /api/session/{id}` 与 `GET /api/sessions/{id}` 同构 JSON
2. `app.routes` 中存在参数名为 `sessionID` 的别名路由，请求可正常到达原 handler
3. `GET /api/experimental/ping` → 200
4. 404 session 错误体含 `_tag: "SessionNotFoundError"` 且 `detail` 仍在；422 体含 `_tag: "InvalidRequestError"` 与 `issues`
5. `/chat/stream` 事件同时含 `type`（legacy）与 `event`（OpenCode 名），`type` 值不变
6. `pytest tests/ && mypy src/ && ruff check src/` 全绿

---

## 5. 实施记录（2026-12-14/15 回写，以本节为准）

### 5.1 实施中修正的设计点

| # | 原设计 | 实际 | 原因（证据） |
|---|---|---|---|
| 1 | 别名注册到 `app` | 注册到 **`api_router`**，调用点放在 `app.include_router(api_router)` 之前 | FastAPI **0.138.0** 的 `include_router` 是 live 的：`app.routes` 是路由树（含 6 个 `_IncludedRouter` 占位），不是扁平列表；对已挂载 router 运行时 `include_router` 不生效（实测探针 404）。官方文档："app.routes is a lower-level route tree" |
| 2 | `add_api_route(alias_path)` | 先剥掉 `target.prefix` 再加 | `route.path` 已含 router 前缀，`add_api_route` 会再拼一次 → 别名落在 `/api/api/...`。既有 `_register_session_aliases` 的注释已记录此坑 |
| 3 | 包装函数 `def wrapper` | 原函数 async → `async def`，否则 `def` | FastAPI 用 `iscoroutinefunction(call)` 决定是否 await；同步包装 async 端点会把 coroutine 当响应体序列化（`ResponseValidationError`）。**由新增的独立小 app 用例抓到**——在真实 app 上旧路由总是先匹配，集成用例证明不了包装函数 |
| 4 | 422 仅 `RequestValidationError` | `HTTPException(422)` 也映射 `InvalidRequestError` | 端点会直接 `raise HTTPException(422, ...)`（如 `permission/request/{id}/reply`），原来落到 `UnknownError` |
| 5 | 只在两个队列消费出口 `stamp` | `_e()` 内 + 4 处字面量直接 `yield` 也 `stamp` | 真实 SSE 验收发现 `complete` 无 `event` 字段：它经 `_e()` 直接 yield，不走队列。现在 `/chat/stream` 所有出口都经 `stamp` |

### 5.2 验收结果

| 验收项 | 结果 | 证据 |
|---|---|---|
| `GET /api/session/{id}` ≡ `GET /api/sessions/{id}` | ✅ | 真实服务器 curl，JSON 逐字节相同；list 亦相同 |
| `{sessionID}` 参数名别名 | ✅ | `api_router.routes` 含 `/api/session/{sessionID}`、`/api/sessions/{sessionID}/info`、`/api/workspaces/{workspaceID}`；无 `/api/api/` 双前缀 |
| 包装函数可被 FastAPI 分发 | ✅ | 独立 app：path+body+query 三类参数注入正确；async/sync 各一 |
| `GET /api/experimental/ping` → 200 | ✅ | `{"pong":true,"experimental":true}` |
| 404 session → `_tag: SessionNotFoundError` + `detail` | ✅ | curl 实测；非 session 404 → `NotFound` |
| 422 → `_tag: InvalidRequestError` + `issues` | ✅ | `?limit=abc` → `issues[0].field == "limit"` |
| `/chat/stream` 每条事件含 `type`（不变）+ `event`（OpenCode 名） | ✅ | 真实流 5 种事件（`step.started` `status` `error` `step.ended` `complete`）全部 stamped；`type` 值未变 |
| `pytest`/`mypy`/`ruff` | ✅ 无回归 | 新增 42 测试全过；全量 `2743 passed`，仅 2 个 `[Pre-existing]` 失败（见 5.3）；mypy/ruff 在改动文件 0 新增 |

### 5.3 `[Pre-existing]` 发现（非本迭代引入，已登记待处理）

| 发现 | 证据 | 归属 |
|---|---|---|
| **会话级切换模型对推理不生效**：`POST /sessions/{id}/model` 只写元数据，`chat_stream` 始终用全局配置建 agent | `routes/sessions.py:341-352` `update_metadata(model=…)`；`app.py` `create_agent_v2(saved_config, …)` 不读 `session_v2.state.model`。实测：会话设 `glm-5.4` 后仍报全局模型的错 | **C-1**（`session.switchModel/switchAgent`） |
| `test_worktree.py` 2 个测试全量下失败、单独跑通过（顺序依赖） | HEAD 基线全量 `2 failed, 2701 passed`，同样 2 个；测试遗留失效 worktree（`wt-add` `feature-x` 分支） | 测试卫生，独立处理 |
| `mypy src/` 基线 27 个错误（9 个文件：`fs_watcher` `provider_tools` `copilot` `version` `session_v2` …） | HEAD 即有；本迭代改动文件 0 新增 | 独立清理 |
| `ruff check src/` 基线 2 个 I001 | HEAD 即有（`app.py` `plugin/host.py` 导入排序）；本迭代已修复（纯排序，零行为变化） | 已修 |

### 5.4 阻塞项（需用户处理）

**百度千帆 Token Plan 订阅已过期**：`/models` 仍列出 13 个模型，但 chat 调用全部 `401 subscription_expired`（`kimi-k2.6` 为 `403 token_plan_person_model_not_supported`）。影响：C-0 的「成功路径」（`text.delta` / `text.ended` / `tool.*` 事件的 `event` 双写）只能由单元测试覆盖（`stamp()` 对这些 type 的映射已测），**真实 LLM 链路未验证**；后续所有迭代的真实 LLM 验收在续费前都无法进行。

---

## 6. 评审修复记录（第 1 轮，2026-12-15）

评审报告：`openspec/reports/c0-code-review-report.md`（Request changes：3 Important + 2 Moderate + 2 Nit）。每条先对照 `opencode-dev-12` 源码核实，再修。

| # | 结论 | 处理 | 证据 / 测试 |
|---|---|---|---|
| F-1 别名丢 `status_code` | **fixed** | 新增 `compat.alias_route_kwargs(route)`，别名继承 `status_code` `response_model` `response_class` `dependencies` `tags`；**既有的 `_register_session_aliases` 有同类缺陷**（实测命中的正是旧别名），一并修 | `test_alias_routes_preserve_status_code_and_route_options`（结构：全部别名逐项比对）；`test_inbox_alias_keeps_201_and_204`（集成：`/api/session/{id}/inbox` POST→201、DELETE→204 空体，单复数两套） |
| F-2 `session.session` 杜撰名 | **fixed** | `session` → `session.created`（`app.py:750` 仅 `is_new` 时发，语义精确）；**取消兜底拼接**，无 OpenCode 等价名的类型（`unknown` `file_created` `session:title`）不再 stamp。`to_opencode` 返回 `str \| None` | `test_types_without_opencode_equivalent_map_to_none`、`test_stamp_leaves_unmapped_types_without_event_field`、`test_stamp_marks_new_session_as_session_created` |
| F-3 tag 词汇表不符 | **fixed** | 400/422→`InvalidRequestError`、401→`UnauthorizedError`、403→`ForbiddenError`、409→`ConflictError`、503→`ServiceUnavailableError`；404 按路径前缀分派到 OpenCode 的资源型 `*NotFoundError`（Session/Project/Provider/Agent/Skill/McpServer/Permission/File）。**驳回「删除 RateLimited」**：CScode 自带限流器会发 429，需要一个 tag，保留并登记为 CScode 扩展；通用 `NotFound` 作为无对应资源类时的兜底，同样登记 | `test_error_body_maps_status_to_opencode_tags`、`test_error_body_dispatches_404_by_resource` |
| F-4 缺 `sessionID` | **fixed** | 404 且路径为 `/api/session(s)/{id}` 时从路径注入 `sessionID`；非 session 路径、非 404 不带 | `test_error_body_dispatches_404_by_resource`、`test_error_body_session_id_only_on_session_paths` |
| F-5 `kind`/`issues` 自造 | **fixed** | `kind` 取解码来源（`body`→`Payload`、`query`→`Query`、`path`→`Params`、`header`→`Headers`），`field` 单字段，删除 `issues`（完整列表仍在 `detail`） | `test_query_validation_error_uses_decode_source_kind`、`test_body_validation_error_uses_payload_kind` |
| F-6 experimental 规范描述不符 | **fixed** | 按 OpenCode **代码**改（`experimental.ts`：组标识 `server.experimental`、端点标识不加前缀、措辞 "without compatibility guarantees"）。注：OpenCode 自己的 AGENTS.md 写的是 `experimental.<group>.<method>` 与 "may change…"，与其代码不一致——复刻以代码为准 | `test_description_wording_matches_opencode_group_comment` |
| F-7 多出 `status` 字段 | **fixed** | 移除（HTTP 状态码即信源；`detail` 是唯一保留的兼容字段，已登记） | `test_error_body_has_no_status_field` |
| 丢弃项 #1 `validation_body` 序列化风险 | **fixed** | 用 `jsonable_encoder`（与 FastAPI 默认 validation handler 同做法，一行） | 既有 422 测试 |
| 丢弃项 #2 `compat.py` 永假条件 | **fixed** | `p.name in alias_of` → `p.name in renames`（`alias_of` 的键是原名，改名后的 `p.name` 是别名） | 类型检查 + 既有包装函数测试 |
| C-2 硬约束（`/api/event` 原生帧格式） | **已登记** | 写入计划 C-2 | `docs/cscode-catchup-iteration-plan.md` C-2 |
| §4.5 repo 卫生 | **部分处理** | `.trae-tmp/` 加入 `.gitignore`；3 份旧报告是用户文件，留给用户分拣 | — |

**方法论教训（Ratchet，回写给后续迭代）**：复刻保真度必须对照**目标源码**，不能只对照框架文档——F-3 的根因是 tag 名取自 Effect 通用类名而非 OpenCode 的 `errors.ts`；F-2 的根因是兜底规则「看起来安全」实则产出目标词汇表里不存在的名字。同类规则写入 AGENTS.md 评审时一并提出。

**新增测试**：42 → 61。
