## Context

当前台账后端由 [app.py](/Users/xxxtd/work_space/xzitzx/egg/app.py)、[db.py](/Users/xxxtd/work_space/xzitzx/egg/db.py)、[ledger.py](/Users/xxxtd/work_space/xzitzx/egg/ledger.py)、[reports.py](/Users/xxxtd/work_space/xzitzx/egg/reports.py) 构成，前端为无构建工具的原生态静态文件（[static/app.js](/Users/xxxtd/work_space/xzitzx/egg/static/app.js)、[static/forms.js](/Users/xxxtd/work_space/xzitzx/egg/static/forms.js)、[static/style.css](/Users/xxxtd/work_space/xzitzx/egg/static/style.css)）。业务单据以快照 JSON 存储在 `docs.detail` 中，且 `docs.store_id` 带有 `REFERENCES stores(id)` 外键约束。变更动机和范围见 [proposal.md](/Users/xxxtd/work_space/xzitzx/egg/openspec/changes/catalog-lifecycle-and-delivery-pricing/proposal.md)。

## Goals / Non-Goals

**Goals:**
- 在不引入任何第三方 Python 或 JS 依赖的前提下，实现包装目录删除、超市改名/安全删除/停用启用，以及送货单行成交包价按单自定义。
- 保持历史单据、退货按原价折算、移动加权平均库存成本与 `requests.token` 幂等重放语义完全一致与向后兼容。
- 保证升级已有线上 SQLite 账本时平滑无损，不破坏已有外键或历史记录。

**Non-Goals:**
- 不在前端记忆各超市历史成交价，不引入门店专属价目表或多品类库存池。
- 不支持已确认业务单据的修改、删除或红冲。
- 不改动单用户认证、HTTPS 代理配置或热备份格式。

## Decisions

### 1. 数据库 Schema 迁移（v2 -> v3）

- **方案**：在 [db.py](/Users/xxxtd/work_space/xzitzx/egg/db.py) 的 `_MIGRATIONS` 元组追加第 3 步迁移：
  `ALTER TABLE stores ADD COLUMN archived INTEGER NOT NULL DEFAULT 0 CHECK (archived IN (0, 1))`
- **替代方案**：在 `stores.rules` JSON 中追加状态位（缺点：SQL 层面无法做约束，也无法直接在事务查询中简洁判定；独立整型列更清晰且向后兼容）。
- **约束**：
  - 迁移 MUST 在 `BEGIN IMMEDIATE` 事务中原子执行，并更新 `PRAGMA user_version` 至 `3`。
  - 迁移 MUST NOT 重建 `stores` 表或破坏已有外键与既有数据行。

### 2. 后端 API、数据不变量与事务校验

- **新增端点动作**：`app.ACTIONS` MUST 新增 `'pack_delete'`、`'store_delete'`、`'store_archive'`，统一通过 `/api/<action>` 与 `ledger.mutate(db_path, action, payload)` 执行。所有动作 MUST 经过 `allowed_site()`、会话认证 `require_session()`、`BEGIN IMMEDIATE` 写事务以及 `requests(token)` 幂等保护。
- **快照输出扩展**：`ledger.snapshot()` MUST 为每条 `stores` 记录补充两个布尔派生字段：
  - `archived`：`bool(row["archived"])`
  - `can_delete`：仅当 `docs` 表中无该 `store_id` 的任何单据，且 `opening.balances` 中该超市余额不存在或为 `0` 时为 `True`。
  该字段用于前端准确判定展示「删除」或「停用」按钮；实际删除仍由服务端事务权威校验。
