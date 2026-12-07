## 1. SQLite 工程化与版本迁移

- [x] 1.1 新增 `db.py` 统一数据库连接工厂（自动启用 `WAL`、`foreign_keys=ON`、`busy_timeout=15000`、`synchronous=NORMAL`）与 `PRAGMA user_version` 顺序迁移框架（v0 -> v1 基线表、v1 -> v2 新增 `users`/`sessions`/`login_attempts` 表及 `docs`/`sessions` 索引），重构 [ledger.py](/Users/xxxtd/work_space/xzitzx/egg/ledger.py) 使用该入口；编写单元测试验证空库初始化、旧版 v0 账本无损升级、重复启动幂等以及 `PRAGMA` 与索引状态。
- [x] 1.2 在 `db.py` 中实现基于 `sqlite3.Connection.backup()` 与 `PRAGMA integrity_check` 的在线热备份函数及旧备份按份数轮转清理逻辑；编写单元测试验证并发读取时导出快照的一致性、损坏校验失败拦截与轮转清理行为。

## 2. 单用户认证与会话安全

- [x] 2.1 新增 `auth.py` 实现 `hashlib.scrypt` 加盐密码哈希与校验、单用户初始化/重置（同步清空历史会话）、服务端随机令牌（仅存 SHA-256 哈希）会话签发/校验/吊销、修改密码并使其他会话失效，以及 15 分钟窗口连续 5 次失败触发 429 冷却的限流逻辑；编写单元测试覆盖上述全部认证与限流场景。

## 3. 服务端接口与 CLI 入口

- [x] 3.1 在 [app.py](/Users/xxxtd/work_space/xzitzx/egg/app.py) 中接入登录态中间件与新接口：`GET /api/health`（免登录、轻量 `SELECT 1`）、`POST /api/login`、`POST /api/logout`、`POST /api/password`、`GET /api/backup`（在线热备份下载），其余业务 `/api/*` 强制校验会话 Cookie（未登录返回 401，公网 HTTPS 自动附带 `Secure` 属性）。
- [x] 3.2 在 [app.py](/Users/xxxtd/work_space/xzitzx/egg/app.py) 中新增命令行子命令 `init-user`（初始化/重置单用户账号密码，支持交互输入或环境变量）与 `backup`（指定备份目录与保留份数）；编写接口测试验证未登录 401、登录后全流程、429 限流、改密后旧会话失效、热备份下载与 `/api/health`。

## 4. 前端登录与账号运维界面

- [x] 4.1 更新 [static/index.html](/Users/xxxtd/work_space/xzitzx/egg/static/index.html)、[static/app.js](/Users/xxxtd/work_space/xzitzx/egg/static/app.js) 与 [static/style.css](/Users/xxxtd/work_space/xzitzx/egg/static/style.css)：收到 401 时清空内存态数据并展示纯登录界面，登录后在工作台提供「修改密码」「下载安全备份」「退出登录」入口并适配窄屏布局。

## 5. 部署配置与整体验收

- [x] 5.1 更新 [deploy/egg-ledger.caddy](/Users/xxxtd/work_space/xzitzx/egg/deploy/egg-ledger.caddy)（移除 `basic_auth`，保留纯反向代理与 HTTPS）和 [README.md](/Users/xxxtd/work_space/xzitzx/egg/README.md)（补充 `init-user` 建号、`/api/health` 探活、CLI 热备份与定时备份说明）。
- [x] 5.2 适配现有 [tests/test_web.py](/Users/xxxtd/work_space/xzitzx/egg/tests/test_web.py)、[tests/test_browser.py](/Users/xxxtd/work_space/xzitzx/egg/tests/test_browser.py)、[tests/test_https.py](/Users/xxxtd/work_space/xzitzx/egg/tests/test_https.py) 的登录态前置步骤，运行全量 `python3 -m unittest discover -s tests` 与 `node --test tests/test_forms.cjs`，确认全部通过。
