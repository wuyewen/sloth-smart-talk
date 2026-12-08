# 数据库表结构

## 口径

- `app/database/models.py` 是表结构的唯一事实来源，本文档是它的可读快照。
- 当前 schema 版本：`2`，定义在 `app/database/engine.py` 的 `SCHEMA_VERSION`。
- 支持 SQLite、MySQL 8+、PostgreSQL 14+；`VARCHAR(n)` / `TEXT` / `INTEGER` / `BOOLEAN` / `DATETIME` / `JSON` 为 SQLAlchemy 逻辑类型，实际 DDL 由数据库方言决定。
- 所有 `id` 均为 `VARCHAR(64)` 主键，由应用生成，不是自增列。
- 所有时间字段写入 naive UTC，来自 `app.database.engine.utcnow()`。
- 下表中的“默认值”是 SQLAlchemy 客户端默认值，由应用写入；`create_all()` 不保证生成数据库端 `DEFAULT` 约束。
- 表间关系仅通过 ID 字段约定，模型未声明数据库外键；删除或更新父记录时需由应用保证一致性。

## 可直接执行的建表语句

- SQLite：[schema_sqlite.sql](schema_sqlite.sql)
- MySQL 8+：[schema_mysql.sql](schema_mysql.sql)
- PostgreSQL 14+：[schema_postgresql.sql](schema_postgresql.sql)

上述文件基于 `app/database/models.py` 生成，包含 15 张表（含 `schema_version`）、6 个索引和版本记录 `2`。仅用于空库初始化或人工重建；已有库请先备份，再按下方“人工升级”流程处理。

## 启动与变更流程

### 首次启动

空库（没有任何表）启动时：

1. 根据 `Base.metadata` 创建全部业务表。
2. 创建 `schema_version` 表。
3. 写入当前 `SCHEMA_VERSION`。

### 已有库

非空库启动时只校验版本，不创建表、不修改列、不补索引：

- 缺少 `schema_version`：启动失败。
- `schema_version.version` 不等于代码中的 `SCHEMA_VERSION`：启动失败。

### 人工升级

表结构需要变化时按以下步骤处理：

1. 备份数据库。
2. 修改 `app/database/models.py`，并更新本文档对应表格。
3. 调高 `app/database/engine.py` 中的 `SCHEMA_VERSION`。
4. 编写并执行人工 DDL，必要时迁移数据；先在测试库验证。
5. 更新版本标记，例如升到 `2`：

   ```sql
   UPDATE schema_version SET version = '2';
   ```

6. 部署新代码。

### v1 → v2：MCP Server 敏感配置加密

新增两个密文列，已有明文配置保持可读；之后通过管理界面重新保存一次配置，敏感键值会写入密文列：

```sql
ALTER TABLE mcp_server_config ADD COLUMN env_encrypted TEXT NOT NULL DEFAULT '';
ALTER TABLE mcp_server_config ADD COLUMN headers_encrypted TEXT NOT NULL DEFAULT '';
UPDATE schema_version SET version = '2';
```

SQLite、MySQL 8+、PostgreSQL 14+ 均可用上述语句。

如果旧库是在引入 `schema_version` 之前创建的，先补标记再启动：

```sql
CREATE TABLE schema_version (version VARCHAR(32) PRIMARY KEY);
INSERT INTO schema_version (version) VALUES ('1');
```

如果旧库来自本项目早期使用 `alembic_version` 的版本，且表结构与当前模型一致，先替换标记：

```sql
DROP TABLE alembic_version;
CREATE TABLE schema_version (version VARCHAR(32) PRIMARY KEY);
INSERT INTO schema_version (version) VALUES ('1');
```

## 版本标记表

### `schema_version`

| 字段 | 类型 | 空 | 说明 |
| --- | --- | --- | --- |
| `version` | `VARCHAR(32)` | 否 | 主键，当前值 `2` |

## 账号与模型配置

### `user_account`

