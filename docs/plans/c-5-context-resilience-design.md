# C-5 上下文韧性 — 设计（Design is Truth）

**迭代**: C-5 · **日期**: 2026-12-18 · **状态**: 实施中
**门禁**: 计划级 `Task Approved`（2026-12-14）；用户 2026-12-17 决定**不暂缓**
**参照**: `github/opencode-dev-12/packages` — `core/src/session/compaction.ts`、`schema/src/config/compaction.ts`、`schema/src/session-context-usage.ts`、`core/src/session/context-usage.ts`、`protocol/src/groups/session.ts`

## 0. 现状核查（决定范围）

| 事实 | 证据 | 含义 |
|---|---|---|
| 服务器的 `Compactor` **没有摘要器** | `app.py` lifespan：`Compactor(_db, _event_store, _projector)`，`summarizer` 为 `None` | 当前「压缩」= 用一句占位文本替换全部历史（有损） |
| 压缩把**全部历史**压成基线，无「保留最近」 | `server/compactor.py:41` `baseline_seq = events[-1].seq` | OpenCode 的 `keep: 15_000` 无从谈起 |
| 压缩时机是「每轮结束后消息数 ≥ 20」 | `app.py:262` `_auto_compact` | 与上下文大小无关 |
| `Summarizer` 是同步可调用 | `compactor.py:18` | LLM 摘要是异步的，需支持 await |
| LLM 上下文 = 系统提示 + 投影出的用户/助手文本；附件只在当次请求转成文本 | `app.py:633` `_build_context_messages`、`1510-1538` | **历史里没有内联媒体**——OpenCode「裁剪最旧内联媒体」在 CScode 没有对象 |
| `LLMErrorReason` 十类中没有「请求过大」 | `schema/errors.py:23` | provider 拒绝后的恢复需要真实 provider 行为才能验证 |
| 旧端点 `/sessions/{id}/overflow?threshold=N` 是消息数语义 | D-03（P1）修的就是它 | 不改其语义 |
| 没有 `Config.compaction` | `core/config.py` | 新增子配置 |

## 1. OpenCode 契约（v2.5.1）

**配置** `Config.Compaction`：`auto`（默认 true）、`background`（默认 true）、`keep: {tokens}`（默认 15_000）、`buffer`（`"1%"`–`"99%"` 或 token 数）。

**上限**（`calculateCeiling`）：窗口未知 → 无穷（只有 provider 拒绝能限制）；`buffer` 为百分比 → `round(window × pct / 100)` 个 token；buffer ≥ 窗口则忽略；未设置 → 保留 `max(floor(window × 0.15), 窗口 ≥ 32_000 时 16_000)`。**触发线 = 窗口 − 保留量**。

**后台压缩**（v2.3.1）：接近自动压缩时在后台写摘要，下一次 prompt 不必等待；`compaction.background: false` 关闭。

**`GET /api/experimental/session/:sessionID/context/usage`**（query：`topItems` 1–50 默认 12、`includeText`）→ `{data: Info}`：
`Info = {sessionID, throughSeq, compacted, compactionCount, estimatedTotal, window{measured, limit, compactionTrigger?, reserve?, lastOutput, lastReasoning, model?}, cache{last, session, misses}, media{count, bytes}, prompt{source: live\|estimated, system[], tools[]}, buckets[], steps[]}`；
`steps[].delta` = 本步 provider 实测 prompt token − 上一步的（首步为自身的 prompt token）。

## 2. 范围拆分

用户决定 C-5 不暂缓。可完整验证的部分现在做；**必须真实 provider 才能验证**的部分按 spec §4.3 的真实 LLM 暂缓规则处理。

### C-5a（本轮）：压缩管线 + 上下文占用可观测

