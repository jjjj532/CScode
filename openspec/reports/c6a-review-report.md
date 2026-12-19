# C-6a MCP 管理与断线韧性 — 独立评审报告

**审查人**: 项目质量审查员（独立复核）
**日期**: 2026-12-18/19
**审查对象**: 未提交工作区（`mcp/manager.py`、`mcp/tool.py`、`mcp/store.py`、`routes/opencode_mcp.py` 新增；`mcp/client.py` 重写；config/tool_registry/db/app/state/routes 修改；6 个测试文件 + `mock_mcp.py` 重写 + 官方 SDK server，约 3078/−408）
**参照**: `docs/plans/c-6-mcp-design.md`（as-built）+ `github/opencode-dev-12`（`protocol/src/groups/mcp.ts`、`schema/src/mcp.ts`、`core/src/mcp/index.ts`、`lifecycle.ts`、`client.ts`、`core/src/tool/runtime.ts`、`server/src/handlers/mcp.ts`）+ MCP 规范 2025-06-18 §Transports

---

## 结论：**Approve**（评审前 1 项 [Important] 已按 TDD 修复；另 1 项观察记录不修）

## 1. 根因核查复核（动手前证据链成立）

实现者的三个「动手前发现」均有可复核证据，其中最关键的一条经我独立复验：**旧客户端的 LSP `Content-Length` 分帧从未连上任何真实 server**——mock 与测试同说错误方言导致全绿假象；官方 SDK 交叉验证（`test_talks_to_a_server_built_with_the_official_sdk`）在本会话**重跑 PASSED（实跑非跳过）**，协商协议版本 `2025-06-18`。这一交叉验证设计（不用自写 mock 单方面作证）正是 Ratchet 要求的「对官方实现验证」，质量高。

## 2. 保真度对照 opencode-dev-12（除 §2.1 发现外全部一致）

| 对照项 | 参照源 | 结果 |
|---|---|---|
| 6 端点：`GET /api/mcp`（Location 信封）/ `PUT`/`DELETE`/`connect`/`disconnect`（204）/ `GET /api/mcp/resource` | protocol/groups/mcp.ts | ✅ 路径、payload `{config}`、错误 `_tag`+`server`、未知 404 全一致 |
| `Mcp.Resource` / `ResourceTemplate` / `ResourceCatalog` 字段与可选省略 | schema/mcp.ts:131-151 | ✅ 逐字段一致 |
| 状态语义：`Failed` 保留工具下次调用重连 / `Disabled` 撤下 / `connect` 覆盖 disabled / 掉线原因入 error | lifecycle.ts + index.ts:159 | ✅ `_dropped` 不撤工具、`_connect` 不检查 disabled（与 OpenCode "overriding a disabled configuration" 一致） |
| 工具命名 `normalizedName(server)_normalizedName(tool)`，纯前缀 | core/tool/runtime.ts | ✅ 正则 `[^a-zA-Z0-9_-]` → `_` 一致；冲突先到者保留为登记偏差 |
| 三段超时默认 startup/catalog 30s、execution 12h；毫秒配置；server 级覆盖全局 | core/mcp/client.ts | ✅ 一致（全局只读一次为登记偏差 #7） |
| 退避 1s、2s、4s… 封顶 10s；`connect` 不受退避限制 | resilience.ts | ✅ 一致（冷启动专用调度为 C-6b 登记项） |
| `mcp.servers` 配置不抛异常（`load_config` 每请求调用） | — | ✅ `McpConfig.from_dict` 吞掉非法形状记警告；非法 server 以 `failed`+原因入列 |
| 设置界面桥接（`mcp_servers` 折算、显式 `mcp.servers` 优先、空 `mcp` 段不算清空、保存后 reconcile 不重启无关 server） | — | ✅ 端点测试 `test_servers_saved_by_the_settings_screen…` 全覆盖 |
| 登记偏差 8 项（design §6） | — | ✅ 与实现逐一相符 |

