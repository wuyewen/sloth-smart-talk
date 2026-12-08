"""业务敏感配置的 AES-256-GCM 加密，密钥支持按 Key ID 轮换。"""

from __future__ import annotations

import base64
import binascii
import json
import os
import re

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.config.settings import settings

PREFIX = "enc:v1"


def _decode_key(raw: str) -> bytes:
    """兼容 URL-safe Base64 与十六进制两种密钥格式，且必须解码为 32 字节。"""
    raw = raw.strip()
    try:
        key = base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4))
    except (binascii.Error, ValueError):
        try:
            key = bytes.fromhex(raw)
        except ValueError as exc:
            raise RuntimeError("SMART_TALK_ENCRYPTION_KEY must be base64 or hex") from exc
    if len(key) != 32:
        raise RuntimeError("SMART_TALK_ENCRYPTION_KEY must decode to 32 bytes (AES-256)")
    return key


def _keys(security_settings=None) -> dict[str, bytes]:
    """当前密钥与已停用密钥按 Key ID 汇总，支持平滑轮换。

    当前密钥取配置值或环境变量；历史密钥从 SMART_TALK_ENCRYPTION_KEYS（JSON）读取，
    使旧密文在轮换后仍可解密。
    """
    security = security_settings or settings.security
    key_id = security.encryption_key_id
    current = security.encryption_key or os.environ.get(
        security.encryption_key_env, ""
    )
    keys: dict[str, bytes] = {}
    multi = os.environ.get("SMART_TALK_ENCRYPTION_KEYS", "")
    if multi:
        try:
            keys = {
                str(k): _decode_key(str(v)) for k, v in json.loads(multi).items()
            }
        except (ValueError, TypeError) as exc:
            raise RuntimeError("SMART_TALK_ENCRYPTION_KEYS is invalid JSON") from exc
    if current:
        keys[key_id] = _decode_key(current)
    if not keys:
        raise RuntimeError(
            f"Missing encryption key: set {security.encryption_key_env} "
            "to a base64-encoded 32-byte key"
        )
    if key_id not in keys:
        raise RuntimeError(f"Missing current encryption key id: {key_id}")
    return keys


def validate_encryption_keys(security_settings=None) -> None:
    """验证当前配置的加密密钥可用。"""
    _keys(security_settings)


def encrypt(plaintext: str) -> str:
    """返回自描述密文（前缀:Key ID:载荷），每次使用新的随机 nonce。"""
    key_id = settings.security.encryption_key_id
    key = _keys()[key_id]
    nonce = os.urandom(12)
    # GCM 使用 12 字节 nonce，随密文一同保存以便解密。
    sealed = AESGCM(key).encrypt(nonce, plaintext.encode("utf-8"), key_id.encode("utf-8"))
    blob = base64.b64encode(nonce + sealed).decode("ascii")
    return f"{PREFIX}:{key_id}:{blob}"


def encrypt_json(value: object) -> str:
    """先序列化为紧凑 JSON 再加密，便于结构化凭据的安全存储。"""
    return encrypt(json.dumps(value, ensure_ascii=False, separators=(",", ":")))


def is_encrypted(value: str | None) -> bool:
    """通过 enc:v1: 前缀判断字段是否已加密。"""
    return bool(value and value.startswith(PREFIX + ":"))


def decrypt(ciphertext: str) -> str:
    """解析密文中的 Key ID 并校验认证标签；篡改或密钥缺失直接报错。"""
    if not is_encrypted(ciphertext):
        raise ValueError("Value is not encrypted with AES-256-GCM")
    key_id, blob = ciphertext[len(PREFIX) + 1 :].split(":", 1)
    if key_id not in _keys():
        raise RuntimeError(f"Unknown encryption key id: {key_id}")
    raw = base64.b64decode(blob)
    nonce, sealed = raw[:12], raw[12:]
    return AESGCM(_keys()[key_id]).decrypt(
        nonce, sealed, key_id.encode("utf-8")
    ).decode("utf-8")


def decrypt_json(ciphertext: str) -> object:
    """解密并反序列化 JSON；认证失败时中止使用凭据，绝不回退到明文。"""
    if not ciphertext:
        return {}
    return json.loads(decrypt(ciphertext))


SENSITIVE_KEY = re.compile(
    r"(token|secret|password|passwd|api[_-]?key|authorization|credential|private[_-]?key|access[_-]?key)",
    re.IGNORECASE,
)


def split_sensitive(mapping: dict | None) -> tuple[dict, dict]:
    """按键名拆分配置：敏感值交给调用方加密，非敏感值继续以明文 JSON 保存。"""
    plain: dict = {}
    sensitive: dict = {}
    for key, value in (mapping or {}).items():
        target = sensitive if SENSITIVE_KEY.search(str(key)) else plain
        target[str(key)] = value
    return plain, sensitive


def read_sensitive_map(plain: dict | None, encrypted: str) -> dict:
    """合并明文配置与解密后的敏感配置；密文损坏时抛出而不静默使用明文。"""
    merged = dict(plain or {})
    if encrypted:
        decrypted = decrypt_json(encrypted)
        if isinstance(decrypted, dict):
            merged.update(decrypted)
    return merged
