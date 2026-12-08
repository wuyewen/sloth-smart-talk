"""验证审批请求的敏感参数脱敏、拒绝操作生效且不可重复使用。"""

from fastapi.testclient import TestClient

from app.approval.manager import approval_manager
from app.api import app
from app.database.engine import session_scope
from tests.base import DatabaseTestCase

HEADERS = {"sec-fetch-site": "same-origin"}


class ApprovalFlowTests(DatabaseTestCase):
    """共享前置条件：DatabaseTestCase 提供隔离数据库，用例先创建含敏感参数的审批请求。"""

    def test_approval_is_bound_and_single_use(self):
        """验证审批列表隐藏敏感参数，拒绝后状态为 REJECTED 且同审批不可再批准；前置条件为已创建含 api_key 的审批请求。"""
        with session_scope() as session:
            approval = approval_manager.request(
                session,
                run_id="run_test",
                conversation_id="conv_test",
                user_id="local-user",
                tool_name="sales_mcp__update_order",
                arguments={"order_id": 1, "api_key": "sk-1234567890"},
            )
            approval_id = approval.approval_id
        with TestClient(app) as client:
            rows = client.get("/api/approvals", headers=HEADERS).json()
            self.assertEqual(len(rows), 1)
            self.assertNotIn("sk-1234567890", str(rows[0]["arguments"]))
            rejected = client.post(
                f"/api/approvals/{approval_id}/reject", headers=HEADERS
            )
            self.assertEqual(rejected.status_code, 200)
            self.assertEqual(rejected.json()["status"], "REJECTED")
            again = client.post(
                f"/api/approvals/{approval_id}/approve", headers=HEADERS
            )
            self.assertEqual(again.status_code, 400)
