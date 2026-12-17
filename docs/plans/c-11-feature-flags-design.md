# C-11 Feature Flags + Experimental API 规范 — 设计（Design is Truth）

**迭代**: C-11 · **日期**: 2026-12-17 · **状态**: 实施中
**门禁**: 计划级 `Task Approved`（2026-12-14）覆盖；C-11 不在单独门禁清单内
**参照**: `github/opencode-dev-12/packages` — `schema/src/config/flag.ts`、`core/src/flag/resolve.ts`、`core/src/flag.ts`、`protocol/src/groups/flag.ts`、`server/src/handlers/flag.ts`

## 0. 现状核查

| 事实 | 证据 | 含义 |
|---|---|---|
| CScode 没有任何特性开关机制 | `flag` / `feature_flag` 在 `src/cscode` 中无命中（C-0 规划期核查） | 全新 |
| `Config.experimental` 是固定字段的数据类（`tools_v2` / `streaming` / `mcp`），**未知键被丢弃** | `core/config.py:33-38` `from_dict` 只保留 `__dataclass_fields__` 中的键 | `experimental.<flag>` 目前存不下来，必须补 |
| 这三个既有字段没有任何读取方 | `experimental\.` 在 server 路由与 app.py 中 0 命中 | 遗留配置，本迭代不动 |
| 没有「开发构建 / 发布构建」的渠道概念 | `core/version.py` 只解析版本号 | 需要定义渠道判定 |
| `src/cscode/web` 的设置面板不展示 experimental | — | 无 UI 影响 |

## 1. OpenCode 契约（v2.5.1）

- **注册表** `ConfigFlag.registry: {key: description}`；每个 flag 有 `optInOnly`、`localOnly` 两种属性，以及对 UI 暴露的子集 `ui`。
- **解析**（`core/src/flag/resolve.ts`，逐行移植）：
  1. `OPENCODE_FLAGS`：逗号分隔，`key` 开、`-key` 关；`all` 开启除 opt-in-only 与同一列表中显式关闭的全部 flag（后者优先，如 `all,-media_blob`）。
  2. `experimental.<key>`（取自最高优先级、设置了 `experimental` 的配置文档）；再是 `experimental.all_flags: true`（取自最高优先级、设置了 `all_flags` 的文档，这样全局开关能穿透项目自己的 `experimental` 块）；`all_flags: false` 不生效（穿透），不用于关闭。
  3. 默认：local / dev 构建为开，其他渠道为关。
  - opt-in-only 的 flag 跳过两个通配，且在任何渠道默认关。
  - local-only 的 flag 在 local / dev 之外强制关，无视环境变量与配置。
  - 每个 flag 的结果带来源：`env` > `config` > `default`。
- **端点** `GET /api/experimental/flag` → 裸记录 `{flag名: bool}`，只含 `ui` 子集（不经 data 信封）。

## 2. 设计

### 2.1 注册表（`schema/flags.py`）

```python
@dataclass(frozen=True)
class FlagSpec: key, description, opt_in_only=False, local_only=False
FLAG_REGISTRY: dict[str, FlagSpec]   # 有序
UI_FLAGS: tuple[str, ...]
WILDCARD = "all"
```

**只登记已有后续迭代会读取的 flag**（YAGNI；后续迭代实现行为时再往里加）：

| key | 说明 | 读取方 |
|---|---|---|
| `artifacts` | 可插拔 provider 支撑的实验性 artifacts | C-14 |
| `mcp_apps` | MCP Apps（`io.modelcontextprotocol/ui`）的资源与调用端点，默认关 | C-6（对应 OpenCode「off unless `mcp_apps` is on」） |

`UI_FLAGS = ("mcp_apps",)`（对齐 OpenCode 的 `ui` 列表含 `mcp_apps`、不含 `artifacts`）。

### 2.2 解析（`core/flag.py`，纯函数）

```python
def resolve(*, channel, experimental=None, overrides=None, registry=FLAG_REGISTRY) -> dict[str, FlagState]
def states_for(config: Config | None, *, overrides: str | None = None) -> dict[str, FlagState]
def build_channel() -> str
```
`registry` 可注入，便于在不登记投机 flag 的前提下测试 opt-in-only / local-only 规则。

