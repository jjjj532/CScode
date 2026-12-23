# C-7 Code Mode — 设计（Design is Truth）

**迭代**: C-7 · **日期**: 2026-12-19 至 23 · **状态**: 决策已定；C-7a 已 `Task Approved`，2026-12-19 至 22 实现并走完四轮评审闭环（§7.5–§7.7 与评审报告），2026-12-23 清掉既有 mypy 错误与一处测试环境泄漏后三道门禁全绿（见 §7 状态）。真实 LLM 验收按 spec §4.3 暂缓
**门禁**: D1–D6 已由用户于 2026-12-19 确认（见 §1）；C-7a 的任务清单（§6）已于 2026-12-19 获 `Task Approved`。C-7b / C-7c 未获批
**参照**: `github/opencode-dev-12/packages` — `packages/codemode`（README、`codemode.ts`、`catalog`、`tool-runtime.ts`、`tool-schema.ts`）、`core/src/codemode/*`（`tool.ts`、`catalog.ts`、`instructions.ts`、`repl.ts`、`agents.ts`…）、`core/src/tool/runtime.ts`、`core/src/tool/model-policy.ts`、`core/src/tool/plugin/*`；npm registry（`psychoscript`）；PyPI（`quickjs`）

> 计划文档 `docs/cscode-catchup-iteration-plan.md` 对 C-7 的三条前提经核查不成立或不准确，见 §0 的第 1、3、8 行。

## 0. 核查结论（先于设计）

| # | 事实 | 证据 | 对计划的影响 |
|---|---|---|---|
| 1 | **Code Mode 的语言不是 `packages/codemode` 解释执行的。** 语言是外部 npm 包 psychoscript（受限、可挂起恢复的类 JavaScript 解释器，0.20.0，MIT，用 `acorn` 解析）。`@opencode/codemode` 建在它之上：工具与 schema、目录与命名空间、`search`、hooks、`maxToolCalls`、`CodeMode.make` | `packages/codemode/README.md`；该包下没有词法/语法分析或求值器 | 计划任务 1「JS 子集解释器（`packages/codemode`，含预算与诊断代数）」不准确 |
| 2 | **规模很大。** core 侧约 6100 行 / 15 个文件，`packages/codemode` 约 4100 行，再加 psychoscript | `wc -l` | 一轮做不完，必须切片 |
| 3 | **v2.5.1 的 flag 注册表里没有 `codemode`。** Code Mode 默认启用；工具按 `defaultCodeMode = tool.options?.codemode !== false` 决定是否进入 Code Mode | `core/src/tool/runtime.ts:410`；`core/src/flag/resolve.ts` 无命中 | 开关方式由 D2 重新决定 |
| 4 | **full 模式下保持原生调用的工具**：`todowrite`、`question`、`env-secret`、子 agent 相关工具、本身即 Code Mode 的 MCP server。`read` / `edit` / `glob` / `grep` / `webfetch` / `websearch` 按模式有条件地进入 Code Mode | `grep 'codemode: false' core/src` | 决定 CScode 的 direct 集合 |
| 5 | **模型策略**：full Code Mode 下隐藏 `glob` / `grep` / `webfetch`；GPT-5+ 隐藏 `edit` / `write`（用 `patch`），其它模型隐藏 `patch`；默认没有直出工具 | `core/src/tool/model-policy.ts` | 按模型的部分依赖 C-16 |
| 6 | **`execute` 的契约**：输入 `{code}`（full 模式另有 `timeout`、`background`）；纯代码，不要代码围栏；只用 `tools` 调用目录里或 `search` 返回的工具；没有 import、文件系统、定时器；建议显式返回；独立调用并行发起；full 模式默认 2 分钟后转后台 | `core/src/codemode/tool.ts:238-292` | 功能上要 1:1 的部分 |
| 7 | **结果与限额**：`Result = Success{ok, value, warnings?, logs?, truncated?, toolCalls[]} | Failure`；「程序失败是数据，不是异常」；限额 `timeoutMs` / `maxToolCalls` / `maxOutputBytes` | `packages/codemode/src/codemode/codemode.ts:197-223, 289-292` | |
| 8 | **目录（catalog）**：header + 分块——带签名的工具、命名空间、「Other tools」（预算 2000 token）、「More tools aren't listed here」；通过 Instructions 下发，并有增量更新 | `core/src/codemode/catalog.ts`、`instructions.ts` | |
| 9 | **CScode 没有 Code Mode。** 两个现成但无人使用的起点：`sandbox/runner.py`（子进程沙箱）和 `sandbox/interpreter.py`（G-11 的 Python 子集 AST 解释器，551 行，已支持 `tools_ns.tool(...)` 与步数预算，但禁止 `try` / `raise` / `class` / `async`，只有列表推导，且有 `import` 之外的明显缺口）。都只有测试在引用 | `grep`；`tests/test_interpreter.py` | 计划只提了前者 |
| 10 | **flag 模型（C-11）**：普通 flag 在 local / dev 渠道默认开，在 release 渠道默认关 | `src/cscode/core/flag.py` | D2 的落地方式 |
| 11 | PyPI 的 `quickjs` 没有 cp313 / cp314 的 wheel | `pypi.org/pypi/quickjs/json` | 与 D1 无关了（见下），留作记录 |

