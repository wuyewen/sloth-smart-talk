import json
import logging
import streamlit as st

from streamlit_echarts import st_echarts
from pipline import langgraph_workflow_init
from modules.texthelper import copy_str_by_button

# 获取模块级 logger
logger = logging.getLogger(__name__)


# 只隐藏Deploy按钮
hide_deploy_style = """
<style>
a[href="https://streamlit.io/deploy?source=toolbar"] {display: none !important;}
[data-testid="stToolbar"] button[kind="secondary"]:last-child {display: none !important;}
</style>
"""
st.markdown(hide_deploy_style, unsafe_allow_html=True)

title_str = "Saga分布式事务智能监控与分析系统"
slogan = "——自然语言驱动数据洞察，可视化呈现执行状态！"
group_name = "SagaMonitor AI"
opening_remarks = "你好！我是你的 Saga 监控助手，可以帮你查询和分析 Saga 编排的执行情况。直接输入或者点击按钮复制示例问题。"
example1 = "最近有哪些Saga执行失败了？"
example2 = "过去一周Saga执行趋势如何？"

hide_menu_style = """
        <style>
        #MainMenu {visibility: hidden;}
        </style>
        """
st.markdown(hide_menu_style, unsafe_allow_html=True)
st.markdown(f"""
<h3 style='text-align: center;'>{title_str}</h3>
<h5 style='text-align: right;'>{slogan}</h5>
<h5 style='text-align: right; color: gray;'>🌐 {group_name}</h5>
""", unsafe_allow_html=True)

# 初始化对话历史
if "messages" not in st.session_state:
    st.session_state.messages = [
        {"role": "assistant",
         "content": f"{opening_remarks}"}
    ]

for msg in st.session_state.messages:
    with st.chat_message(msg["role"]):
        st.markdown(msg["content"])

copy_str_by_button(example1)
copy_str_by_button(example2)

# 输入新消息
user_input = st.chat_input("请输入你的问题")

if user_input:

    # 把用户消息加到历史
    st.session_state.messages.append({"role": "user", "content": user_input})
    # 显示用户消息
    with st.chat_message("user"):
        st.markdown(user_input)

    app = langgraph_workflow_init()

    # 创建中间结果容器（建议放在顶部或中部）
    if "intermediate_thoughts" not in st.session_state:
        st.session_state.intermediate_thoughts = []

    # 用于保存最终回复（例如最后一个节点内容）
    final_reply = ""
    options = 0
    user_message = ""
    for message in st.session_state.messages:
        if message["role"] == "user":
            user_message += message['content'] + "\n"

    for chain in app.stream({"input": user_message}):
        for event_name, event_content in chain.items():
            for role, content in event_content.items():
                if role != "echarts" and role != "analyze":
                    st.session_state.intermediate_thoughts.append((role, content))
                    with st.expander(f"{role} Agent Results:", expanded=False):
                        st.markdown(content)

                if role == "echarts":
                    options = content
                    if options:
                        logger.info(f"ECHARTS：{options}")
                        options = json.loads(options)
                        st_echarts(options=options, height="500px")

                if role == "analyze":
                    final_reply += content
                    if final_reply:
                        st.session_state.messages.append({
                            "role": "assistant",
                            "content": final_reply
                        })
                        st.markdown(final_reply)


