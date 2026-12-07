"""按 MCP Server 隔离的熔断器，状态为 CLOSED / OPEN / HALF_OPEN。"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass

from app.config.settings import settings


@dataclass
class BreakerSnapshot:
    """熔断器的只读状态快照，供诊断与管理接口展示。"""

    state: str
    failures: int
    opened_at: float


class CircuitBreaker:
    """按 server_alias 统计失败：达到阈值后 OPEN，冷却期结束进入 HALF_OPEN 探测。

    探测成功即重置为 CLOSED；探测期间再次失败则重新 OPEN 并刷新冷却期。
    """

    def __init__(self, alias: str, threshold: int | None = None, open_seconds: int | None = None):
        self.alias = alias
        self.threshold = threshold or settings.mcp.failure_threshold
        self.open_seconds = open_seconds or settings.mcp.open_duration_seconds
        self._state = "CLOSED"
        self._failures = 0
        self._opened_at = 0.0
        self._lock = threading.Lock()

    @property
    def state(self) -> str:
        with self._lock:
            self._maybe_half_open()
            return self._state

    def _maybe_half_open(self) -> None:
        """仅在 OPEN 且冷却期已过时切换到 HALF_OPEN。"""

        if self._state == "OPEN" and time.time() - self._opened_at >= self.open_seconds:
            self._state = "HALF_OPEN"

    def allow(self) -> bool:
        """返回当前是否允许调用；状态读取与冷却期转换都在锁内完成。"""

        with self._lock:
            self._maybe_half_open()
            return self._state in {"CLOSED", "HALF_OPEN"}

    def record_success(self) -> None:
        """调用成功后清空失败计数并恢复 CLOSED。"""

        with self._lock:
            self._state = "CLOSED"
            self._failures = 0
            self._opened_at = 0.0

    def record_failure(self) -> None:
        """累计失败；HALF_OPEN 探测失败或达到阈值时立即 OPEN。"""

        with self._lock:
            self._failures += 1
            if self._state == "HALF_OPEN" or self._failures >= self.threshold:
                self._state = "OPEN"
                self._opened_at = time.time()

    def snapshot(self) -> BreakerSnapshot:
        return BreakerSnapshot(self.state, self._failures, self._opened_at)


class CircuitBreakerRegistry:
    """按 server_alias 延迟创建并共享熔断器实例。"""

    def __init__(self):
        self._breakers: dict[str, CircuitBreaker] = {}
        self._lock = threading.Lock()

    def get(self, alias: str) -> CircuitBreaker:
        """获取别名对应的熔断器，首次访问时按默认配置创建。"""

        with self._lock:
            if alias not in self._breakers:
                self._breakers[alias] = CircuitBreaker(alias)
            return self._breakers[alias]

    def reset(self, alias: str | None = None) -> None:
        """移除单个别名或全部熔断器，使下次调用从 CLOSED 重新开始。"""

        with self._lock:
            if alias:
                self._breakers.pop(alias, None)
            else:
                self._breakers.clear()


circuit_breakers = CircuitBreakerRegistry()