**渠道判定**（CScode 自有，OpenCode 用其发布流程的 channel）：`CSCODE_CHANNEL` 显式指定优先；否则包的上级目录存在 `.git`（源码检出）→ `dev`；否则 `release`。

**环境变量名**：`CSCODE_FLAGS`（遵循 CScode 的 `CSCODE_` 前缀约定，如 `CSCODE_CORS_ORIGINS`；语法与 `OPENCODE_FLAGS` 相同）。

### 2.3 配置层（`core/config.py`）

`ExperimentalConfig` 新增两个 **kwargs 字段**：
- `all_flags: bool | None = None`
- `flags: dict[str, bool]`——收纳 `from_dict` 遇到的未知布尔键（即 `experimental.<flag>`）

`to_dict()` 把 `flags` 摊平回顶层（不输出 `flags` 键），保证往返；`merge()` 对 `flags` 做字典合并而不是整体替换（YAML 的 `experimental.artifacts` 与 DB 的 `experimental.mcp_apps` 不能互相覆盖）；`Config.merge` 的子配置深合并处对 `flags` 做同样的处理。

### 2.4 端点

`GET /api/experimental/flag` 挂在 `experimental_router`，返回 `{key: states[key].enabled for key in UI_FLAGS}`。

### 2.5 Experimental API 规范落地

C-0 已建 `/api/experimental` 路由器。本迭代把约定写成可执行的检查：注册在 `experimental_router` 上的路由路径必须以 `/api/experimental/` 开头、描述必须含 "without compatibility guarantees"（C-0 已有测试覆盖描述）。标识符约定按 OpenCode **代码**的实际行为（`c0` 评审 F-6）：标识符不带 `experimental.` 前缀。

## 3. 变更文件

| 文件 | 动作 |
|---|---|
| `src/cscode/schema/flags.py` | 新增：注册表 |
| `src/cscode/core/flag.py` | 新增：解析、渠道 |
| `src/cscode/core/config.py` | 修改：`ExperimentalConfig` 的 `all_flags` / `flags` 及往返、合并 |
| `src/cscode/server/routes/experimental.py` | 修改：`GET /api/experimental/flag` |
| `tests/test_flags.py` `tests/test_flag_config.py` `tests/test_experimental_routes.py` | 新增 / 修改 |

## 4. 验收（可实测，全部不依赖 LLM）

1. 默认：dev 渠道全开、release 全关；opt-in-only 在任何渠道默认关，`all` 也打不开；local-only 在 release 强制关
2. `CSCODE_FLAGS=artifacts,-mcp_apps`：逐项覆盖；`all,-mcp_apps`：通配且排除生效；来源标注 `env` > `config` > `default`
3. `experimental.artifacts: true` 在 release 下生效；`all_flags: true` 生效、`all_flags: false` 穿透
4. `Config.from_dict(...).to_dict()` 往返保留 `experimental.<flag>` 且不泄露 `flags` 键；两层配置合并时 flag 不互相覆盖
5. `GET /api/experimental/flag` 返回裸记录、只含 UI flag，并反映 `CSCODE_FLAGS`
6. 未注册的 key 读取时报错（`KeyError`），不静默返回 False
7. 全量 pytest / mypy / ruff

---

## 5. 实施记录（2026-12-17 回写）

**状态**: 已实现并验证，未提交（待独立评审）。

### 5.1 交付

| 范围 | 内容 |
|---|---|
| `schema/flags.py` | `FlagSpec` / `FLAG_REGISTRY`（`artifacts`、`mcp_apps`）/ `UI_FLAGS` / `WILDCARD` |
| `core/flag.py` | `resolve()` 逐行移植 OpenCode 的优先级规则；`FlagStates` 读取未注册 flag 抛 `KeyError`；`build_channel()`；`states_for(config)` |
| `core/config.py` | `ExperimentalConfig.all_flags` 与 `.flags`；`flatten()` 保证配置形状不变；`merge` 与 `Config.merge` 对 flags 做字典合并 |
| `routes/experimental.py` | `GET /api/experimental/flag`，按请求读取环境（不缓存） |

