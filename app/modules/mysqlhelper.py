import logging
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import mysql.connector

from app.modules.langchainhelper import (create_llm, mysql_prompt_init)
from app.modules.texthelper import custom_json_serializer, extract_object_from_response
from app.config.smart_talk_config import DATABASE_HOST, DATABASE_PORT, DATABASE_USER, DATABASE_PASSWORD, DATABASE_DATABASE
# 获取 logger 实例
logger = logging.getLogger(__name__)

MySqlConfig = {
    'host': DATABASE_HOST,
    'port': DATABASE_PORT,
    'username': DATABASE_USER,
    'password': DATABASE_PASSWORD,
    'database': DATABASE_DATABASE,
}

class MySqlDB:
    def __init__(self):
        self.connect()

    def __exit__(self):
        self.close()

    def query(self, sql):
        # 执行查询
        cursor = self.conn.cursor()
        cursor.execute(sql)
        result = cursor.fetchall()
        cursor.close()
        return result

    def langchain_query(self, query):
        try:
            sql = extract_object_from_response(query, "mysql")
            logger.info(f"执行sql 语句： {sql}")
            result = self.query(sql)
            if len(result) > 0:
                return custom_json_serializer(result)
            else:
                return ["Error:MYSQL数据库不存在相关信息！"]
        except Exception as e:
            return [f"Error: {str(e)}"]

    def description(self, sql):
        cursor = self.conn.cursor()
        cursor.execute(sql)
        descriptions = [desc[0] for desc in cursor.description]
        # cursor.close()  # 不用关闭
        return descriptions

    def get_all(self, collection_name="saga_step_record"):
        query = f"SELECT * FROM {collection_name}"
        result = self.query(query)
        return result

    def get_description(self, collection_name="saga_step_record"):
        query = f"SELECT * FROM {collection_name}"
        return self.description(query)

    def connect(self):
        # 连接到数据库
        self.conn = mysql.connector.connect(
            host=MySqlConfig['host'],  # 数据库服务器地址，通常为 "localhost" 或者数据库服务器的 IP 地址
            port=MySqlConfig['port'],
            user=MySqlConfig['username'],  # 数据库用户名
            password=MySqlConfig['password'],  # 数据库密码
            database=MySqlConfig['database']  # 需要连接的数据库名称
        )
        self.cursor = self.conn.cursor()
        # 创建游标对象

    def close(self):
        self.conn.close()


def create_mysql_chain():
    """
    生成sql
        将用户的自然语言输入转换为SQL语句
    :return:
    """
    mysql_llm = create_llm()
    prompt = mysql_prompt_init()
    sql_chain = prompt | mysql_llm
    return sql_chain


if __name__ == "__main__":
    db = MySqlDB()
    print(db.get_all())
