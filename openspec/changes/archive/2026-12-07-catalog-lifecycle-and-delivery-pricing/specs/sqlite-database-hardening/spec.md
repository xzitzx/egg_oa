## MODIFIED Requirements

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
