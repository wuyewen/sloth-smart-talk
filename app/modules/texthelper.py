import json
import re
from datetime import datetime, date
from decimal import Decimal


def type_serializer(value):
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    elif isinstance(value, Decimal):
        return float(value)
    elif hasattr(value, '__dict__'):
        return value.__dict__
    else:
        return str(value)  # fallback


def custom_json_serializer(obj):
    if isinstance(obj, list):
        for id, sub_obj in enumerate(obj):
            obj[id] = custom_json_serializer(sub_obj)
        return obj
    if isinstance(obj, dict):
        for key, value in obj.items():
            obj[key] = type_serializer(value)
    if isinstance(obj, tuple):
        new_obj = []
        for item in obj:
            new_obj.append(type_serializer(item))
        obj = new_obj
    return obj



def extract_object_from_response(response, type_string="json"):
    if not isinstance(response, str):
        raise TypeError("response 必须为字符串类型")

    text = response.strip()

    # 1. 尝试匹配 Markdown 代码块（兼容带/不带语言标签、带/不带换行的情况）
    match = re.search(r'```\s*(?:\w+\s*)?([\s\S]*?)\s*```', text)
    extracted = match.group(1).strip() if match else text

    # 2. 根据类型解析
    if type_string.lower() == "json":
        try:
            return json.loads(extracted)
        except json.JSONDecodeError as e:
            raise ValueError(f"JSON 解析失败: {e}\n提取内容: {extracted[:100]}...")
    else:
        # sql, cypher, mysql 等直接返回清理后的纯字符串
        return extracted