| 字段 | 类型 | 空 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| `id` | `VARCHAR(64)` | 否 | — | 主键 |
| `username` | `VARCHAR(128)` | 否 | — | 唯一 |
| `password_hash` | `VARCHAR(256)` | 否 | `""` | 密码哈希 |
| `email` | `VARCHAR(256)` | 否 | `""` | 邮箱 |
| `role` | `VARCHAR(32)` | 否 | `user` | 角色 |
| `status` | `VARCHAR(32)` | 否 | `active` | 状态 |
| `api_token_hash` | `VARCHAR(128)` | 否 | `""` | API Token 的 SHA-256 |
| `created_at` | `DATETIME` | 否 | — | 创建时间 |
| `updated_at` | `DATETIME` | 否 | — | 更新时间 |

### `llm_config`

| 字段 | 类型 | 空 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| `id` | `VARCHAR(64)` | 否 | — | 主键 |
| `name` | `VARCHAR(128)` | 否 | — | 配置名 |
| `provider` | `VARCHAR(64)` | 否 | `openai` | 模型提供方 |
| `model_name` | `VARCHAR(128)` | 否 | — | 模型名 |
| `api_base` | `VARCHAR(512)` | 否 | `""` | API 地址 |
| `api_key_encrypted` | `TEXT` | 否 | `""` | 加密后的 API Key |
| `model_parameters` | `JSON` | 否 | `{}` | 模型参数 |
| `enabled` | `BOOLEAN` | 否 | `true` | 是否启用 |
| `created_at` | `DATETIME` | 否 | — | 创建时间 |
| `updated_at` | `DATETIME` | 否 | — | 更新时间 |

## MCP 接入与治理

### `auth_method`

| 字段 | 类型 | 空 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| `id` | `VARCHAR(64)` | 否 | — | 主键 |
| `name` | `VARCHAR(128)` | 否 | — | 唯一（`uq_auth_method_name`） |
| `auth_type` | `VARCHAR(32)` | 否 | `NONE` | `NONE` / `API_KEY` / `BEARER` / `CUSTOM_HEADER` / `OAUTH2` |
| `description` | `TEXT` | 否 | `""` | 说明 |
| `config_encrypted` | `TEXT` | 否 | `""` | 加密后的凭证配置 |
| `enabled` | `BOOLEAN` | 否 | `true` | 是否启用 |
| `created_at` | `DATETIME` | 否 | — | 创建时间 |
| `updated_at` | `DATETIME` | 否 | — | 更新时间 |

### `mcp_server_config`

| 字段 | 类型 | 空 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| `id` | `VARCHAR(64)` | 否 | — | 主键 |
| `name` | `VARCHAR(128)` | 否 | — | 展示名 |
| `server_alias` | `VARCHAR(64)` | 否 | — | 唯一（`uq_mcp_server_alias`） |
| `domain_description` | `TEXT` | 否 | `""` | 领域描述 |
| `transport_type` | `VARCHAR(32)` | 否 | `streamable_http` | `streamable_http` / `sse` / `stdio` |
| `endpoint_url` | `VARCHAR(1024)` | 否 | `""` | HTTP 端点 |
| `command` | `VARCHAR(512)` | 否 | `""` | STDIO 命令 |
| `args` | `JSON` | 否 | `[]` | STDIO 参数 |
| `env` | `JSON` | 否 | `{}` | STDIO 非敏感环境变量明文 |
| `env_encrypted` | `TEXT` | 否 | `""` | STDIO 敏感环境变量密文（AES-256-GCM） |
| `working_dir` | `VARCHAR(512)` | 否 | `""` | STDIO 工作目录 |
| `timeout_ms` | `INTEGER` | 否 | `15000` | 调用超时（毫秒） |
| `failure_threshold` | `INTEGER` | 否 | `5` | 熔断失败阈值 |
| `permission_mode` | `VARCHAR(32)` | 否 | `confirm_write` | 权限模式 |
| `auth_method_id` | `VARCHAR(64)` | 是 | — | 引用 `auth_method.id`，无数据库外键 |
| `headers` | `JSON` | 否 | `{}` | 非敏感静态请求头明文 |
| `headers_encrypted` | `TEXT` | 否 | `""` | 敏感静态请求头密文（AES-256-GCM） |
| `enabled` | `BOOLEAN` | 否 | `true` | 是否启用 |
| `status` | `VARCHAR(32)` | 否 | `DISCONNECTED` | 连接状态 |
| `last_error` | `TEXT` | 否 | `""` | 最近错误 |
| `created_at` | `DATETIME` | 否 | — | 创建时间 |
| `updated_at` | `DATETIME` | 否 | — | 更新时间 |

