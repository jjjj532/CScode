# C-5a 上下文韧性 — 独立评审报告

**审查人**: 项目质量审查员（独立复核）
**日期**: 2026-12-18
**审查对象**: 未提交工作区（`core/compaction.py` 等新增 4 源文件 + 3 测试文件 / `server/compactor.py`、`core/config.py`、`server/app.py`、`routes/opencode_session.py`、`server/system_prompt.py` 等修改，+478/−98）
**参照**: `docs/plans/c-5-context-resilience-design.md`（§6 as-built）+ `github/opencode-dev-12`（`core/src/session/compaction.ts`、`schema/src/config/compaction.ts`、`schema/src/session-context-usage.ts`、`protocol/src/groups/session.ts`）

---

## 结论：**Approve**（评审前 2 项发现，均已在同一工作区按 TDD 修复）

## 1. 保真度对照 opencode-dev-12（全部一致）

| 对照项 | 参照源 | 结果 |
|---|---|---|
| `calculateCeiling` 四分支：未知窗口→无穷；百分比取整；buffer ≥ window 忽略；默认 reserve | compaction.ts:1229-1237 | ✅ 逐行一致；百分比用 `floor(x+0.5)` 等价 `Math.round`（Python `round` 是银行家舍入，不能用） |
| `Percent` 正则与 token 数校验 | schema/config/compaction.ts:11 | ✅ `[1-9]\d?(\.\d+)?%` 同源；`0%`/`100%` 拒绝；`calculate_ceiling` 对未校验入参仍自防（`"100%"` 落默认分支） |
| keep 语义（`oldestToDrop` 跨越消息计入保留尾；keep=0 → 全折叠） | compaction.ts:1074-1124 | ✅ 等价；「尾内含全部消息则不压缩」为登记偏差（design §6.2-2），语义自洽 |
| `Info`/`Step`/`Bucket`/`BucketItem`/`PromptPart`/`Window` 字段 | schema/session-context-usage.ts | ✅ 逐字段一致；bucket ID 用合法字面量子集；`delta` 允许负值同 `Schema.Int` |
| 端点：路径 / `topItems` 1–50 默认 12 / `includeText` / `{data}` 信封 / 未知会话 404 | protocol/groups/session.ts:577-589 | ✅ 一致（`_load` 404 语义既有） |
| 登记偏差（`window.model` 字符串、`source: "estimated"`、cache/media 恒 0、`context_window` 代替 models.dev、SSE 归 C-2b） | design §6.3 | ✅ 与实现相符 |

## 2. 发现与处置

### C5a-1 [Important] `_baseline_for` 空 candidates + `keep_tokens=0` → IndexError（回归）

**位置**: `server/compactor.py:40`（评审时行号）。

**触发**: legacy 端点 `POST /api/sessions/{id}/compact` 对已完全折叠的会话**再次调用**（如 UI 连点两次）——上一压缩后无新事件 → `candidates = []` → `events[-1].seq` 越界 → 路由 `except` 转 **500**。旧代码此路径返回 200 + 退化事件，属行为回归。auto 路径 `keep_tokens=15000 > 0` 安全；`keep_tokens` 配置为 0 时 auto 路径同样可达。

**测试漏检根因**: `test_history_folded…` 的二次 compact 用 `keep_tokens=100`，恰好走安全分支；无 `keep_tokens=0` 的空 candidates 用例。

**处置（TDD）**: 先补单元 + 端点两个回归测试确认 RED（`IndexError: list index out of range` @ compactor.py:40，与推演一致）→ `_baseline_for` 加空列表守卫返回 0 → GREEN。回归测试保留：
- `test_compactor.py::test_compacting_again_with_nothing_new_and_no_keep_budget_is_a_noop`
- `test_routes_session_compact.py::TestSessionCompactEndpoint::test_compact_twice_is_a_noop`

### C5a-2 [Nit] 就地压缩摘要器忽略会话级模型覆盖（两路径不一致）

**位置**: `app.py::_compact_inline_if_needed` 传原始 config；后台路径 `_schedule_background_compaction` 传 `_config_for_session(...)`。`background: false` + 会话级模型覆盖时，摘要用错模型。

**处置**: 一行对齐为 `_config_for_session`，与后台路径一致。

### 观察与既有项

- 观察不修：策略测量口径不含附件 `file_context` 与插件上下文（design §3.3 已声明口径，端点与策略同口径自洽）→ 触发至多晚一轮，可接受。
- `[Pre-existing]`: `tests/test_worktree.py` 2 个顺序依赖失败（单跑 18/18 过，diff 不触及 worktree），与 09:12 既有记录一致，不阻塞。
- 评审中**已修的实现期缺陷**（基础系统提示丢失、配置合并 500）经源码与回归测试复核确认修复有效（`_build_context_messages` 恒插基础提示 + inline 测试断言首位；`CompactionConfig.from_dict` None 跳过 + merge 显式字段 + YAML 路径回归测试）。

## 3. 验证证据（checker 复跑）

| 项 | 结果 |
|---|---|
| 定向（compactor/routes_compact/policy/context_usage/background） | 43 passed（修复后复跑 23 passed） |
| 全量 | `2889 passed, 8 skipped, 0 failed`（437s，排除既有 worktree 文件；与基线 2903−16 精确对账） |
| mypy / ruff | 触及 6 源文件 0 issue / 全绿 |

## 4. 处置记录

发现修复并入交付提交：`8602b7c`（feat: C-5a，含 2 个回归测试与 2 处修复）、`579c869`（docs: 设计 §6.6 评审记录 + ratchet + spec 登记）。未 push（发布由用户触发）。
