# C-7a Code Mode — 独立评审报告

**审查人**: 项目质量审查员（独立复核）
**日期**: 2026-12-21
**审查对象**: 本地提交 `3eb288c`（解释器与门面）+ `74b7ccc`（接线与 flag）+ `757dfe3`（docs）之上的**未提交修复工作区**（`builtins.py`/`interpreter.py`/`analysis.py` + 2 个测试文件）
**参照**: `docs/plans/c-7-codemode-design.md`（§7 as-built + 作者自审 §7.5）+ `github/opencode-dev-12`（`packages/codemode`、`core/src/codemode/tool.ts`、`catalog.ts`、`execution.ts`、`core/src/tool/runtime.ts`、`model-policy.ts`）+ MCP/psychoscript 契约事实
**范围声明**: 不重复作者自审已修的三项（门面接受 hidden/direct、未计步的复制、缺日志——均已核实落地）

---

## 结论：**Approve**（评审前 1 [Important] + 1 [Nit]，均已在同一工作区按 TDD 修复）

Code Mode 是执行模型生成代码的安全敏感模块。评审按两条线走：OpenCode 契约保真度（目录/说明/结果形状/策略/限额语义——D1「脚本语言换 Python」为已批准偏差，不在保真度范围）与**沙箱逃逸面的独立探测**（白名单完备性、计费盲区、纯数据边界）。

## 1. 沙箱面核实通过的部分（探测而非目测）

| 面 | 方法 | 结果 |
|---|---|---|
| AST 白名单 ↔ 求值器键一致 | `ALLOWED_*` 与 `STATEMENTS/EXPRESSIONS` 逐项对表（既有符合性测试在守） | ✅ |
| 属性访问 | 类对象（`str.upper` 取不到——`type(str)` 不在方法表）、异常类、脚本函数、Facade 上的属性全部 `UnknownMember`→AttributeError；`_` 前缀静态拒绝 | ✅ |
| Try/raise 边界 | 只捕 `Exception`；`Signal`/`BudgetExceeded` 是 `BaseException` 脚本吞不掉；`raise` 只能到 `EXCEPTIONS` 表 | ✅ |
| f-string | conversion 三个 id 处理、格式说明里的数字设限（`MAX_FORMAT_NUMBER`）；`format(value, spec)` 不走属性 | ✅ |
| 运算符护栏 | `*`（序列重复 10M 上限）、`**`/`<<`（位预算）全部按**结果**计步；对照组实测 `list(range())`、`+` 拼接、`str.join` 计费正确 | ✅ |
| 纯数据边界 | `to_plain` 深度 256、非有限浮点拒绝、set/bytes/迭代器带指引拒绝；Facade 无 `__setitem__`（下标赋值 fail-closed） | ✅ |
| 自审修复落地 | 门面 hidden/direct 拒绝带提示（tools.py:101-121）、`admit_tool_call` 先于 settle、`sum` 序列起点拒绝、`all_settled` 的 `asyncio.wait(FIRST_EXCEPTION)` 模式 | ✅ 代码核实 |
| 结果/说明/策略 | `format_result` 对齐 `formatResult` 语义（值→警告→日志；失败带建议与已跑工具）；policy HIDDEN 仅在 bash 可用时、DIRECT 集合与设计 §3.6 一致；wiring 的 `applied` 门控（via_tools 非空 + execute 获权限允许） | ✅ |

## 2. 发现与处置

### C7a-1 [Important] 返回 `None` 的原位变异方法完全绕过步数计费（内存/事件循环 DoS）

**位置**: `evaluate.py::call`（按 `size(result)` 计步）+ `builtins.py::METHODS`。

**机制**: `list.extend`、`dict.update`、`set.update`、`set.symmetric_difference_update` 等返回 `None` → `size(None)=0` → 一条语句在**单个不可中断的 C 级调用**里构建任意多数据，零计步。步数预算看不到它；时钟每 1024 步才查一次也看不到它；`asyncio.timeout` 无法中断同步 C 调用。

**实测（评审探针，修复前）**:
```
extend 三轮倍增: 800,008 项 / 36 步      ← 应按增长计 ~80 万步
extend ×20 倍增: 2,097,152 项 / 138 步   ← 外推 ~35 轮 → 32G 项（宿主 OOM）在数百步内
set.update 倍增: 50,000 项 / 23 步
对照: list(range(50k)) 计 50,010 步 ✅   ← 机制本身对「返回数据的内建」是好的
```
作者自审修复 #2 处理了同类的切片/解包/star-args/f-string/`sum`，恰好漏了「返回 None」这一族——设计 §7.2 #7 声称「内建批量产生的数据计入步数（按两张表身份识别）」，对此族未兑现。

**处置（TDD，RED→GREEN）**:
1. RED：`tests/test_codemode_interpreter.py` 新增 `test_in_place_bulk_methods_charge_their_growth`（5 用例：list.extend 大表 / extend 倍增 / dict.update / set.update / symmetric_difference_update）+ `test_shrinking_in_place_operations_are_not_charged_again`（模型文档）。
2. 修复：`builtins.py` 把六个变异方法包装为 host 绑定（沿 `list.sort` 的 `partial` 先例），按**接收者增长量**经新增的 `Host.charge` 钩子计步；`interpreter.py` 实现 `charge`。
3. GREEN：400 passed；攻击形状复验全部 `STEP_LIMIT_EXCEEDED`（倍增在第一次大 extend 即停）；小规模正常 extend 不受影响。