1. **压缩策略**（新 `core/compaction.py`，纯函数）：逐行移植 `calculateCeiling`；`CompactionSettings`；`measure`。
2. **`Compactor`**：摘要器支持异步；新增 `keep_tokens`（保留最近 ≥ keep_tokens 的消息不压缩）；摘要器只接收被压缩的跨度；新增 `on_failure="abort"`——配置了摘要器而摘要失败时**不压缩**（保留历史），而不是用占位文本替换。默认仍为 `"fallback"`（既有契约与测试不变）。
3. **LLM 摘要器**（新 `core/summarizer.py`）：`llm_summarizer(config)`，复用 `create_agent_v2` 的路由与密钥解析。
4. **配置** `Config.compaction`：`auto` / `background` / `keep_tokens` / `buffer` / `context_window`。
5. **调度**：`_auto_compact` 改为策略驱动——每轮结束后，活跃上下文 ≥ 触发线 → 后台压缩（每会话至多一个任务，关闭时取消）；`background: false` → 在下一次 prompt 构建上下文前就地压缩；`auto: false` → 从不自动压缩。原「消息数 ≥ 20」规则移除。
6. **`context/usage` 端点**：`source: "estimated"`。这是策略在真实服务器上**不依赖 LLM** 的可观测面。

### C-5b（续费后）：provider 拒绝恢复、`live` 来源、`context/raw`、`session.context`

- 请求过大（413 / 上下文超限）→ 压缩后重试：`LLMErrorReason` 无对应类别，检测逻辑需要真实 provider 验证。
- `prompt.source: "live"`（以 provider 实测值作 `window.measured`）。
- `GET …/context/raw`、`GET /api/session/:id/context`（后者依赖 OpenCode 消息模型对齐）。

## 3. 设计细节

### 3.1 配置（`CompactionConfig`）

| 字段 | 默认 | 说明 |
|---|---|---|
| `auto` | `True` | 达到触发线时自动压缩 |
| `background` | `True` | 在后台压缩；`False` 则在下一次 prompt 前就地压缩 |
| `keep_tokens` | `15000` | 最近这么多 token 的消息保持原样 |
| `buffer` | `None` | 窗口下方保留的空间：`"20%"` 或 token 数；未设置用 OpenCode 的保留规则 |
| `context_window` | `128000` | **CScode 自有**：模型上下文窗口。OpenCode 从 models.dev 读取；C-16 落地前以此为止，`0` 表示未知（触发线为无穷） |

`CompactionConfig` 是子配置，按既有六个子配置的惯例登记在 `_SUB_CONFIG_CLASSES`，不进 `CONFIG_KEY_META`（后者只描述顶层标量键）。

### 3.2 `Compactor.compact(session_id, system_prompt=None, *, keep_tokens=0, on_failure="fallback")`

- `keep_tokens > 0`：从尾部累加消息事件的 token，直到 ≥ `keep_tokens`；这些消息留在基线之后。`baseline_seq = 首条保留消息的 seq − 1`；没有可压缩的消息则返回 0。
- 摘要器输入为 `seq ≤ baseline_seq` 的事件。
- `on_failure="abort"` 且摘要器失败/返回空 → 记日志、不写任何事件、返回 0。

### 3.3 调度（`app.py`）

- `_context_usage(session_v2, config)`（新 `server/context_usage.py`）同时服务策略与端点：返回 `Info` 字典与 `measured`。
- `measured` = 基础系统提示 + 会话指令 + 活跃消息（压缩后含快照）的估算 token。
- 后台任务登记在 `_compaction_tasks`；同一会话已在压缩则不重复调度；服务关闭时取消。

### 3.4 `context/usage` 的估算口径

| 字段 | 来源 |
|---|---|
| `window.measured` | `measured`；`limit` = `context_window`；`compactionTrigger` / `reserve` 仅在窗口已知时给出 |
| `window.lastOutput` / `lastReasoning` | 最后一条助手消息的估算 / 0（CScode 不单独记录推理 token） |
| `window.model` | `provider/model` |
| `cache` | 活跃 epoch 内 `complete` 事件的 `usage`：`input` = prompt tokens，`cacheRead` / `cacheWrite` / `misses` = 0（未记录） |
| `media` | `{count: 0, bytes: 0}`（历史中无内联媒体） |
| `prompt` | `source: "estimated"`；`system[]` = 基础系统提示、会话指令；`tools[]` = 每个工具定义一项 |
| `buckets` | `baseline`（系统提示 + 工具）、`notices`（会话指令）、`compaction`（快照）、`chat`（消息），按 `topItems` 截断 |
| `steps` | 活跃 epoch 内带 `usage` 的 `complete` 事件：`prompt` / `input` = prompt tokens，`output` = completion tokens，`delta` 按 OpenCode 定义 |
| `estimatedTotal` | 各桶 `tokens` 之和 |