- **目录编号不复用**：新增超市或包装 MUST 在同一 `BEGIN IMMEDIATE` 事务内，对当前表的 `MAX(id)` 与该类型所有已成功删除回执的 `result.id` 取最大值，再加 `1` 显式插入。匹配 `requests.payload` 中的动作名 MUST 使用精确前缀比较，不使用 `LIKE`。这样旧窗口使用已删除编号提交时会被拒绝，而不会将收款或送货误记到新资料。MUST NOT 为此修改 v3 迁移或重建表。
- **包装删除（`pack_delete`）**：
  - MUST 校验 `id` 为合法正整数且在 `packs` 中存在，不存在时抛出 `ValueError("包装不存在")`。
  - 删除 `packs` 行时 MUST NOT 触碰或修改任何历史 `docs` 记录（`docs.detail.lines` 已独立保存包装快照）。
- **超市改名（`store` 动作扩展）**：
  - `store` 动作的 `id` 非 `null` 时 MUST 仅更新 `stores.name`（校验非空文本、存在性），MUST NOT 改动 `stores.rules` 或 `stores.archived`；缺省 `id` 或显式传 `null` 时维持原有新建超市语义。
  - 替代方案：新增独立的 `store_rename` 动作（缺点：与已有 `pack` 用是否带 `id` 区分新增/编辑的风格不一致，复用 `store` 动作更统一）。
- **超市物理删除（`store_delete`）**：
  - MUST 在 `BEGIN IMMEDIATE` 事务内权威复核：① `docs` 表中不存在 `store_id = id` 的任何行；② `opening.balances` 中该超市欠款为 `0` 或不存在。
  - 满足条件时删除该 `stores` 行，且若 `opening` 已存在并包含 `str(store_id)` 的 `0` 余额键，MUST 同步从 `opening.balances` 移除该键并更新 `opening` 行（避免期初详情展示悬空超市编号）。
  - 若存在任何业务单据或非零期初欠款，MUST 抛出 `ValueError` 拒绝删除并提示改用停用功能。
- **超市停用与重新启用（`store_archive`）**：
  - MUST 校验 `id` 存在且 `archived` 为严格的布尔类型（`type(data.get("archived")) is bool`），更新 `stores.archived` 为 `1` 或 `0`。
  - 停用后，所有业务写入路径（`opening` 录入非零期初欠款，以及 `delivery`、`payment`、`return`、`refund`）MUST 校验目标超市未被停用（`archived == 0`），否则抛出 `ValueError` 拒绝入账并提示如需补录可先重新启用该超市。
  - 调整结算规则（`rule`）允许或拒绝停用超市不影响账本一致性；前端在停用状态仅展示「改名」「重新启用」，减少误操作。
- **送货单行自定义成交包价（`_delivery`）**：
  - 请求行 `lines[i]` 显式提供 `price`（非 `None`）时，MUST 通过 `_cost(item["price"], "成交包价")` 解析为精确到分的非负整数分，写入 `docs.detail.lines[i]["price"]`，且 MUST 校验 `expected_size`（若提供）；MUST NOT 修改 `packs.price`。
  - 请求行 `lines[i]` 省略 `price`（为 `None`）时，MUST 回退使用 `pack["price"]` 并保留原有的 `expected_price` 校验，维持接口与现有测试的完全向后兼容。
  - `_return_entry` 按原单折算退款（`refund == "original"`）继续读取 `docs.detail.lines[i]["price"]`，自动按实际成交包价计算。

### 3. 前端交互、状态同步与响应式布局约束

- **送货表单单行成交包价（[static/forms.js](/Users/xxxtd/work_space/xzitzx/egg/static/forms.js)）**：
  - `.line-row` 控件组成调整为：包装选择框（`name="pack_id"`）、成交包价（元）（`name="price"`，非负数字、步长 `0.01`）、包数（`name="count"`）与移除按钮。
  - 选中或切换 `pack_id` 时自动将该行的 `price` 填入 `(pack.price / 100).toFixed(2)`；支持仅修改当前行 `price` 而不重置包数，实时重算右侧汇总面板的销售额、送货总额以及 `expected_size` 校验载荷（显式传递 `price` 字符串与 `expected_size`）。
  - 新增包装弹窗在送货页内回调插入新包装后，自动填充对应行的默认 `price`。