**计费模型裁定**（收缩族不重复计费）：`intersection_update`/`difference_update` 只删不增，所删数据在建时已计费；长耗时由每 1024 步的时钟纪律兜底（与 for 循环同一纪律）——记入 AGENTS.md ratchet。

**过程注记**: 评审自身的第一版测试数据有 bug（`SET` 与 `BIG` 元素相同 → 增长为 0，探针 `charge: 0` 证明机制正常而非修复失效）——修正数据后用例如预期转绿。记录此插曲以防后人误读用例。

### C7a-2 [Nit] Lambda 的仅位置参数逃过静态检查

analysis 只对 `FunctionDef` 检查 `posonlyargs`；`lambda a, /: a` 通过解析，运行时以错误的参数计数报 TypeError/NameError（fail-loud，不可利用），与裁定 §7.2 #23「仅位置参数在语言之外」不符。**处置**: 检查扩到 Lambda，表驱动用例 `f = lambda a, /: a` → 运行前拒绝（RED→GREEN）。

### 观察不修（记录于本节）

- **builtin 中介的脚本函数调用重置深度**：`sorted(key=f)` 经 `ScriptFunction.__call__ → invoke(caller=None)` 首跳深度归 0。经 `def r(x): return sorted([x], key=r)` 可无限递归 → Python `RecursionError` → `run()` 捕获报 `_DEPTH_LIMIT`（诊断文案「超过 50 层」在 Python 帧意义上成立）。fail-safe、不可利用，不改。
- **`Interpreter._location_of` 依赖求值器帧里的 `node` 局部名**：可工作但属实现耦合；当前有测试覆盖诊断行号，不动。

## 3. 验证证据（checker 复跑）

| 项 | 结果 |
|---|---|
| codemode 10 测试文件（含修复与新用例） | **400 passed** |
| 关联子集（flags / app_agent / agent_modes） | 47 passed |
| 全量 `pytest tests/`（排除既有顺序失败的 `test_worktree.py`） | **3385 passed, 8 skipped, 0 failed**（515s）；与基线精确对账：3394 − 16（单跑能过的 worktree 用例）+ 7（本轮新增）= 3385 |
| ruff / mypy（触及的 codemode 模块） | 全绿 / 0 issue（15 文件） |

## 4. 既有项确认（不阻塞）

- `tests/test_worktree.py` 2 个顺序失败：单跑过，与本 diff 无关（历轮已记录）。
- 全量 `mypy src/` 27 错误在 9 个未触及文件（实现者已在基线提交复现，C-5a 轮亦确认）。
- spec §4.2 的 C-7 行「沙箱外写入被拒」仍待按决策 D6 改写（实现者已登记，属 spec 文本维护）。

## 5. 处置记录

发现修复在**未提交工作区**（`builtins.py`、`interpreter.py`、`analysis.py`、`tests/test_codemode_interpreter.py`、`tests/test_codemode_analysis.py`、`tests/test_codemode_builtins.py` 的 FakeHost 补 `charge`），随本报告一起等用户明确指令后提交；不自动 commit / push。

## 6. 增量复核（2026-12-22）：作者对 §2 修复的后续核查 `730f34b` + `35b4184`

作者在新会话核查本评审的修复（`91a8266`），发现并修复了三个同类旁路，每处先探针后测试先行。本节为独立复核（探针均为复核人自测，非复述作者数字）：

| 修复 | 复核探针 | 判定 |
|---|---|---|
| 切片赋值 `xs[len(xs):] = xs` 不走方法表、零计步 → `evaluate.bind` 按列表增长量计步 | 倍增 20 轮：2133 步被步数预算拦截（修复前 2000 步预算内可堆 800 万项）；头部插入 5000 项：5008 步被拦 | ✅ |
| 整数 `*` 无位预算，重复平方绕过 `**`/`<<` 护栏（8 次达 2.56M bits）→ `*` 共享 `MAX_BITS` 并降至 100K（大数除法平方级：实测 0.31s@1M bits、4ms@100K） | 3 次平方合法（80008 bits）；第 4 次被拒，报错算术精确（80001×80001 位） | ✅ |
| 时钟每 1024 步读一次，单步耗时大时上限失真（0.5s 实测 2.41s）→ **每步读**（实测每步 0.75→0.80µs，约 7%） | 0.3s 上限下的慢元素扫描循环在 **306ms / 254 步**处停止 | ✅ |

同类旁路再扫一轮（augassign 切片、dict 切片键、`xs[:]=xs` 无增长全拷贝）：全部按既定纪律兜底或与 CPython 同怪癖，**无新发现**。`CLOCK_INTERVAL` 无遗留引用；位上限边界用例的模运算验算正确。

**发现 1 项 [Nit] 并已修**：`GUARD_CASES` 注释算术错误（"the seventh is already refused"——实际第 4 次平方即 160016 bits 越限；探针报错信息为证）。已改为准确表述并复跑该文件 127 passed。

**验证**：codemode + 关联 13 文件 **453 passed**（与作者声称一致）；全量 `3391 passed, 8 skipped, 0 failed`（542s，排除既有顺序失败的 worktree 文件；与作者「3407 passed」精确对账：3391 + 16 个单跑能过的 worktree 用例）；ruff/mypy 触及模块全绿。

**结论**：`730f34b` 三处修复独立验证通过，`35b4184` 的 ratchet 更正（「每 1024 步」→「每一步」）与 §7.2 裁定 26-28 核实相符。C-7a 至此三轮闭环（实现 → 独立评审 → 作者后续核查 → 本复核），**推送门禁已满足**，待用户指令。