## 1. 决策记录（用户 2026-12-19 确认）

**用户对目标的澄清**：「1:1 复刻指的是**功能上** 1:1；整体技术栈要遵循现有的 CScode。」

| # | 决定 | 结论 |
|---|---|---|
| D1 | 脚本语言与运行时 | **Python 子集语言**，用 CScode 现有的 Python 栈实现（Python 自带的 `ast` 解析 + 自己的白名单求值器）。不引入 Node、不引入原生 JS 引擎、不用 Python 再写一个类 JS 解释器。功能与 OpenCode 的 Code Mode 一一对应，只是脚本语法是 Python |
| D2 | 默认开关 | **注册为普通 flag `codemode`**：local / dev 默认开，release 默认关；等语言的符合性测试通过后再改为非实验特性。（这改掉了此前「不做 off 过渡」的决定。） |
| D3 | 切片 | C-7a / C-7b / C-7c，见 §2 |
| D4 | Bun 专有全局对象 | 不复刻；读写文件用 `tools.read` / `tools.write` 代替。**列目录用 `tools.ls` 或 `tools.bash`**：`glob` 在 `bash` 可用时被隐藏（§3.6，默认配置就是如此），只有 `bash` 被禁时脚本才调得到 `tools.glob`。（原文写的是「用 `tools.glob` 代替」，与 §3.6 不符；2026-12-23 更正，决定本身不变。）登记为偏差 |
| D5 | `fetch` 全局 | C-7a 不做；在此之前 `webfetch` 作为普通工具经 `tools` 调用，所以 C-7a 不隐藏 `webfetch`。登记为偏差。（2026-12-23 重新评估，决定不变，但记下缺口：`webfetch` 只支持 GET，不能带请求头和请求体；参考实现的 `fetch` 可以。脚本要调需要 POST 或鉴权头的 API，只能走 `tools.bash` + curl。是否给 `webfetch` 加 method / headers / body 是另一个工具级任务，需单独设计） |
| D6 | 子进程沙箱 | 不接。受限解释器的隔离来自「程序只能调用工具」这一构造。**残余风险（2026-12-23 重新评估后写明，决定不变）**：解释器在进程内运行，一步的耗时就是事件循环被占的时间，所以时限的实际含义是「时限 + 最慢的一步」；一个不调工具的死循环最多让整个服务卡到时限（默认 120 秒）。评审四轮在这片找到的都是资源耗尽类问题，已全部修复。现有的 `sandbox/runner.py` 不能直接接上：解释器要异步回调进程内的工具，子进程方案需要一条 RPC 通道，是重新设计。单用户的桌面端 / TUI 可接受；如果要做多租户服务端，重新评估 |

**与 OpenCode 的偏差（均已登记）**：脚本语言是 Python 而不是 JavaScript；`execute` 的说明文本与目录里的签名相应改写；D4、D5；没有后台续跑与可挂起快照（C-7c 之前）。

## 2. 切片

- **C-7a（本轮待批）**：Python 子集解释器、`execute` 工具、目录与说明、限额、隐藏 / 直出策略、flag `codemode`。
- **C-7b**：脚本内的 `search()`、命名空间、目录按预算裁剪与增量更新、REPL（`codemode_repl`）、输入块（`inputs`）。
- **C-7c**：按模型的策略（patch / edit+write，依赖 C-16）、超时转后台、子 agent 集成、可挂起恢复的快照。

## 3. C-7a 设计

### 3.1 模块布局