### `mcp_tool_registry`

| 字段 | 类型 | 空 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| `id` | `VARCHAR(64)` | 否 | — | 主键 |
| `server_id` | `VARCHAR(64)` | 否 | — | 引用 `mcp_server_config.id` |
| `original_tool_name` | `VARCHAR(256)` | 否 | — | 原始工具名 |
| `namespaced_tool_name` | `VARCHAR(320)` | 否 | — | 唯一（`uq_mcp_tool_namespaced`） |
| `description` | `TEXT` | 否 | `""` | 工具描述 |
| `original_schema` | `JSON` | 否 | `{}` | 原始 Schema |
| `normalized_schema` | `JSON` | 否 | `{}` | 规范化 Schema |
| `schema_hash` | `VARCHAR(64)` | 否 | `""` | Schema 哈希 |
| `risk_level` | `VARCHAR(32)` | 否 | `READ` | 风险等级 |
| `risk_explicit` | `BOOLEAN` | 否 | `false` | 是否显式标注风险 |
| `enabled` | `BOOLEAN` | 否 | `true` | 是否启用 |
| `available` | `BOOLEAN` | 否 | `true` | 当前是否可用 |
| `unavailable_reason` | `TEXT` | 否 | `""` | 不可用原因 |
| `last_discovered_at` | `DATETIME` | 否 | — | 最近发现时间 |
| `created_at` | `DATETIME` | 否 | — | 创建时间 |
| `updated_at` | `DATETIME` | 否 | — | 更新时间 |

索引：`ix_mcp_tool_server (server_id)`。

### `mcp_oauth_token`

| 字段 | 类型 | 空 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| `id` | `VARCHAR(64)` | 否 | — | 主键 |
| `server_id` | `VARCHAR(64)` | 否 | — | 引用 `mcp_server_config.id` |
| `principal_id` | `VARCHAR(64)` | 否 | — | 用户标识 |
| `access_token_encrypted` | `TEXT` | 否 | `""` | 加密 access token |
| `refresh_token_encrypted` | `TEXT` | 否 | `""` | 加密 refresh token |
| `token_type` | `VARCHAR(32)` | 否 | `Bearer` | Token 类型 |
| `expires_at` | `DATETIME` | 否 | — | 过期时间 |
| `scope` | `VARCHAR(512)` | 否 | `""` | 授权范围 |
| `updated_at` | `DATETIME` | 否 | — | 更新时间 |

唯一约束：`uq_oauth_principal (server_id, principal_id)`。

## 会话与上下文

### `chat_conversation`

| 字段 | 类型 | 空 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| `id` | `VARCHAR(64)` | 否 | — | 主键 |
| `user_id` | `VARCHAR(64)` | 否 | — | 用户标识 |
| `title` | `VARCHAR(256)` | 否 | `新会话` | 会话标题 |
| `rolling_summary` | `JSON` | 否 | `{}` | 滚动摘要 |
| `summary_until_msg_id` | `VARCHAR(64)` | 否 | `""` | 摘要覆盖到的消息 |
| `summary_version` | `INTEGER` | 否 | `0` | 摘要版本 |
| `last_active_at` | `DATETIME` | 否 | — | 最近活跃时间 |
| `deleted_at` | `DATETIME` | 是 | — | 软删除时间 |
| `created_at` | `DATETIME` | 否 | — | 创建时间 |
| `updated_at` | `DATETIME` | 否 | — | 更新时间 |

