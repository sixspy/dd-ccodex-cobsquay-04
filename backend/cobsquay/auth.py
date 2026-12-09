"""登录与会话令牌（轻量 HMAC，无外部依赖）。"""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import threading
import time
from typing import Any

from cobsquay import db

SESSION_SECRET = os.environ.get("COBSQUAY_SESSION_SECRET", "cobsquay-dev-secret-change-me")
TOKEN_TTL_SEC = 8 * 3600

# 高压轮询热路径：同一 Bearer 令牌在短 TTL 内复用校验结果，避免每个轮询
# 请求都新开 SQLite 连接查 users。令牌本身是 HMAC 签名且带过期时间，
# 缓存只存放“已完整校验通过”的结果；本系统无服务端吊销/改密入口，
# 30s TTL 不改变鉴权语义。
_TOKEN_CACHE_TTL_SEC = 30.0
_TOKEN_CACHE_MAX = 512
_token_cache: dict[str, tuple[float, dict[str, Any]]] = {}
_token_cache_lock = threading.Lock()


def hash_password(password: str, salt: bytes | None = None) -> str:
    if salt is None:
        salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 120_000)
    return salt.hex() + ":" + dk.hex()


def verify_password(password: str, stored: str) -> bool:
    try:
        salt_hex, dk_hex = stored.split(":", 1)
        salt = bytes.fromhex(salt_hex)
        expect = bytes.fromhex(dk_hex)
        got = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 120_000)
        return hmac.compare_digest(expect, got)
    except (ValueError, TypeError):
        return False


def find_user(username: str) -> dict[str, Any] | None:
    with db.transaction() as conn:
        row = conn.execute(
            "SELECT id, username, password_hash, display_name FROM users WHERE username = ?",
            (username,),
        ).fetchone()
    if not row:
        return None
    return dict(row)


def authenticate(username: str, password: str) -> dict[str, Any] | None:
    user = find_user(username)
    if not user or not verify_password(password, user["password_hash"]):
        return None
    return {
        "id": user["id"],
        "username": user["username"],
        "display_name": user["display_name"],
        "token": issue_token(user["username"]),
    }


def issue_token(username: str) -> str:
    exp = int(time.time()) + TOKEN_TTL_SEC
    payload = f"{username}:{exp}"
    sig = hmac.new(SESSION_SECRET.encode(), payload.encode(), hashlib.sha256).hexdigest()
    return f"{payload}:{sig}"


def validate_token(token: str | None) -> dict[str, Any] | None:
    if not token:
        return None
    now = time.time()
    with _token_cache_lock:
        hit = _token_cache.get(token)
        if hit is not None and hit[0] > now:
            return dict(hit[1])
    parts = token.split(":")
    if len(parts) != 3:
        return None
    username, exp_s, sig = parts
    try:
        exp = int(exp_s)
    except ValueError:
        return None
    if exp < int(now):
        return None
    payload = f"{username}:{exp_s}"
    expect = hmac.new(SESSION_SECRET.encode(), payload.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expect, sig):
        return None
    user = find_user(username)
    if not user:
        return None
    result = {"username": username, "display_name": user["display_name"]}
    with _token_cache_lock:
        if len(_token_cache) >= _TOKEN_CACHE_MAX:
            # 简单淘汰最旧的一批
            for key in sorted(_token_cache, key=lambda k: _token_cache[k][0])[: _TOKEN_CACHE_MAX // 4]:
                _token_cache.pop(key, None)
        _token_cache[token] = (now + _TOKEN_CACHE_TTL_SEC, dict(result))
    return result