```
src/cscode/core/codemode/
  analysis.py     # AST 白名单与静态检查（禁止的结构在运行前报出，带行号）
  values.py       # 可跨越脚本边界的纯数据规则
  builtins.py     # 白名单内建函数与方法表
  interpreter.py  # 异步求值器、预算、结果
  tools.py        # `tools` 门面与 all_settled
  catalog.py      # 签名文本、目录块、说明文本
  policy.py       # hidden / direct 集合
  limits.py  diagnostic.py
src/cscode/tools2/codemode/
  execute.py      # the `execute` tool
```

G-11 的 `sandbox/interpreter.py` 不原地扩展：它禁止 `try` / `raise`、方法调用与字典推导，补齐等于重写，且与「沙箱」的语义混在一起。新模块以它为前车之鉴。

### 3.2 语言子集

- **用 `ast.parse` 解析，永不 `eval` / `exec`。** 只解释白名单里的节点；不在白名单里的节点在运行前报 `UnsupportedSyntax`（带行号），不做静默降级。
- **语句**：赋值（含增强赋值、标注赋值）、表达式语句、`if` / `elif` / `else`、`for`、`while`、函数定义、`return`、`break` / `continue` / `pass`、`try` / `except` / `finally`、`raise`。
- **表达式**：字面量、名字、元组 / 列表 / 集合 / 字典、三种推导式、布尔与算术运算、比较（含 `in` / `is`）、调用、下标与切片、条件表达式、`lambda`、f-字符串、星号展开。
- **不允许**：`import`、类定义、`with`、`global` / `nonlocal`、`async` / `await`、`yield`、海象赋值以外的一切新语法。
- **属性访问**不使用 `getattr`：只有一张 `{类型: {方法名: 函数}}` 白名单表（`str` / `list` / `dict` / `set` 的常用方法）。名字以 `_` 开头的一律拒绝。
- **内建函数白名单**：`len` `range` `enumerate` `zip` `sorted` `reversed` `min` `max` `sum` `any` `all` `abs` `round` `int` `float` `str` `bool` `list` `dict` `set` `tuple` `isinstance` `print`，以及 `json.dumps` / `json.loads`。
- **全局对象**：`tools`、`session_id`、`all_settled`。
- **结果**：脚本最后一条顶层表达式语句的值（没有则为 `None`）；`print` 的输出进入 `logs`。对应参考实现「没有显式 `return` 时，最后一个顶层表达式就是结果」。
- **错误**：工具失败抛 `ToolError`，脚本可以 `except ToolError as e:` 处理。超出预算抛出的错误不可被脚本捕获。

### 3.3 工具门面

- `tools.<name>(path=..., ...)`：参数就是工具的输入 schema 字段。调用走**现有的** `materialize().settle(name, kwargs)`——所以权限、参数校验、错误处理与原生调用完全相同。
- 成功时返回纯数据：工具返回结构化数据则是 dict / list，否则是字符串。失败时抛 `ToolError`。
- `all_settled([lambda: tools.a(...), lambda: tools.b(...)])`：并发执行，返回 `[{"status": "fulfilled", "value": ...} | {"status": "rejected", "reason": "..."}]`，对应 `Promise.allSettled`。

### 3.4 限额与结果

| 限额 | 含义 |
|---|---|
| 活跃执行时间 | 默认 120 秒（对齐参考实现的 `execute` 超时）；C-7a 超时即失败，不转后台 |
| 工具调用次数 | 有上限（默认值在实现时对照 `core/src/codemode/execution.ts` 确定） |
| 求值步数 | 防止没有工具调的死循环；每若干步检查一次时钟 |
| 输出字节数 | 超出则截断并置 `truncated` |

结果形状对齐事实 7：`{ok, value, warnings?, logs?, truncated?, toolCalls}` 或 `{ok: false, error, diagnostics}`；交给模型的是 `value` 的 JSON 文本，失败时是错误文本。

### 3.5 目录与说明

Code Mode 开启时，给模型的系统提示追加一段说明与目录：

- **说明**（CScode 的 Python 版措辞）：在受限的 Code Mode 运行时里运行 Python 来编排工具调用并组合结果；直接发纯代码，不要代码围栏；`session_id` 是当前会话的 ID；每次调用都是全新的程序；不能 import，没有文件、网络、定时器；只通过 `tools` 调用目录里列出的工具；独立的调用用 `all_settled` 一起发；最后一条顶层表达式就是结果。
- **目录**：每个可经 `tools` 调用的工具一行——`- tools.read(path: string, offset?: integer, limit?: integer) // 描述的第一句`，签名由 `ToolDefinition.input_schema` 生成；另有一行说明哪些工具仍要原生调用。C-7a 不裁剪（CScode 的内置工具只有二十来个），裁剪与 `search` 一起放在 C-7b。

