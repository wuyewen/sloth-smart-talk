import json
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from langchain_core.callbacks import StdOutCallbackHandler
from langchain_core.prompts import FewShotPromptTemplate, PromptTemplate
from langchain_openai import ChatOpenAI
from app.config.smart_talk_config import OPENAI_MODEL_NAME, OPENAI_MODEL_URL, OPENAI_MODEL_KEY

PROMPT_DIR = Path(__file__).resolve().parent.parent / "prompt"


def create_llm():
    model_name = OPENAI_MODEL_NAME
    api_key = OPENAI_MODEL_KEY
    base_url = OPENAI_MODEL_URL
    llm = ChatOpenAI(
        model=model_name,
        verbose=True,
        api_key=api_key,
        base_url=base_url,
        callbacks=[StdOutCallbackHandler()]  # 自动打印所有请求和响应
    )
    return llm


def mysql_prompt_init():
    mysql_system_prompt = 0
    with open(PROMPT_DIR / "mysql_system.md", 'r', encoding='utf-8') as f:
        mysql_system_prompt = f.read()

    with open(PROMPT_DIR / "mysql_examples.json", 'r', encoding='utf-8') as f:
        mysql_examples = json.loads(f.read())

    example_prompt = PromptTemplate(
        input_variables=["input", "output"],
        template="Input: {input}\nOutput: {output}\n",
    )

    prompt = FewShotPromptTemplate(
        examples=mysql_examples,
        example_prompt=example_prompt,
        suffix="Input:{input}\nOutput:",
        prefix=mysql_system_prompt,
        input_variables=["input"],
    )
    return prompt



def create_echarts_prompt():
    echarts_system_prompt = 0
    with open(PROMPT_DIR / "echarts_system.md", 'r', encoding='utf-8') as f:
        echarts_system_prompt = f.read()

    # 加载 saga 趋势图表配置和数据
    options_saga_trend = 0
    with open(PROMPT_DIR / "echarts_saga_trend.json", 'r', encoding='utf-8') as f:
        options_saga_trend = json.loads(f.read())

    result_saga_trend = 0
    with open(PROMPT_DIR / "saga_trend_result.json", 'r', encoding='utf-8') as f:
        result_saga_trend = json.loads(f.read())

    examples = 0
    with open(PROMPT_DIR / "echarts_examples.json", 'r', encoding='utf-8') as f:
        examples = json.loads(f.read())

    # 为所有示例分配相同的模板（saga 趋势图）
    for i, example in enumerate(examples):
        example['options'] = str(options_saga_trend).replace("{", "{{").replace("}", "}}")
        example['result'] = str(result_saga_trend).replace("{", "{{").replace("}", "}}")

    example_prompt = PromptTemplate(
        input_variables=["input", "result", "echarts_options"],
        template="Input: {input}\nSQL Result: {result}\nOutput: {options}\n"
    )

    prompt = FewShotPromptTemplate(
        examples=examples,
        example_prompt=example_prompt,
        prefix=echarts_system_prompt,
        suffix="Input:{input}\nSQL Result:{result}\nEcharts Options:",
        input_variables=["input", "result"]
    )
    return prompt


def create_echarts_chain():
    echarts_llm = create_llm()
    echarts_prompt = create_echarts_prompt()
    echarts_chain = echarts_prompt | echarts_llm
    return echarts_chain


def get_optimizer_chain():
    optimizer_llm = create_llm()
    optimizer_prompt = 0
    with open(PROMPT_DIR / "optimizer.md", 'r', encoding='utf-8') as f:
        optimizer_prompt = f.read()
    optimizer_prompt = PromptTemplate(
        input_variables=["question", "mysql", "sql_result"],
        template=optimizer_prompt + "输入问题：{question}\nmysql查询指令：{mysql}\nmysql查询结果输出：{sql_result}",
    )
    optimizer_chain = optimizer_prompt | optimizer_llm
    return optimizer_chain


if "__main__" == __name__:
    input_string = r"最近有哪些Saga执行失败了?"
    mysql_llm = create_llm()
    prompt = mysql_prompt_init()
    response = mysql_llm.invoke(prompt.format(input=input_string))
    print(response.content)
