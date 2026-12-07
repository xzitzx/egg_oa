## Context

当前台账由 [app.py](/Users/xxxtd/work_space/xzitzx/egg/app.py)、[ledger.py](/Users/xxxtd/work_space/xzitzx/egg/ledger.py)、[reports.py](/Users/xxxtd/work_space/xzitzx/egg/reports.py) 与原生静态前端构成，使用 Python 3.9+ 标准库和本地 SQLite，无第三方依赖。设计动机见 [proposal.md](/Users/xxxtd/work_space/xzitzx/egg/openspec/changes/add-auth-and-sqlite-hardening/proposal.md)。

## Goals / Non-Goals

**Goals:**
- 在不引入任何第三方 Python/JS 依赖的前提下，实现单用户安全登录、服务端会话控制与密码管理。
- 建立可演进的 SQLite 工程层：统一连接工厂、`PRAGMA user_version` 顺序迁移、索引补齐与不停机热备份。
- 保持既有 `data/ledger.sqlite3` 向后兼容，原有记账业务、金额精度与幂等提交逻辑零回归。

**Non-Goals:**
- 不迁移至 PostgreSQL/MySQL，不引入 ORM 或 Web 框架。
- 不支持多用户体系、权限分级或外部身份源。
- 不改动现有 `docs.detail`、`stores.rules`、`opening.balances` 的 JSON 结构。

## Decisions

### 1. 认证架构：服务端 Session 表 + HttpOnly Cookie

- **方案**：新增 `auth.py` 封装密码哈希、会话签发/校验/吊销及登录限流。密码哈希使用 Python 标准库 `hashlib.scrypt`（随机 16 字节盐，`n=2**14, r=8, p=1`），校验使用 `hmac.compare_digest`。
- **会话机制**：登录成功生成 `secrets.token_urlsafe(32)` 原始令牌下发到 Cookie `egg_session`，服务端 `sessions` 表仅存该令牌的 SHA-256 哈希（防止数据库泄露时直接复用活跃会话）。默认有效期 7 天。
- **Cookie 属性**：`HttpOnly; SameSite=Lax; Path=/`；当配置了 `EGG_PUBLIC_ORIGIN`（公网 HTTPS）时 MUST 附加 `Secure`。
- **替代方案**：JWT 无状态令牌（缺点：改密/退出时难以立即吊销，且单机 SQLite 查一次 `sessions` 表耗时极低，服务端会话更可控）。

### 2. 登录初始化与防爆破约束

- **CLI 建号**：在 `app.py` 增加子命令或参数模式（如 `python3 app.py init-user --username <name>`，支持交互式 `getpass` 或环境变量 `EGG_ADMIN_PASSWORD` 用于非交互部署/自动化测试）。
- **单用户约束**：`users` 表设 `CHECK (id = 1)`，确保全库严格单用户；再次运行 `init-user` 视为重置该唯一用户的用户名与密码，并同步清空所有旧 `sessions`。
- **限流策略**：`login_attempts` 表（或进程内+SQLite 持久化）按客户端 IP（在受信反代或直连下提取）与用户名维度统计 15 分钟滑动窗口内的连续失败次数，达到 5 次后锁定 15 分钟返回 HTTP 429 与 `Retry-After` 头；登录成功后清零该维度失败计数。
- **反代 IP 获取**：仅在配置 `EGG_PUBLIC_ORIGIN` 时从可信本机反代（Caddy）透传的 `X-Forwarded-For` 最末项提取真实客户端 IP，未配置公网模式时直接使用 `client_address[0]`。

### 3. SQLite 连接工厂与 Schema 迁移

- **独立数据库模块**：新增 `db.py` 统一管理连接与迁移，[ledger.py](/Users/xxxtd/work_space/xzitzx/egg/ledger.py) 与 `auth.py` 均通过 `db.connect(path)` 获取连接。
- **连接初始化**：每次打开连接 MUST 执行 `PRAGMA foreign_keys = ON` 和 `PRAGMA busy_timeout = 15000`；数据库初始化时 MUST 设为 `PRAGMA journal_mode = WAL` 和 `PRAGMA synchronous = NORMAL`。
- **迁移框架**：
  - `user_version = 0 -> 1`：兼容创建基线业务表（`stores`、`packs`、`opening`、`docs`、`requests`，全部 `CREATE TABLE IF NOT EXISTS`），保证旧库和空库都能无缝进入 v1。
  - `user_version = 1 -> 2`：新增 `users`、`sessions`、`login_attempts` 表，创建索引 `idx_docs_kind_store_date(kind, store_id, date)`、`idx_docs_posted_at(posted_at)`、`idx_sessions_expires_at(expires_at)`。
  - 每次迁移在 `BEGIN IMMEDIATE` 事务中执行并原子更新 `PRAGMA user_version`。

