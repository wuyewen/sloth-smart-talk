-- Sloth Smart Talk 建表语句：PostgreSQL 14+
-- 生成来源：app/database/models.py + app/database/engine.py::SCHEMA_VERSION
-- schema 版本：1
-- 适用：空库初始化或人工重建；已有库请先备份，不要直接执行。
-- 注意：应用默认值（空串、0、{}、[]、true 等）由代码写入，DDL 不包含 DEFAULT。
-- 注意：表间关系仅靠 ID 字段约定，没有 FOREIGN KEY。
-- 注意：DATETIME 对应 TIMESTAMP WITHOUT TIME ZONE，写入的是 naive UTC。

-- 版本标记
CREATE TABLE schema_version (
	version VARCHAR(32) NOT NULL,
	PRIMARY KEY (version)
);
INSERT INTO schema_version (version) VALUES ('1');

-- Agent Checkpoint
CREATE TABLE agent_checkpoint (
	id VARCHAR(64) NOT NULL,
	run_id VARCHAR(64) NOT NULL,
	checkpoint_id VARCHAR(64) NOT NULL,
	checkpoint_data JSON NOT NULL,
	checkpoint_version INTEGER NOT NULL,
	created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_checkpoint_id UNIQUE (checkpoint_id)
);

-- Agent 执行轨迹
CREATE TABLE agent_execution_trace (
	id VARCHAR(64) NOT NULL,
	run_id VARCHAR(64) NOT NULL,
	trace_id VARCHAR(64) NOT NULL,
	event_seq INTEGER NOT NULL,
	step_index INTEGER NOT NULL,
	event_type VARCHAR(64) NOT NULL,
	target_mcp VARCHAR(64) NOT NULL,
	tool_name VARCHAR(256) NOT NULL,
	status VARCHAR(32) NOT NULL,
	latency_ms INTEGER NOT NULL,
	tokens INTEGER NOT NULL,
	masked_metadata JSON NOT NULL,
	error_message TEXT NOT NULL,
	created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_trace_event_seq UNIQUE (run_id, event_seq)
);

-- 人工审批
CREATE TABLE agent_pending_approval (
	id VARCHAR(64) NOT NULL,
	approval_id VARCHAR(64) NOT NULL,
	run_id VARCHAR(64) NOT NULL,
	conversation_id VARCHAR(64) NOT NULL,
	user_id VARCHAR(64) NOT NULL,
	tool_name VARCHAR(256) NOT NULL,
	arguments_hash VARCHAR(128) NOT NULL,
	masked_arguments JSON NOT NULL,
	status VARCHAR(32) NOT NULL,
	expires_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
	approved_by VARCHAR(64) NOT NULL,
	approved_at TIMESTAMP WITHOUT TIME ZONE,
	created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_approval_id UNIQUE (approval_id)
);

-- Agent 运行记录
CREATE TABLE agent_run (
	id VARCHAR(64) NOT NULL,
	run_id VARCHAR(64) NOT NULL,
	trace_id VARCHAR(64) NOT NULL,
	conversation_id VARCHAR(64) NOT NULL,
	user_id VARCHAR(64) NOT NULL,
	status VARCHAR(32) NOT NULL,
	input_message_id VARCHAR(64) NOT NULL,
	started_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
	finished_at TIMESTAMP WITHOUT TIME ZONE,
	total_tokens INTEGER NOT NULL,
	total_tool_calls INTEGER NOT NULL,
	error_message TEXT NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_run_id UNIQUE (run_id)
);
CREATE INDEX ix_run_conversation_started ON agent_run (conversation_id, started_at);

-- 统一认证方式
CREATE TABLE auth_method (
	id VARCHAR(64) NOT NULL,
	name VARCHAR(128) NOT NULL,
	auth_type VARCHAR(32) NOT NULL,
	description TEXT NOT NULL,
	config_encrypted TEXT NOT NULL,
	enabled BOOLEAN NOT NULL,
	created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
	updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_auth_method_name UNIQUE (name)
);

-- 会话
CREATE TABLE chat_conversation (
	id VARCHAR(64) NOT NULL,
	user_id VARCHAR(64) NOT NULL,
	title VARCHAR(256) NOT NULL,
	rolling_summary JSON NOT NULL,
	summary_until_msg_id VARCHAR(64) NOT NULL,
	summary_version INTEGER NOT NULL,
	last_active_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
	deleted_at TIMESTAMP WITHOUT TIME ZONE,
	created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
	updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
	PRIMARY KEY (id)
);
CREATE INDEX ix_conversation_user_active ON chat_conversation (user_id, last_active_at);

-- 会话消息
CREATE TABLE chat_message (
	id VARCHAR(64) NOT NULL,
	conversation_id VARCHAR(64) NOT NULL,
	trace_id VARCHAR(64) NOT NULL,
	role VARCHAR(32) NOT NULL,
	message_type VARCHAR(32) NOT NULL,
	content JSON NOT NULL,
	tool_call_id VARCHAR(128) NOT NULL,
	tool_name VARCHAR(256) NOT NULL,
	snapshot_id VARCHAR(64) NOT NULL,
	token_count INTEGER NOT NULL,
	message_status VARCHAR(32) NOT NULL,
	metadata JSON NOT NULL,
	created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
	PRIMARY KEY (id)
);
CREATE INDEX ix_message_conversation_created ON chat_message (conversation_id, created_at);
CREATE INDEX ix_message_trace ON chat_message (trace_id);

