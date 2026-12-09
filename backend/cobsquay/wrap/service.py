"""刀4 确认窗服务：唯一口径 B（草稿 → 裁定 → 合法段仅保留一次）。

同源原则
--------
* 回绕声称面：:func:`cobsquay.wrap.analyzer.analyze_stream` 的 canonical
  裁定（落 ``wrap_window_cases.analysis_json``，热轮询走缓存）。
* 确认窗并入面：``wrap_window_cases.state / window_added``，到达恒为
  ``held + 0``；裁定保留后才变为 ``adjudicated_legal + 1``。
* 册外静默面：回绕段同时落一条 ``refuse_frames.status='draft'`` 草稿
  （拒帧廊可见）；合法段裁定后经与主链路一致的序列/版本校验写入
  ``formal_hoist_entries``，沙箱与册面读同一批行。

并发安全
--------
到达用 ``INSERT ... ON CONFLICT DO NOTHING`` + 草稿部分唯一索引去重；
裁定在 ``BEGIN IMMEDIATE`` 写事务内做条件状态迁移，重复裁定返回
``idempotent=True`` 且绝不二次写册——两路读法/两个轮询者不可能同时并窗。
"""

from __future__ import annotations

import json
import sqlite3
import threading
from typing import Any

from cobsquay import db
from cobsquay.berth.service import BerthService
from cobsquay.stuffing.slip import hex_preview
from cobsquay.wrap import POLICY_ID, POLICY_LABEL
from cobsquay.wrap.analyzer import (
    CASE_ID,
    REASON_CODE,
    analyze_cached,
    analyze_stream,
)
from cobsquay.wrap.catalog import all_cases, get_case

STATE_AWAITING = "awaiting_arrival"
STATE_HELD = "held"
STATE_LEGAL = "adjudicated_legal"
STATE_REJECTED = "rejected"

DECISION_RETAIN = "retain_legal"
DECISION_REJECT = "reject"


