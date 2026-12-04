import sys
from typing import TypedDict
import logging
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from langgraph.graph import StateGraph, END
from app.modules.langchainhelper import create_echarts_chain, get_optimizer_chain
from app.modules.mysqlhelper import create_mysql_chain, MySqlDB
from app.modules.texthelper import extract_object_from_response
from app.config.smart_talk_config import FAIL_RETRY_COUNT
from app.config.logging_config import init_logging_and_scheduler

# 初始化日志配置
scheduler = init_logging_and_scheduler()

# 获取 logger 实例
logger = logging.getLogger(__name__)

# 设置 LangChain 日志级别
logging.getLogger("langchain").setLevel(logging.INFO)

def langgraph_workflow_init():

    class AgentState(TypedDict):
        input: str
        sql: str
        sql_result: list
        feedback: dict
        echarts: str
        analyze: str
        retry_count: int

    # 1、生成SQL
    sql_chain = create_mysql_chain()
    def generate_sql_node(state):
        logger.info(f"正在生成SQL: {state['input']}")
        result = {"sql": sql_chain.invoke(state["input"]).content}
        logger.debug(f"生成的SQL: {result['sql']}")
        return result

    # 2、执行SQL
    def execute_sql_node(state):
        logger.info(f"正在执行SQL: {state['sql']}")
        result = {"sql_result": MySqlDB().langchain_query(state["sql"])}
        logger.info(f"SQL执行完成，返回 {len(result['sql_result'])} 条记录")
        return result

    # 3、SQL优化器
    optimizer_chain = get_optimizer_chain()
    def optimizer_chain_node(state):
        logger.info("正在执行SQL优化器")
        content = optimizer_chain.invoke({
            "question": state["input"],
            "mysql": state["sql"],
            "sql_result": state["sql_result"]
        }).content
        result = {"feedback": content}
        logger.info("SQL优化完成")
        return result

    # 4、重试计数器节点
    def increment_retry_node(state):
        logger.info(f"增加重试计数: {state.get('retry_count', 0)} -> {state.get('retry_count', 0) + 1}")
        return {"retry_count": state.get("retry_count", 0) + 1}

    # 5、生成可视化
    echarts_chain = create_echarts_chain()
    def generate_echarts_node(state):
        logger.info("正在生成ECharts可视化")
        result = {
            "echarts": echarts_chain.invoke({
                "input": state["input"],
                "result": state["sql_result"]
            }).content
        }
        logger.info("ECharts可视化生成完成")
        return result

    # 6、条件路由 —— 只负责判断走哪条边，不修改 state
    def route_optimizer(state):
        logger.info("进入条件路由决策")
        retry_flag = extract_object_from_response(state["feedback"]).get("retry", False)
        retry_count = state.get("retry_count", 0)
        logger.info(f"重试标志: {retry_flag}, 当前重试次数: {retry_count}, 最大重试次数: {FAIL_RETRY_COUNT}")
        if retry_flag and retry_count < FAIL_RETRY_COUNT:
            logger.info("需要重试，路由至增量重试节点")
            return "increment_retry"   # 先经过计数节点再重试
        else:
            logger.info("无需重试，路由至生成图表节点")
            return "generate_echarts"

    # 7、工作流图构建
    graph_builder = StateGraph(AgentState)
    graph_builder.add_node("generate_sql", generate_sql_node)
    graph_builder.add_node("run_sql", execute_sql_node)
    graph_builder.add_node("optimizer", optimizer_chain_node)
    graph_builder.add_node("increment_retry", increment_retry_node)  # 新增
    graph_builder.add_node("generate_echarts", generate_echarts_node)

    graph_builder.set_entry_point("generate_sql")

    graph_builder.add_edge("generate_sql", "run_sql")
    graph_builder.add_edge("run_sql", "optimizer")
    graph_builder.add_conditional_edges("optimizer", route_optimizer)
    graph_builder.add_edge("increment_retry", "generate_sql")  # 计数后回到生成SQL
    graph_builder.add_edge("generate_echarts", END)

    app = graph_builder.compile()
    logger.info("工作流编译完成")
    return app


if __name__ == '__main__':
    logger.info("开始执行测试")
    input_string = "过去一周Saga执行趋势如何？"
    app = langgraph_workflow_init()
    for step in app.stream({"input": input_string}):  # 每一步事件
        for event_name, event_content in step.items():
            for role, content in event_content.items():
                logger.info(f"步骤 {event_name}: {role} = {content}")
                print(role, content)
