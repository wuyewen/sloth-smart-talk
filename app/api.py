"""SagaMonitor AI 后端接口：SSE 流式查询 + 前端静态资源托管。"""

import asyncio
import json
import logging
from pathlib import Path
from typing import AsyncGenerator, Iterator
from urllib.parse import urlparse

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.concurrency import iterate_in_threadpool

from app.config import smart_talk_config as settings
from app.pipline import langgraph_workflow_init

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = PROJECT_ROOT / "web" / "dist"

# 不暴露接口文档与 OpenAPI 描述
app = FastAPI(
    title="SagaMonitor AI API",
    description="Saga 分布式事务智能监控与分析系统 - 内部查询接口",
    version="3.0.0",
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)

# 允许直接调用接口的本机 IP；其他来源必须是页面自身的同源请求
ALLOWED_CLIENT_IPS = set(
    getattr(settings, "API_ALLOWED_IPS", ["127.0.0.1", "::1"])
)


def _is_local(client_ip: str) -> bool:
    return client_ip in ALLOWED_CLIENT_IPS or client_ip.startswith("127.")


def _is_same_origin(request: Request) -> bool:
    """浏览器同源请求会带 Sec-Fetch-Site 或 Origin / Referer。"""
    if request.headers.get("sec-fetch-site") == "same-origin":
        return True
    host = request.url.netloc
    for header in ("origin", "referer"):
        value = request.headers.get(header)
        if value and urlparse(value).netloc == host:
            return True
    return False


@app.middleware("http")
async def guard_api(request: Request, call_next):
    """禁止外部直接调用 /api/*，只允许本机或页面自身的同源请求。"""
    if request.url.path.startswith("/api/"):
        client_ip = request.client.host if request.client else ""
        if not (_is_local(client_ip) or _is_same_origin(request)):
            return JSONResponse(
                status_code=403, content={"detail": "接口禁止外部调用"}
            )
    return await call_next(request)


class QueryRequest(BaseModel):
    question: str
    history: list[str] = []


def build_user_message(question: str, history: list[str]) -> str:
    """拼接历史问题与当前问题，与前端发送的数据保持一致。"""
    return "\n".join(history + [question])


def iter_workflow_events(question: str, history: list[str]) -> Iterator[dict]:
    """同步驱动 LangGraph 工作流，逐个产出 SSE 事件。"""
    workflow = langgraph_workflow_init()
    user_message = build_user_message(question, history)

    for chain in workflow.stream({"input": user_message}):
        for _event_name, event_content in chain.items():
            for role, content in event_content.items():
                if role == "echarts":
                    try:
                        echarts_obj = json.loads(content) if content else {}
                    except (json.JSONDecodeError, TypeError):
                        echarts_obj = {}
                    yield {"type": "echarts", "role": role, "content": echarts_obj}
                elif role == "analyze":
                    yield {"type": "analyze", "role": role, "content": content}
                else:
                    yield {"type": "node", "role": role, "content": content}


async def event_stream(question: str, history: list[str]) -> AsyncGenerator[str, None]:
    """将工作流事件包装成 SSE 数据流。"""
    try:
        events = iter_workflow_events(question, history)
        async for event in iterate_in_threadpool(events):
            yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
        yield 'data: {"type": "done"}\n\n'
    except Exception as exc:  # noqa: BLE001 - 流式接口需要把异常告知前端
        logger.exception("工作流执行失败")
        payload = json.dumps(
            {"type": "error", "message": str(exc)}, ensure_ascii=False
        )
        yield f"data: {payload}\n\n"


@app.get("/api/health")
async def health():
    return {"status": "ok", "message": "服务正常"}


@app.post("/api/query")
async def query_sync(request: QueryRequest):
    """一次性返回全部结果（便于调试或非流式客户端）。"""
    if not request.question.strip():
        raise HTTPException(status_code=400, detail="question 不能为空")

    def collect() -> dict:
        result = {"nodes": [], "echarts": {}, "analyze": ""}
        for event in iter_workflow_events(request.question, request.history):
            if event["type"] == "echarts":
                result["echarts"] = event["content"]
            elif event["type"] == "analyze":
                result["analyze"] += event["content"]
            else:
                result["nodes"].append(
                    {"role": event["role"], "content": event["content"]}
                )
        return result

    try:
        return await asyncio.to_thread(collect)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/api/query/stream")
async def query_stream(request: QueryRequest):
    """流式查询接口（SSE），逐条返回 node / echarts / analyze / done 事件。"""
    if not request.question.strip():
        raise HTTPException(status_code=400, detail="question 不能为空")

    return StreamingResponse(
        event_stream(request.question, request.history),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


# ── 前端静态资源（MinIO 式：同一进程提供页面与接口） ──────────
if (STATIC_DIR / "assets").is_dir():
    app.mount("/assets", StaticFiles(directory=STATIC_DIR / "assets"), name="assets")


@app.get("/{full_path:path}", include_in_schema=False)
async def spa(full_path: str):
    """托管 Vite 构建产物；文档路径和未构建时返回明确响应。"""
    if full_path.strip("/") in {"docs", "redoc", "openapi.json"}:
        return JSONResponse(status_code=404, content={"detail": "Not Found"})

    index = STATIC_DIR / "index.html"
    if not index.is_file():
        return JSONResponse(
            {"status": "ok", "message": "前端尚未构建，请先执行 npm run build"},
            status_code=200,
        )

    candidate = (STATIC_DIR / full_path).resolve()
    static_root = STATIC_DIR.resolve()
    if candidate.is_file() and (candidate == static_root or static_root in candidate.parents):
        return FileResponse(candidate)

    return FileResponse(index)