## 4. 变更文件

| 文件 | 动作 |
|---|---|
| `src/cscode/core/compaction.py` | 新增 |
| `src/cscode/core/summarizer.py` | 新增 |
| `src/cscode/server/context_usage.py` | 新增 |
| `src/cscode/server/compactor.py` | 修改 |
| `src/cscode/core/config.py` | 修改：`CompactionConfig` |
| `src/cscode/server/app.py` | 修改：调度、摘要器接线、就地压缩 |
| `src/cscode/server/routes/opencode_session.py` | 修改：`context/usage` |
| `tests/test_compaction_policy.py` `tests/test_context_usage.py` `tests/test_background_compaction.py` `tests/test_summarizer.py` | 新增；`tests/test_compactor.py` 扩展 |

## 5. 验收（可实测）

1. 上限计算与 OpenCode 一致：百分比、token 数、buffer ≥ 窗口被忽略、未设置时 `max(15%, 窗口 ≥ 32k 时 16k)`、窗口未知为无穷
2. `keep_tokens`：最近的消息留在基线之后；摘要器只收到被压缩的跨度；摘要失败时 `abort` 不写事件、`fallback` 用占位文本
3. 后台压缩：会话超过触发线的一轮结束后，后台完成压缩；下一次 prompt 的上下文已变小；`background: false` 时在 prompt 前就地压缩；`auto: false` 时从不压缩
4. `context/usage`：`estimatedTotal` = 各桶之和；压缩后 `compacted: true` 且 `measured` 下降；`steps[].delta` 与落盘 `usage` 一致；未知会话 404
5. 全量 pytest / mypy / ruff；真实服务器上用估算值验证触发与压缩（**不需要 LLM**）
6. **登记暂缓**（spec §4.3）：真实摘要质量；provider 拒绝后的恢复

---

## 6. C-5a 实施记录（2026-12-18 回写，以本节为准）

**状态**: 已实现并验证，未提交（待独立评审）。C-5b 未开始。

### 6.1 交付

| 范围 | 内容 |
|---|---|
| `core/compaction.py` | 逐行移植 `calculateCeiling`；`CompactionSettings`；`parse_buffer`；`measure_messages`；`should_compact` |
| `server/compactor.py` | 摘要器支持异步；`keep_tokens`；只总结未压缩的跨度；`on_failure="abort"`；单次调用的 `summarizer` 覆盖 |
| `app/summarizer.py` | `llm_summarizer(config)`，复用 agent 工厂的路由与密钥解析 |
| `core/config.py` | `CompactionConfig`（`auto` / `background` / `keep_tokens` / `buffer` / `context_window`） |
| `server/context_usage.py` | 活跃上下文的 token 测量与 `SessionContextUsage.Info` 组装 |
| `server/app.py` | 策略驱动的后台 / 就地压缩；关闭时取消任务；原「消息数 ≥ 20」规则移除 |
| `routes/opencode_session.py` | `GET /api/experimental/session/{id}/context/usage` |
| `server/system_prompt.py` | 系统提示独立成模块（策略、端点、app 共用） |

### 6.2 实施中修正与发现

