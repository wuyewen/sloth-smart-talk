"""托管认证方式的 CRUD、配置校验、加密存储与展示脱敏。"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database.engine import utcnow
from app.database.models import AuthMethod, MCPOAuthToken, MCPServerConfig
from app.database.repositories import new_id
from app.mcp.errors import McpError
from app.security.encryption import decrypt_json, encrypt_json
from app.security.sanitizer import mask_secrets

AUTH_TYPES = {"NONE", "API_KEY", "BEARER", "CUSTOM_HEADER", "OAUTH2"}
OAUTH_FIELDS = {
    "authorization_url", "token_url", "client_id", "client_secret", "scope",
    "audience", "redirect_uri", "resource", "grant_type",
}
_NON_SECRET_FIELDS = {
    "header_name", "prefix", "grant_type", "authorization_url", "token_url",
    "redirect_uri", "scope", "audience", "resource",
}


def validate_config(auth_type: str, config: dict | None) -> dict:
    """按认证类型校验并裁剪配置；拒绝把掩码值当作真实凭证提交。"""

    if auth_type not in AUTH_TYPES:
        raise ValueError(f"不支持的认证类型: {auth_type}")
    config = dict(config or {})
    for key, value in config.items():
        if key in _NON_SECRET_FIELDS or not isinstance(value, str):
            continue
        if "---" in value or (value and set(value) == {"*"}):
            raise ValueError(f"{key} 不能提交掩码值，请填写完整凭证")
    if auth_type == "API_KEY":
        if not config.get("key"):
            raise ValueError("API_KEY 认证必须提供 key")
        return {
            "header_name": str(config.get("header_name") or "X-API-Key"),
            "prefix": str(config.get("prefix") or ""),
            "key": str(config["key"]),
            "extra_headers": config.get("extra_headers") or {},
        }
    if auth_type == "BEARER":
        if not config.get("token"):
            raise ValueError("BEARER 认证必须提供 token")
        return {"token": str(config["token"]), "extra_headers": config.get("extra_headers") or {}}
    if auth_type == "CUSTOM_HEADER":
        headers = config.get("headers") or {}
        if not isinstance(headers, dict) or not headers:
            raise ValueError("CUSTOM_HEADER 认证必须提供至少一个请求头")
        return {"headers": {str(k): str(v) for k, v in headers.items()}}
    if auth_type == "OAUTH2":
        if not config.get("token_url"):
            raise ValueError("OAUTH2 认证必须提供 token_url")
        return {key: str(value) for key, value in config.items() if key in OAUTH_FIELDS and value}
    return {}


def public_method(method: AuthMethod) -> dict:
    """输出管理端可见配置；解密失败时只返回错误提示，不泄露原始密文。"""

    try:
        config = mask_secrets(decrypt_json(method.config_encrypted))
    except Exception:
        config = {"error": "凭证解密失败，需要重新配置"}
    return {
        "id": method.id,
        "name": method.name,
        "auth_type": method.auth_type,
        "description": method.description,
        "config": config,
        "enabled": method.enabled,
        "created_at": method.created_at.isoformat(),
        "updated_at": method.updated_at.isoformat(),
    }


def create_method(session: Session, payload: dict) -> AuthMethod:
    """创建新认证方式；凭证在入库前加密，名称保持唯一。"""

    name = str(payload.get("name") or "").strip()
    if not name:
        raise ValueError("认证方式名称不能为空")
    if session.scalar(select(AuthMethod.id).where(AuthMethod.name == name)):
        raise ValueError("认证方式名称已存在")
    auth_type = str(payload.get("auth_type") or "NONE").upper()
    config = validate_config(auth_type, payload.get("config"))
    now = utcnow()
    method = AuthMethod(
        id=new_id("auth"),
        name=name,
        auth_type=auth_type,
        description=str(payload.get("description") or ""),
        config_encrypted=encrypt_json(config),
        enabled=bool(payload.get("enabled", True)),
        created_at=now,
        updated_at=now,
    )
    session.add(method)
    session.flush()
    return method


def update_method(session: Session, method: AuthMethod, payload: dict) -> AuthMethod:
    """更新认证方式；修改类型或凭证时作废旧令牌，避免旧授权继续使用。"""

    if "name" in payload:
        name = str(payload["name"] or "").strip()
        if not name:
            raise ValueError("认证方式名称不能为空")
        duplicate = session.scalar(
            select(AuthMethod.id).where(AuthMethod.name == name, AuthMethod.id != method.id)
        )
        if duplicate:
            raise ValueError("认证方式名称已存在")
        method.name = name
    if "description" in payload:
        method.description = str(payload["description"] or "")
    if "enabled" in payload:
        method.enabled = bool(payload["enabled"])
    if "auth_type" in payload or "config" in payload:
        auth_type = str(payload.get("auth_type") or method.auth_type).upper()
        raw_config = payload.get("config")
        if raw_config is None:
            # 不允许仅重提认证类型而不带凭证；界面回填的掩码值不是有效凭证。
            raise ValueError("修改认证类型时必须同时提交完整的认证参数")
        method.auth_type = auth_type
        method.config_encrypted = encrypt_json(validate_config(auth_type, raw_config))
        _invalidate_oauth_tokens(session, method.id)
    method.updated_at = utcnow()
    session.flush()
    return method


def set_enabled(session: Session, method: AuthMethod, enabled: bool) -> AuthMethod:
    """启停认证方式；停用后使用该方式的服务器会在解析配置时失败。"""

    method.enabled = bool(enabled)
    method.updated_at = utcnow()
    session.flush()
    return method


def _invalidate_oauth_tokens(session: Session, method_id: str) -> None:
    """删除绑定该认证方式的所有服务器的 OAuth2 令牌缓存。"""

    server_ids = list(
        session.scalars(
            select(MCPServerConfig.id).where(MCPServerConfig.auth_method_id == method_id)
        )
    )
    if not server_ids:
        return
    for row in session.scalars(
        select(MCPOAuthToken).where(MCPOAuthToken.server_id.in_(server_ids))
    ):
        session.delete(row)


def delete_method(session: Session, method: AuthMethod) -> None:
    """仅允许删除未被服务器使用的认证方式，并清理残留令牌。"""

    in_use = session.scalar(
        select(MCPServerConfig.id).where(MCPServerConfig.auth_method_id == method.id).limit(1)
    )
    if in_use:
        raise ValueError("该认证方式仍被 MCP Server 使用，不能删除")
    _invalidate_oauth_tokens(session, method.id)
    session.delete(method)


def load_config(session: Session, method_id: str | None, headers: dict | None = None) -> tuple[str, dict, dict]:
    """返回（认证类型，解密后的配置，服务器静态请求头）。"""
    if not method_id:
        return "NONE", {}, dict(headers or {})
    method = session.get(AuthMethod, method_id)
    if method is None or not method.enabled:
        raise McpError("MCP_AUTH_ERROR", "认证方式不存在或已停用", retryable=False)
    try:
        config = decrypt_json(method.config_encrypted)
    except Exception as exc:
        raise McpError("MCP_AUTH_ERROR", "认证凭证解密失败，禁止继续调用", retryable=False) from exc
    if not isinstance(config, dict):
        raise McpError("MCP_AUTH_ERROR", "认证配置格式错误", retryable=False)
    return method.auth_type.upper(), config, dict(headers or {})