class WrapError(Exception):
    """业务可预期错误（路由映射为 400/404 响应体）。"""

    def __init__(self, code: str, message: str, status_code: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


def _connect_write() -> sqlite3.Connection:
    conn = db.connect()
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


def _parse_hex(hex_text: str) -> bytes:
    return bytes.fromhex((hex_text or "").replace(" ", ""))


class WrapWindowService:
    """刀4 确认窗服务。

    进程内镜像 ``_mirror`` 只服务高压轮询的只读热路径（poll）：
    状态的权威持久源仍是 ``wrap_window_cases`` 表；所有写事务提交后
    在同一进程内同步更新镜像。部署形态为单 uvicorn worker（与 Docker
    CMD 一致）；即便多 worker，poll 回报的 ``merge_allowed=False`` 是
    不可变不变量，详细状态以 ``get_case`` 的库读为准。
    """

    def __init__(self) -> None:
        self._mirror_lock = threading.Lock()
        self._mirror: dict[str, dict[str, Any]] = {}

    def _mirror_load(self, case_id: str) -> dict[str, Any]:
        with db.transaction() as conn:
            row = conn.execute(
                "SELECT state, window_added, formal_entry_id, refuse_id "
                "FROM wrap_window_cases WHERE case_id = ?",
                (case_id,),
            ).fetchone()
        if row is None:
            m = {
                "state": STATE_AWAITING,
                "window_added": 0,
                "formal_entry_id": None,
                "refuse_id": None,
                "arrived": False,
            }
        else:
            m = {
                "state": row["state"],
                "window_added": row["window_added"],
                "formal_entry_id": row["formal_entry_id"],
                "refuse_id": row["refuse_id"],
                "arrived": True,
            }
        with self._mirror_lock:
            self._mirror[case_id] = m
        return m

    def _mirror_get(self, case_id: str) -> dict[str, Any]:
        with self._mirror_lock:
            m = self._mirror.get(case_id)
        return m if m is not None else self._mirror_load(case_id)

    def _mirror_put(self, case_id: str, **fields: Any) -> None:
        with self._mirror_lock:
            cur = self._mirror.get(case_id) or {
                "state": STATE_HELD,
                "window_added": 0,
                "formal_entry_id": None,
                "refuse_id": None,
                "arrived": True,
            }
            cur.update(fields)
            self._mirror[case_id] = cur
    # ------------------------------------------------------------------ #
    # 读模型
    # ------------------------------------------------------------------ #
    def list_cases(self) -> dict[str, Any]:
        with db.transaction() as conn:
            rows = conn.execute("SELECT * FROM wrap_window_cases").fetchall()
        state_by_id = {r["case_id"]: dict(r) for r in rows}
        items = []
        for case_def in all_cases():
            cid = case_def["case_id"]
            row = state_by_id.get(cid)
            items.append(self._summary(case_def, row))
        # 数据库里可能有内联样本案件，也一并列出
        known = {c["case_id"] for c in all_cases()}
        for cid, row in state_by_id.items():
            if cid not in known:
                items.append(self._summary(None, row))
        return {"policy": POLICY_ID, "policy_label": POLICY_LABEL, "items": items}

    def _summary(self, case_def: dict[str, Any] | None, row: dict[str, Any] | None) -> dict[str, Any]:
        cid = (case_def or {}).get("case_id") or (row or {}).get("case_id")
        analysis = None
        if row and row.get("analysis_json"):
            analysis = json.loads(row["analysis_json"])
        elif case_def:
            analysis = analyze_cached(case_def["stream_hex"])
        state = (row or {}).get("state") or STATE_AWAITING
        return {
            "case_id": cid,
            "title": (case_def or {}).get("title") or (analysis or {}).get("case_id"),
            "cut_id": (case_def or {}).get("cut_id", 4),
            "berth_id": (case_def or {}).get("berth_id") or (row or {}).get("berth_id"),
            "lane": (case_def or {}).get("lane") or (row or {}).get("lane"),
            "berth_code": (case_def or {}).get("berth_code"),
            "hoist_label": (case_def or {}).get("hoist_label"),
            "policy": POLICY_ID,
            "state": state,
            "arrived": row is not None,
            "reading": (analysis or {}).get("reading") or (row or {}).get("reading"),
            "wrap_detected": bool((analysis or {}).get("wrap_detected")),
            "merge_allowed": False if (analysis or {}).get("wrap_detected") else True,
            "window_added": (row or {}).get("window_added") or 0,
            "formal_entry_id": (row or {}).get("formal_entry_id"),
            "refuse_id": (row or {}).get("refuse_id"),
            "consistent": self._consistency_simple(case_def, row, analysis),
        }

    def get_case(self, case_id: str) -> dict[str, Any]:
        case_def = get_case(case_id)
        with db.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM wrap_window_cases WHERE case_id = ?", (case_id,)
            ).fetchone()
            berth = conn.execute(
                "SELECT id, code, name, lane FROM berths WHERE id = ?",
                ((case_def or {}).get("berth_id") or (dict(row) if row else {}).get("berth_id") or 1,),
            ).fetchone()
            current_count = conn.execute(
                "SELECT COUNT(*) AS c FROM formal_hoist_entries WHERE berth_id = ?",
                (berth["id"] if berth else 1,),
            ).fetchone()["c"]
            linked = None
            if row and row["formal_entry_id"]:
                linked = conn.execute(
                    "SELECT id, sequence_no, payload_hex, hoist_label FROM formal_hoist_entries WHERE id = ?",
                    (row["formal_entry_id"],),
                ).fetchone()
                linked = dict(linked) if linked else None
            draft = None
            if row and row["refuse_id"]:
                draft = conn.execute(
                    "SELECT id, status, reason_code FROM refuse_frames WHERE id = ?",
                    (row["refuse_id"],),
                ).fetchone()
                draft = dict(draft) if draft else None

        row_d = dict(row) if row else None
        if case_def is None and row_d is None:
            raise WrapError("unknown_wrap_case", f"unknown wrap case: {case_id}", 404)

        analysis = (
            json.loads(row_d["analysis_json"]) if row_d and row_d.get("analysis_json")
            else analyze_cached(case_def["stream_hex"]) if case_def
            else None
        )
        baseline = (
            row_d["baseline_formal_count"]
            if row_d is not None
            else current_count
        )
        state = row_d["state"] if row_d else STATE_AWAITING
        detail: dict[str, Any] = {
            "ok": True,
            "case_id": case_id,
            "policy": POLICY_ID,
            "policy_label": POLICY_LABEL,
            "title": (case_def or {}).get("title"),
            "cut_id": 4,
            "stream_format": (case_def or {}).get("stream_format", "QY-FW-1"),
            "stream_hex": (case_def or {}).get("stream_hex") or (row_d or {}).get("stream_hex"),
            "description": (case_def or {}).get("description"),
            "oracle": (case_def or {}).get("oracle"),
            "berth": dict(berth) if berth else None,
            "hoist_label": (case_def or {}).get("hoist_label"),
            "frame_version_id": (case_def or {}).get("frame_version_id", 1),
            "state": state,
            "arrived": row_d is not None,
            "analysis": analysis,
            "window_added": (row_d or {}).get("window_added") or 0,
            "ledger": {
                "baseline_count": baseline,
                "current_count": current_count,
                "delta": current_count - baseline,
                "formal_entry_id": (row_d or {}).get("formal_entry_id"),
                "linked_entry": linked,
            },
            "refuse_draft": draft,
            "adjudicated_at": (row_d or {}).get("adjudicated_at"),
            "adjudicator": (row_d or {}).get("adjudicator"),
            "adjudication_note": (row_d or {}).get("adjudication_note"),
        }
        detail["consistency"] = self._consistency(detail)
        detail["surfaces"] = self._surfaces(detail)
        return detail

    def poll(self, case_id: str = CASE_ID) -> dict[str, Any]:
        """高压轮询热路径：稳态下只读进程镜像 + 缓存分析，零数据库写入。"""
        case_def = get_case(case_id)
        if case_def is None:
            raise WrapError("unknown_wrap_case", f"unknown wrap case: {case_id}", 404)
        analysis = analyze_cached(case_def["stream_hex"])
        m = self._mirror_get(case_id)
        return {
            "ok": True,
            "case_id": case_id,
            "policy": POLICY_ID,
            "state": m["state"],
            "arrived": m["arrived"],
            "reading": analysis["reading"],
            "wrap_detected": bool(analysis["wrap_detected"]),
            # 恒 False：回绕声称在任何轮询读法下都不允许并入确认窗
            "merge_allowed": False,
            "claim_matches_buffer": bool(analysis["claim"]["matches_buffer"]),
            "window_added": m["window_added"],
            "formal_entry_id": m["formal_entry_id"],
            "refuse_id": m["refuse_id"],
        }

    # ------------------------------------------------------------------ #
    # 写模型：到达（草稿）
    # ------------------------------------------------------------------ #
    def arrive(
        self,
        *,
        case_id: str | None = None,
        stream_hex: str | None = None,
        actor: str = "cut-04-probe",
    ) -> dict[str, Any]:
        case_def: dict[str, Any] | None = None
        if case_id:
            case_def = get_case(case_id)
            if case_def is None and not stream_hex:
                raise WrapError("unknown_wrap_case", f"unknown wrap case: {case_id}", 404)
            cid = case_id
        else:
            cid = None

        if stream_hex is not None:
            try:
                stream = _parse_hex(stream_hex)
            except ValueError as exc:
                raise WrapError("bad_hex", "frame_hex 不是合法十六进制") from exc
            analysis = analyze_stream(stream)
            if not analysis.get("wrap_detected"):
                return {
                    "ok": True,
                    "wrap_detected": False,
                    "case_id": analysis.get("case_id") or cid,
                    "state": "clear",
                    "analysis": analysis,
                    "window_added": 0,
                    "formal_delta": 0,
                    "consistency": {"consistent": True, "checks": []},
                }
            detected_cid = analysis["case_id"] or CASE_ID
            if cid is None:
                cid = detected_cid
            if case_def is None:
                case_def = get_case(cid) or self._ad_hoc_case(cid, analysis)
            stream_for_store = stream.hex()
        else:
            assert case_def is not None
            cid = case_def["case_id"]
            stream_for_store = case_def["stream_hex"]
            analysis = analyze_cached(stream_for_store)

        if not analysis.get("wrap_detected"):
            return {
                "ok": True,
                "wrap_detected": False,
                "case_id": cid,
                "state": "clear",
                "analysis": analysis,
                "window_added": 0,
                "formal_delta": 0,
                "consistency": {"consistent": True, "checks": []},
            }

        berth_id = int(case_def.get("berth_id") or analysis["header"]["berth_id"] or 1)
        lane = case_def.get("lane") or "北岸干线"
        hoist_label = case_def.get("hoist_label") or f"HOIST-WRAP-{cid[-2:]}"
        legal = analysis.get("legal_segment") or {}
        claim = analysis.get("claim") or {}
        buffer_info = analysis.get("buffer") or {}
        reason_text = (
            f"{cid} 填充回绕声称 {claim.get('raw_hex')} "
            f"(u8={claim.get('u8')}, i8={claim.get('signed_i8')} 反向长度) "
            f"与缓冲 {buffer_info.get('declared_len')}B 对不上；"
            "回绕填充不是新吊具段，草稿待裁定，确认窗零增"
        )
        draft_key = f"wrap-draft:{cid}"

        conn = _connect_write()
        created_case = False
        created_draft = False
        try:
            conn.execute("BEGIN IMMEDIATE")
            baseline = conn.execute(
                "SELECT COUNT(*) AS c FROM formal_hoist_entries WHERE berth_id = ?",
                (berth_id,),
            ).fetchone()["c"]

            existing = conn.execute(
                "SELECT case_id FROM wrap_window_cases WHERE case_id = ?", (cid,)
            ).fetchone()
            if existing is None:
                cur = conn.execute(
                    """
                    INSERT INTO wrap_window_cases
                        (case_id, cut_id, sample_id, berth_id, lane, policy, reading,
                         claim_value, claim_signed, buffer_len, mismatch, analysis_json,
                         stream_hex, legal_segment_hex, legal_payload_hex, state,
                         window_added, baseline_formal_count, created_by)
                    VALUES (?, 4, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, 'held', 0, ?, ?)
                    """,
                    (
                        cid,
                        cid,
                        berth_id,
                        lane,
                        POLICY_ID,
                        analysis["reading"],
                        claim.get("u8"),
                        claim.get("signed_i8"),
                        buffer_info.get("declared_len"),
                        json.dumps(analysis, ensure_ascii=False),
                        stream_for_store,
                        legal.get("frame_hex", ""),
                        legal.get("payload_hex", ""),
                        baseline,
                        actor,
                    ),
                )
                created_case = cur.rowcount > 0

            cur_draft = conn.execute(
                """
                INSERT INTO refuse_frames
                    (source, frame_hex, reason_code, reason_text, status, case_id,
                     draft_key, legal_hex)
                VALUES (?, ?, ?, ?, 'draft', ?, ?, ?)
                ON CONFLICT(draft_key) DO NOTHING
                """,
                (
                    f"wrap:{cid}",
                    stream_for_store,
                    REASON_CODE,
                    reason_text,
                    cid,
                    draft_key,
                    legal.get("payload_hex", ""),
                ),
            )
            created_draft = cur_draft.rowcount > 0

            draft_row = conn.execute(
                "SELECT id FROM refuse_frames WHERE draft_key = ?", (draft_key,)
            ).fetchone()
            refuse_id = draft_row["id"] if draft_row else None
            if refuse_id:
                conn.execute(
                    "UPDATE wrap_window_cases SET refuse_id = ? WHERE case_id = ? AND refuse_id IS NULL",
                    (refuse_id, cid),
                )

            if created_case:
                conn.execute(
                    "INSERT INTO hoist_audit (action, detail, actor) VALUES ('wrap_arrive', ?, ?)",
                    (
                        f"{cid} arrive reading={analysis['reading']} "
                        f"baseline_formal={baseline} draft_refuse={refuse_id}",
                        actor,
                    ),
                )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

        # 以库为准刷新进程镜像（重复到达时案件可能已被裁定为终态）
        self._mirror_load(cid)
        detail = self.get_case(cid)
        detail["arrival"] = {
            "created_case": created_case,
            "created_draft": created_draft,
            "draft_key": draft_key,
            "window_added_at_arrival": 0,
            "formal_delta_at_arrival": 0,
        }
        detail["ok"] = True
        return detail

    # ------------------------------------------------------------------ #
    # 写模型：裁定（幂等、 exactly-once 保留合法段）
    # ------------------------------------------------------------------ #
    def adjudicate(
        self, *, case_id: str, decision: str, actor: str = "quay01", note: str | None = None
    ) -> dict[str, Any]:
        if decision not in (DECISION_RETAIN, DECISION_REJECT):
            raise WrapError("bad_decision", "decision 必须是 retain_legal 或 reject", 422)
        case_def = get_case(case_id)
        if case_def is None:
            raise WrapError("unknown_wrap_case", f"unknown wrap case: {case_id}", 404)

        conn = _connect_write()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM wrap_window_cases WHERE case_id = ?", (case_id,)
            ).fetchone()
            if row is None:
                conn.rollback()
                raise WrapError("case_not_arrived", f"{case_id} 尚未到达，不能裁定", 409)
            row_d = dict(row)

            # 幂等：已裁定的案件直接回读既有结局，绝不二次写册
            if row_d["state"] == STATE_LEGAL:
                linked = conn.execute(
                    "SELECT sequence_no, payload_hex FROM formal_hoist_entries WHERE id = ?",
                    (row_d["formal_entry_id"],),
                ).fetchone()
                conn.commit()
                self._mirror_put(
                    case_id, state=STATE_LEGAL, window_added=row_d["window_added"],
                    formal_entry_id=row_d["formal_entry_id"],
                    refuse_id=row_d.get("refuse_id"), arrived=True,
                )
                return {
                    "ok": True,
                    "idempotent": True,
                    "case_id": case_id,
                    "policy": POLICY_ID,
                    "state": STATE_LEGAL,
                    "decision": DECISION_RETAIN,
                    "window_added": row_d["window_added"],
                    "formal_entry_id": row_d["formal_entry_id"],
                    "sequence_no": linked["sequence_no"] if linked else None,
                    "legal_payload_hex": row_d["legal_payload_hex"],
                    "retained_segments": 1,
                    "message": "已裁定保留过合法段，重复裁定不重复写册",
                }
            if row_d["state"] == STATE_REJECTED:
                conn.commit()
                self._mirror_put(
                    case_id, state=STATE_REJECTED, window_added=0,
                    formal_entry_id=None, refuse_id=row_d.get("refuse_id"), arrived=True,
                )
                return {
                    "ok": False,
                    "idempotent": True,
                    "case_id": case_id,
                    "state": STATE_REJECTED,
                    "decision": DECISION_REJECT,
                    "error": "case_already_rejected",
                    "message": "该回绕案件已驳回，口径终态不可改口",
                }

            analysis = json.loads(row_d["analysis_json"])
            legal = analysis.get("legal_segment") or {}

            if decision == DECISION_REJECT:
                conn.execute(
                    """
                    UPDATE wrap_window_cases
                       SET state = ?, adjudicated_at = datetime('now'),
                           adjudicator = ?, adjudication_note = ?, window_added = 0
                     WHERE case_id = ? AND state = 'held'
                    """,
                    (STATE_REJECTED, actor, note or "裁定驳回：回绕段不得升册", case_id),
                )
                if row_d.get("refuse_id"):
                    conn.execute(
                        "UPDATE refuse_frames SET status = 'rejected' WHERE id = ?",
                        (row_d["refuse_id"],),
                    )
                conn.execute(
                    "INSERT INTO hoist_audit (action, detail, actor) VALUES ('wrap_adjudicate', ?, ?)",
                    (f"{case_id} reject by {actor}", actor),
                )
                conn.commit()
                self._mirror_put(
                    case_id, state=STATE_REJECTED, window_added=0,
                    formal_entry_id=None, refuse_id=row_d.get("refuse_id"), arrived=True,
                )
                return {
                    "ok": True,
                    "idempotent": False,
                    "case_id": case_id,
                    "policy": POLICY_ID,
                    "state": STATE_REJECTED,
                    "decision": DECISION_REJECT,
                    "window_added": 0,
                    "retained_segments": 0,
                }

            # —— retain_legal：先复核合法段确实可往返且与 canonical 分析一致 ——
            from cobsquay.stuffing.cobs import unwrap_telemetry_cobs_slip

            frame_hex = legal.get("frame_hex") or row_d.get("legal_segment_hex") or ""
            try:
                frame_bytes = bytes.fromhex(frame_hex)
            except ValueError:
                conn.rollback()
                raise WrapError("legal_segment_bad_hex", "合法段帧十六进制非法", 409)
            plain, err = unwrap_telemetry_cobs_slip(frame_bytes)
            if err is not None or plain.hex() != (row_d.get("legal_payload_hex") or ""):
                conn.rollback()
                raise WrapError(
                    "legal_segment_invalid",
                    f"裁定保留前复核失败: {err or 'payload mismatch'}",
                    409,
                )

            version_id = int(case_def.get("frame_version_id") or 1)
            ver = conn.execute(
                "SELECT id, label FROM frame_versions WHERE id = ? AND registered = 1",
                (version_id,),
            ).fetchone()
            if ver is None:
                conn.rollback()
                raise WrapError("version_unregistered", f"帧版本 {version_id} 未登记", 409)

            berth_id = row_d["berth_id"]
            hoist_label = case_def.get("hoist_label") or f"HOIST-WRAP-{case_id[-2:]}"
            payload_hex = plain.hex()
            preview = hex_preview(plain, 32)
            seq = BerthService(conn).next_sequence(berth_id)

            feed_cur = conn.execute(
                """
                INSERT INTO telemetry_feeds
                    (berth_id, hoist_label, raw_hex, payload_preview, stuffed_hex, created_by)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (berth_id, hoist_label, payload_hex, preview, frame_hex, actor),
            )
            feed_id = feed_cur.lastrowid

            formal_cur = conn.execute(
                """
                INSERT INTO formal_hoist_entries
                    (feed_id, berth_id, hoist_label, sequence_no, payload_hex, frame_version_id)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (feed_id, berth_id, hoist_label, seq, payload_hex, version_id),
            )
            entry_id = formal_cur.lastrowid

            ruling_note = note or (
                f"裁定保留未回绕合法吊具段 {payload_hex}（{hoist_label}）seq={seq}；"
                "回绕填充段不计吊次"
            )
            conn.execute(
                """
                UPDATE wrap_window_cases
                   SET state = ?, window_added = 1, formal_entry_id = ?,
                       adjudicated_at = datetime('now'), adjudicator = ?,
                       adjudication_note = ?
                 WHERE case_id = ? AND state = 'held'
                """,
                (STATE_LEGAL, entry_id, actor, ruling_note, case_id),
            )
            if row_d.get("refuse_id"):
                conn.execute(
                    """
                    UPDATE refuse_frames
                       SET status = 'adjudicated_legal', legal_hex = ?,
                           reason_text = reason_text || ?
                     WHERE id = ?
                    """,
                    (payload_hex, f"｜裁定保留合法段 seq={seq} entry={entry_id}", row_d["refuse_id"]),
                )
            conn.execute(
                "INSERT INTO hoist_audit (action, detail, actor) VALUES ('wrap_adjudicate', ?, ?)",
                (
                    f"{case_id} retain_legal feed={feed_id} entry={entry_id} seq={seq} "
                    f"payload={payload_hex} by {actor}",
                    actor,
                ),
            )
            conn.commit()
        except WrapError:
            raise
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

        self._mirror_put(
            case_id, state=STATE_LEGAL, window_added=1, formal_entry_id=entry_id,
            refuse_id=row_d.get("refuse_id"), arrived=True,
        )
        return {
            "ok": True,
            "idempotent": False,
            "case_id": case_id,
            "policy": POLICY_ID,
            "state": STATE_LEGAL,
            "decision": DECISION_RETAIN,
            "feed_id": feed_id,
            "formal_entry_id": entry_id,
            "sequence_no": seq,
            "legal_payload_hex": payload_hex,
            "legal_frame_hex": frame_hex,
            "window_added": 1,
            "retained_segments": 1,
            "message": "裁定完成：仅未回绕合法吊具段保留一次，回绕段未并窗",
        }

    # ------------------------------------------------------------------ #
    # 同源一致性
    # ------------------------------------------------------------------ #
    def _consistency_simple(
        self, case_def: dict[str, Any] | None, row: dict[str, Any] | None, analysis: dict[str, Any] | None
    ) -> bool:
        if analysis and analysis.get("wrap_detected"):
            if analysis["decision"].get("merge_allowed") is not False:
                return False
        if row is None:
            return True  # 尚未到达，目录样本自身裁定自洽即可
        if row["state"] == STATE_HELD:
            return (row.get("window_added") or 0) == 0 and not row.get("formal_entry_id")
        if row["state"] == STATE_LEGAL:
            return (
                (row.get("window_added") or 0) == 1
                and bool(row.get("formal_entry_id"))
                and bool(row.get("refuse_id"))
            )
        if row["state"] == STATE_REJECTED:
            return (row.get("window_added") or 0) == 0 and not row.get("formal_entry_id")
        return False

    def _surfaces(self, detail: dict[str, Any]) -> dict[str, Any]:
        a = detail.get("analysis") or {}
        ledger = detail.get("ledger") or {}
        draft = detail.get("refuse_draft")
        return {
            "wrap_claim_surface": {
                "name": "回绕声称面",
                "source": "wrap.analyzer.analyze_stream -> wrap_window_cases.analysis_json",
                "reading": a.get("reading"),
                "wrap_detected": bool(a.get("wrap_detected")),
                "claim_matches_buffer": bool((a.get("claim") or {}).get("matches_buffer")),
                "canonical_only": True,
            },
            "confirmation_window_surface": {
                "name": "确认窗并入面",
                "source": "wrap_window_cases.state / window_added",
                "state": detail.get("state"),
                "window_added": detail.get("window_added"),
                "merge_allowed": False if a.get("wrap_detected") else True,
            },
            "ledger_outside_surface": {
                "name": "册外静默面（拒帧廊草稿 + 正式册）",
                "source": "refuse_frames(status/draft_key) + formal_hoist_entries",
                "refuse_draft_status": (draft or {}).get("status") if draft else None,
                "refuse_id": (draft or {}).get("id") if draft else None,
                "ledger_baseline": ledger.get("baseline_count"),
                "ledger_current": ledger.get("current_count"),
                "ledger_delta": ledger.get("delta"),
                "formal_entry_id": ledger.get("formal_entry_id"),
            },
        }

    def _consistency(self, detail: dict[str, Any]) -> dict[str, Any]:
        checks: list[dict[str, Any]] = []
        a = detail.get("analysis") or {}
        state = detail.get("state")
        ledger = detail.get("ledger") or {}
        draft = detail.get("refuse_draft") or {}

        checks.append(
            {
                "name": "claim_canonical_no_merge",
                "ok": bool(a.get("wrap_detected"))
                and a.get("reading") == "wrap_reverse_length"
                and a["decision"].get("merge_allowed") is False,
                "detail": "回绕声称必须被唯一 canonical 读法识别且裁定禁并",
            }
        )
        if state in (STATE_AWAITING, STATE_HELD):
            checks.append(
                {
                    "name": "window_zero_at_arrival",
                    "ok": detail.get("window_added") == 0,
                    "detail": "到达/待裁定阶段确认窗零增",
                }
            )
            checks.append(
                {
                    "name": "ledger_zero_at_arrival",
                    "ok": (ledger.get("delta") or 0) == 0 and not ledger.get("formal_entry_id"),
                    "detail": "到达/待裁定阶段正式吊次册相对基线零增",
                }
            )
            if state == STATE_HELD:
                checks.append(
                    {
                        "name": "draft_visible_in_refuse_corridor",
                        "ok": draft.get("status") == "draft",
                        "detail": "回绕段必须以草稿进入拒帧廊（册外不得静默）",
                    }
                )
        elif state == STATE_LEGAL:
            linked = ledger.get("linked_entry") or {}
            legal_payload = (a.get("legal_segment") or {}).get("payload_hex")
            checks.append(
                {
                    "name": "window_keeps_only_legal_once",
                    "ok": detail.get("window_added") == 1,
                    "detail": "裁定后确认窗只保留 1 个未回绕合法吊具段",
                }
            )
            checks.append(
                {
                    "name": "formal_entry_matches_legal_segment",
                    "ok": bool(linked)
                    and linked.get("payload_hex") == legal_payload
                    and linked.get("id") == ledger.get("formal_entry_id"),
                    "detail": "正式册新行载荷必须等于 canonical 合法段，回绕字节不成吊次",
                }
            )
            checks.append(
                {
                    "name": "refuse_draft_adjudicated",
                    "ok": draft.get("status") == STATE_LEGAL,
                    "detail": "拒帧廊草稿状态须与裁定终态同源",
                }
            )
        elif state == STATE_REJECTED:
            checks.append(
                {
                    "name": "rejected_keeps_zero",
                    "ok": detail.get("window_added") == 0 and not ledger.get("formal_entry_id"),
                    "detail": "驳回终态确认窗与册面均零增",
                }
            )
            checks.append(
                {"name": "refuse_draft_rejected", "ok": draft.get("status") == STATE_REJECTED,
                 "detail": "拒帧廊草稿须标记已驳回"}
            )
        consistent = all(c["ok"] for c in checks)
        return {"consistent": consistent, "checks": checks}

    @staticmethod
    def _ad_hoc_case(cid: str, analysis: dict[str, Any]) -> dict[str, Any]:
        header = analysis.get("header") or {}
        return {
            "case_id": cid,
            "cut_id": 4,
            "title": f"内联回绕样本 {cid}",
            "berth_id": header.get("berth_id", 1),
            "lane": "北岸干线",
            "berth_code": "B-A1",
            "hoist_label": f"HOIST-WRAP-{str(cid)[-2:]}",
            "frame_version_id": 1,
            "stream_hex": "",
            "oracle": {},
        }
