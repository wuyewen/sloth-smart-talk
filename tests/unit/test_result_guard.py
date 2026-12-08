"""验证工具结果的小载荷直出、大载荷快照抽样与快照聚合。"""

from datetime import timedelta

from app.database.engine import session_scope, utcnow
from app.database.repositories import create_snapshot, get_snapshot
from app.memory.result_guard import ToolResultGuard, numeric_summary, read_snapshot
from tests.base import DatabaseTestCase


class ResultGuardTests(DatabaseTestCase):
    """共享前置条件：DatabaseTestCase 提供隔离数据库，工具结果与快照均写入其中。"""

    def test_small_payload_stays_inline(self):
        """验证小载荷工具结果保持内联且不被截断；前置条件为结构化结果仅含单条记录。"""
        with session_scope() as session:
            result = ToolResultGuard(session).process(
                {"content": [], "structured_content": {"revenue": 123}, "is_error": False},
                conversation_id="conv_1",
                trace_id="trace_1",
                server_alias="sales_mcp",
                tool_name="query_revenue",
            )
        self.assertFalse(result["truncated"])
        self.assertEqual(result["payload"]["revenue"], 123)

    def test_large_payload_is_snapshotted_and_sampled(self):
        """验证大载荷被截断为含记录数、抽样行、数值摘要与快照 ID 的摘要，并可分页读取快照；前置条件为构造 500 行含数值与非数值字段的结果。"""
        rows = [{"order_id": i, "amount": i * 2, "note": "x" * 100} for i in range(500)]
        with session_scope() as session:
            result = ToolResultGuard(session).process(
                {"content": [], "structured_content": rows, "is_error": False},
                conversation_id="conv_1",
                trace_id="trace_1",
                server_alias="sales_mcp",
                tool_name="query_orders",
            )
        self.assertTrue(result["truncated"])
        summary = result["summary"]
        self.assertEqual(summary["total_records"], 500)
        self.assertEqual(len(summary["sample_rows"]), 5)
        self.assertEqual(summary["numeric_summary"]["amount"]["max"], 998.0)
        self.assertNotIn("order_id", summary["numeric_summary"])
        with session_scope() as session:
            paged = read_snapshot(session, summary["snapshot_id"], offset=10, limit=5)
        self.assertEqual(paged["rows"][0]["order_id"], 10)

    def test_snapshot_aggregation(self):
        """验证快照支持按字段聚合；前置条件为已创建含两条 amount 数值的快照。"""
        with session_scope() as session:
            snapshot = create_snapshot(
                session,
                [{"amount": 10}, {"amount": 20}],
                conversation_id="conv_1",
                trace_id="trace_1",
                server_alias="sales_mcp",
                tool_name="query_revenue",
                schema_meta={},
                expires_at=utcnow() + timedelta(hours=1),
            )
            result = read_snapshot(
                session, snapshot.snapshot_id, aggregate={"field": "amount", "operation": "sum"}
            )
            self.assertEqual(result["aggregate"]["amount"]["sum"], 30)

    def test_numeric_summary_excludes_identifiers(self):
        """验证数值摘要排除 id、phone 等标识字段；前置条件为输入同时包含标识字段和金额字段。"""
        summary = numeric_summary([{"id": 1, "phone": 13800000000, "amount": 7}])
        self.assertEqual(set(summary), {"amount"})
