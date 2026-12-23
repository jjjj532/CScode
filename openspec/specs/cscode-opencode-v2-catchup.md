# CScode 追赶 OpenCode V2.5.1 Spec v1.0

> **依据**：`docs/opencode-v2-gap-analysis.md`（源码级差距，全部带 `文件:行号` 证据）+ `docs/cscode-catchup-iteration-plan.md`（4 批 22 个迭代）
> **基线**：OpenCode v1.18.18（`opencode-dev-10`，上一轮 G-1~G-12 所用）→ **v2.5.1**（`opencode-dev-12`，2026-12-09）
> **CScode**：0.4.0（`b2699bb`）
> **状态**：5 项决策全部确认；`Task Approved` 2026-12-14 → BUILD
> **本轮目标（用户明确）**：用 CScode 现有技术栈 **1:1 复刻** OpenCode v2.5.1 的功能与行为

---

## 1. 要解决的问题

OpenCode 在上一基线之后完成 V1→V2 重写并发布 30 个版本。CScode 目前：

- 44 个 API 分组中 **12 对齐 / 5 半实现 / 27 缺失**（214 vs 101 端点）
- 32 个内置工具中 **缺 20**（含 subagent、codemode、wait/cancel、session-*、env-secret）
- 15 张表 vs ≈35 张；插件钩子 3 个 vs 完整 hook 族
- 16 项能力「核心层已有、协议层缺」（revert、fork、inbox 持久化、bash 超时转后台、MCP 管理、Code Mode、subagent 等）

目标：**1:1 复刻功能与行为**（端点路径、事件名、工具语义、配置键、CLI 命令集、Desktop/TUI 特性全部一致），实现保持 Python/FastAPI/SQLite/Tauri/React/Textual。

## 2. 预期行为（按批次）

| 批次 | 迭代 | 完成后用户可感知的行为 |
|---|---|---|
| A 会话核心 | C-0~C-5 | 可 fork/revert 会话；重启不丢排队 prompt；agent 可派生后台子代理并等结果；长命令超时自动转后台并回报；终端跨重启保留；长对话压缩无停顿 |
| B 工具生态 | C-6~C-10 | MCP 服务器可经 API 管理且断线不丢工具；Code Mode 可开关；skill/command 可经 API 发现；可创建定时任务；新增 10 个工具 |
| C 平台 | C-11~C-16 | 特性可经 flag 门控；插件可拦截模型 HTTP、按优先级覆盖工具；权限可按项目/托管策略；可发布 artifact；多模态生成；`cs run -w`；provider 目录对齐 |
| D 服务端与客户端 | C-17~C-21 | 多客户端附着同一托管后台服务；可配对远程访问；Desktop 支持 tabs/未读/搜索/Question UI/Automations 面板/内置浏览器/LaTeX+Mermaid；TUI 对齐 + 主题 token；全端中英文；CLI 20 个命令对齐 |

## 3. 不做

Rust/Rune 语言迁移（技术栈决策）、OpenCode 自有云（Go/Zen/Console，用户确认跳过）、集群化执行（OpenCode 自身未实现）、`simulation` `http-recorder` `nav-menus` `data` `identity` `storybook`（录制回放/测试工具/官网站点，非产品功能）。**内置浏览器、LaTeX/Mermaid 渲染、主题系统已纳入范围。**详见计划 §2。

## 4. 验收标准

### 4.1 每个迭代通用
- TDD：先失败测试后实现；`pytest tests/ && mypy src/ && ruff check src/` 全绿
- 至少 1 条真实 LLM 链路（kimi-k2.6 @ 千帆）；涉及 MCP 用真实 stdio server。**2026-12-17 用户决定：Token Plan 暂不续费，本条暂缓执行**——依赖真实 LLM 的验收项必须登记到 §4.3，不得省略、不得以单测通过代替
- 新端点先落 `/api/experimental/<group>/...`，响应字段名与 OpenCode 对应端点一致（附 diff）
- 现有 2,705 个测试与 `ui_full_test.py` 不退化
- 迭代报告写 `openspec/reports/`，loop-state 归档 `.opencode/loop-state/`，metrics 追加一行

### 4.2 关键迭代的硬验收（可实测）
| 迭代 | 验收 |
|---|---|
| C-0 | `GET /api/session` 与 `/api/sessions` 同构；`/api/experimental/ping` 200 |
| C-1 | fork 后子会话历史一致且可独立对话；revert 后 inbox 为空 |
| C-2 | enqueue 后 `kill -9` 重启，未投递项继续执行；同 `item_id` 重复 POST 只入队一次 |
| C-3 | 父会话派生 2 个 subagent 后可继续对话；子 idle 时父收到 `<background-result>`；重启后 running 子会话恢复 |
| C-4 | `sleep 300` 30s 时转后台并返回 job id，完成后父会话收到结果；重开桌面端 scrollback 仍在 |
| C-5 | 80% 阈值时后台已生成摘要；10 张大图触发 413 后自动裁剪成功 |
| C-6 | kill MCP server 后工具仍在 `GET /tools`，重启后下次调用成功 |
| C-7 | 默认配置（on）下「列目录并读第一个文件」只 1 次 `execute`；脚本无法直接读写文件，写文件只能经 `tools.write`，与原生 `write` 调用受同一套权限规则约束；含 `import` / `open` / `eval` / `__class__` / 类 / `with` / `async` 的脚本在运行前被拒绝；flag off 时与现状一致 |
| C-8 | 放 skill 文件后 `GET /skill` 出现；连续 put 3 条 entry 后 prompt cache 命中 |
| C-9 | 每分钟 automation 90s 内触发；pause 后不触发 |
| C-12 | 插件替换模型响应为固定文本；同名工具后者覆盖、dispose 后前者恢复；插件 sleep 5s 时 `/api/health` 即时 200 |
| C-17 | Desktop + TUI + CLI 三端 `/api/health` 同一 pid；扫码配对后可发 prompt |
| C-21 | `cs run --message "..." --format json` 输出字段与 OpenCode 一致；`cs stats --json` 与 sqlite 直查一致 |