| # | 问题 | 处理 |
|---|---|---|
| 1 | **既有的上下文构建缺陷**：`_build_context_messages` 只在首条消息不是 system 时才插入基础系统提示，而压缩快照和会话指令都是 system 消息——一旦压缩过或设置过指令，agent 就丢失基础系统提示 | 基础系统提示始终排第一，其后才是指令 / 快照 / 消息 |
| 2 | 最新的消息本身很大时，`keep_tokens` 把它整个留在基线之后，压缩跨度里一条消息都没有，却仍会调用摘要器并写入一条无意义的压缩事件 | 跨度内没有消息则不压缩（`_baseline_for` 返回 0） |
| 3 | 再次压缩时会对**已经折叠过的历史**重复总结（两条基线相同的压缩事件） | 可压缩跨度从上一次压缩的基线之后开始；新快照叠在旧快照之上 |
| 4 | 摘要失败时用占位文本替换历史（既有 `fallback` 行为）对自动压缩来说是有损的 | 自动压缩使用 `on_failure="abort"`：摘要失败则保留历史。既有的 legacy 端点 `POST /sessions/{id}/compact` 行为不变 |
| 5 | **真实服务器探针抓到的配置合并 bug**：底层是默认值（`compaction=None`）而上层配置文件设置了 `compaction` 时，`Config.merge` 把上层的完整字段（含未设置的 `buffer: None`）交给 `from_dict`，校验抛 `ValueError` → 所有请求 500 | `None` 视为未设置；补走 `load_config` + YAML 合并的回归测试（此前的测试只直接构造 `Config`，没覆盖这条路） |
| 6 | `steps` 找「本步产出的助手消息」时按正序遍历，取到最早而非最近的一条 | 倒序查找 |
| 7 | 我最初的探针用 `session.prompt` 准备历史——那只是准入（C-2a），消息不会进入对话，导致「保留历史」的路径根本没被触发却看似通过 | 探针改用两次真实对话流 |

### 6.3 登记的决策与偏差

- **旧端点 `/sessions/{id}/overflow?threshold=N` 未改**（计划原文是「`check_overflow` 改为 token 估算」）：它是消息数语义，D-03 那个 P1 修的就是它的 `threshold` 参数，UI 与 UAT 脚本依赖该语义。token 口径的占用由新端点 `context/usage` 提供。
- **`compaction.context_window` 是 CScode 自有的临时配置**：OpenCode 从 models.dev 读取每个模型的窗口；C-16 落地前以此为止，默认 128 000，`0` 表示未知（触发线为无穷）。
- **`prompt.source` 恒为 `"estimated"`**；`cacheRead` / `cacheWrite` / `misses` / `media` 恒为 0（CScode 未记录这些数据）。
- `steps` 只列出有 `usage` 记录的模型调用；`delta` 按 OpenCode 定义（本步实测 prompt token − 上一步）。
- 压缩不在请求流上发 SSE 事件（CScode 尚无事件总线，归 C-2b）。

### 6.4 验收结果

| 验收项 | 结果 | 证据 |
|---|---|---|
| 1. 上限计算与 OpenCode 一致 | ✅ | `tests/test_compaction_policy.py` 11 条 |
| 2. `keep_tokens` / 跨度 / abort 与 fallback | ✅ | `tests/test_compactor.py` 新增 7 条 |
| 3. 后台 / 就地 / 关闭三种调度；摘要失败保留历史 | ✅ | `tests/test_background_compaction.py` 5 条 |
| 4. `context/usage` | ✅ | `tests/test_context_usage.py` 5 条 |
| 5. 全量 / 类型 / 风格 / UI | ✅ | `2903 passed`，仅 2 个既有 `test_worktree` 失败；mypy 基线 27 不变；ruff 全绿；Playwright 冒烟 8/8 |
| 真实服务器（不依赖有效 LLM） | ✅ | 两次真实对话（provider 403）后：`measured 6016 / limit 3000 / 触发线 2550`；日志依次出现调度 → 摘要器真实调用 → 失败 → `leaving the session uncompacted`；0 条压缩事件、2 条消息原样保留 |

新增测试 30 个（2873 → 2903）。

### 6.5 暂缓项（spec §4.3）

真实摘要的质量、摘要成功后下一轮上下文的实际效果，都需要有效订阅；当前真实服务器只能走到「摘要失败 → 保留历史」。C-5b（provider 拒绝恢复、`live` 来源、`context/raw`、`session.context`）未开始。

### 6.6 独立评审（2026-12-18，新会话复核）

逐行对照 opencode-dev-12 参照源（`calculateCeiling` 四分支、`Percent` 正则、`oldestToDrop` 保留语义、`Info`/`Step`/`Bucket` schema、protocol 端点参数）全部一致；登记的偏差（`window.model` 字符串、`source: "estimated"`、`context_window` 配置代替 models.dev）与 §6.3 相符。

