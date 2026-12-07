"""本地 MCP Server 子进程的 STDIO 传输。"""

from __future__ import annotations

import asyncio
import itertools
import json
import logging

from app.config.settings import settings
from app.mcp.errors import McpError, parse_jsonrpc_error
from app.mcp.transports.base import AuthHeaders, Transport
from app.security.ssrf import UnsafeTargetError, validate_stdio_command

logger = logging.getLogger(__name__)


class StdioTransport(Transport):
    """通过 stdin/stdout 交换 JSON-RPC；stderr 只用于记录告警日志。"""

    def __init__(
        self,
        command: str,
        args: list[str],
        auth_headers: AuthHeaders,
        principal_id: str,
        timeout_ms: int = 15000,
        env: dict[str, str] | None = None,
        working_dir: str = "",
    ):
        super().__init__(auth_headers, principal_id)
        self.command = command
        self.args = args
        self.timeout_ms = timeout_ms
        self.env = env or {}
        self.working_dir = working_dir or settings.security.stdio_working_dir
        self.ids = itertools.count(1)
        self._process: asyncio.subprocess.Process | None = None
        self._reader: asyncio.Task | None = None
        self._stderr_reader: asyncio.Task | None = None
        self._pending: dict[int, asyncio.Future] = {}

    async def connect(self) -> None:
        """校验命令白名单后启动本地进程，并启动 stdout/stderr 读取任务。"""

        if self._process:
            return
        try:
            executable = validate_stdio_command(self.command, self.args)
        except UnsafeTargetError as exc:
            raise McpError("MCP_CONNECTION_ERROR", str(exc), retryable=False) from exc
        environment = {
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "LANG": "C.UTF-8",
            "PYTHONUNBUFFERED": "1",
            **{str(k): str(v) for k, v in self.env.items()},
        }
        self._process = await asyncio.create_subprocess_exec(
            executable,
            *self.args,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=environment,
            cwd=self.working_dir or None,
        )
        self._reader = asyncio.create_task(self._read_stdout())
        self._stderr_reader = asyncio.create_task(self._read_stderr())

    async def _read_stdout(self) -> None:
        """逐行解析 stdout 的 JSON-RPC 响应，按 id 唤醒等待中的请求。"""

        assert self._process and self._process.stdout
        while True:
            line = await self._process.stdout.readline()
            if not line:
                break
            try:
                message = json.loads(line.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                continue
            request_id = message.get("id")
            if request_id in self._pending and not self._pending[request_id].done():
                if "error" in message:
                    self._pending[request_id].set_exception(parse_jsonrpc_error(message))
                else:
                    self._pending[request_id].set_result(message.get("result") or {})
        for future in list(self._pending.values()):
            if not future.done():
                future.set_exception(McpError("MCP_CONNECTION_ERROR", "STDIO 进程已退出", retryable=True))

    async def _read_stderr(self) -> None:
        """stderr 单独读取并记录截断日志，不与 stdout 的 JSON-RPC 数据混用。"""

        assert self._process and self._process.stderr
        while True:
            line = await self._process.stderr.readline()
            if not line:
                break
            logger.warning("STDIO MCP stderr: %s", line.decode("utf-8", "replace")[:300])

    async def _send(self, message: dict) -> None:
        """把单条 JSON-RPC 消息以换行分隔写入 stdin。"""

        await self.connect()
        assert self._process and self._process.stdin
        payload = (json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8")
        self._process.stdin.write(payload)
        await self._process.stdin.drain()

    async def request(self, method: str, params: dict | None = None, timeout: float = 15) -> dict:
        """发送带 id 的请求并等待 stdout 返回对应结果，超时转为 McpError。"""

        request_id = next(self.ids)
        future: asyncio.Future = asyncio.get_running_loop().create_future()
        self._pending[request_id] = future
        message: dict = {"jsonrpc": "2.0", "id": request_id, "method": method}
        if params is not None:
            message["params"] = params
        try:
            await asyncio.wait_for(self._send(message), timeout=timeout)
            return await asyncio.wait_for(future, timeout=timeout)
        except asyncio.TimeoutError as exc:
            raise McpError("MCP_TIMEOUT", f"{method} 调用超时", retryable=True) from exc
        finally:
            self._pending.pop(request_id, None)

    async def notify(self, method: str, params: dict | None = None) -> None:
        """发送无 id 的通知，不等待子进程响应。"""

        message: dict = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            message["params"] = params
        await self._send(message)

    async def close(self) -> None:
        """先尝试优雅终止子进程，超时后强制 kill，并取消读取任务。"""

        if self._process:
            try:
                if self._process.stdin:
                    self._process.stdin.close()
                self._process.terminate()
                await asyncio.wait_for(self._process.wait(), timeout=3)
            except (ProcessLookupError, asyncio.TimeoutError):
                if self._process.returncode is None:
                    self._process.kill()
            self._process = None
        for task in (self._reader, self._stderr_reader):
            if task:
                task.cancel()
        self._reader = self._stderr_reader = None