- **响应式容器排版约束（[static/style.css](/Users/xxxtd/work_space/xzitzx/egg/static/style.css)）**：
  - `#entry-form` 使用 CSS Container Queries。桌面宽布局中 `.line-row` 展示为 4 列（包装选择框固定保持 `var(--control-width)`，保证与所有 `select` 尺寸完全一致）。
  - 在 `@container (max-width: 600px)` 时 `.line-row` MUST 折为两行：第一行包装选择框占满整行（或保持与其他页面一致的控件宽度，确保 `tests/browser_flow.cjs` 在 `320px`/`375px`/`900px`/`1100px` 下检查的所有可见 `select` 尺寸一致且 `scrollWidth <= innerWidth` 不横向溢出），第二行依次排列成交包价、包数和移除按钮。
- **全站已停用超市展示策略（[static/app.js](/Users/xxxtd/work_space/xzitzx/egg/static/app.js)、[static/forms.js](/Users/xxxtd/work_space/xzitzx/egg/static/forms.js)）**：
  - **业务录入页**（开账、送货、收款、退货）：超市下拉框仅列出 `archived === false` 的启用超市；开账页新增超市同步刷新启用列表。
  - **查询页**（经营概览、门店对账、单据明细）：超市筛选器保留全部超市，对 `archived === true` 的条目在名称后标注「（已停用）」。门店对账默认选中第一家启用超市，若全部停用则回退第一家。经营概览的分店汇总表和单据详情同样标注已停用状态，不隐藏历史余额。
- **基础资料生命周期操作（[static/app.js](/Users/xxxtd/work_space/xzitzx/egg/static/app.js)）**：
  - **包装目录**：每行操作列提供「编辑包装」和「删除」。点击删除弹出确认对话框，确认后调用 `submitOnce('pack_delete', {id})`。
  - **超市档案**：展示「超市」「现行结算周期」「下期调整」「状态（启用中/已停用）」「操作」：
    - 启用中：提供「改名」「设置周期」，以及「删除」（当 `store.can_delete` 为真，弹窗二次确认后调用 `store_delete`）或「停用」（当 `store.can_delete` 为假，弹窗说明历史记录保留规则并确认后调用 `store_archive` `{id, archived: true}`）。
    - 已停用：提供「改名」「重新启用」（直接或确认后调用 `store_archive` `{id, archived: false}`）。
- **零外部依赖约束**：MUST NOT 引入任何第三方 Python 或 JS 依赖，所有交互继续使用原生 DOM 与 `<dialog>` 元素。

## Risks / Trade-offs

- **送货行新增输入框可能影响窄屏选择框宽度校验** → [tests/browser_flow.cjs](/Users/xxxtd/work_space/xzitzx/egg/tests/browser_flow.cjs) 在 `320px`/`375px`/`900px`/`1100px` 视口强制断言 `main select` 尺寸与标准框一致且无横向溢出。通过调整 `@container` 断点和独立 `grid-template-columns` 规避，并在真实 Chrome 验收中覆盖回归。
- **单行成交包价与目录默认价分离后用户误以为会同步更新目录** → 界面文案与输入框标签明确标注「成交包价（元）」并在帮助文本说明「仅对本单生效，不影响基础资料默认价」。
- **开账期初余额保留已删除零余额超市的键** → `store_delete` 在删除超市时同步清理 `opening.balances` 中值为 `0` 的对应键，避免「查看期初记录」出现「全仓 ¥0.00」的悬空展示。

## Migration Plan

1. 升级前建议先执行一次安全备份（网页下载或 `python3 app.py backup`）。
2. 服务器 `git pull` 拉取新代码后重启 `egg-ledger.service`，首次打开数据库时 `db.initialize` 自动执行 `v2 -> v3` 迁移，已有超市 `archived` 默认设为 `0`（启用中），不改变历史单据与余额。
3. 回滚策略：如需回退旧版代码，停服后需同时恢复升级前保存的 `user_version = 2` 数据库快照（因旧版 `db._MIGRATIONS` 长度校验会拒绝 `user_version = 3` 的库）。
