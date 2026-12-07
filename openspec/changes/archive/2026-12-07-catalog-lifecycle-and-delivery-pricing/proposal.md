## Why

供货商在实际经营中经常遇到随行情微调单次送货成交价、给出临时特价或补录历史旧价单的场景，目前必须先切回「基础资料」修改包装默认售价后再开单，再改回原价，极易漏改出错；同时「基础资料」目前只能新增，缺少清理误建包装/超市、修改超市名称以及停用不再合作门店的能力。

## What Changes

- **送货单行支持自定义成交包价**：送货出库明细每行新增「成交包价（元）」输入框，选择包装后自动带出包装目录的默认售价，允许当场修改为本次实际成交价（非负且精确到分）。该价格仅保存于本张送货单明细，不改动包装目录默认售价；后续对该行按原单折算退货退款时自动以本单实际成交包价计算。
- **包装目录支持删除**：基础资料的包装目录支持删除不再使用的包装。历史已确认送货单已固化当时的包装名称、枚数和成交包价，删除目录项不影响历史单据、退货折算与经营报表。
- **超市档案支持改名**：支持修改已有超市的名称，修改后全站经营概览、门店对账、单据明细与详情页同步显示最新名称，不改动历史结算规则与单据归属。
- **超市档案支持安全删除**：对于没有任何关联业务单据且无非零期初欠款的超市（包括未开账或开账记录中该超市欠款为 0 的情况），允许直接物理删除，并同步清理开账记录中该超市的零余额键。
- **超市档案支持停用与重新启用**：对于已有业务单据或非零期初欠款的超市，禁止物理删除，支持「停用（归档）」与「重新启用」。停用后从所有录入表单（开账、送货、收款、退货）的超市下拉框隐藏并由服务端拒绝新单据入账；经营概览、门店对账和单据明细完整保留其历史数据并标注停用状态；重新启用后恢复正常录入。
- **数据库 Schema 升级至 v3**：通过顺序迁移为 `stores` 表新增 `archived` 状态列，确保既有账本数据无损升级。

## Non-Goals

- 不引入多品类或多商品独立库存成本池（保持全仓单库存池与移动加权平均成本核算）。
- 不自动记忆或带出「某超市上次成交价」，不引入独立门店价目表或阶梯定价规则。
- 不提供已确认业务单据（采购、送货、收款、退货、退款、开账）的编辑、删除或红冲功能。
- 不允许物理删除已有业务单据或存在非零期初欠款的超市。
- 不修改单用户认证机制、部署模板（systemd / Caddy / Nginx）或在线热备份格式。

## Capabilities

### New Capabilities

### Modified Capabilities

- `store-deliveries`: 将包装目录售价定位为默认售价并支持删除包装；新增送货单每行支持自定义本次成交包价，并按本单实际成交包价折算后续原单退货。
- `store-receivables`: 新增超市档案修改名称、删除无业务记录的超市，以及停用与重新启用已有业务记录的超市的能力。
- `sqlite-database-hardening`: 将顺序 Schema 迁移目标版本由 `user_version = 2` 升级至 `user_version = 3`，为 `stores` 表增加 `archived` 列。

## Impact

- **数据库与迁移**：[db.py](/Users/xxxtd/work_space/xzitzx/egg/db.py) 新增 v2 -> v3 迁移步骤。
- **后端接口与业务校验**：[ledger.py](/Users/xxxtd/work_space/xzitzx/egg/ledger.py)、[app.py](/Users/xxxtd/work_space/xzitzx/egg/app.py) 新增 `pack_delete`、`store_delete`、`store_archive` 动作，扩展 `store` 改名与 `_delivery` 单行 `price` 处理，以及已停用超市的新单据拦截。
- **前端界面与样式**：[static/app.js](/Users/xxxtd/work_space/xzitzx/egg/static/app.js)、[static/forms.js](/Users/xxxtd/work_space/xzitzx/egg/static/forms.js)、[static/style.css](/Users/xxxtd/work_space/xzitzx/egg/static/style.css) 新增送货单行成交包价输入与响应式排版、基础资料删除/改名/停用启用操作弹窗，以及各页面对已停用超市的过滤或标注展示。
- **测试与文档**：[tests/test_db.py](/Users/xxxtd/work_space/xzitzx/egg/tests/test_db.py)、[tests/test_ledger.py](/Users/xxxtd/work_space/xzitzx/egg/tests/test_ledger.py)、[tests/test_web.py](/Users/xxxtd/work_space/xzitzx/egg/tests/test_web.py)、[tests/browser_flow.cjs](/Users/xxxtd/work_space/xzitzx/egg/tests/browser_flow.cjs) 与 [README.md](/Users/xxxtd/work_space/xzitzx/egg/README.md)。
