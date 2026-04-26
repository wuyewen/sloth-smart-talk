import json
from typing import AsyncGenerator

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from pipline import langgraph_workflow_init

# ── 应用初始化 ──────────────────────────────────────────────
app = FastAPI(
    title="SagaMonitor AI API",
    description="Saga 分布式事务智能监控与分析系统 - REST 接口",
    version="1.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ── 请求 / 响应模型 ─────────────────────────────────────────
class QueryRequest(BaseModel):
    question: str
    history: list[str] = []   # 可选：携带历史问题

class HealthResponse(BaseModel):
    status: str
    message: str


# ── 工具函数 ────────────────────────────────────────────────
def build_user_message(question: str, history: list[str]) -> str:
    """将历史问题与当前问题拼接，与 app.py 保持一致"""
    messages = history + [question]
    return "\n".join(messages)


async def stream_workflow(question: str, history: list[str]) -> AsyncGenerator[str, None]:
    """
    驱动 LangGraph 工作流，将每个节点产出以 SSE 格式逐块 yield。

    SSE 数据格式（每行一个 JSON）：
        data: {"type": "node", "role": "generate_sql", "content": "..."}
        data: {"type": "echarts", "role": "echarts", "content": {...}}
        data: {"type": "analyze", "role": "analyze", "content": "..."}
        data: {"type": "done"}
    """
    workflow = langgraph_workflow_init()
    user_message = build_user_message(question, history)

    try:
        for chain in workflow.stream({"input": user_message}):
            for event_name, event_content in chain.items():
                for role, content in event_content.items():

                    # ── ECharts 可视化配置 ──────────────────
                    if role == "echarts":
                        try:
                            echarts_obj = json.loads(content) if content else {}
                        except json.JSONDecodeError:
                            echarts_obj = {}
                        payload = json.dumps(
                            {"type": "echarts", "role": "echarts", "content": echarts_obj},
                            ensure_ascii=False,
                        )
                        yield f"data: {payload}\n\n"

                    # ── 最终分析结论 ────────────────────────
                    elif role == "analyze":
                        payload = json.dumps(
                            {"type": "analyze", "role": "analyze", "content": content},
                            ensure_ascii=False,
                        )
                        yield f"data: {payload}\n\n"

                    # ── 中间节点（SQL / 优化器等） ──────────
                    else:
                        payload = json.dumps(
                            {"type": "node", "role": role, "content": content},
                            ensure_ascii=False,
                        )
                        yield f"data: {payload}\n\n"

        # 流结束标志
        yield f"data: {json.dumps({'type': 'done'})}\n\n"

    except Exception as e:
        error_payload = json.dumps(
            {"type": "error", "message": str(e)},
            ensure_ascii=False,
        )
        yield f"data: {error_payload}\n\n"


# ── 路由 ────────────────────────────────────────────────────
@app.get("/", response_model=HealthResponse)
async def root():
    return HealthResponse(status="ok", message="SagaMonitor AI API 运行中")


@app.get("/health", response_model=HealthResponse)
async def health():
    return HealthResponse(status="ok", message="服务正常")


@app.post("/query/stream")
async def query_stream(request: QueryRequest):
    """
    流式查询接口（SSE）

    - **question**: 用户问题
    - **history**: 历史问题列表（可选）

    返回 `text/event-stream`，客户端逐行解析 `data:` 字段。
    """
    if not request.question.strip():
        raise HTTPException(status_code=400, detail="question 不能为空")

    return StreamingResponse(
        stream_workflow(request.question, request.history),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",   # 关闭 Nginx 缓冲，保证实时推送
        },
    )


@app.post("/query")
async def query_sync(request: QueryRequest):
    """
    同步查询接口（一次性返回全部结果）

    返回结构：
    ```json
    {
      "nodes": [{"role": "...", "content": "..."}],
      "echarts": {...},
      "analyze": "..."
    }
    ```
    """
    if not request.question.strip():
        raise HTTPException(status_code=400, detail="question 不能为空")

    workflow = langgraph_workflow_init()
    user_message = build_user_message(request.question, request.history)

    result = {"nodes": [], "echarts": {}, "analyze": ""}

    try:
        for chain in workflow.stream({"input": user_message}):
            for event_name, event_content in chain.items():
                for role, content in event_content.items():
                    if role == "echarts":
                        try:
                            result["echarts"] = json.loads(content) if content else {}
                        except json.JSONDecodeError:
                            result["echarts"] = {}
                    elif role == "analyze":
                        result["analyze"] += content
                    else:
                        result["nodes"].append({"role": role, "content": content})
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

    return result
