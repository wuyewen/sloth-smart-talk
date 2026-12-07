"""Agent 运行的后台任务注册表：按用户限制并发并跟踪运行中的任务。"""

from __future__ import annotations

import asyncio

from app.agent.graph import run_agent
from app.config.settings import settings

_tasks: dict[str, asyncio.Task] = {}
_user_runs: dict[str, set[str]] = {}


def launch_run(run_id: str, trace_id: str, conversation_id: str, user_id: str, question: str) -> asyncio.Task:
    """为用户启动后台运行任务；超过用户并发上限时抛出 RuntimeError。

    任务结束时通过回调从全局任务表和用户并发集合中移除自身。
    """
    active = _user_runs.setdefault(user_id, set())
    if len(active) >= settings.agent.max_user_concurrency:
        raise RuntimeError("用户并发 Agent 运行数超过限制")
    active.add(run_id)
    task = asyncio.create_task(
        run_agent(run_id, trace_id, conversation_id, user_id, question),
        name=f"agent-run-{run_id}",
    )
    _tasks[run_id] = task

    def _cleanup(_task: asyncio.Task) -> None:
        """任务结束回调：移除运行注册信息，用户无活跃运行时释放其并发配额。"""
        _tasks.pop(run_id, None)
        active.discard(run_id)
        if not active:
            _user_runs.pop(user_id, None)

    task.add_done_callback(_cleanup)
    return task


def active_runs() -> list[str]:
    """返回当前仍在进行中的运行 ID 列表。"""
    return list(_tasks)
