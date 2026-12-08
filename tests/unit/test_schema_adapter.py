"""验证工具 schema 归一化、不支持字段剔除、非对象根节点拒绝与哈希稳定性。"""

import unittest

from app.mcp.schema_adapter import normalize_tool_schema, schema_hash


class SchemaAdapterTests(unittest.TestCase):
    """无共享数据库前置条件；直接以字典形式的工具 schema 调用归一化函数。"""

    def test_fills_missing_object_type_and_required(self):
        """验证缺失根类型会自动补为 object、字段补 string，并剔除不存在的 required 项；前置条件为输入 schema 缺少 type 且含幽灵 required。"""
        result = normalize_tool_schema(
            {"properties": {"name": {"description": "客户名"}}, "required": ["name", "ghost"]}
        )
        self.assertTrue(result.available)
        self.assertEqual(result.schema["type"], "object")
        self.assertEqual(result.schema["properties"]["name"]["type"], "string")
        self.assertEqual(result.schema["required"], ["name"])
        self.assertTrue(any("required" in warning for warning in result.warnings))

    def test_drops_unsupported_fields(self):
        """验证不支持的类型和 $ref 字段被丢弃且 required 同步收敛；前置条件为输入包含 integer、binary 与 $ref 属性。"""
        result = normalize_tool_schema(
            {
                "type": "object",
                "properties": {
                    "good": {"type": "integer"},
                    "bad": {"type": "binary"},
                    "ref": {"$ref": "#/$defs/x"},
                },
                "required": ["good", "bad"],
            }
        )
        self.assertEqual(list(result.schema["properties"]), ["good"])
        self.assertEqual(result.schema["required"], ["good"])
        self.assertEqual(len(result.dropped_fields), 2)

    def test_rejects_non_object_root(self):
        """验证非 object 根节点被标记为不可用且 schema 清空；前置条件为输入根节点 type 为 string。"""
        result = normalize_tool_schema({"type": "string"})
        self.assertFalse(result.available)
        self.assertEqual(result.schema, {})

    def test_hash_is_stable(self):
        """验证 schema 哈希对键顺序不敏感；前置条件为同一 schema 以两种键顺序传入。"""
        first = schema_hash({"type": "object", "properties": {"a": {"type": "string"}}})
        second = schema_hash({"properties": {"a": {"type": "string"}}, "type": "object"})
        self.assertEqual(first, second)


if __name__ == "__main__":
    unittest.main()
