# sqlite-database-hardening Specification

## Purpose

将台账的 SQLite 存储从原型脚本升级为可长期稳定运行的数据库工程层，提供统一连接策略、版本化自动迁移、核心索引约束、在线热备份与轻量健康检查。

## Requirements

### Requirement: 统一数据库连接与并发完整性配置

系统 SHALL 通过统一的数据库连接入口打开 SQLite 数据库，每次打开连接时自动启用 `WAL` 日志模式、外键约束检查与合理的锁等待超时，避免并发读写锁报错与悬空外键。

#### Scenario: 启动后验证数据库运行参数

- **WHEN** 服务启动并初始化数据库后检查 SQLite 连接参数
- **THEN** 数据库处于 `WAL` 日志模式，连接已启用 `foreign_keys=ON` 且配置了非零 `busy_timeout`

### Requirement: 基于版本号的顺序 Schema 迁移

系统 SHALL 使用 `PRAGMA user_version` 跟踪数据库结构版本，在启动时按序在事务中执行待应用的迁移脚本，确保旧版既有账本数据无损升级且重复启动幂等。目标版本升级至 `user_version = 3`（在 v2 基础上为 `stores` 表新增 `archived` 状态列，默认值为 `0` 表示启用中）。

#### Scenario: 旧版账本无损升级到最新 Schema

- **WHEN** 使用旧版（`user_version = 0`）且已包含期初、超市、包装和业务单据的数据库文件启动新版服务
- **THEN** 系统自动补建认证表、查询索引与 `stores.archived` 列并将 `user_version` 更新至 `3`，原有期初、基础资料与单据数据完整不变且既有超市默认处于启用状态

#### Scenario: v2 账本无损升级至 v3

- **WHEN** 已升级至 `user_version = 2` 的账本启动新版服务
- **THEN** 系统在事务中为 `stores` 表补齐 `archived` 列（默认 `0`）并将 `user_version` 更新至 `3`，原有认证数据与全部业务单据完整保留

#### Scenario: 重复启动幂等

- **WHEN** 已完成迁移的数据库再次启动服务
- **THEN** 系统跳过已应用迁移，不产生重复建表、重复加列或索引报错

### Requirement: 核心业务查询索引与数据约束

系统 SHALL 为高频业务查询路径建立索引（至少覆盖单据按类型/门店/业务日查询、按入账时间查询以及会话按过期时间清理），并对核心业务表施加基础完整性约束。

#### Scenario: 迁移后索引就绪

- **WHEN** 数据库初始化或升级完成后查询 `sqlite_master`
- **THEN** `docs` 表与 `sessions` 表均已创建预期索引，业务查询与过期会话清理可直接利用索引

### Requirement: 在线热备份与完整性校验

系统 SHALL 使用 SQLite 在线备份机制在不停止服务的前提下生成一致性数据库快照，并在导出前对快照执行 `PRAGMA integrity_check` 校验。系统 SHALL 同时提供命令行备份入口（支持保留策略）与已登录用户的网页端一键下载备份入口。

#### Scenario: 网页端一键下载一致性备份

- **WHEN** 已登录用户点击下载备份，且服务在下载期间仍有正常读取操作
- **THEN** 系统返回完整的 `.sqlite3` 快照文件，该文件可通过 `PRAGMA integrity_check` 且包含最新已确认单据，未登录请求返回 401

#### Scenario: 命令行定时备份与旧备份轮转

- **WHEN** 运维脚本通过命令行执行备份到指定目录并设置保留份数上限
- **THEN** 系统在目标目录生成带时间戳的一致性备份文件，校验通过后自动清理超出保留份数的最旧备份

### Requirement: 轻量级健康检查接口

系统 SHALL 提供独立的 `/api/health` 接口用于服务存活探活，仅执行轻量数据库连通性检查，不扫描业务单据表，且无需登录态即可返回服务状态。

#### Scenario: 健康检查不暴露业务数据

- **WHEN** 运维脚本未登录直接请求 `GET /api/health`
- **THEN** 系统返回 HTTP 200 与简短状态 JSON（如 `{"status":"ok"}`），响应中不包含任何账本业务数据