| # | 发现 | 处理 |
|---|---|---|
| 8 | **[Important]** `_baseline_for` 在空 candidates + `keep_tokens=0` 时执行 `events[-1].seq` → IndexError；legacy 端点 `POST /api/sessions/{id}/compact` 对已完全折叠的会话再次调用会 500（旧代码是 200 + 退化事件） | 先写失败测试确认 RED（单元 + 端点各一），`_baseline_for` 加空列表守卫返回 0，RED→GREEN |
| 9 | **[Nit]** 就地压缩的摘要器用原始 config，会话级模型覆盖不生效；后台路径用 `_config_for_session` 两边不一致 | 一行对齐为 `_config_for_session` |

评审补充测试 2 个（`test_compactor.py::test_compacting_again_with_nothing_new_and_no_keep_budget_is_a_noop`、`test_routes_session_compact.py::TestSessionCompactEndpoint::test_compact_twice_is_a_noop`）。

## 7. 后续修复：配置里的非法值不再让请求失败（2026-12-19）

**来源**: C-6a 评审报告 §5 登记的既有项（`openspec/reports/c6a-review-report.md`）。用户于 2026-12-19 选择「先小修再 C-7」。

**问题**: `CompactionConfig.from_dict` 对非法值 `raise ValueError`——`auto` / `background` 不是布尔、`keep_tokens` / `context_window` 不是非负整数、`buffer` 不是合法份额或 token 数。`load_config()` 没有异常处理，而它有 28 处调用（服务端路由、CLI……）：配置文件或数据库里**一个值写错，所有需要配置的请求都 500**。§3.1 当初按「schema 拒绝非法值」实现，没有考虑加载路径上没有人接这个异常。

**决定**: 与 `McpConfig` 同一策略——`from_dict` 不抛异常。

- 非法的键在该层被丢弃：不进 `_explicit_fields`，所以不会用默认值盖掉低层合法的值。
- 记一条 warning，指明是哪个键、什么值、改用了默认值。
- `parse_buffer` 本身保持严格（直接调用仍抛 `ValueError`）；只有配置加载路径捕获它。
- **契约变更**: `Config.from_dict({"compaction": {"buffer": "100%"}})` 从抛异常改为忽略并使用默认值。原先断言抛异常的测试随之改为断言新契约。

**不在本次范围的同类风险**: `Config.__post_init__` 对 `temperature` / `max_tokens` 仍抛 `ConfigError`。它涉及顶层字段的程序化构造语义，另行处理。

**文件**: `src/cscode/core/config.py`（`CompactionConfig.from_dict` 与一个校验辅助函数）；`tests/test_compaction_policy.py`。

**验收**: (1) 非法的 `compaction` 值不抛异常，同一层里的合法值保留；(2) warning 指明键名与值；(3) 高层的非法值不覆盖低层的合法值；(4) 带非法值的配置文件能被 `load_config` 加载；(5) `parse_buffer` 对非法输入仍抛异常；(6) 全量 pytest / mypy / ruff。

**验证记录（2026-12-19）**

- 先改测试确认 RED：`Config.from_dict` 抛 `ValueError: compaction.auto must be true or false, got 'maybe'`，经 `load_config` 读配置文件的那条同样抛——这就是请求 500 的路径。实现后 GREEN。
- (1)–(5) 由 `tests/test_compaction_policy.py` 的 3 个新测试与改写后的 `parse_buffer` 测试覆盖；压缩 / 配置 / flag / 会话模型覆盖等相关测试 119 个通过。
- 真实服务进程对照，同一份含 `keep_tokens: -5` 与 `background: nope` 的配置文件：修复前 `GET /api/config` 返回 **500**，修复后返回 **200**，日志里有两条 warning，分别点名这两个键和它们的值。
- `ruff check src/` 干净；`mypy src/cscode/core/config.py` 无问题。
- 全量 `pytest tests/`：**3001 passed, 2 failed, 8 skipped**（11 分 47 秒）。2 个失败是 `tests/test_worktree.py` 既有的顺序相关失败，单独运行该文件 18 个全过。