## 2.1 [Important] 发现：`Mcp.Status` tagged union 被摊平（未登记 wire-shape 偏差）

**位置**: `mcp/manager.py::MCPServerEntry.to_server`（评审时版本）。

**证据**: OpenCode 的 `Mcp.Server.status` 字段持有**嵌套对象**——`core/src/mcp/index.ts:159` `{ status: "connected" }`、`:1341` `status: status(entry)`、`:1573` `status: { status: "pending" }`；`lifecycle.ts:186-198` offline 各形状同构；schema 侧 `Status = Schema.Union([...]).pipe(Schema.toTaggedUnion("status"))`。CScode 实现摊平为顶层 `"status": "failed"` 字符串 + `error` 兄弟字段。**按 schema 解码的 OpenCode 客户端会拒绝该形状**——OpenCode 方言端点的全部意义即兼容此类客户端。设计 §6 偏差表未登记此项。

**处置（TDD）**: 先将 `test_mcp_endpoints.py` / `test_mcp_manager.py` 约 30 处断言改为嵌套形状 → **RED（40 failed）** → `to_server` 改为 `{"name", "status": {"status", "error"?}, "title"?}` → **GREEN（130 passed）**。测试自此锁定嵌套形状，防再次摊平。

## 2.2 观察不修：连接成功与 `entry.client` 赋值间的极窄 `pending` 窗口

server 在 `tools/list` 应答后、`entry.client = client` 前死亡：掉线回调因 `entry.client` 尚为 None 早退，末尾 `client.is_connected` 检查只拦不报 → 状态短暂停留 `pending`（工具已注册且保留，`retry_at` 已重置 0）→ 下次 `call_tool` 立即重连自愈。窗口为微秒级、自愈无副作用，记录于 design §8，不构成缺陷。

## 3. 评审中追查并推翻的疑点（记录以防重查）

`McpConfig` 无 `merge` 方法（其余子配置有）——一度怀疑 `Config.merge` 双层带 `mcp` 时崩溃。**实测推翻**：`Config.merge` 全程操作 asdict 的 dict 形态，`Config.__post_init__`（config.py:463-467）把 dict 值重新实例化为子配置；两层合并（YAML+db）实测类型与 servers 保留均正确。已写入 AGENTS.md ratchet：不要按 CompactionConfig 模式给每个子配置补 merge。

## 4. 验证证据（checker 复跑）

| 项 | 结果 |
|---|---|
| MCP 相关 8 文件（含嵌套形状修复后） | **130 passed** |
| 官方 SDK 交叉验证 | 本会话重跑 **PASSED（实跑）**，协商 `2025-06-18` |
| 全量 | `2982 passed, 8 skipped, 0 failed`（567s，排除既有 worktree 文件；与实现者基线 2998−16 精确对账） |
| ruff / mypy | `src/` + 触及的 10 文件全绿 / 触及模块 0 issue（tests/ 322 条为无关旧债，C-6a 验证口径为 `ruff check src/`） |

## 5. 沿带确认的既有项（不阻塞本轮）

- `tests/test_worktree.py` 2 个顺序依赖失败：单跑 18/18 过，diff 不触及 worktree 代码。
- **`CompactionConfig.from_dict` 对非法原始值抛 ValueError 而 `load_config` 无异常处理 → 所有请求 500**（C-5a 引入的潜在风险，实现者已登记、本轮不修以保 diff 外科性）——**建议下一迭代以 `McpConfig` 的不抛异常模式专项修复**。
- `web/src/lib/api/generated/endpoints.ts` 与路由漂移；重新生成前需先解决生成器命名确定性问题（实现者已登记）。

## 6. 处置记录

发现修复并入交付提交：`186f659`（feat: C-6a，含嵌套形状修复与随形状更新的测试）、`d2ed0c5`（docs: design §8 评审记录 + AGENTS.md ratchet + spec 登记）。未 push（发布由用户触发）。
