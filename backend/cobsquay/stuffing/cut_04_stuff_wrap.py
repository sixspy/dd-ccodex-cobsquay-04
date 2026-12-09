"""刀4 · 填充回绕声称禁并入确认窗（cobsquay-04）。

空桩契约保留：不带任何样本/帧的通用 ``{"probe": true}`` 仍返回
``pending``（十五刀占位测试与 CUTS.md 默认行为不变）。

一旦携带 ``case_id=QY-STUFF-WRAP-04`` 或回绕样本 ``frame_hex``，
即走 :class:`cobsquay.wrap.service.WrapWindowService` 的唯一乙路径口径
（到达双零 + 拒帧廊草稿 + 裁定后仅保留合法段一次），与
``/api/wrap/*`` 共用同一 canonical 分析与状态源。
"""

from __future__ import annotations

from typing import Any

from cobsquay.stuffing.cut_base import pending_response
from cobsquay.wrap import POLICY_ID
from cobsquay.wrap.analyzer import CASE_ID
from cobsquay.wrap.service import WrapError, WrapWindowService

CUT_ID = 4
TITLE = "填充回绕"

_svc = WrapWindowService()


def handle(payload: dict | None = None) -> dict[str, Any]:
    payload = payload or {}
    case_id = payload.get("case_id") or payload.get("sample_id")
    frame_hex = payload.get("frame_hex")
    actor = payload.get("actor") or "cut-04-probe"

    # 十五刀通用占位探测：保持 pending 契约
    if not case_id and not frame_hex:
        return pending_response(CUT_ID, TITLE, "回绕长度与缓冲声明不一致时 pending")

    try:
        if case_id:
            detail = _svc.arrive(case_id=str(case_id), actor=actor)
        else:
            detail = _svc.arrive(stream_hex=str(frame_hex), actor=actor)
    except WrapError as exc:
        return {
            "status": "error",
            "cut_id": CUT_ID,
            "title": TITLE,
            "writes_formal": False,
            "error": exc.code,
            "detail": exc.message,
        }

    analysis = detail.get("analysis") or {}
    if not analysis.get("wrap_detected"):
        return {
            "status": "clear",
            "cut_id": CUT_ID,
            "title": TITLE,
            "policy": POLICY_ID,
            "writes_formal": False,
            "wrap_detected": False,
            "case_id": detail.get("case_id"),
            "detail": "未识别为填充回绕记录，确认窗正常处理",
        }

    state = detail.get("state")
    consistent = (detail.get("consistency") or {}).get("consistent", False)
    # probe 是「到达/复核」语义：本次调用本身不写正式册；若案件已裁定，
    # 响应里带回既有 formal_entry_id 供调用方核对同源状态。
    return {
        "status": "wrap_held_draft" if state == "held" else state,
        "cut_id": CUT_ID,
        "title": TITLE,
        "issue_id": "cobsquay-04",
        "policy": POLICY_ID,
        "case_id": detail.get("case_id") or CASE_ID,
        "writes_formal": False,
        "wrap_detected": True,
        "reading": analysis.get("reading"),
        "merge_allowed": False,
        "state": state,
        "window_state": state,
        "window_added": detail.get("window_added", 0),
        "ledger_delta": (detail.get("ledger") or {}).get("delta"),
        "formal_entry_id": (detail.get("ledger") or {}).get("formal_entry_id"),
        "draft_refuse_id": (detail.get("refuse_draft") or {}).get("id"),
        "surfaces_consistent": consistent,
        "detail": (
            "填充回绕声称与缓冲对不上：禁并入确认窗，到达零增；"
            "回绕段已入拒帧廊草稿，裁定后仅保留未回绕合法吊具段"
        ),
    }
