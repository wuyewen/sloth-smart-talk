"""Agent 运行管理：SSE 事件分发、事件落库、取消标记与审批等待器。"""

from __future__ import annotations

import asyncio
from typing import Any

from sqlalchemy.orm import Session

from app.database.engine import session_scope
from app.database.repositories import record_event


class RunCancelled(Exception):
    """运行被取消时抛出的控制流异常，由外层统一收尾。"""
    pass


class RunManager:
    """维护各运行的事件订阅、取消标记与审批等待器，供 API 和各节点共享。"""
    def __init__(self):
        """初始化订阅表、取消集合、审批等待表以及保护等待表的锁。"""
        self._subscribers: dict[str, set[asyncio.Queue]] = {}
        self._cancelled: set[str] = set()
        self._approvals: dict[str, asyncio.Future] = {}
        self._lock = asyncio.Lock()

    def subscribe(self, run_id: str) -> asyncio.Queue:
        """为指定运行注册一个 SSE 事件队列并返回它。"""
        queue: asyncio.Queue = asyncio.Queue()
        self._subscribers.setdefault(run_id, set()).add(queue)
        return queue

    def unsubscribe(self, run_id: str, queue: asyncio.Queue) -> None:
        """移除订阅队列；最后一个订阅者离开时清理该运行的订阅表项。"""
        subscribers = self._subscribers.get(run_id)
        if subscribers:
            subscribers.discard(queue)
            if not subscribers:
                self._subscribers.pop(run_id, None)

    async def emit(
        self,
        run_id: str,
        trace_id: str,
        event_type: str,
        payload: dict[str, Any] | None = None,
        *,
        step_index: int = 0,
        target_mcp: str = "",
        tool_name: str = "",
        status: str = "",
        latency_ms: int = 0,
        tokens: int = 0,
        error_message: str = "",
        session: Session | None = None,
    ) -> dict:
        """记录并广播一个事件：落库后立即提交，提交成功才分发给订阅队列。

        传入运行会话时直接在其中提交，避免 SQLite 下跨会话写入的锁竞争；未提供会话时
        自行创建短会话。事件不再滞留在长事务中，断线重连可从数据库完整回放。
        """
        payload = dict(payload or {})
        fields = dict(
            step_index=step_index,
            target_mcp=target_mcp,
            tool_name=tool_name,
            status=status,
            latency_ms=latency_ms,
            tokens=tokens,
            error_message=error_message,
        )
        if session is not None:
            row = record_event(session, run_id, trace_id, event_type, payload, **fields)
            session.commit()
            event_seq = row.event_seq
        else:
            with session_scope() as event_session:
                row = record_event(event_session, run_id, trace_id, event_type, payload, **fields)
                event_seq = row.event_seq
        event = {"type": event_type, "run_id": run_id, "event_seq": event_seq, **payload}
        # 使用副本遍历，避免广播过程中订阅集合发生变化。
        for queue in list(self._subscribers.get(run_id, set())):
            queue.put_nowait(event)
        return event

    def cancel(self, run_id: str) -> None:
        """标记运行待取消，由各节点在检查点主动检查并退出。"""
        self._cancelled.add(run_id)

    def is_cancelled(self, run_id: str) -> bool:
        """查询运行是否已被标记取消。"""
        return run_id in self._cancelled

    def clear(self, run_id: str) -> None:
        """运行收尾时清理取消标记、订阅队列及该运行尚未完成的审批等待。"""
        self._cancelled.discard(run_id)
        self._subscribers.pop(run_id, None)
        for key in list(self._approvals):
            if key.startswith(f"{run_id}:"):
                future = self._approvals.pop(key)
                if not future.done():
                    future.cancel()

    async def wait_for_approval(self, approval_id: str, run_id: str, timeout: float) -> bool:
        """登记审批 Future 并限时等待结果；无论成功、超时还是取消都会移除等待表项。"""
        key = f"{run_id}:{approval_id}"
        future = asyncio.get_running_loop().create_future()
        async with self._lock:
            self._approvals[key] = future
        try:
            return bool(await asyncio.wait_for(future, timeout=timeout))
        finally:
            self._approvals.pop(key, None)

    async def resolve_approval(self, run_id: str, approval_id: str, approved: bool) -> bool:
        """唤醒对应的审批等待器；等待器不存在或已完成时返回 False。"""
        key = f"{run_id}:{approval_id}"
        async with self._lock:
            future = self._approvals.get(key)
        if future and not future.done():
            future.set_result(approved)
            return True
        return False


# 全局单例：API、节点与审批回调共享同一份运行状态。
run_manager = RunManager()