### 4.3 暂缓的真实 LLM 验收登记（续费后集中补跑）

| 迭代 | 暂缓项 | 当前替代证据 |
|---|---|---|
| C-0 | 成功路径下 `text.delta` / `text.ended` / `tool.*` 事件的 `event` 双写 | `stamp()` 映射单测；真实流仅在 403 错误路径上验证了 5 种事件 |
| C-1 | 会话级 `switchModel` 在真实推理中生效；真实运行下的 `Info.time.busy/idle`、`outcome` | `_config_for_session` 单测；403 路径验证了 `busy/idle` 的投影 |
| C-2b | steer 在步边界生效；重启后未投递项继续执行 | 未开始 |
| C-5a | 真实摘要的质量；摘要成功后下一轮上下文的实际效果 | 触发与调度已用假摘要器验证（30 个测试）；真实服务器在 provider 403 下只走通「摘要失败 → 保留历史」；窗口大小暂用 `compaction.context_window` 配置代替 models.dev（C-16） |
| C-5b | provider 拒绝（413 / 上下文超限）后的恢复；`prompt.source: "live"`；`context/raw`；`session.context` | 未开始，需真实 provider 才能验证 |
| C-6 | 模型在真实对话中选择并调用 MCP 工具、看到结果后继续 | 只证明了工具在 agent 实际使用的注册表里、且经注册表调用成功（manager / 端点测试 + 真实服务进程冒烟）；传输层对官方 SDK 构建的 server 实测通过。模型是否会用，未验证 |
| C-7a | 默认配置下 prompt「列出 /tmp 并读取第一个文件」只产生 1 次 `execute` 调用；现有工具链的真实回归；模型写出的 Python 是否落在子集内，不在时的诊断是否足以让它改正 | 已用假 LLM 证明：flag 开时模型只看到直出工具与 `execute`，系统提示含说明与目录，flag 关时工具定义与系统提示逐项不变（`test_codemode_wiring.py`）；脚本经 `execute` 走同一个 `settle`，`all_settled` 两次 settle 一次结果，`ToolError` 可捕获（`test_codemode_tools.py`、`test_codemode_execute.py`）。模型会不会写、写得对不对，未验证。另：§4.2 的「沙箱外写入被拒」已被决策 D6 取代（不接子进程沙箱，隔离来自「程序只能调用工具」），对应的可实测项是设计 §4 验收第 5 条（含 `import` / `open` / `eval` / `__class__` / 类 / `with` / `async` 的脚本在运行前被拒绝），已由 `test_codemode_analysis.py` 覆盖；§4.2 那一行已于 2026-12-23 改写（原文「沙箱外写入被拒」假定的是子进程沙箱的目录级限制，C-7a 不提供，原生的 `write` 工具今天也没有） |

补跑条件：Token Plan 续费或更换可用 provider。补跑时逐项销账并在本表标注日期。

## 5. 决策记录

| # | 事项 | 决定 | 状态 |
|---|---|---|---|
| 1 | 技术栈 | Python + Tauri + React + Textual | ✅ 已确认 |
| 2 | C-17 托管后台服务 | 纳入，Batch D | ✅ 已确认 |
| 3 | Code Mode 默认值 | **直接默认 on**，不做 off 过渡；flag 保留 | ✅ 已确认 |
| 4 | 路径策略 | 别名层，不破坏现有 UI | ✅ 已确认 |
| 5 | OpenCode 自有云 | 跳过 | ✅ 已确认 |
| 6 | 真实 LLM 验收 | Token Plan 暂不续费；依赖项登记暂缓（§4.3） | ✅ 用户决定 2026-12-17 |
| 7 | C-2 范围 | 拆为 2a（inbox 模型 + 端点 + outcome 修复）与 2b（执行模型）；设计 `docs/plans/c-2-inbox-design.md` §5 的 5 个决策点全部确认 | ✅ 用户确认 2026-12-17 |
| — | 门禁 | `Task Approved`：**仅 C-2a**；C-2b 需单独批准 | ✅ 2026-12-17 |

Code Mode 说明见 `docs/cscode-catchup-iteration-plan.md` §7.1。

## 6. 与上一版 spec 的修正

| 旧结论（`cscode-iteration-upgrade.md` v1.0） | 本次核查 |
|---|---|
| 子代理体系 ✅ 已实现（`AgentMode + SubAgentOrchestrator`） | **误判**：`core/sub_agent.py:1-12` 仅处理 `@tool:` 提及；注册表无 subagent 工具 → 列为 C-3 |
| codemode ❌ 无（G-4）→ G-4 已交付 | G-4 交付的是进程级脚本沙箱 `SandboxRunner`，包外 0 处 import，**与 codemode 不等价** → 列为 C-7 |
| Plugin v2 ✅ 已实现 | 仅 3 个钩子，无 transform 注册 / 异步加载 → 列为 C-12 |
