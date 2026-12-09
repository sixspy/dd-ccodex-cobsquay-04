"""十五刀注册表路由：挂载 POST，默认 pending；刀4 已接通 cobsquay-04 闭环。"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from cobsquay import cut_registry
from cobsquay.routes_auth import require_user

router = APIRouter(prefix="/api/cuts", tags=["cuts"])


class CutProbeBody(BaseModel):
    note: str | None = None
    frame_hex: str | None = None
    case_id: str | None = None


@router.get("/")
def list_all(_user=Depends(require_user)):
    return {"items": cut_registry.list_cuts()}


@router.post("/{cut_id}/probe")
def probe_cut(cut_id: int, body: CutProbeBody | None = None, user=Depends(require_user)):
    payload = body.model_dump() if body else None
    if payload is not None:
        # 审计/草稿归属到当班账号；handler 本身不依赖请求上下文
        payload["actor"] = user["username"]
    return cut_registry.run_cut(cut_id, payload)
