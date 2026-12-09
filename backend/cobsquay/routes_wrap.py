"""刀4 cobsquay-04 路由：回绕样本、到达、高压轮询、裁定、预算与口径。"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from cobsquay.routes_auth import require_user, require_user_async
from cobsquay.wrap import POLICY_ID, POLICY_LABEL
from cobsquay.wrap.analyzer import CASE_ID, CUT_ID
from cobsquay.wrap.budget import poll_p99_budget_ms
from cobsquay.wrap.service import (
    DECISION_REJECT,
    DECISION_RETAIN,
    WrapError,
    WrapWindowService,
)

router = APIRouter(prefix="/api/wrap", tags=["wrap-cut-04"])
_svc = WrapWindowService()


class ArriveBody(BaseModel):
    case_id: str | None = None
    stream_hex: str | None = None


class PollBody(BaseModel):
    case_id: str = CASE_ID


class AdjudicateBody(BaseModel):
    case_id: str = CASE_ID
    decision: Literal["retain_legal", "reject"] = DECISION_RETAIN
    note: str | None = Field(default=None, max_length=500)


def _wrap_error(exc: WrapError) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content={"ok": False, "error": exc.code, "detail": exc.message},
    )


@router.get("/policy")
def policy(_user=Depends(require_user)):
    """当班选定口径（单选，系统不提供切换）。"""
    return {
        "cut_id": CUT_ID,
        "issue_id": "cobsquay-04",
        "sample_case_id": CASE_ID,
        "policy": POLICY_ID,
        "policy_label": POLICY_LABEL,
        "single_choice": True,
        "alternatives_disabled": ["A_halt_zero", "mixed"],
        "invariant": "填充回绕声称在任何读法下都不得并入确认窗、不得写正式吊次",
        "poll_p99_budget_ms": poll_p99_budget_ms(),
    }


@router.get("/budget")
def budget(_user=Depends(require_user)):
    return {
        "poll_path": "POST /api/wrap/poll",
        "p99_budget_ms": poll_p99_budget_ms(),
        "measurement": "client-side elapsed around authenticated HTTP calls",
    }


@router.get("/cases")
def list_cases(_user=Depends(require_user)):
    return _svc.list_cases()


@router.get("/cases/{case_id}")
def get_case(case_id: str, _user=Depends(require_user)):
    try:
        return _svc.get_case(case_id)
    except WrapError as exc:
        return _wrap_error(exc)


@router.post("/arrive")
def arrive(body: ArriveBody, user=Depends(require_user)):
    try:
        return _svc.arrive(
            case_id=body.case_id,
            stream_hex=body.stream_hex,
            actor=user["username"],
        )
    except WrapError as exc:
        return _wrap_error(exc)


@router.post("/poll")
async def poll(body: PollBody, _user=Depends(require_user_async)):
    """高压轮询拒并决策：async 内存只读热路径，稳态零 SQL、不产生写入。"""
    try:
        return _svc.poll(body.case_id)
    except WrapError as exc:
        return _wrap_error(exc)


@router.post("/adjudicate")
def adjudicate(body: AdjudicateBody, user=Depends(require_user)):
    try:
        return _svc.adjudicate(
            case_id=body.case_id,
            decision=body.decision,
            actor=user["username"],
            note=body.note,
        )
    except WrapError as exc:
        return _wrap_error(exc)
