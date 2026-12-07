# 单用户认证与 SQLite 加固 Implementation Plan

> **For agentic workers:** Use superpowers:subagent-driven-development to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. Do not commit.

**Goal:** 在不改变既有账目与核算规则的前提下，以单账号保护账本，并提供可校验的在线备份。

**Architecture:** `db.py` 管连接、迁移与快照，`auth.py` 在同一 SQLite 库中持久化凭据、会话和登录失败。HTTP 层区分静态、探活、登录与受保护接口；前端只在有效会话下渲染账本。

**Tech Stack:** Python 3.9+（标准库含 `hashlib.scrypt`）、SQLite、原生 JS/CSS。浏览器验收复用 Chrome 与 Node。

**Spec:** `openspec/changes/add-auth-and-sqlite-hardening/{proposal.md,design.md,tasks.md,specs/sqlite-database-hardening/spec.md,specs/user-authentication/spec.md}`。

## Global Constraints

- Python 3.9+ 标准库、SQLite 和原生前端；不引入依赖、不替换数据库、不做注册、多用户、RBAC、红冲、备注、导出业务报表或分页。
- 保持 `docs.detail`、`stores.rules`、`opening.balances`、旧单据、账务计算与幂等行为不变。
- 连接使用 `foreign_keys=ON`、`busy_timeout=15000`、`journal_mode=WAL`、`synchronous=NORMAL`；每次版本跃迁使用 `BEGIN IMMEDIATE`，事务内设置 `user_version`。
- v0→v1 创建五张原业务表，v1→v2 创建 `users`、`sessions`、`login_attempts` 和三个指定索引 `idx_docs_kind_store_date`、`idx_docs_posted_at`、`idx_sessions_expires_at`。
- `users.id CHECK (id = 1)`；密码至少 8 字符，16 字节随机盐，`scrypt(n=2**14,r=8,p=1)` 和 `hmac.compare_digest`。`secrets.token_urlsafe(32)` 仅下发给客户端，SQLite 中仅存 SHA-256；会话 7 天。
- 以来源 IP 与用户名组合记录 15 分钟滑窗的连续失败；达到 5 次即锁定 15 分钟；429 提供 `Retry-After`。仅公网模式可信本机反代可使用 XFF 最后一项。
- `egg_session; HttpOnly; SameSite=Lax; Path=/`，配置公网地址时加 `Secure`；所有保护接口保留 `allowed_site()`。仅登录与探活 API 免会话；健康检查只执行 `SELECT 1`，错误不泄露账目、账号是否存在或堆栈。
- 保留 `make_server(db_path, port, public_origin=None)` 与原启动参数。登录失败不得显示账本；320/375px 不横向溢出，保留深色模式与原生控件尺寸。
- 所有测试使用临时目录，不碰真实 `data/`；不提交，不归档。每项完成时检查变动文件与 Non-Goals，更新 OpenSpec `tasks.md`。

## Review Focus

1. 两次启动同时观察到旧版本：在写锁内重读版本，不能重复执行迁移；未来版本拒绝降级。
2. 备份失败、保留数无效或源与目标相同：不覆盖原库、上个好快照，不清理无关文件。
3. 在窗口边界分散输错以及多个并发失败：按真实滑窗计数、锁定期正确、成功后清零。
4. 公网与本地代理头的信任边界；公开路由不能因为缺少 Origin 或伪造 Host 而绕过既有校验。
5. 过期会话时正在显示详情或等待异步报表：清空内存和 DOM，迟到的响应不恢复业务界面。

## Task 1.1：连接工厂与迁移

**Files:** 新增 `db.py`、`tests/test_db.py`；修改 `ledger.py`。

**Interfaces:** 消费旧 `ledger.initialize/snapshot/mutate` 的表结构；产出 `db.connect(path) -> sqlite3.Connection`、`db.initialize(path) -> None`；保留 `ledger.initialize(path)`。

- [ ] 在数据库测试固定旧版五表样本与期初、包装、门店、单据、幂等回执，断言升级前后行值相同；独立连接验证四项 PRAGMA、三个索引的列序、v2 版本。加入空库、重复/同时初始化及未来版本拒绝用例。先运行 `python3 -m unittest tests.test_db` 观察缺失行为。
- [ ] 将原五表 DDL 原样迁入第一版，在第二版新建认证表与索引；不使用会提前提交外层事务的 `executescript` 来执行迁移。将业务读写切换至连接工厂，运行 `python3 -m unittest tests.test_db tests.test_ledger tests.test_reports`。

## Task 1.2：可验证的备份与轮转

**Files:** `db.py`、`tests/test_db.py`。

**Interfaces:** 消费 `db.connect`；产出 `db.backup_database(src_path, dst_path) -> None` 和 `db.rotate_backup(src_path, directory, keep) -> Path`。

- [ ] 先写失败测试：服务端继续读取时快照包含已提交单据；完整性检查失败时旧目标逐字节不变；保留 2 份后第三份只挤掉最老的托管文件，源文件、非托管文件保留。
- [ ] 在目标目录生成私有临时文件，`Connection.backup()` 后检查 `PRAGMA integrity_check` 确切返回 `ok`，关闭连接后原子发布；校验通过后轮转，失败清临时文件。运行 `python3 -m unittest tests.test_db`。

