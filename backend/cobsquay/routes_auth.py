from __future__ import annotations

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel

from cobsquay import auth

router = APIRouter(prefix="/api/auth", tags=["auth"])


class LoginBody(BaseModel):
    username: str
    password: str


def require_user(authorization: str | None = Header(default=None)) -> dict:
    token = None
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization.split(" ", 1)[1].strip()
    user = auth.validate_token(token)
    if not user:
        raise HTTPException(status_code=401, detail="未登录")
    return user


async def require_user_async(authorization: str | None = Header(default=None)) -> dict:
    """异步鉴权依赖：供高压轮询热路径使用。

    令牌校验结果在 ``auth`` 内有 30s 短 TTL 缓存，稳态轮询只做 HMAC
    与字典查找，不触碰 SQLite、不占 anyio 线程池；缓存未命中的少数
    请求才回源查 users（毫秒级）。
    """
    return require_user(authorization)


@router.post("/login")
def login(body: LoginBody):
    user = auth.authenticate(body.username, body.password)
    if not user:
        raise HTTPException(status_code=401, detail="账号或口令错误")
    return user


@router.get("/me")
def me(authorization: str | None = Header(default=None)):
    return require_user(authorization)