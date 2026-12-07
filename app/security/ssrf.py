"""MCP 服务端配置的 SSRF 与 STDIO 命令校验。"""

from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlparse

from app.config.settings import settings

# 这里只保留不属于常规“私网”语义、但 SSRF 场景仍需单独拒绝的特殊网段。
# 私网、回环、链路本地统一由下方 IP 属性判断，不在此硬编码具体网段。
_SHARED_NETWORKS = [
    ipaddress.ip_network("100.64.0.0/10"),  # 运营商级 NAT，不是普通私网
]


class UnsafeTargetError(ValueError):
    """目标地址或命令违反安全策略时抛出。"""

    pass


def _private_allowed() -> list[ipaddress._BaseNetwork]:
    """读取管理员显式放行的私网 CIDR 列表。"""
    return [ipaddress.ip_network(cidr) for cidr in settings.security.allow_private_cidrs]


def _explicitly_allowed(ip: ipaddress._BaseAddress) -> bool:
    """判断管理员是否通过 CIDR 白名单显式放行了某个地址。"""
    return any(ip in allowed for allowed in _private_allowed())


def _is_blocked(ip: ipaddress._BaseAddress) -> bool:
    """按 IP 属性判断是否拒绝，不依赖任何具体的本地开发网段。"""
    # 回环地址优先处理：Python 会把 ::1 同时标为 reserved，必须先走白名单判断。
    # 开发期默认放行本机回环；生产环境可清空白名单恢复拒绝。
    if ip.is_loopback:
        return not _explicitly_allowed(ip)
    # 链路本地包含云元数据地址（169.254.169.254），任何情况下都不放行。
    if ip.is_multicast or ip.is_reserved or ip.is_unspecified or ip.is_link_local:
        return True
    # 普通私网默认拒绝；全局开关或 CIDR 白名单可以放行。
    if ip.is_private and not settings.security.allow_private_networks:
        return not _explicitly_allowed(ip)
    # 运营商级 NAT 不受“允许私网”开关影响，仍需显式放行。
    if any(ip in network for network in _SHARED_NETWORKS):
        return not _explicitly_allowed(ip)
    return False


def resolve_and_validate(url: str, *, allow_loopback: bool = False) -> list[str]:
    """连接前校验协议、URL 凭据、端口以及 DNS 解析出的每个 IP。"""
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        raise UnsafeTargetError("Only http/https MCP endpoints are allowed")
    if parsed.username or parsed.password:
        raise UnsafeTargetError("Credentials in endpoint URL are not allowed")
    if not parsed.hostname:
        raise UnsafeTargetError("Endpoint URL has no hostname")
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    if port <= 0 or port > 65535:
        raise UnsafeTargetError("Invalid endpoint port")
    try:
        # 校验所有解析结果，避免域名映射多个地址时绕过检查。
        infos = socket.getaddrinfo(parsed.hostname, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise UnsafeTargetError(f"DNS resolution failed: {exc}") from exc
    addresses = sorted({info[4][0] for info in infos})
    if not addresses:
        raise UnsafeTargetError("Endpoint hostname has no address")
    for address in addresses:
        ip = ipaddress.ip_address(address)
        if allow_loopback and ip.is_loopback:
            continue
        if _is_blocked(ip):
            raise UnsafeTargetError(f"Endpoint resolves to a disallowed address: {address}")
    return addresses


def assert_no_dns_rebinding(url: str, original: list[str]) -> None:
    """使用前重新解析域名；结果变化说明可能存在 DNS 重绑定，直接拒绝。"""
    current = resolve_and_validate(url)
    if current != original:
        raise UnsafeTargetError("Endpoint DNS answer changed (possible DNS rebinding)")


def validate_stdio_command(command: str, args: list[str] | None = None) -> str:
    """STDIO 命令必须在管理员白名单中，并校验可执行路径与参数合法性。"""
    import shutil

    allowed = settings.security.allowed_stdio_commands
    if command not in allowed:
        raise UnsafeTargetError(
            f"STDIO command '{command}' is not in the administrator allowlist"
        )
    resolved = shutil.which(command)
    if not resolved:
        raise UnsafeTargetError(f"STDIO command not found: {command}")
    for arg in args or []:
        if not isinstance(arg, str) or "\x00" in arg:
            raise UnsafeTargetError("Invalid STDIO argument")
    return resolved
