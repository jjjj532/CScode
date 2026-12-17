# 三轮审查发现修复验证 + C-2 设计审查 — 闭环报告

**审查人**: 项目质量审查员（独立复核）
**日期**: 2026-12-16
**审查对象**: 5 个新提交（`e2f5594` C-1 落地 / `6cfed59` cross-site 防御 / `9c3df3d` read 翻页 / `423344d` 文档 / `8361e40` pytest 挂起修复）+ `docs/plans/c-2-inbox-design.md`（设计完成，未实现）

---

## 1. 修复验证：三份报告的全部发现均已闭环 ✅

| 报告 | 发现 | 修复验证（复核人实测/源码核验） |
|---|---|---|
| C-0（7 项） | F-1..F-7 | 上一轮已全部验证闭环（`c1-continuation-review-report.md` §1） |
| C-1 | **C1-1** remove 非递归 | ✅ 探针：fork→fork→删根，child/grand **双双 404**。实现优于建议：`_descendants()` 全树收集 + `_interrupt_and_wait()`（取消 agent 任务 + 等锁，忙则 409 `SessionBusyError`）+ 逆序删除（子先于父，对齐 OpenCode core/session.ts:439-452 的顺序语义） |
| C-1 | **C1-2** detail usage 缺 unfinished | ✅ 探针：`read: unfinished=0`、`bash: unfinished=1`（未结算的 tool.called 按 (session, tool_call_id) 集合差计算）——与 OpenCode stats.ts 口径一致 |
| C-1 | **C1-3** streak 语义 | ✅ 改为 longest run（docstring 明注 "OpenCode longestStreak"） |
| C-1 | **C1-4** 计数口径 | ✅ `sessions` 改为区间内**有活跃记录**的会话（docstring 注明 "not creation events"，对齐 stats.ts `sessions.size`）；探针确认 |
| C-1 | **C1-5** order 参数 | ✅ `Literal["asc","desc"]` 默认 desc |
| C-1 | **C1-6** stats 逐会话全量重放 | ✅ 顺带解决：`compute_session_stats` 移除 `event_store` 参数，provider/model 直接从 created/updated 事件 data 读取（session_stats.py:165-177），不再重放投影 |
| 地基 | **F-1** read() 截断 | ✅ 翻页读满（游标 `cursor_seq = rows[-1]["seq"]` 推进 + 不足一页提前终止——我逐行核验无死循环可能）；配套 `test_event_store_read.py` 3 测试含 >1000 事件投影完整性 |
| 安全 | **F-2** cross-site 防御缺失 | ✅ `request_site.py` 忠实移植（Sec-Fetch-Site cross-site/same-site + navigate 拒绝 + Origin 白名单）；探针：`Sec-Fetch-Site: cross-site` + `Origin: https://evil.com` → **403 ForbiddenError**；same-origin / 无头（CLI/TUI）→ 200；CORS 改为 loopback+tauri renderer 正则白名单（`allow_origins=[]` + regex），`CSCODE_CORS_ORIGINS` 环境变量扩展，偏差有文档说明；配套 9 测试含「CORS 不再回显任意 Origin」 |
| 安全 | **F-3** 403 旧错误形状 | ✅ body = `{_tag: ForbiddenError, message}` |
| — | pytest 挂起（我超时判别为 CPU 争抢的同一现象） | ✅ 根因比我判断的更深：**失败的异步测试 + 未关闭的 DB 连接会让 pytest 僵而不退**（aiosqlite 工作线程存活）；`8361e40` 在 conftest 里处置连接。复核人今日亲历同机制：探针脚本异常后进程 0% CPU 僵住 7 分钟——修复判定正确，我此前的「纯 CPU 争抢」结论不完全 |

**修复质量总评：两轮全绿。** C1-1 的 interrupt-and-wait、C1-6 的参数移除、F-2 的忠实移植+可配置扩展，都超出报告的最低要求且各有配套回归测试。

## 2. C-2 设计审查（设计完成、未实现）：**通过，可进入实施门禁**

| 维度 | 结论 |
|---|---|
| 现状核查 | **高质量**：用 codegraph 实证 `InputInbox.dequeue` 的 4 个调用方全是测试——**投递路径在生产中根本不存在**，推翻了迭代计划「缺持久化」的根因判断（这正是 AGENTS.md Ratchet 要求的核查纪律） |
| OpenCode 契约 | 逐项对源码核验通过：prompt 幂等/409 语义（groups/session.ts:386-389 原文一致）、inbox Item/Delivery/payload 形状（session-inbox.ts:11-60）、interrupt `?resume=` + `{interrupted: bool}`（:802-820）、inbox 四事件名。唯一省略：prompt 错误清单缺 `SkillLoadError`（skill 引用触发，归 C-8，可接受） |
| 吸收前轮反馈 | ✅ /api/event 硬约束（type 字段、无 event 字段、server.connected、15s 心跳、?types= 过滤）原样写入 §1；outcome:failed 修复纳入 2a |
| 范围拆分 | 2a（数据模型+端点，不动执行）/ 2b（执行模型重构）拆分正确——2b 改的是 chat_stream 的执行路径，单独评审风险更低 |
| 风险决策点 | 5 项待用户确认（含真实 LLM 依赖声明）——门禁姿态正确 |

**给实施的两个提醒**（不阻塞）：
1. 2b 的「事件总线」与既有 `WebSocketManager._event_bridge`、`GET /api/events`（SSE）三方并存，实施时需明确合并/替代关系，避免第三套事件通道。
2. 2a 的旧事件名只读兼容（`input.*` → 新投影）要覆盖 `commit_revert` 里 `InputInbox.clear()` 的调用路径（C-1 引入），改名后两处语义需同步。

## 3. 验证证据

| 项 | 结果 |
|---|---|
| 修复相关 7 个测试文件（含 request_site/event_store_read/stats/lifecycle 等） | **92 passed** (21.8s) |
| 递归删除 / cross-site / stats 三组探针 | 全部预期值（§1 表） |
| 全量套件 | **2 failed, 2829 passed, 8 skipped** (510.74s)——2805 + 24 条修复配套新测试；2 败仍为既有 `test_worktree` 顺序依赖用例，与历次基线一致；无新增失败 |

## 4. 结论

- **C-1 及三轮审查全部发现：已修复并验证，可保持提交状态。**
- **C-2 设计：通过。** 5 个决策点（2a/2b 拆分等）待用户确认后进入实施——按流程需新一轮 `Task Approved`（计划级门禁已覆盖，但 2b 的执行模型变更建议单独确认）。
- 遗留阻塞不变：千帆 Token Plan 过期——2b 的核心验收（steer 步边界、重启恢复）明确依赖真实 LLM，建议续费后再启动 2b；2a 无此依赖可先行。