### 3.6 策略

- **隐藏**（既不原生提供、也不能经 `tools` 调用）：`glob`、`grep`——对齐参考实现「脚本通过 shell 搜索」。仅当 `bash` 在当前权限规则下可用时才隐藏，否则保留它们，避免用户禁了 `bash` 之后无法搜索。
- **直出**（仍是原生工具调用）：`execute`、`question`、`todowrite`、`task`（子 agent）、`pty`。
- **其余**（`read`、`write`、`edit`、`apply_patch`、`bash`、`webfetch`、`websearch`、`skill`、`browser`、`lsp`、`plan`、`output_store`、`truncate`、全部 MCP 工具）：只能经 `tools` 调用。

### 3.7 接线

`AgentV2` 在 `ToolRegistryV2.materialize(permissions)` 之后加一步：flag 开启时，用 `policy` 把本次的 `definitions` 换成「直出工具 + `execute`」，并把原来的 `settle` 作为 `tools` 门面的后端绑定给 `execute`；系统提示追加 §3.5 的文本。flag 关闭时这一步是恒等变换。flag 一律经 `cscode.core.flag.states_for()` 读取。

`FLAG_REGISTRY` 新增 `codemode`（普通 flag，不进 `UI_FLAGS`）。

### 3.8 安全

- 不能 import、打开文件、联网、起进程、定时；没有 `eval` / `exec` / `getattr` / `open` / `__import__`。
- 以 `_` 开头的名字不可访问；没有任意属性访问。
- 工具调用仍受现有权限规则约束；每次调用的参数只以纯数据跨越边界。
- 资源上限见 §3.4；预算错误不可被脚本吞掉。

### 3.9 测试策略

- 语言的符合性语料：每个允许的构造一例，每个禁止的构造一例（运行前被拒绝）。
- 门面：经 `ToolRegistryV2` 的端到端——一段调用两个工具并用 `all_settled` 汇总的脚本，产生两次 `settle`、一次 `execute` 结果。
- 限额四项各一例；目录文本有快照测试。
- flag 关：给模型的工具定义与现在逐项一致（快照）。

## 4. 验收

**不依赖 LLM**

1. flag 关（release 渠道）时，给模型的工具定义与现在完全一致。
2. flag 开时，模型只看到直出工具与 `execute`；系统提示里有说明与目录，格式与 §3.5 一致。
3. 一段调用两个工具并用 `all_settled` 汇总的脚本，产生两次 `settle`、一次 `execute` 结果；工具失败在脚本里可被 `except ToolError` 处理。
4. 超过时间 / 调用次数 / 步数 / 输出上限的脚本分别得到对应诊断。
5. 含 `import`、`open`、`eval`、`__class__`、类定义、`with`、`async` 的脚本在运行前被拒绝。
6. 全量 pytest / mypy / ruff。

**需要真实 LLM（登记到 spec §4.3）**

- 默认配置下，prompt「列出 /tmp 并读取第一个文件」只产生 1 次 `execute` 调用。
- 现有工具链的真实回归；模型写出的 Python 是否落在子集内（不在时的诊断是否足以让它改正）。

## 5. 实现时需对照参考源确定

- 工具调用次数的默认上限、输出字节数的默认上限（`core/src/codemode/execution.ts`）。
- `search(...)` 的签名与匹配规则（C-7b）。
- 「pinned」工具的选取规则（C-7b）。
- `Mode.full` 在参考实现里由什么决定。

## 6. C-7a 任务清单（已 `Task Approved` 2026-12-19）

每项先写失败测试。

1. `analysis.py`：AST 白名单与静态检查。
2. `values.py` + `builtins.py`：纯数据规则、内建函数与方法白名单表。
3. `interpreter.py`：异步求值器、步数与时钟预算、结果与 `logs`。
4. `tools.py`：`tools` 门面（经 `settle`）、`ToolError`、`all_settled`。
5. `limits.py` + `diagnostic.py`：四项限额与诊断形状。
6. `catalog.py`：由 `input_schema` 生成签名；目录块与说明文本。
7. `policy.py`：hidden / direct 集合与 `bash` 可用性的判断。
8. `tools2/codemode/execute.py`：`execute` 工具。
9. `FLAG_REGISTRY` 加 `codemode`；`AgentV2` 接线（§3.7）。
10. 文档：本文档回写 as-built；spec §4.3 登记；AGENTS.md ratchet。