## Task 2.1：认证服务

**Files:** 新增 `auth.py`、`tests/test_auth.py`。

**Interfaces:** 消费 `db.connect` 与 v2 表；产出 `auth.init_user(path, username, password)`、`auth.login(path, username, password, ip) -> str`、`auth.valid_session(path, token) -> bool`、`auth.logout(path, token)`、`auth.change_password(path, token, current_password, new_password)`、`auth.is_initialized(path) -> bool`；认证异常携带 `status`、可选 `retry_after`。

- [ ] 先写测试覆盖未初始化、密码长度、随机盐与数据库无原文令牌、会话过期/吊销、重置后历史会话失效、错误原密码与正确改密的不同结果。模拟时钟覆盖第 5/6 次失败、冷却期正确密码仍被拒、期满解锁、成功清零和跨滑窗边界。
- [ ] 实现哈希与验证，用事务将登录结果、限流记录与会话变更原子保存；失败计数须在抛出拒绝异常前提交。运行 `python3 -m unittest tests.test_auth`。

## Task 3.1：受保护 HTTP 接口

**Files:** `app.py`、`tests/test_web.py`。

**Interfaces:** 消费 `db` 和 `auth` 接口；产出 GET `health/state/overview/statement/backup`、POST `login/logout/password` 和既有业务动作。JSON 登录字段 `username,password`；改密 `current_password,new_password`；成功返回 JSON，备份返回附件。

- [ ] 写未登录、伪造/过期、未初始化、登出重放、改密、第五/六次失败 429、Host/Origin、XFF 信任、公开探活和下载附件的 HTTP 断言。对 `health` 使用不能调用业务快照的测试替身。
- [ ] 先做站点检查；在读取业务数据或执行业务动作前认证；二进制下载不附文本字符集，临时文件在响应完成或中断后清理。运行 `python3 -m unittest tests.test_web`。

## Task 3.2：CLI 与端到端接口契约

**Files:** `app.py`、`tests/test_web.py`。

**Interfaces:** 消费前述初始化、重置与轮转；产出 `app.py init-user --db PATH --username NAME`（用户名可缺省为 `admin`）、`app.py backup --db PATH --dir DIR --keep N`，保留旧的无子命令启动。

- [ ] 用子进程在临时目录测试建号、重置、非法密码、备份轮转与非零错误退出；环境变量提供测试密码，测试交互路径用模拟的 `getpass`。以真实 HTTP 客户端登录并打开快照验证最新单据。
- [ ] 只有 `init-user` 能初始化/重置账号；账号未初始化时输出 CLI 提示；备份不得因路径写错创建空源库。运行 `python3 -m unittest tests.test_web`。

## Task 4.1：登录态与浏览器

**Files:** `static/index.html`、`static/app.js`、`static/style.css`、`tests/test_browser.py`、`tests/browser_flow.cjs`。

**Interfaces:** 消费 Task 3.1 的 Cookie、JSON 和附件；产出纯登录界面及工作台内的「修改密码」「下载安全备份」「退出登录」。

- [ ] 浏览器夹具使用临时账号；先验证导航、余额与账目均未显示，再实际填写登录表单；增加失效/退出、改密、下载、320/375px 和既有深色/控件尺寸断言。
- [ ] 统一处理 401（含备份）；清空 `state`、过滤条件、弹窗及旧报表，避免迟到请求恢复敏感数据；用 `python3 -m unittest tests.test_browser` 和 `node --test tests/test_forms.cjs` 回归。

## Task 5.1：部署与操作文档

**Files:** `deploy/egg-ledger.caddy`、`README.md`、`tests/test_https.py`。

**Interfaces:** 消费 CLI/HTTP 契约，保留 `ledger.example.com`、反代 `127.0.0.1:18765` 和 HTTPS；不改变现有服务启动命令。

- [ ] 将旧的 Basic Auth 配置断言改为整站无匹配限制地反向代理/自动 HTTPS；保留 Caddy 可执行文件在场时的适配校验，增加无需二进制的模板结构断言，确保不会因跳过而漏验模板。
- [ ] README 更新传输文件清单、首次建号、命令行重置、旧版升级/回滚、健康检查、备份与 cron 示例；说明 WAL 单文件复制限制和备份包含机密。运行 `python3 -m unittest tests.test_https`。

## Task 5.2：整体验收

**Files:** 核对全套测试与 `openspec/changes/add-auth-and-sqlite-hardening/tasks.md`。

**Interfaces:** 消费全部变更；产出测试输出、分项状态和最终评审。

- [ ] 跑 `python3 -m unittest discover -s tests`、`node --test tests/test_forms.cjs`、`openspec validate add-auth-and-sqlite-hardening --strict`。报告实际解释器、可选工具缺失和任何跳过，不能把跳过算成功。
- [ ] 做整支评审，逐项比对 Non-Goals、MUST 与 Scenario；修正并重跑受影响用例和上述三组验收；无遗留问题后勾选 5.2，不提交或归档。

**本机验收前提：** 默认 macOS Python 3.9.6 使用 LibreSSL，实测未提供 `hashlib.scrypt`。已有 pyenv Python 3.11.9 实测可执行要求的算法；验证在当前 shell 设置 `PYENV_VERSION=3.11.9`，不更改用户的默认解释器，不用弱哈希兜底。
