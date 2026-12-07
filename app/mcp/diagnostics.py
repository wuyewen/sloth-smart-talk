"""MCP Server 三阶段诊断：网络/认证、协议握手、Schema 与命名空间。"""

from __future__ import annotations

import time
from collections import Counter

import httpx
from sqlalchemy.orm import Session

from app.database.models import MCPServerConfig
from app.mcp.auth.manager import AuthManager
from app.mcp.client import MCPClient
from app.mcp.errors import McpError, from_exception
from app.mcp.schema_adapter import normalize_tool_schema
from app.security.ssrf import UnsafeTargetError, resolve_and_validate, validate_stdio_command


def _phase(name: str, ok: bool, **details) -> dict:
    return {"phase": name, "success": ok, **details}


async def _network_phase(
    server: MCPServerConfig, principal_id: str, session: Session | None = None
) -> dict:
    """校验目标地址/命令与认证头，并用最轻的请求探测基础连通性。

    STDIO 只做命令白名单校验而不启动进程；HTTP 与 SSE 分别用 ping 和 GET 探测，
    避免把协议握手问题混入网络阶段。
    """

    started = time.monotonic()
    try:
        provider = AuthManager.for_server(server, session)
        headers = await provider.headers(principal_id)
        if server.transport_type == "stdio":
            validate_stdio_command(server.command, server.args or [])
            return _phase(
                "network_auth",
                True,
                latency_ms=int((time.monotonic() - started) * 1000),
                detail="STDIO 命令已通过白名单校验",
            )
        resolve_and_validate(server.endpoint_url)
        async with httpx.AsyncClient(timeout=10, follow_redirects=False) as client:
            if server.transport_type == "sse":
                async with client.stream(
                    "GET", server.endpoint_url, headers={"Accept": "text/event-stream", **headers}
                ) as response:
                    status = response.status_code
            else:
                response = await client.post(
                    server.endpoint_url,
                    json={"jsonrpc": "2.0", "id": 0, "method": "ping"},
                    headers={"Content-Type": "application/json", "Accept": "application/json, text/event-stream", **headers},
                )
                status = response.status_code
        ok = status < 400
        return _phase(
            "network_auth",
            ok,
            latency_ms=int((time.monotonic() - started) * 1000),
            http_status=status,
            error="" if ok else f"HTTP {status}",
        )
    except (UnsafeTargetError, McpError) as exc:
        return _phase(
            "network_auth", False, error=str(exc),
            latency_ms=int((time.monotonic() - started) * 1000),
        )
    except Exception as exc:  # noqa: BLE001
        return _phase(
            "network_auth", False, error=str(from_exception(exc, server.server_alias)),
            latency_ms=int((time.monotonic() - started) * 1000),
        )


async def test_server(
    server: MCPServerConfig, principal_id: str = "default", session: Session | None = None
) -> dict:
    """依次执行三个阶段；网络/认证失败后跳过握手与 Schema 阶段。

    返回每个阶段的成功状态、延迟、错误和预览数据，供管理端定位故障点。
    """
    network = await _network_phase(server, principal_id, session)
    result = {"server_alias": server.server_alias, "phases": [network], "success": network["success"]}
    if not network["success"]:
        return result

    started = time.monotonic()
    try:
        async with MCPClient(server, principal_id, session) as client:
            await client.connect()
            tools = await client.list_tools()
            result["phases"].append(
                _phase(
                    "protocol_handshake",
                    True,
                    protocol_version=client.protocol_version,
                    capabilities=client.server_capabilities,
                    tool_count=len(tools),
                    latency_ms=int((time.monotonic() - started) * 1000),
                )
            )
    except Exception as exc:  # noqa: BLE001
        error = from_exception(exc, server.server_alias)
        result["phases"].append(
            _phase("protocol_handshake", False, error=error.to_dict())
        )
        result["success"] = False
        return result

    names = [tool.get("name") for tool in tools if isinstance(tool, dict)]
    # 重名工具不影响握手，但会让模型难以区分，因此只作为告警输出。
    duplicates = [name for name, count in Counter(names).items() if count > 1]
    warnings: list[str] = []
    namespaced: list[str] = []
    for tool in tools:
        raw_name = tool.get("name") if isinstance(tool, dict) else None
        if not isinstance(raw_name, str):
            warnings.append("发现缺少合法 name 的工具")
            continue
        full = f"{server.server_alias}__{raw_name}"
        namespaced.append(full)
        # 预览名与实际注册时使用的命名空间保持一致。
        normalized = normalize_tool_schema(tool.get("inputSchema"))
        if not normalized.available:
            warnings.append(f"{full}: {'; '.join(normalized.warnings)}")
    result["phases"].append(
        _phase(
            "schema_namespace",
            True,
            namespace_preview=namespaced,
            duplicate_tool_names=duplicates,
            warnings=warnings,
        )
    )
    return result
