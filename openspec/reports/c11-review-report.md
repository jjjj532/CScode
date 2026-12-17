# C-2a 修复验证 + C-11 Feature Flags 审查报告

**审查人**: 项目质量审查员（独立复核）
**日期**: 2026-12-17
**审查对象**: ① C-2a 提交 `83ec749`（含 C2a-1 修复）② C-11 进行中工作（`schema/flags.py` + `core/flag.py` + config 扩展 + `GET /api/experimental/flag`，未提交）
**参照**: `github/opencode-dev-12` — `core/src/flag/resolve.ts`、`schema/src/config/flag.ts`、`protocol/src/groups/flag.ts`

---

## 1. C-2a 修复验证（上轮 C2a-1）：✅ 通过

| 项 | 验证 |
|---|---|
| C2a-1 跨会话 ID 复用 | ✅ 探针：s1 准入 `msg_shared` → 200；**s2 复用 → 409 ConflictError**；s1 重试仍幂等 200。实现为 `EventStore.claim_inbox_item`（`inbox_items` 表主键原子预约，写入失败回滚释放）——比我建议的全表扫描方案更正确（原子性）。测试直接标注「C-2a review: cross-session ID reuse」 |
| C2a-2 files 形状 / C2a-3 interrupt resume | 登记进设计偏差表 / 留待 2b（接受） |

## 2. C-11 审查结论：**通过（Approve）** — 可提交

### 2.1 保真度核验（逐项对照 OpenCode 源码）

| 项 | 结论 |
|---|---|
| resolve() 移植 | ✅ 与 `resolve.ts` 逐行语义一致：`-key`/通配 `all`（opt-in-only 跳过）/排除优先、local-only 在非 dev 渠道**先于一切**强制关、来源标注 `env > config > default`、`all_flags: false` 穿透不关 |
| 事件解析细节 | ✅ 逗号分隔 trim 后滤空；`env.get(key) ?? (all && !optInOnly ? true : undefined)` 的空值合并语义等价实现（`isinstance(configured, bool)`） |
| 注册表裁剪 | ✅ `artifacts`/`mcp_apps` 均在 OpenCode registry（flag.ts 全 26 项核对）；只登记后续迭代会读取的两项，opt-in-only/local-only 规则用可注入 `registry` 测试而非假 flag——YAGNI 决策已登记（§5.3） |
| ui 子集 | ✅ OpenCode `ui = [full_codemode, mcp_apps, env_secrets, sidebar_multi_select]`；CScode 注册集内 UI flag 仅 `mcp_apps`，`UI_FLAGS=("mcp_apps",)` 一致 |
| 端点 | ✅ `GET /api/experimental/flag` 裸 record（`Schema.Record(String, Boolean)`，无 data 信封）、只含 UI flag、按请求重读环境不缓存。探针：release → `{"mcp_apps": false}`；`all,-mcp_apps` 排除生效；`mcp_apps` → true |
| 配置层 | ✅ `from_dict` 未知布尔键收进 `flags` 不再静默丢弃；`flatten()` 往返不泄露内部键；两层配置 merge 对 flags 字典并集（不互相覆盖）；实施记录诚实（§5.2 三处修正，含 `build_channel` 扁平布局 bug 被测试抓到） |

### 2.2 已登记的 CScode 自有偏差（文档完备，均接受）

1. `CSCODE_FLAGS`（非 `OPENCODE_FLAGS`）——遵循 `CSCODE_` 前缀约定，语法相同
2. 渠道判定：`CSCODE_CHANNEL` 或「包目录近旁有 `.git` → dev」——OpenCode 用发布流程 channel；DMG 无 `.git` → release → 默认关，语义等价
3. OpenCode 的「最高优先级文档」语义以 CScode 配置合并近似（`experimental.flags` 字典并集）——设计 §2.3 已记录
4. `flag.get` 的 `LocationQuery`（位置作用域）忽略——归 C-18 的既有登记模式

### 2.3 测试与验证（复核人复跑）

| 项 | 结果 |
|---|---|
| flag 相关 5 个测试文件 | **99 passed** (15.4s) |
| 端点探针（release 默认 / all,-key / 逐项） | §2.1 表 |
| 全量套件（后台） | 结果回填 |

## 3. 流程观察

- 迭代顺序：C-2a 后跳到 C-11（Feature Flags）而非 C-2b——**合理**：C-2b 改执行模型且依赖真实 LLM（千帆未续费），C-6/C-14 等 flag 消费方也需要开关先落地；iteration-plan 已同步修改
- 设计文档纪律延续：现状核查（`Config.experimental` 丢未知键的证据：`config.py:33-38`）、实施回写、偏差登记全部到位

## 4. 结论

**C-2a：修复验证通过，提交状态良好。**
**C-11：通过，可提交。** 无需修复项；两个后续提醒：
1. C-6 实现 `mcp_apps` 行为时，注意 OpenCode 语义是「off unless flag on」——flag 默认关意味着 C-6 的 MCP Apps 端点上线时默认不可达，这是预期行为而非缺陷
2. `FlagStates` 的 KeyError 提示已含注册列表——后续迭代读 flag 时建议统一经 `states_for()`，避免散落的 `os.environ` 读取