### 4. 在线热备份与健康检查

- **热备份实现**：`db.backup_database(src_path, dst_path)` 使用 `sqlite3.Connection.backup()` 将在线库复制到临时文件，随后对临时文件执行 `PRAGMA integrity_check`（必须返回 `ok`），校验通过后再原子重命名到目标路径或流式返回给浏览器下载（`Content-Type: application/x-sqlite3`，带 `Content-Disposition: attachment` 与时间戳文件名）。
- **CLI 备份**：提供 `python3 app.py backup --db <path> --dir <backup_dir> --keep <N>`，便于配置 `systemd timer` 或 `cron` 每日自动备份并按时间清理多余旧备份。
- **健康检查**：新增 `GET /api/health` 仅执行 `SELECT 1`，不读业务表、不要求登录，返回 `200 {"status": "ok"}`。

### 5. 技术约束（MUST / MUST NOT）

- **MUST**：保持 Python 3.9+ 标准库与 SQLite 零第三方依赖。
- **MUST**：所有写操作和受保护读接口（含 `/api/backup`、`/api/password`、`/api/logout`）继续经过现有的 `allowed_site()` Origin/Host 校验以及会话认证校验。
- **MUST**：会话令牌在数据库中 MUST 仅存储哈希值，密码 MUST 使用 `scrypt` 随机盐哈希存储。
- **MUST**：前端在未登录（`/api/state` 返回 401）时 MUST 清空内存态台账数据并切换至纯登录界面，不渲染任何业务导航或余额卡片。
- **MUST NOT**：不得在网页端暴露首次注册或免密重置密码接口。
- **MUST NOT**：不得在 `/api/health` 或 401/429 错误响应中泄露账本数据、用户名是否存在或内部堆栈。
- **MUST NOT**：不得破坏现有 `data/ledger.sqlite3` 的既有表字段与历史单据兼容性。

## Risks / Trade-offs

- **旧测试适配成本**：现有 [tests/test_web.py](/Users/xxxtd/work_space/xzitzx/egg/tests/test_web.py)、[tests/test_browser.py](/Users/xxxtd/work_space/xzitzx/egg/tests/test_browser.py)、[tests/test_https.py](/Users/xxxtd/work_space/xzitzx/egg/tests/test_https.py) 默认无登录态直接访问接口 → 缓解：测试夹具在启动临时库时统一调用 `init-user` 并在测试客户端执行登录，同时新增专项未登录/401/429/迁移/备份用例。
- **Caddy 模板切换**：移除 [deploy/egg-ledger.caddy](/Users/xxxtd/work_space/xzitzx/egg/deploy/egg-ledger.caddy) 的 `basic_auth` 后，若运维忘记先运行 `init-user`，公网访问将无法登录 → 缓解：服务未初始化用户时在启动日志打印明确提示，且网页登录页返回“尚未初始化管理员账号”而非放行。
- **WAL 文件与直接拷贝**：启用 WAL 后会产生 `-wal`、`-shm` 伴生文件，若用户仍手动直接 `cp ledger.sqlite3` 可能漏掉未 checkpoint 的数据 → 缓解：更新 [README.md](/Users/xxxtd/work_space/xzitzx/egg/README.md) 明确要求使用内置热备份命令或网页下载备份，不再建议直接复制单文件。

## Migration Plan

1. 升级服务器程序文件前先执行一次冷备保存旧版 `data/ledger.sqlite3`。
2. 上传新代码后，在服务器执行 `python3 app.py init-user --db ~/egg-ledger/data/ledger.sqlite3` 初始化单用户账号密码（该步骤同时触发 Schema v0 -> v2 自动迁移）。
3. 更新 `/etc/caddy/egg-ledger.caddy` 移除 `basic_auth` 并重载 Caddy，重启 `egg-ledger.service`。
4. 用 `curl` 验证 `/api/health` 返回 200、未登录 `/api/state` 返回 401，随后在浏览器登录并核对库存、欠款与一键热备份下载。
5. 如需回滚：停止服务，恢复升级前备份的 `ledger.sqlite3`、旧版代码与旧版 Caddy 配置。