索引：`ix_conversation_user_active (user_id, last_active_at)`。

### `chat_message`

| 字段 | 类型 | 空 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| `id` | `VARCHAR(64)` | 否 | — | 主键 |
| `conversation_id` | `VARCHAR(64)` | 否 | — | 引用 `chat_conversation.id` |
| `trace_id` | `VARCHAR(64)` | 否 | `""` | 链路 ID |
| `role` | `VARCHAR(32)` | 否 | — | `user` / `assistant` / `tool` |
| `message_type` | `VARCHAR(32)` | 否 | `TEXT` | 消息类型 |
| `content` | `JSON` | 否 | — | 消息内容 |
| `tool_call_id` | `VARCHAR(128)` | 否 | `""` | 工具调用 ID |
| `tool_name` | `VARCHAR(256)` | 否 | `""` | 工具名 |
| `snapshot_id` | `VARCHAR(64)` | 否 | `""` | 结果快照 ID |
| `token_count` | `INTEGER` | 否 | `0` | Token 数 |
| `message_status` | `VARCHAR(32)` | 否 | `OK` | 消息状态 |
| `metadata` | `JSON` | 否 | `{}` | 扩展元数据，Python 属性名为 `message_metadata` |
| `created_at` | `DATETIME` | 否 | — | 创建时间 |

索引：`ix_message_conversation_created (conversation_id, created_at)`、`ix_message_trace (trace_id)`。

### `tool_result_snapshot`

| 字段 | 类型 | 空 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| `id` | `VARCHAR(64)` | 否 | — | 主键 |
| `snapshot_id` | `VARCHAR(64)` | 否 | — | 唯一（`uq_snapshot_id`） |
| `conversation_id` | `VARCHAR(64)` | 否 | `""` | 引用 `chat_conversation.id` |
| `trace_id` | `VARCHAR(64)` | 否 | `""` | 链路 ID |
| `server_alias` | `VARCHAR(64)` | 否 | `""` | MCP Server 别名 |
| `tool_name` | `VARCHAR(256)` | 否 | `""` | 工具名 |
| `raw_payload` | `JSON` | 否 | — | 原始结果 |
| `row_count` | `INTEGER` | 否 | `0` | 结果行数 |
| `schema_meta` | `JSON` | 否 | `{}` | 结果结构信息 |
| `expires_at` | `DATETIME` | 否 | — | 过期时间 |
| `created_at` | `DATETIME` | 否 | — | 创建时间 |

索引：`ix_snapshot_conversation_created (conversation_id, created_at)`。

## Agent 运行与审计

### `agent_run`

| 字段 | 类型 | 空 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| `id` | `VARCHAR(64)` | 否 | — | 主键 |
| `run_id` | `VARCHAR(64)` | 否 | — | 唯一（`uq_run_id`） |
| `trace_id` | `VARCHAR(64)` | 否 | — | 链路 ID |
| `conversation_id` | `VARCHAR(64)` | 否 | — | 会话 ID |
| `user_id` | `VARCHAR(64)` | 否 | `""` | 用户标识 |
| `status` | `VARCHAR(32)` | 否 | `PENDING` | 运行状态 |
| `input_message_id` | `VARCHAR(64)` | 否 | `""` | 输入消息 ID |
| `started_at` | `DATETIME` | 否 | — | 开始时间 |
| `finished_at` | `DATETIME` | 是 | — | 结束时间 |
| `total_tokens` | `INTEGER` | 否 | `0` | 总 Token 数 |
| `total_tool_calls` | `INTEGER` | 否 | `0` | 总工具调用数 |
| `error_message` | `TEXT` | 否 | `""` | 错误信息 |

索引：`ix_run_conversation_started (conversation_id, started_at)`。

