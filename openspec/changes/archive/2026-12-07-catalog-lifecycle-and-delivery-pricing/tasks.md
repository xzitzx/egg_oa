## 1. 数据库 Schema v3 迁移与兼容性测试

- [x] 1.1 在 [db.py](/Users/xxxtd/work_space/xzitzx/egg/db.py) 的 `_MIGRATIONS` 追加第 3 项迁移，为 `stores` 表新增 `archived INTEGER NOT NULL DEFAULT 0 CHECK (archived IN (0, 1))`；在 [tests/test_db.py](/Users/xxxtd/work_space/xzitzx/egg/tests/test_db.py) 更新预期版本为 `3`，并新增 v0 -> v3、v2 -> v3 无损升级、重复启动幂等及失败回滚测试，运行 `python3 -m unittest tests/test_db.py` 验证通过。

## 2. 后端业务能力与接口扩展

- [x] 2.1 在 [ledger.py](/Users/xxxtd/work_space/xzitzx/egg/ledger.py) 的 `snapshot()` 中为每家超市输出布尔字段 `archived` 与 `can_delete`，在 `mutate()` 与 [app.py](/Users/xxxtd/work_space/xzitzx/egg/app.py) `ACTIONS` 新增 `pack_delete`、`store_delete`、`store_archive`，并扩展 `store` 动作支持带 `id` 时仅修改超市名称；保证全部写操作走 `BEGIN IMMEDIATE` 与 `requests(token)` 幂等及 `store_delete` 清理零余额键，补充 [tests/test_ledger.py](/Users/xxxtd/work_space/xzitzx/egg/tests/test_ledger.py) 单元测试并验证通过。
- [x] 2.2 在 [ledger.py](/Users/xxxtd/work_space/xzitzx/egg/ledger.py) 中为 `opening`（非零欠款）、`delivery`、`payment`、`return`、`refund` 增加已停用超市拦截校验，并扩展 `_delivery()` 支持可选单行自定义 `price`（含精确到分非负校验、保留 `expected_size` 校验、不修改 `packs.price` 且兼容省略 `price` 的既有调用）；在 [tests/test_ledger.py](/Users/xxxtd/work_space/xzitzx/egg/tests/test_ledger.py) 与 [tests/test_web.py](/Users/xxxtd/work_space/xzitzx/egg/tests/test_web.py) 补充 HTTP 接口、按自定义成交价原价折算退货及停用拦截测试并验证通过。

## 3. 前端送货单行成交包价与响应式排版

- [x] 3.1 在 [static/forms.js](/Users/xxxtd/work_space/xzitzx/egg/static/forms.js) 的送货表单 `.line-row` 增加「成交包价（元）」输入框（`name="price"`），选定或新增包装时自动填入目录默认售价，修改包价后实时重算右侧汇总并随表单提交 `price` 与 `expected_size`；在 [static/style.css](/Users/xxxtd/work_space/xzitzx/egg/static/style.css) 调整 `.line-row` 桌面与 `@container (max-width: 600px)` 两行折行样式，确保在 `320px`、`375px`、`900px`、`1100px` 视口下所有 `select` 尺寸一致且无横向溢出。

## 4. 前端基础资料维护与停用超市展示策略

- [x] 4.1 在 [static/app.js](/Users/xxxtd/work_space/xzitzx/egg/static/app.js) 的基础资料页为包装目录增加「删除」按钮与二次确认弹窗，为超市档案增加「改名」、无记录时「删除」、有记录时「停用 / 重新启用」操作按钮及状态列，并适配 [static/style.css](/Users/xxxtd/work_space/xzitzx/egg/static/style.css) 弹窗与表格按钮样式；在 [static/app.js](/Users/xxxtd/work_space/xzitzx/egg/static/app.js) 与 [static/forms.js](/Users/xxxtd/work_space/xzitzx/egg/static/forms.js) 过滤录入页下拉框中的已停用超市，并在经营概览、门店对账、单据明细保留其历史数据与「（已停用）」标识。

## 5. 端到端验收、文档与全量验证

- [x] 5.1 在 [tests/browser_flow.cjs](/Users/xxxtd/work_space/xzitzx/egg/tests/browser_flow.cjs) 增加真实浏览器端到端验证用例：送货单修改单行成交包价后按该成交价原价折算退货且目录默认价不变、包装删除不影响历史单据、超市改名、空超市删除、已记账超市停用与重新启用及窄屏响应式检测；同步更新 [README.md](/Users/xxxtd/work_space/xzitzx/egg/README.md) 业务使用说明。
- [x] 5.2 运行全量 `python3 -m unittest discover -s tests` 与 `node --test tests/test_forms.cjs`，确认全部相关测试通过后执行 `openspec validate catalog-lifecycle-and-delivery-pricing` 验证规格与实现一致。