### 5.2 实施中修正的点

| # | 问题 | 处理 |
|---|---|---|
| 1 | `Config.to_dict()` 用 `asdict`，不会调用子配置的 `to_dict`，会把 `flags` 与 `all_flags: None` 原样嵌套输出 | 在 `Config.to_dict` 里对 `experimental` 显式调用 `flatten()` |
| 2 | `Config.merge` 的子配置深合并是按键整体替换，`flags` 字典会被上层配置整体覆盖 | 合并前把两层的 `flags` 字典相并；仍受 `_explicit_fields` 过滤约束 |
| 3 | `build_channel()` 起初只检查包目录的上级目录 | 同时检查包目录本身（扁平布局下包目录就是仓库根）；测试抓到 |

### 5.3 登记的决策

- **环境变量名用 `CSCODE_FLAGS`**（不是 OpenCode 的 `OPENCODE_FLAGS`）：遵循 CScode 的 `CSCODE_` 前缀约定；语法完全相同。
- **渠道判定是 CScode 自有的**：OpenCode 用其发布流程的 channel；CScode 用 `CSCODE_CHANNEL` 或「源码检出即 dev」。DMG 内没有 `.git` → release → flag 默认关。
- **注册表只有两个 flag**：只登记后续迭代会读取的（`artifacts` → C-14，`mcp_apps` → C-6）。OpenCode 注册表里的其余 flag 对应 CScode 尚未规划或已决定直接默认开启的能力（如 Code Mode），不为它们登记投机开关。opt-in-only / local-only 规则通过可注入的 `registry` 参数测试，而不是登记假 flag。

### 5.4 验收结果

| 验收项 | 结果 | 证据 |
|---|---|---|
| 1. 默认随渠道；opt-in-only 与 local-only 规则 | ✅ | `test_defaults_follow_the_build_channel`、`test_opt_in_only_flags_need_to_be_named`、`test_local_only_flags_stay_off_outside_dev_whatever_else_says` |
| 2. `CSCODE_FLAGS` 逐项覆盖、`all,-key`、来源标注 | ✅ | `test_env_overrides_win_and_report_their_source`、`test_all_wildcard_honours_exclusions`、`test_env_beats_config` |
| 3. `experimental.<key>`、`all_flags` 开关与穿透 | ✅ | `test_config_key_beats_the_channel_default`、`test_all_flags_switch` |
| 4. 配置往返与两层合并 | ✅ | `tests/test_flag_config.py` 4 条 |
| 5. 端点返回裸记录、只含 UI flag、反映环境 | ✅ | `tests/test_experimental_routes.py` 新增 2 条；真实服务器：release → `{"mcp_apps": false}`，`CSCODE_FLAGS=all` → `true`，源码检出 → `true` |
| 6. 未注册 key 报错 | ✅ | `test_reading_an_unregistered_flag_is_an_error` |
| 7. 全量 / 类型 / 风格 | ✅ | `2873 passed`，仅 2 个既有 `test_worktree` 失败；mypy 基线 27 不变；ruff 全绿 |

新增测试 18 个（2855 → 2873）。本迭代不依赖 LLM。

### 5.5 评审记录（`openspec/reports/c11-review-report.md`，Approve，无需修复）

评审确认 `resolve()` 与 OpenCode `resolve.ts` 逐行语义一致，四项 CScode 自有偏差（`CSCODE_FLAGS` 命名、渠道判定、「最高优先级文档」以配置合并近似、`LocationQuery` 忽略）均接受。给后续迭代的两条提醒已写入计划：

1. **C-6** 实现 MCP Apps 行为时，`mcp_apps` 默认关意味着端点上线时默认不可达——这是 OpenCode 的预期语义（off unless flag on），不是缺陷。
2. **读取 flag 统一经 `states_for()`**，不要散落 `os.environ["CSCODE_FLAGS"]` 读取；`FlagStates` 对未注册 flag 抛 `KeyError` 并列出已注册项。

开发者侧全量结果：`2873 passed, 2 failed`（既有的 2 个 `test_worktree`），与评审的后台全量独立。