### `agent_execution_trace`

| 字段 | 类型 | 空 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| `id` | `VARCHAR(64)` | 否 | — | 主键 |
| `run_id` | `VARCHAR(64)` | 否 | — | 关联 `agent_run.run_id` |
| `trace_id` | `VARCHAR(64)` | 否 | `""` | 链路 ID |
| `event_seq` | `INTEGER` | 否 | — | 事件序号 |
| `step_index` | `INTEGER` | 否 | `0` | 步骤序号 |
| `event_type` | `VARCHAR(64)` | 否 | — | 事件类型 |
| `target_mcp` | `VARCHAR(64)` | 否 | `""` | 目标 MCP Server |
| `tool_name` | `VARCHAR(256)` | 否 | `""` | 工具名 |
| `status` | `VARCHAR(32)` | 否 | `""` | 事件状态 |
| `latency_ms` | `INTEGER` | 否 | `0` | 耗时（毫秒） |
| `tokens` | `INTEGER` | 否 | `0` | Token 数 |
| `masked_metadata` | `JSON` | 否 | `{}` | 脱敏元数据 |
| `error_message` | `TEXT` | 否 | `""` | 错误信息 |
| `created_at` | `DATETIME` | 否 | — | 创建时间 |

唯一约束：`uq_trace_event_seq (run_id, event_seq)`。

### `agent_pending_approval`

| 字段 | 类型 | 空 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| `id` | `VARCHAR(64)` | 否 | — | 主键 |
| `approval_id` | `VARCHAR(64)` | 否 | — | 唯一（`uq_approval_id`） |
| `run_id` | `VARCHAR(64)` | 否 | — | 关联 `agent_run.run_id` |
| `conversation_id` | `VARCHAR(64)` | 否 | `""` | 会话 ID |
| `user_id` | `VARCHAR(64)` | 否 | `""` | 用户标识 |
| `tool_name` | `VARCHAR(256)` | 否 | — | 工具名 |
| `arguments_hash` | `VARCHAR(128)` | 否 | — | 参数哈希 |
| `masked_arguments` | `JSON` | 否 | `{}` | 脱敏参数 |
| `status` | `VARCHAR(32)` | 否 | `PENDING` | 审批状态 |
| `expires_at` | `DATETIME` | 否 | — | 过期时间 |
| `approved_by` | `VARCHAR(64)` | 否 | `""` | 审批人 |
| `approved_at` | `DATETIME` | 是 | — | 审批时间 |
| `created_at` | `DATETIME` | 否 | — | 创建时间 |

### `agent_checkpoint`

| 字段 | 类型 | 空 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| `id` | `VARCHAR(64)` | 否 | — | 主键 |
| `run_id` | `VARCHAR(64)` | 否 | — | 关联 `agent_run.run_id` |
| `checkpoint_id` | `VARCHAR(64)` | 否 | — | 唯一（`uq_checkpoint_id`） |
| `checkpoint_data` | `JSON` | 否 | `{}` | Checkpoint 数据 |
| `checkpoint_version` | `INTEGER` | 否 | `1` | Checkpoint 版本 |
| `created_at` | `DATETIME` | 否 | — | 创建时间 |

## 权限

### `user_mcp_permission`

| 字段 | 类型 | 空 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| `id` | `VARCHAR(64)` | 否 | — | 主键 |
| `user_id` | `VARCHAR(64)` | 否 | — | 用户标识 |
| `server_id` | `VARCHAR(64)` | 否 | `""` | MCP Server ID |
| `tool_id` | `VARCHAR(64)` | 否 | `""` | 工具 ID |
| `permission_level` | `VARCHAR(32)` | 否 | `allow` | 权限级别 |
| `created_at` | `DATETIME` | 否 | — | 创建时间 |
| `updated_at` | `DATETIME` | 否 | — | 更新时间 |

唯一约束：`uq_user_tool (user_id, server_id, tool_id)`。