## 7. As-built（C-7a，2026-12-19 至 20）

**状态**：任务 1–10 完成。提交：`3eb288c`（解释器与门面）、`74b7ccc`（接线与 flag）、`757dfe3`（文档）、评审的 `91a8266`（修复）与 `0a1285e`（评审文档）、复核的 `730f34b`（修复）与 `35b4184`（文档）、评审轮 3 与归档 `b2cd9e4` / `debe0ae`，以及 2026-12-23 的收尾提交（测试环境泄漏、既有 mypy 错误、本文档）。

最新验证（2026-12-23，收尾之后）：codemode 的 10 个测试文件 + `test_flags` / `test_app_agent` / `test_agent_modes` 共 453 通过（Python 3.14.3）、443 通过（3.11.15）；全量 `pytest tests/` **3409 通过、0 失败、8 跳过**（10 分 12 秒，无并行命令）；`ruff check src/` 通过；**`mypy src/` 全量无错误**（270 个源文件）。验收第 6 条至此满足。此前的两个「既有问题」都已处理：2 个顺序失败的根因是 `test_i18n` 删掉了进程的 locale 变量没还原，已修；27 个既有 mypy 错误是类型标注问题，已清（不改行为）。独立评审已做（§7.6），复核的三处修复也已独立实证（报告轮 3）。

### 7.1 模块

| 文件 | 内容 |
|---|---|
| `core/codemode/analysis.py` | AST 白名单、静态检查、`UnsupportedSyntax` |
| `core/codemode/diagnostic.py` | `DiagnosticKind`、`Location`、`Diagnostic`、`DiagnosticError` |
| `core/codemode/values.py` | 纯数据规则 `to_plain` / `format_json`、`Facade` |
| `core/codemode/builtins.py` | 内建函数表、方法白名单表、`EXCEPTIONS` |
| `core/codemode/limits.py` | `Limits`、`Budget`、`BudgetExceeded`、`fit_output` |
| `core/codemode/runtime.py` · `evaluate.py` · `interpreter.py` | 解释器（§3.1 写的是一个模块，见 7.2 #2） |
| `core/codemode/tools.py` | `tools` 门面、`ToolError`、`all_settled`、`bindings` |
| `core/codemode/catalog.py` | 签名、目录行、说明文本 |
| `core/codemode/policy.py` | `HIDDEN` / `DIRECT` / `partition` |
| `core/codemode/wiring.py` | `CodeMode`：一次 materialize 在策略下的结果 |
| `tools2/codemode/execute.py` | `execute` 工具 |

### 7.2 与 §3 的差异（实现时裁定）

