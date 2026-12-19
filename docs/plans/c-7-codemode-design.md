# C-7 Code Mode — 设计（Design is Truth）

**迭代**: C-7 · **日期**: 2026-12-19 · **状态**: 决策已定；**C-7a 待 `Task Approved`，之前不编码**
**门禁**: D1–D6 已由用户于 2026-12-19 确认（见 §1）；C-7a 的任务清单（§6）需 `Task Approved`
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
| D4 | Bun 专有全局对象 | 不复刻；用 `tools.read` / `tools.write` / `tools.glob` 代替。登记为偏差 |
| D5 | `fetch` 全局 | C-7a 不做；在此之前 `webfetch` 作为普通工具经 `tools` 调用，所以 C-7a 不隐藏 `webfetch`。登记为偏差 |
| D6 | 子进程沙箱 | 不接。受限解释器的隔离来自「程序只能调用工具」这一构造 |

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

## 6. C-7a 任务清单（待 `Task Approved`）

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
