# Sloth Smart Talk — 基于 MCP 的智能问数 Agent

![Python](https://img.shields.io/badge/Python-3.10+-blue.svg)
![React](https://img.shields.io/badge/React-18-blue.svg)
![FastAPI](https://img.shields.io/badge/FastAPI-0.110+-teal.svg)
![LangGraph](https://img.shields.io/badge/LangGraph-0.0.50+-orange.svg)
![License](https://img.shields.io/badge/License-MIT-green.svg)

从固定 Text2SQL Pipeline 改造为 **单 Agent + 多 MCP Tools** 的企业智能问数工程。系统不生成 SQL、不读取业务库 Schema、不直接连接业务数据库；所有数据能力由 MCP Server 提供。

本项目面向需要接入多个 MCP Server 的项目团队：管理员配置项目管理、销售、研发等数据 MCP 后，用户可以在一个工作台中用自然语言精准查询项目数据，Agent 只调用已授权的 MCP 工具。查询遇到参数不完整、数据源异常或结果不确定时，用户可以根据错误提示进一步确认、补充条件或重试；涉及写操作时仍需人工审批。

## 能力概览

- LangGraph Agent：任务理解 → 工具决策 → 权限/审批 → MCP 调用 → 结果观察 → 最终回答
- MCP 接入：Streamable HTTP、旧版 SSE、STDIO；NONE / API_KEY / BEARER / CUSTOM_HEADER / OAuth2
- 工具治理：自动发现、Schema 规范化、命名空间路由、风险等级、熔断、缓存与刷新
- 上下文工程：近期原始消息 + 滚动摘要 + 外部结果快照，Token 预算与 Result Guard
- 会话管理：新建/重命名/删除会话、历史消息、继续追问
- 安全治理：AES-256-GCM 凭证加密、SSRF 防护、Tool 级权限、Human-in-the-loop 审批、Prompt Injection 隔离
- 可观测性：Agent Run / Trace / SSE 事件序号持久化，支持断线恢复与取消运行
- 数据库：SQLAlchemy 2.x，支持 SQLite（本地）、MySQL、PostgreSQL

## 架构

```text
React 工作台
  │ REST + SSE
  ▼
FastAPI
  ├─ Chat / Conversation / MCP / Approval / Snapshot / Trace API
  ▼
LangGraph Agent Runtime
  ├─ Context Manager / Rolling Summary / Result Guard / Token Budget
  ├─ Tool Registry / Namespace Router / Run Manager / Approval Manager
  ▼
MCP Client Adapter
  ├─ Transport: Streamable HTTP / SSE / STDIO
  ├─ Auth Manager / Schema Adapter / Circuit Breaker
  ▼
MCP Server A / B / C  →  业务数据源
```

数据访问路径固定为 `用户问题 → Agent → MCP Tool → MCP Server → 业务数据源`。

## 快速开始

环境要求：Python 3.10+、Node.js 18+；MySQL 8+/PostgreSQL 14+（生产）或本地 SQLite。CI 与 Docker 使用 Python 3.12，`requirements.lock.txt` 基于该版本生成。

```bash
# 1. Python 依赖（可复现安装）
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.lock.txt
# 如需使用最新兼容版本，可改为：pip install -r requirements.txt

# 2. 前端依赖
cd web && npm install && cd ..

# 3. 配置（默认使用 data/smart_talk.db）
cp app/config/smart_talk_config.yaml.example app/config/smart_talk_config.yaml
export SMART_TALK_ENV=development
export SMART_TALK_ENCRYPTION_KEY="$(python3 -c 'import os,base64;print(base64.urlsafe_b64encode(os.urandom(32)).decode())')"
export SMART_TALK_API_KEY="sk-your-model-key"
export SMART_TALK_API_BASE="http://localhost:8000/v1"
export SMART_TALK_MODEL_NAME="qwen-plus"
```

开发模式：

```bash
python run.py                 # 后端 http://localhost:7850
cd web && npm run dev         # 前端 http://localhost:5173
```

生产模式（后端托管前端）：

```bash
export SMART_TALK_ENV=production
export SMART_TALK_ADMIN_TOKEN="生成的高强度随机 Token"
# 配置文件中的 security.allow_anonymous 必须为 false，
# security.users.api_token 使用 ${SMART_TALK_ADMIN_TOKEN}
cd web && npm run build && cd ..
python run.py
```

生产环境缺少有效用户 Token、仍允许匿名访问或缺少加密密钥时，服务会在启动阶段失败，不会回退为匿名管理员。生产部署前请先阅读下方「生产环境登录建议」，按实际安全要求改造页面登录。

首次启动空库时自动建表并写入 schema 版本；已有库不会自动改结构，版本不一致时启动失败。详见 [docs/database-schema.md](docs/database-schema.md)。

## 配置说明

`app/config/smart_talk_config.yaml` 只保存基础设施配置与全局默认值，业务数据全部入库：

- `database.driver`：`sqlite` / `mysql` / `postgresql`；连接密码等支持 `${ENV_VAR}` 注入
- `security.encryption_key_env`：AES-256-GCM 主密钥的环境变量名（32 字节，base64/hex）
- `security.users`：用户与 API Token 映射；development 不配置时默认开放本机匿名管理员，production 必须配置有效 Token，否则启动失败
- `SMART_TALK_ENV`：运行环境，默认为 `development`；设为 `production` 后强制关闭匿名访问并校验用户 Token
- `SMART_TALK_CONFIG`：可选环境变量，指向 Docker 挂载的配置文件路径；默认 `app/config/smart_talk_config.yaml`
- `security.allow_private_cidrs`：由挂载的 YAML 决定；示例默认放行回环便于本地开发，生产请清空或按内网白名单收窄
- `agent.*`：迭代轮数、工具调用次数、并发、超时与 Token 上限
- `context.*`：原始窗口轮数、摘要阈值/超时、结果截断阈值、快照 TTL
- `mcp.*`：默认超时、熔断阈值、冷却时间

### 本地与生产的 IP 配置

这里有两个不同的白名单，不要混在一起：

- `server.allowed_ips`：**谁能访问 Smart Talk 的 `/api/*`**。当前是精确 IP 字符串匹配，不写 CIDR；默认只有 `127.0.0.1` 和 `::1`。如果生产环境从其他机器访问页面/API，就把那台机器的 IP 加进来。
- `security.allow_private_cidrs`：**Smart Talk 能调用哪些私网 MCP 地址**（SSRF 目标白名单）。支持 CIDR；`127.0.0.1/32`、`::1/128` 是本地开发默认放行项。

本地开发保持示例默认即可：

```yaml
server:
  allowed_ips: ["127.0.0.1", "::1"]

security:
  allow_private_networks: false
  allow_private_cidrs: ["127.0.0.1/32", "::1/128"]
```

生产示例：Smart Talk 部署在 `192.168.23.4`，MCP Server 在内网 `192.168.11.3`：

```yaml
server:
  host: 0.0.0.0
  port: 7850
  allowed_ips:
    - 127.0.0.1
    - ::1
    - 192.168.23.4   # 需要访问 API 的客户端 IP，精确匹配

security:
  allow_private_networks: false
  allow_private_cidrs:
    - 127.0.0.1/32
    - ::1/128
    - 192.168.11.3/32    # 单个 MCP Server
    # - 192.168.11.0/24  # 整个 MCP 内网段，按需启用
```

在 Docker 中把生产配置挂进去即可；如果挂载到非默认路径，同时设置 `SMART_TALK_CONFIG`。

注意：`192.169.11.3` 不是 RFC1918 私网地址，而是公网地址；如果 MCP 确实是这个地址，SSRF 默认不会拦截，不需要写进 `allow_private_cidrs`。如果你实际想写的是 `192.168.11.3`，才需要按上面的私网白名单配置。

凭证使用唯一随机 Nonce 加密，密文包含 Key ID 与认证标签；支持 `SMART_TALK_ENCRYPTION_KEYS`（JSON: `{"kid": "base64key"}`）做密钥轮换。解密失败时禁止继续使用该凭证。前端只显示掩码。

### 生产环境登录建议

当前页面登录是轻量方案：管理员在 `security.users[].api_token` 配置访问令牌，用户在登录页粘贴一次，后端校验后写入 HttpOnly Cookie；后续请求由浏览器自动携带 Cookie，前端不再保存或发送 Token。该方案适合内网工具与开发调试，但不建议直接作为对外生产系统的账号体系，原因是：Token 长期有效、没有密码哈希、缺少登录失败限流与审计、无法自助改密或轮换、没有 SSO / MFA。

生产部署前建议按实际安全要求改造登录与认证：

1. **接入企业 SSO / OIDC（推荐）**：保留现有 API Token 作为服务间调用凭证，页面登录改走标准身份提供商，由后端校验 IdP 签发的短期 Token 并映射本地用户与角色。
2. **用户名 + 密码**：在用户存储中增加密码哈希字段（bcrypt / argon2），禁止明文存储；登录换取短期 JWT + refresh token，支持过期、撤销与轮换。
3. **最低限度加固**：增加登录失败限流与锁定、审计日志、Token 有效期与轮换机制；不要在前端持久化 Token，保持现有 HttpOnly Cookie + `SameSite` + HTTPS `Secure` 策略。

页面登录凭据与 MCP Server 的认证方式（见下文「认证方式管理」）是两套概念，不要混用：前者控制谁能访问 Smart Talk，后者控制 Smart Talk 能用什么凭证调用 MCP Server。

## 认证方式管理

所有 MCP 认证凭证统一作为“认证方式”独立管理，在「认证方式」页面创建后，MCP Server 通过下拉框引用，不再在每个 Server 表单里重复填写凭证。

- 支持 `NONE` / `API_KEY` / `BEARER` / `CUSTOM_HEADER` / `OAUTH2`
- 凭证以 AES-256-GCM 加密存储，API 和页面只返回掩码（如 `sk---1234`）
- 修改认证类型时必须重新提交完整凭证；修改凭证会自动清理相关 OAuth Token
- 被 MCP Server 引用的认证方式不能删除，需先修改或删除引用它的 Server
- OAuth2 Authorization Code 的 Token 仍按 `server_id` 与用户主体隔离

## MCP Server 接入

在「MCP 管理」页面新增 Server，并选择已配置的认证方式。关键字段：

- `server_alias`：命名空间前缀，仅字母/数字/下划线，创建后不可修改
- `transport_type`：`streamable_http` / `sse` / `stdio`
- `auth_method_id`：引用的认证方式；无认证也需要先创建一个 `NONE` 类型的认证方式
- `permission_mode`：`read_only`（仅 READ）/ `confirm_write`（WRITE 需审批，DANGEROUS 默认拒绝）
- 工具风险等级需管理员在工具列表显式配置，未配置的工具不会被 Agent 调用

连通性测试分三阶段：网络与认证、协议握手（initialize + tools/list）、Schema 与命名冲突检查。真实调用属于调试功能，写操作会进入审批流程。STDIO 命令受白名单限制，默认仅管理员可配置。

## API

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/chat` | 创建 Agent Run |
| GET | `/api/runs/{run_id}/events` | SSE 事件流，支持 `event_seq` / `Last-Event-ID` 断线恢复 |
| POST | `/api/runs/{run_id}/cancel` | 取消运行 |
| GET/POST | `/api/conversations` | 会话列表/新建 |
| GET/PATCH/DELETE | `/api/conversations/{id}` | 会话详情/改名/删除 |
| GET | `/api/conversations/{id}/messages` | 历史消息 |
| GET/POST | `/api/auth-methods` | 认证方式列表/新增 |
| GET/PUT/DELETE | `/api/auth-methods/{id}` | 认证方式详情/修改/删除 |
| POST | `/api/auth-methods/{id}/enable\|disable` | 认证方式启停 |
| GET/POST | `/api/mcp/servers` | MCP Server 列表/新增 |
| GET/PUT/DELETE | `/api/mcp/servers/{id}` | MCP Server 详情/修改/删除 |
| POST | `/api/mcp/servers/{id}/enable\|disable\|test\|refresh-tools` | 启停/诊断/刷新工具 |
| GET/PATCH | `/api/mcp/servers/{id}/tools[/{tool_id}]` | 工具列表与风险策略 |
| POST | `/api/mcp/servers/{id}/tools/{tool_id}/invoke` | 工具调试（写操作需审批） |
| GET/POST | `/api/approvals` | 审批列表/处理 |
| GET | `/api/snapshots/{id}[/rows\|/export]` | 快照查看、分页与 CSV 导出 |
| GET | `/api/runs/{run_id}[/traces\|/events]` | 运行记录与事件 |

所有 `/api/*` 仅允许本机或页面同源请求；生产可通过 `server.allowed_ips` 放行内部调用方。配置了 `security.users` 后，请求需携带 `Authorization: Bearer <token>`。

## 测试

```bash
SMART_TALK_ENV=development python -m pytest -q
SMART_TALK_ENV=development python -m pytest --cov=app --cov-report=term-missing
```

测试覆盖 Schema 规范化、命名空间路由、加密与脱敏、Result Guard、上下文摘要、MCP 协议客户端、Agent/API 链路、启动配置和认证边界。已有数据库升级必须人工执行 DDL，测试会验证启动过程不会自动修改版本一致的数据库结构。

## 版本管理

版本号以 `pyproject.toml` 的 `[project].version` 为唯一来源，后端运行时直接读取该文件。升级版本后执行：

```bash
python scripts/sync_version.py
```

CI 会通过 `python scripts/sync_version.py --check` 校验前端 `web/package.json` 与 `web/package-lock.json` 是否同步。

## Docker

```bash
docker build -t sloth-smart-talk .
docker run -d --name sloth-smart-talk -p 7850:7850 \
  -e SMART_TALK_ENV=production \
  -e SMART_TALK_ADMIN_TOKEN="生成的高强度随机 Token" \
  -e SMART_TALK_ENCRYPTION_KEY="$(python3 -c 'import os,base64;print(base64.urlsafe_b64encode(os.urandom(32)).decode())')" \
  -e SMART_TALK_API_KEY="sk-your-model-key" \
  -v "$(pwd)/app/config/smart_talk_config.yaml:/app/config/smart_talk_config.yaml:ro" \
  -v "$(pwd)/data:/app/data" \
  sloth-smart-talk
```

配置也可以挂到任意路径，再指定环境变量：

```bash
docker run ... -e SMART_TALK_CONFIG=/config/smart_talk_config.yaml \
  -v "$(pwd)/app/config/smart_talk_config.yaml:/config/smart_talk_config.yaml:ro" ...
```

## 项目结构

```text
app/
  api.py                 FastAPI 路由、鉴权、SSE
  agent/                 LangGraph 图、节点、Run 管理
  mcp/                   Client Adapter、Transport、Auth、Registry、Router、诊断
  memory/                Context、Summary、Token Budget、Result Guard、Snapshot
  conversation/          会话与消息服务
  approval/              人工审批
  security/              加密、脱敏、SSRF、权限
  database/              SQLAlchemy 模型与仓储
  config/                YAML 配置（smart_talk_config.yaml）与日志
  observability/         过期数据清理
web/src/                 React 工作台
docs/                    数据库表结构与人工升级说明
tests/                   单元与集成测试
app/config/              配置文件位于 config/ 目录
```

## 免责声明

本项目用于学习与工程实践，不保证生产可用性。接入 MCP Server 前请确认数据源权限、网络策略与凭证安全。