| # | 设计写的 | 实际做的 | 代价（若错） |
|---|---|---|---|
| 1 | §3.4：调用次数与输出字节数的默认值「对照 `execution.ts` 确定」 | 参考库对三项限额**都没有默认值**（`codemode.ts` 注释 "No default"；`execution.ts` 未设；唯一的宿主 `automation/code.ts` 用 32 KiB）。CScode 默认：超时 120 秒、工具调用 100 次、步数 100 万、输出 32 KiB | 太低 → 合法脚本提前停止并得到清楚的诊断；太高 → 失控循环在超时前多跑一会 |
| 2 | §3.1：解释器是一个 `interpreter.py` | 拆成 `runtime.py`（作用域、信号、脚本函数、结果）、`evaluate.py`（每个允许的节点一个函数）、`interpreter.py`（运行循环）。单文件 1031 行，超过项目 800 行上限 | 开三个文件而不是一个 |
| 3 | §3.2：「名字以 `_` 开头的一律拒绝」 | 静态拒绝的是**属性名**；脚本自己的局部变量可以 `_` 开头（提供的全局、内建、方法里没有这种名字） | `for _ in range(3)` 可用而不是被拒；没有任何东西因此可达 |
| 4 | §3.2：不允许 `import` 等 | `open` / `eval` / … 在**以裸名字被调用**处拒绝；同名的关键字参数或局部变量是脚本自己的标识符 | 自己定义 `open` 再调用的脚本被拒 |
| 5 | §3.2：方法白名单「常用方法」 | 不含 `str.format` / `format_map` / `maketrans` / `encode` 和不限宽度的 `zfill` / `ljust` / `rjust` / `center` / `expandtabs`；`range` 是 Python 的 range，上限 1000 万项 | 格式串会在 CPython 内部走属性（`"{0.__class__}"`），AST 检查看不到；填充方法一步可建任意大的字符串；长 range 让一个 C 级消费者长时间占住事件循环 |
| 6 | §3.2：内建函数清单 | 另有 `Exception` 与常见内建异常类可用于 `raise` / `except`（设计只提 `ToolError`） | 词汇略宽，无害 |
| 7 | §3.4：四项限额 | **内建批量产生的数据计入步数**（N 项 = N 步），代替第五项「内存」限额；`**`、`<<`、序列重复、格式串里的数字超限抛可捕获的 `ValueError` | `list(range(1 000 000))` 报步数超限；可调高 `max_steps` |
| 8 | §3.2：三种推导式 | 生成器表达式**立即求值、只能消费一次**（元素可能调工具，Python 生成器不能 await） | `sum(i*i for i in range(10**7))` 在步数上限处停止 |
| 9 | §3.2：标注赋值 | 标注只检查不求值 | `x: Undefined = 1` 能跑 |
| 10 | §3.2：「最后一条顶层表达式语句」 | 模块作用域的任何表达式语句都算，包括 `if` / `for` / `try` 块里的；函数里的不算（与参考实现的 completion value 一致） | 模型期望有值的地方得到 `None` |
| 11 | §3.4：超时 | 墙钟：`asyncio.timeout` 管住正在等待工具的脚本，读时钟管住从不 await 的循环（间隔见 #28）；嵌套调用上限 50（`CallDepthExceeded`，不可捕获） | 合理的深层递归被拒 |
| 12 | §3.3：成功时返回纯数据 | 顺序：`ToolResultValue`（json / text）→ 输出模型转 dict，但**覆盖了 pydantic `__str__` 的模型**（MCP 输出）给文本 → `data` 原样；全部须为纯数据（`InvalidToolOutput`） | MCP 结果是 `{"text": …}` 而不是文本 |
| 13 | §3.3：`tools.<name>(path=..., ...)` | 只接受关键字参数；门面认识**所有已注册**的工具名（含被权限拒绝的），拒绝的交给 `settle` 给它自己的答复；未注册的名字才是 `UnknownTool` | 脚本可以探到一个被拒工具的存在 |
| 14 | §3.5：签名 `- tools.read(path: string, offset?: integer)` | Python 写法：必填在前，`name: type = default`（超过 30 字符的默认值写成 `...`），枚举 `Literal[...]`，`$ref` 就地解析；不是标识符的名字（MCP 保留连字符）列为 `tools["server_tool-name"]`；说明里另列内建和异常名 | 只是给模型看的文字 |
| 15 | §3.7：`AgentV2` 在 materialize 之后加一步 | flag 只在 `create_agent_v2`（唯一有 Config 的构造处）经 `states_for(config)` 读一次，传给 `AgentV2(codemode=...)`，默认关。`core/agent/` 下三个没有 Config 的旧包装器拿不到 Code Mode | 直接构造 `AgentV2` 的调用方在 dev 构建下也没有 Code Mode |
| 16 | §3.7 / §3.8：工具调用受权限规则约束 | `execute` 自身也服从权限规则：有规则且不允许 `execute`，或没有任何工具可经 `tools` 调用时，Code Mode 不生效（与 flag 关时逐项一致） | 严格的规则集会静默保持原生调用 |
| 17 | §3.2：全局对象 `session_id` | 每次运行绑定（`CodeMode.settle_for(session_id)`），因为 agent 在知道会话之前就建好了 | 无 |
| 18 | §3.4：失败 `{ok: false, error, diagnostics}` | 模型读到的文本：`line N: ` + 错误 + 建议 + 「已运行的工具」+ 到目前为止的日志；`execute` 不注册进进程级注册表，由 wiring 按请求构造 | `execute` 不出现在工具列表类接口里 |
| 19 | §3.6：隐藏「既不原生提供、也不能经 `tools` 调用」；直出工具「仍是原生工具调用」 | 门面显式拒绝这两类名字（`UnknownTool`，各带一句提示），与权限规则无关；只有被权限拒绝的工具才交给 `settle` 给它自己的答复。（自审发现：最初门面接受所有已注册的名字，`glob` / `question` 都能从脚本里调到） | 脚本不能在 `execute` 里调 `question`，即使那样做无害 |
| 20 | §3.4：四项限额 | 切片、解包、`*args` / `**kwargs`、f-string 与 `repr` 的结果也计步；`sum` 拒绝序列起点（`sum(列表的列表, [])` 在 CPython 内是二次方的，一步内无法中断）。（自审发现） | 需要拼接序列的脚本要改写成循环 |
| 21 | §3.7 | flag 开但 Code Mode 不生效时（没有工具可经 `tools` 调用，或规则不允许 `execute`）记一行 `logger.info` | 无 |
| 22 | §3.2：「海象赋值以外的一切新语法」不允许 | 海象运算符**允许**（设计把它列在禁令之外） | 一行可删，无害 |
| 23 | §3.2：不允许 `import` 等 | 装饰器、仅位置参数、类型参数、`except*`、`@`、`match`、`del`、`assert` 也算语言之外，运行前拒绝 | 一个合法构造得到清楚的诊断而不是运行 |
| 24 | §6 任务顺序 | `diagnostic.py` 随任务 1 写，`limits.py` 先于任务 3（解释器）写：两者都被后面的模块依赖 | 一个数据类算在「错的」任务里 |
| 25 | §3.4：限额 | 预算错误报告它耗尽的那一行（`line N: …`） | 无 |
| 26 | §3.4：内建批量产生的数据计入步数 | 不经过方法表的原位增长（切片赋值 `xs[0:0] = big`）也按列表的增长量计步（复核评审修复时发现，见 7.7） | 无 |
| 27 | §3.4：`**`、`<<` 的位预算 | `*` 受同一个位预算约束，否则连乘可以绕过它；上限从 100 万位降到 10 万位（约 3 万个十进制位，Python 默认最多打印 4300 位），因为大数除大数是平方级的（实测 100 万位 0.31 秒、10 万位 4 毫秒）（见 7.7） | 需要更大整数的脚本被拒 |
| 28 | §3.4：「每若干步检查一次时钟」 | **每一步都读时钟**，原来每 1024 步。一步的耗时并不总是微秒级：对工具返回的百万项列表做一次 `in` 实测约 15 毫秒，0.5 秒的时限实测 2.41 秒才生效（见 7.7） | 解释器慢约 7%（实测每步 0.75 → 0.80 微秒） |

