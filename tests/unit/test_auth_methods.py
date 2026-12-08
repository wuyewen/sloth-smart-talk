"""验证认证方式的加密存储、脱敏展示、更新、删除保护与 API 生命周期。"""

from fastapi.testclient import TestClient

from app.api import app
from app.database.engine import session_scope
from app.database.models import MCPServerConfig
from app.mcp.auth.method_service import (
    create_method,
    delete_method,
    load_config,
    public_method,
    update_method,
)
from app.mcp.errors import McpError
from tests.base import DatabaseTestCase

HEADERS = {"sec-fetch-site": "same-origin"}


class AuthMethodTests(DatabaseTestCase):
    """共享前置条件：DatabaseTestCase 提供隔离数据库，认证方式在用例内经服务层或 API 创建。"""

    def test_config_is_encrypted_masked_and_rotatable(self):
        """验证 API_KEY 配置加密存储、公开视图脱敏、可加载明文，并能在更新为 BEARER 后读取新 token；前置条件为服务层创建认证方式。"""
        with session_scope() as session:
            method = create_method(
                session,
                {
                    "name": "销售 API Key",
                    "auth_type": "API_KEY",
                    "config": {"header_name": "X-API-Key", "key": "sk-abcdefghijkl"},
                },
            )
            method_id = method.id
            self.assertNotIn("sk-abcdefghijkl", method.config_encrypted)
            self.assertNotIn("sk-abcdefghijkl", str(public_method(method)))
            auth_type, config, _headers = load_config(session, method_id)
            self.assertEqual(auth_type, "API_KEY")
            self.assertEqual(config["key"], "sk-abcdefghijkl")

            update_method(
                session,
                method,
                {"auth_type": "BEARER", "config": {"token": "sk-new-token-value"}},
            )
            auth_type, config, _headers = load_config(session, method_id)
            self.assertEqual(auth_type, "BEARER")
            self.assertEqual(config["token"], "sk-new-token-value")

    def test_unconfigured_method_fails_closed(self):
        """验证密文被篡改时加载失败而非降级使用；前置条件为已创建认证方式并手动改写 config_encrypted。"""
        with session_scope() as session:
            method = create_method(session, {"name": "空认证", "auth_type": "BEARER", "config": {"token": "abc"}})
            method.config_encrypted = "tampered"
            session.flush()
            with self.assertRaises(McpError):
                load_config(session, method.id)

    def test_delete_blocked_when_in_use(self):
        """验证被 MCP 服务引用的认证方式禁止删除，解除引用后可删除；前置条件为已创建认证方式和关联服务配置。"""
        with session_scope() as session:
            method = create_method(session, {"name": "无认证", "auth_type": "NONE", "config": {}})
            server = MCPServerConfig(
                id="mcp_1", name="S", server_alias="sales_mcp", domain_description="",
                transport_type="streamable_http", endpoint_url="http://127.0.0.1:9/mcp",
                command="", args=[], env={}, working_dir="", timeout_ms=1000,
                failure_threshold=5, permission_mode="read_only", auth_method_id=method.id,
                headers={}, enabled=True, status="CONNECTED", last_error="",
                created_at=method.created_at, updated_at=method.created_at,
            )
            session.add(server)
            session.flush()
            with self.assertRaises(ValueError):
                delete_method(session, method)
            session.delete(server)
            session.flush()
            delete_method(session, method)

    def test_api_crud_masks_secrets(self):
        """验证 API 创建/列表均脱敏、禁用生效，且新建服务必须选择启用的认证方式；前置条件为通过 TestClient 创建 BEARER 认证方式。"""
        with TestClient(app) as client:
            created = client.post(
                "/api/auth-methods",
                headers=HEADERS,
                json={
                    "name": "BEARER 凭证",
                    "auth_type": "BEARER",
                    "config": {"token": "sk-1234567890"},
                },
            )
            self.assertEqual(created.status_code, 201, created.text)
            method_id = created.json()["id"]
            self.assertNotIn("sk-1234567890", created.text)
            rows = client.get("/api/auth-methods", headers=HEADERS).json()
            self.assertEqual(len(rows), 1)
            self.assertNotIn("sk-1234567890", str(rows))
            disabled = client.post(
                f"/api/auth-methods/{method_id}/disable", headers=HEADERS
            )
            self.assertFalse(disabled.json()["enabled"])
            rejected = client.post(
                "/api/mcp/servers",
                headers=HEADERS,
                json={
                    "name": "缺认证方式",
                    "server_alias": "missing_auth",
                    "transport_type": "streamable_http",
                    "endpoint_url": "http://127.0.0.1:9/mcp",
                },
            )
            self.assertEqual(rejected.status_code, 400)
            self.assertIn("认证方式", rejected.json()["detail"])
            with session_scope() as session:
                with self.assertRaises(McpError):
                    load_config(session, method_id)