-- LLM 配置
CREATE TABLE llm_config (
	id VARCHAR(64) NOT NULL,
	name VARCHAR(128) NOT NULL,
	provider VARCHAR(64) NOT NULL,
	model_name VARCHAR(128) NOT NULL,
	api_base VARCHAR(512) NOT NULL,
	api_key_encrypted TEXT NOT NULL,
	model_parameters JSON NOT NULL,
	enabled BOOLEAN NOT NULL,
	created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
	updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
	PRIMARY KEY (id)
);

-- MCP OAuth Token
CREATE TABLE mcp_oauth_token (
	id VARCHAR(64) NOT NULL,
	server_id VARCHAR(64) NOT NULL,
	principal_id VARCHAR(64) NOT NULL,
	access_token_encrypted TEXT NOT NULL,
	refresh_token_encrypted TEXT NOT NULL,
	token_type VARCHAR(32) NOT NULL,
	expires_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
	scope VARCHAR(512) NOT NULL,
	updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_oauth_principal UNIQUE (server_id, principal_id)
);

-- MCP Server 配置
CREATE TABLE mcp_server_config (
	id VARCHAR(64) NOT NULL,
	name VARCHAR(128) NOT NULL,
	server_alias VARCHAR(64) NOT NULL,
	domain_description TEXT NOT NULL,
	transport_type VARCHAR(32) NOT NULL,
	endpoint_url VARCHAR(1024) NOT NULL,
	command VARCHAR(512) NOT NULL,
	args JSON NOT NULL,
	env JSON NOT NULL,
	env_encrypted TEXT NOT NULL,
	working_dir VARCHAR(512) NOT NULL,
	timeout_ms INTEGER NOT NULL,
	failure_threshold INTEGER NOT NULL,
	permission_mode VARCHAR(32) NOT NULL,
	auth_method_id VARCHAR(64),
	headers JSON NOT NULL,
	headers_encrypted TEXT NOT NULL,
	enabled BOOLEAN NOT NULL,
	status VARCHAR(32) NOT NULL,
	last_error TEXT NOT NULL,
	created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
	updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_mcp_server_alias UNIQUE (server_alias)
);

-- MCP 工具注册表
CREATE TABLE mcp_tool_registry (
	id VARCHAR(64) NOT NULL,
	server_id VARCHAR(64) NOT NULL,
	original_tool_name VARCHAR(256) NOT NULL,
	namespaced_tool_name VARCHAR(320) NOT NULL,
	description TEXT NOT NULL,
	original_schema JSON NOT NULL,
	normalized_schema JSON NOT NULL,
	schema_hash VARCHAR(64) NOT NULL,
	risk_level VARCHAR(32) NOT NULL,
	risk_explicit BOOLEAN NOT NULL,
	enabled BOOLEAN NOT NULL,
	available BOOLEAN NOT NULL,
	unavailable_reason TEXT NOT NULL,
	last_discovered_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
	created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
	updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_mcp_tool_namespaced UNIQUE (namespaced_tool_name)
);
CREATE INDEX ix_mcp_tool_server ON mcp_tool_registry (server_id);

-- 工具结果快照
CREATE TABLE tool_result_snapshot (
	id VARCHAR(64) NOT NULL,
	snapshot_id VARCHAR(64) NOT NULL,
	conversation_id VARCHAR(64) NOT NULL,
	trace_id VARCHAR(64) NOT NULL,
	server_alias VARCHAR(64) NOT NULL,
	tool_name VARCHAR(256) NOT NULL,
	raw_payload JSON NOT NULL,
	row_count INTEGER NOT NULL,
	schema_meta JSON NOT NULL,
	expires_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
	created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_snapshot_id UNIQUE (snapshot_id)
);
CREATE INDEX ix_snapshot_conversation_created ON tool_result_snapshot (conversation_id, created_at);

-- 用户账号
CREATE TABLE user_account (
	id VARCHAR(64) NOT NULL,
	username VARCHAR(128) NOT NULL,
	password_hash VARCHAR(256) NOT NULL,
	email VARCHAR(256) NOT NULL,
	role VARCHAR(32) NOT NULL,
	status VARCHAR(32) NOT NULL,
	api_token_hash VARCHAR(128) NOT NULL,
	created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
	updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (username)
);

-- 用户工具权限
CREATE TABLE user_mcp_permission (
	id VARCHAR(64) NOT NULL,
	user_id VARCHAR(64) NOT NULL,
	server_id VARCHAR(64) NOT NULL,
	tool_id VARCHAR(64) NOT NULL,
	permission_level VARCHAR(32) NOT NULL,
	created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
	updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_user_tool UNIQUE (user_id, server_id, tool_id)
);