### 7.3 实测纠正的假设（都曾写进代码或测试）

- `asyncio.gather(..., return_exceptions=True)` **会把 `BaseException` 当结果返回**（3.11.15 与 3.14.3 实测）。最初的 `all_settled` 因此把预算错误变成一条 rejected 结果、兄弟任务继续跑；现改用 `asyncio.wait(FIRST_EXCEPTION)` 循环。
- pydantic 的 `BaseModel` **自带 `__str__`**（即 repr）。最初按「模型定义了 `__str__` 就取文本」取值，会让所有结构化输出变成字符串；现与 `BaseModel.__str__` 比较。
- `typing.cast("X", v)` 的字符串在 3.11 和 3.14 **都不**求值（曾以为 3.11 会求值）；未定义的名字只是 lint 错误。

### 7.4 既有代码与既有测试的改动

- `app/agent.py`（+31/−1）：`codemode=` 参数、`code_mode` 属性、`_bind_session`；`app/factory.py`（+3）：读 flag；`schema/flags.py`（+4）：`codemode`。
- `tests/test_flags.py`：注册表清单加 `codemode`。`tests/test_app_agent.py`：两个工厂测试固定 `CSCODE_FLAGS=-codemode`——它们断言系统提示原样透传，而 dev 构建下该 flag 默认开。
- 新增测试：`tests/test_codemode_{analysis,values,builtins,limits,interpreter,tools,catalog,policy,execute,wiring}.py`，共 393 个。

### 7.5 自审（2026-12-20，作者本人；未做独立评审）

| 级别 | 发现 | 处理 |
|---|---|---|
| 重要 | 策略隐藏的 `glob` / `grep` 和保持原生调用的 `question` 等工具能从脚本里调到（门面接受所有已注册的名字） | 先写 3 个失败测试，再让门面拒绝这两类名字（7.2 #19） |
| 重要 | 切片、解包、`*args` / `**kwargs`、f-string / `repr` 结果这些 O(N) 复制不计步；`sum(列表的列表, [])` 一步内二次方 | 先写 7 个失败测试，再逐处计步、给 `sum` 加拒绝（7.2 #20） |
| 次要 | 规则让 Code Mode 不生效时没有日志 | 加一行 `logger.info`（无测试） |

