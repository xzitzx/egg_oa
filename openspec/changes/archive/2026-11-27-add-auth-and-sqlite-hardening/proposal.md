## Why

台账即将以单用户形态部署到个人服务器上线，目前依赖外部网关的 HTTP Basic Auth，存在无法主动登出、换网关需重写鉴权配置以及交互简陋的问题；同时 SQLite 缺少版本迁移、WAL 并发配置、查询索引和不停机热备份能力，长期运行和后续演进存在数据与运维风险。

## What Changes

- 新增应用内单用户登录验证能力，提供登录页、退出登录、修改密码与登录失败限流，不再依赖网关层的 `basic_auth`。
- 新增服务器命令行初始化/重置单用户账号密码的入口，禁止在公网页面开放首次免密注册。
- 新增基于 `PRAGMA user_version` 的 SQLite Schema 版本管理与启动自动迁移机制，平滑兼容既有 `data/ledger.sqlite3`。
- 统一 SQLite 连接配置，默认启用 `WAL` 日志模式、`foreign_keys=ON` 与 `busy_timeout`，并补充核心查询索引与约束。
- 新增基于 SQLite `backup()` API 与 `PRAGMA integrity_check` 的不停机热备份能力，提供网页端一键下载备份与命令行定时备份入口。
- 新增轻量级 `/api/health` 健康检查接口，避免健康检查触发全库扫描；同步更新 Caddy 模板与部署说明。

## Non-Goals

- 不引入 PostgreSQL、MySQL 或任何第三方 Python 依赖包（保持 Python 标准库 + SQLite 零外部依赖）。
- 不实现多用户注册、角色权限控制（RBAC）、找回密码邮件或 OAuth/SSO 集成。
- 不拆分现有 `docs.detail`、`stores.rules`、`opening.balances` 的 JSON 存储结构，不改变既有记账口径与核算规则。
- 本次不包含错单红冲、单据备注、对账单导出或列表分页等业务功能扩展。

## Capabilities

### New Capabilities
- `user-authentication`: 单用户应用内登录验证、HttpOnly Session 会话生命周期管理、退出登录、修改密码、CLI 账号初始化与登录失败限流。
- `sqlite-database-hardening`: SQLite 统一连接策略（WAL、外键、超时）、基于 `user_version` 的顺序 Schema 迁移、核心索引与约束、在线热备份（网页下载与 CLI）及轻量健康检查。

### Modified Capabilities

## Impact

- 后端：[app.py](/Users/xxxtd/work_space/xzitzx/egg/app.py)、[ledger.py](/Users/xxxtd/work_space/xzitzx/egg/ledger.py)，以及新增数据库管理/认证辅助模块（保持标准库实现）。
- 前端：[static/index.html](/Users/xxxtd/work_space/xzitzx/egg/static/index.html)、[static/app.js](/Users/xxxtd/work_space/xzitzx/egg/static/app.js)、[static/style.css](/Users/xxxtd/work_space/xzitzx/egg/static/style.css)（增加登录视图、顶部/侧栏退出、修改密码与下载备份入口）。
- 部署与文档：[deploy/egg-ledger.caddy](/Users/xxxtd/work_space/xzitzx/egg/deploy/egg-ledger.caddy)、[deploy/egg-ledger.service](/Users/xxxtd/work_space/xzitzx/egg/deploy/egg-ledger.service)、[README.md](/Users/xxxtd/work_space/xzitzx/egg/README.md)。
- 测试：更新现有接口与浏览器测试以适配认证会话，新增认证安全、Schema 迁移与在线热备份回归测试。
