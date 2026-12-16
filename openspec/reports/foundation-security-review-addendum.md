# 地基与安全专项审查 — C-1 续审附录

**审查人**: 项目质量审查员（独立复核）
**日期**: 2026-12-16
**背景**: C-1 发现尚未修复（remove 仍单层 / stats 仍缺 unfinished+尾部 streak），本附录不重复该清单（见 `c1-continuation-review-report.md`）。本轮把审查推进到 C-2..C-21 全部依赖的**承重结构**：EventStore / 投影器，以及 C-0/C-1 新增 API 面的**安全态势**。

---

## F-1 [Important] EventStore.read() 默认 limit=1000 静默截断——所有投影路径共用该默认值

**位置**: `src/cscode/storage/event_store.py:87-89` — `read(aggregate_id, after_seq=0, limit=1000)`，docstring 自己写着 "callers should check has_more or paginate"，**但没有任何调用方这么做**。

**证据**:
- 15+ 个投影调用点全部使用默认值（`session.py:509/524/536/555/588/620/645/682-694/735/850/887`、`context_epoch.py:86/244`）——`_reload`、`find_message`、`fork` 的历史复制、`load`、上下文 epoch 构建，无一翻页、无一告警。
- 事件增速（`PERSIST_EVENT_TYPES`，app.py:139-152）：每轮 ≈ prompt.admitted + step.started/ended + text.ended + complete + **每次工具调用 3 个事件**（tool.called/success/failed，且开发者已登记 tool.success/failed 不参与消息投影——事件数涨得比消息快）。
- 真实 dogfood DB（`~/.config/cscode/cscode.db`，只读查询）：最大单聚合 **232** 事件、均值 8。当前 LLM 被订阅过期阻塞、工具链未跑，数据未触顶；一旦工具跑起来（每次工具调用 3 事件），工具密集会话几十轮即破 1000。

**触发场景**（一旦超限）:
- `SessionV2.load` / `_reload` 投影只看到前 1000 条 → `state.messages` 截断、`state.seq` 错误 → chat 上下文、fork 复制（`fork` 直接 `read()` 后按白名单复制）、导出、`to_session_info` 全部基于残缺状态
- `find_message` 找不到 1000 之后的消息 → revert/fork `before` 报 `MessageNotFoundError`，而消息真实存在
- `revert` 的 `target_seq < current_seq` 校验基准错误

**修复方向**（归 C-1 或单独小迭代）: 投影路径改为循环翻页读满（`after_seq` 游标推进直至不足 limit），或 read 默认 limit 提高 + 超限 logger.warning；最廉价的第一步是在 `read()` 返回 `has_more` 信息并在投影侧断言读满。

---

## F-2 [Important, 安全] 缺少 OpenCode 的 cross-site 请求防御；CORS 配置主动放行任意网站的跨站读写

**三段证据链**:

1. **CORS 全开 + 带凭据**（`app.py:426-432`）: `allow_origins=["*"]` + `allow_credentials=True`。安装版 Starlette 源码实证（`starlette/middleware/cors.py:167-178`）: `allow_all_origins and allow_credentials` 时 **ACAO 回显请求方 Origin**——任何网站（evil.com）的 preflight 都通过、响应都可跨站读取。
2. **localhost_only 中间件拦不住浏览器**（`app.py:494-506`）: 校验的是 `request.client.host`（TCP 对端地址）。本地浏览器发起的跨站 fetch 对端就是 127.0.0.1 → **通过**。该中间件只防远程网络直连（绑定 0.0.0.0 时的外部访问），不防网页驱动。
3. **全 API 无鉴权**: 无任何 Authorization/API-key 请求校验（grep 确认 `api_key` 仅用于 integration token 签发与 provider 配置状态）。

**攻击链**（具体触发）: 用户开着 CScode 桌面端（127.0.0.1:8080）浏览恶意网页 → 页面 JS `fetch("http://127.0.0.1:8080/api/session", {method:"POST", headers:{"Content-Type":"application/json"}, ...})` → preflight 通过（Origin 回显）→ client.host=127.0.0.1 通过 → 无鉴权 200 → **任意网站可创建会话、下发带工具指令的 prompt（读写文件）、读 `/api/files`、操作凭据/分享**。本地 agent 完全被劫持。

**OpenCode v2.5.1 的对应防御**（1:1 复刻目标下的行为差距）: `packages/server/src/request-site.ts:14-24` — 检查 `Sec-Fetch-Site: cross-site/same-site` +（navigate 模式 或 Origin 不在白名单）→ 403 `{"_tag":"ForbiddenError","message":"Cross-site requests to the API are not allowed"}`。无 Sec-Fetch 头的 CLI/TUI/SDK 客户端与 same-origin 请求放行。**CScode 完全没有移植这层**。

**修复方向**: 移植 request-site 语义——`/api/*` 上检查 `Sec-Fetch-Site`（cross-site/same-site 即拒绝，除非 Origin 命中白名单，白名单只放行 web UI 自身 origin）；CORS 从 `["*"]`+credentials 改为显式 origin 列表。非浏览器客户端无 Sec-Fetch 头不受影响，兼容性风险低。

---

## F-3 [Nit] localhost_only 的 403 响应仍是旧错误形状

`app.py:501-503` 直接返回 `{"error": "..."}`，绕过了 C-0 的异常处理器（不经 `raise`），与全站 `{"_tag": "ForbiddenError", ...}` 契约不一致。修 F-2 时顺手统一（OpenCode 的同语义 403 就是 `_tag: ForbiddenError`）。

---

## 本轮其余核验结论（无缺陷）

| 项 | 结论 |
|---|---|
| 版本号 7 处一致 | ✅ 全部 0.4.0（`__init__.py` / app.py / mcp client+server / tauri.conf / Cargo.toml / build.sh） |
| 开发者 §5.5 登记「失败仍记 outcome: succeeded」 | ✅ 属实——`Error` LLMEvent 走事件队列、`agent_task.result()` 正常返回导致 `mark_run_complete()` 照常执行（app.py:1021-1045），登记准确、归 C-2 合理 |
| 投影器 fork/revert/message_id 处理 | ✅ session.created 的 parent_id/fork/metadata 正确入投影；reverted 按 `seq <= target_seq` 截断；message_id 带确定性 legacy 回退 |
| 事件表约束 | ✅ `UNIQUE(aggregate_id, seq)`（db.py:151），append 有 per-aggregate asyncio 锁（单进程假设下正确） |
| 全量套件（昨日清场跑） | 2805 passed + 2 既有 worktree 失败，与开发者声称一致；今日工作区无变化，结果仍有效 |

## 结论

- **F-1**（投影截断）建议随 C-1 一起修或紧随其后——C-2 的 inbox 投递、C-3 的 subagent 恢复全部建在 `read()` 之上，越晚修波及面越大。
- **F-2**（cross-site 防御）是安全红线级差距：本地 agent 可被任意网页驱动。OpenCode 有现成语义可移植，且这正是 1:1 复刻目标内的行为（不是额外需求）。建议排在 C-2 之前或并行处理，连同 F-3 顺手统一错误形状。

修复优先级（累计，含上一份报告）:
1. C1-1 递归删除（~40 min）
2. C1-2 stats unfinished（~15 min）
3. **F-2 cross-site 防御 + CORS 收紧（~1 h）** — 安全红线
4. **F-1 read() 翻页（~40 min）**
5. C1-3 streak（~10 min）/ C1-4、C1-5、F-3 登记或对齐（~30 min）