逐项演练过但**没有**发现问题的面：属性访问只经白名单表（类对象、partial、脚本函数、异常实例上的属性都取不到）；下标只作用于纯数据与门面；运算符只作用于纯数据；`except` 子句与 `raise` 只能取到提供的异常类；预算错误与控制流信号是 `BaseException`，脚本吞不掉；f-string 的格式说明不是模板，不走属性。

### 7.6 独立评审（2026-12-21，新会话复核；报告 `openspec/reports/c7a-review-report.md`）

保真度与沙箱面核实通过（报告 §1 有逐面证据）；自审三项修复均核实落地。评审发现两项并已按 TDD 修复（未提交工作区）：

| # | 发现 | 处置 |
|---|---|---|
| 1 | **[Important]** 返回 `None` 的原位变异方法（`list.extend`、`dict.update`、`set.update`、`set.symmetric_difference_update` 等）按结果计步时计 0：`extend` 倍增实测 800k 项仅 36 步，~35 轮可在数百步内堆出 32G 项（每轮单个不可中断 C 调用；步数预算与每 1024 步的时钟检查都触不到）→ OOM 杀宿主 / 锁死事件循环。§7.2 #7「内建批量产生的数据计入步数」对此族未兑现，是自审修复 #2 的同类漏网 | RED（5 个增长计费用例 + 1 个收缩文档用例）→ 六个方法包装为 host 绑定、按**接收者增长量**经新增 `Host.charge` 计步 → GREEN（400 passed；攻击形状全部被步数预算拦截）。**模型裁定**：收缩族（`intersection_update`/`difference_update`）不重复计费——所删数据在建时已计费，长耗时由时钟纪律兜底 |
| 2 | [Nit] Lambda 的仅位置参数逃过静态检查（只查了 FunctionDef），运行时以错误的参数计数报错而非运行前拒绝 | analysis 检查扩到 Lambda + 表驱动用例 |

观察不修（报告 §2 末）：builtin 中介的脚本函数调用首跳深度归 0（无限递归由 `except RecursionError` 兜底，诊断可达）；`_location_of` 对求值器帧 `node` 局部名的实现耦合（有测试覆盖）。

评审教训两条已入 AGENTS.md ratchet：变异方法按**接收者增长**计费而非返回值；测试数据与集合运算要先验算增长方向（第一版用例 `SET` 与 `BIG` 元素相同导致增长为 0，险些误判修复失效）。

### 7.7 对评审修复的复核（2026-12-21，原作者在新会话；修复提交 `91a8266`）

评审会话既评审又写了修复，所以这个修复本身还没有人核过。复核做了两件事：确认修复生效；把「单个不可中断的步骤里做出任意多工作」这一类再过一遍，因为自审在这一类上已经漏过一次。

**修复生效**：400 个 codemode 测试通过；`extend` 倍增在 2117 步处被步数上限停住。

**同类漏网三处，都先写了失败测试再修（提交 `730f34b`）**：

| # | 发现 | 实测（修复前） | 修法 | 实测（修复后） |
|---|---|---|---|---|
| 1 | [Important] 切片赋值 `xs[len(xs):] = xs` 不走方法表，增长不计步 | 2000 步的预算内建出 8,388,608 项 | `evaluate.bind` 按列表的增长量计步 | 2133 步处停住 |
| 2 | [Important] 整数相乘没有位预算，`**` 和 `<<` 的上限可以用连乘绕过 | 从合法的 `2 ** 10000` 起 8 步到 256 万位，没有任何拒绝 | `*` 也按位预算拒绝；上限降到 10 万位 | 第 4 次相乘即被拒 |
| 3 | [Important] 时钟每 1024 步才读一次，而一步并不总是微秒级 | 工具返回百万项列表，循环做 `-1 in big`：时限 0.5 秒，实际 2.41 秒才停；换成 `min(big)` 是 3.72 秒 | 每一步都读时钟 | 0.51 秒 / 0.50 秒 |

代价实测：解释器每步 0.75 → 0.80 微秒，约 6.7%。

**写文档时被实测纠正的两处**：大整数除以小数是线性的（100 万位除以 3 几乎不花时间），慢的是大数除大数且商也大；上限的说明按实测的数字写，没有按外推。

**仍然只是观察、未处理**：在进程内运行意味着一步的耗时就是事件循环被占的时间。现在时限的含义是「时限加上最慢的一步」，最慢的一步来自工具返回的大数据（例如对乱序的百万项列表排序，实测 0.33 秒；对已排好序的只要 16 毫秒）。
