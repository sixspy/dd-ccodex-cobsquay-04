"""刀4 纯字节分析：填充回绕声称 vs 缓冲，唯一 canonical 读法。

复现样本 ``QY-STUFF-WRAP-04``（北岸干线，泊位 B-A1）使用 QY-FW-1
「填充确认窗记录」承载一串待确认的填充窗字节：

    偏移  长度  字段                 样本值
    0     2     magic                ``51 59`` ("QY")
    2     1     schema_version       ``01``
    3     1     case_no              ``04``
    4     1     berth_id             ``01`` (B-A1 北岸干线)
    5     1     flags                bit0=1：声称来自回绕计数器
    6     1     claim_width          ``08``（长度计数器位宽，模 256）
    7     1     claim_raw            ``FF``（回绕声称字节）
    8     1     buffer_len           ``19`` = 25
    9     N     buffer               合法 COBS+SLIP 吊具帧(15B) + 回绕填充尾(10B)

回绕机理：8 位填充字节计数器绕回后，声称字节为 ``0xFF``——按无符号正向
读是 255（远超 25B 缓冲，声称与缓冲对不上）；按有符号反向读是 -1
（「反向长度」，方向向后，不能作为前向确认窗的段边界）。

关键定性（任务口径）：**填充绕回去不是新的一段吊具数据**。缓冲前缀里
那帧可完整往返的 COBS+SLIP 帧才是「未回绕的合法吊具段」；``claim_raw``
与填充尾只描述回绕事件本身，任何读法都不得把它并成新吊次。

本模块不 import 服务层、不碰数据库，可被 cut handler、HTTP 服务、
压测脚本与测试直接复用；所有展示面都消费这里产出的同一份 dict。
"""

from __future__ import annotations

from functools import lru_cache
from typing import Any

from cobsquay.stuffing.cobs import unwrap_telemetry_cobs_slip
from cobsquay.stuffing.slip import END_BYTE, hex_preview

CASE_ID = "QY-STUFF-WRAP-04"
CUT_ID = 4
REASON_CODE = "stuff_wrap_reverse_length"

MAGIC = b"QY"
SCHEMA_VERSION = 1
HEADER_LEN = 9

READING_WRAP_REVERSE = "wrap_reverse_length"
READING_CLEAR = "clear"


def extract_first_slip_frame(buf: bytes) -> tuple[bytes | None, int]:
    """从缓冲偏移 0 起取第一帧完整 SLIP 帧。

    返回 ``(帧字节(含首尾 END), 闭合 END 在 buf 中的下标)``；
    若起始不是 END 或找不到闭合 END，返回 ``(None, -1)``。
    转义对（``DB DC`` / ``DB DD``）整体跳过，不会把转义后的 END
    误判为帧界。
    """
    if not buf or buf[0] != END_BYTE:
        return None, -1
    i = 1
    n = len(buf)
    while i < n:
        b = buf[i]
        if b == 0xDB:  # ESC：转义对占两字节
            i += 2
            continue
        if b == END_BYTE:
            return bytes(buf[: i + 1]), i
        i += 1
    return None, -1


def _claim_readings(claim_raw: int, width: int, buffer_len: int, tail_len: int) -> dict[str, Any]:
    modulus = 1 << max(1, min(width, 16))
    claim_u = claim_raw & (modulus - 1)
    half = modulus // 2
    claim_signed = claim_u - modulus if claim_u >= half else claim_u

    u8_overrun_buffer = claim_u > buffer_len
    u8_overrun_tail = claim_u > tail_len
    is_reverse = claim_signed < 0

    return {
        "claim_raw_hex": f"{claim_raw:02x}",
        "claim_raw_u8": claim_raw,
        "claim_width": width,
        "modulus": modulus,
        "u8_forward": {
            "code": "u8_forward_span",
            "value": claim_u,
            "direction": "forward",
            "accepted": False,
            "overruns_buffer": u8_overrun_buffer,
            "overruns_tail": u8_overrun_tail,
            "reason": (
                f"把回绕低字节 {claim_raw:#04x} 当作正向 {claim_u} 字节段长，"
                f"超过缓冲 {buffer_len}B（填充尾仅 {tail_len}B），声称与缓冲对不上"
            ),
        },
        "i8_reverse": {
            "code": "i8_reverse_delta",
            "value": claim_signed,
            "direction": "backward",
            "accepted": False,
            "is_negative": is_reverse,
            "reason": (
                f"按 {width} 位有符号读法得到反向长度 {claim_signed}，"
                "方向向后，不能充当确认窗前向段边界"
            ),
        },
        "canonical": {
            "code": READING_WRAP_REVERSE,
            "accepted": True,
            "summary": "回绕声称（无符号越界 + 有符号反向）与缓冲不一致，判定填充回绕",
        },
    }


def analyze_stream(stream: bytes) -> dict[str, Any]:
    """解析一条填充窗字节流，返回三表面共用的 canonical 裁定。

    永不抛异常：畸形输入以 ``ok=False`` / ``errors`` 表达，便于 HTTP
    层与拒帧廊直接落账。
    """
    stream = bytes(stream or b"")
    result: dict[str, Any] = {
        "ok": True,
        "wrap_detected": False,
        "reading": READING_CLEAR,
        "case_id": None,
        "length": len(stream),
        "errors": [],
        "header": None,
        "claim": None,
        "buffer": None,
        "legal_segment": None,
        "readings": None,
        "mismatches": [],
        "decision": {
            "merge_allowed": True,
            "policy": None,
            "arrival_window_added": 0,
            "arrival_formal_delta": 0,
        },
    }

    if len(stream) < HEADER_LEN:
        result["ok"] = False
        result["errors"].append(f"record_truncated: need >= {HEADER_LEN} header bytes, got {len(stream)}")
        return result
    if stream[:2] != MAGIC:
        result["kind"] = "not_qy_fill_window"
        return result

    version = stream[2]
    case_no = stream[3]
    berth_id = stream[4]
    flags = stream[5]
    claim_width = stream[6]
    claim_raw = stream[7]
    buffer_len = stream[8]

    header = {
        "magic_hex": stream[:2].hex(),
        "magic_text": MAGIC.decode("ascii"),
        "schema_version": version,
        "case_no": case_no,
        "berth_id": berth_id,
        "flags": flags,
        "wrap_flag": bool(flags & 0x01),
        "claim_width": claim_width,
        "claim_raw_hex": f"{claim_raw:02x}",
        "buffer_len_declared": buffer_len,
    }
    result["header"] = header
    result["case_id"] = CASE_ID if case_no == 4 else f"QY-STUFF-WRAP-{case_no:02d}"

    buffer = stream[HEADER_LEN : HEADER_LEN + buffer_len]
    buffer_truncated = len(buffer) < buffer_len
    buffer_info: dict[str, Any] = {
        "declared_len": buffer_len,
        "actual_len": len(buffer),
        "truncated": buffer_truncated,
    }
    if buffer_truncated:
        result["ok"] = False
        result["errors"].append(
            f"buffer_truncated: declared {buffer_len}B but only {len(buffer)}B present"
        )

    frame, close_idx = extract_first_slip_frame(buffer)
    legal: dict[str, Any] = {
        "found": frame is not None,
        "frame_hex": frame.hex() if frame else "",
        "frame_len": len(frame) if frame else 0,
        "offset": 0 if frame else None,
        "close_index_in_buffer": close_idx,
        "payload_hex": "",
        "payload_preview": "",
        "payload_text": "",
        "valid": False,
        "decode_error": None,
    }
    tail = b""
    if frame is not None:
        plain, err = unwrap_telemetry_cobs_slip(frame)
        if err is None:
            legal["valid"] = True
            legal["payload_hex"] = plain.hex()
            legal["payload_preview"] = hex_preview(plain, 32)
            try:
                legal["payload_text"] = plain.decode("utf-8")
            except UnicodeDecodeError:
                legal["payload_text"] = ""
        else:
            legal["decode_error"] = err
        tail = buffer[close_idx + 1 :]
    buffer_info["legal_frame_len"] = legal["frame_len"]
    buffer_info["wrap_tail_len"] = len(tail)
    buffer_info["wrap_tail_hex"] = tail.hex()
    result["buffer"] = buffer_info
    result["legal_segment"] = legal

    readings = _claim_readings(claim_raw, claim_width, buffer_len, len(tail))
    result["readings"] = readings
    result["claim"] = {
        "raw_hex": readings["claim_raw_hex"],
        "u8": readings["claim_raw_u8"],
        "signed_i8": readings["i8_reverse"]["value"],
        "direction": "backward" if readings["i8_reverse"]["is_negative"] else "forward",
        "matches_buffer": False,
    }

    mismatches: list[str] = []
    u8r = readings["u8_forward"]
    i8r = readings["i8_reverse"]
    if u8r["overruns_buffer"]:
        mismatches.append(
            f"claim_u8={u8r['value']} > buffer_len={buffer_len}（回绕声称与缓冲对不上）"
        )
    if i8r["is_negative"]:
        mismatches.append(f"claim_signed={i8r['value']} 为反向长度（绕回去的填充计数，非新吊具段）")
    if header["wrap_flag"] and claim_raw >= (1 << max(1, claim_width) // 2):
        mismatches.append(f"flags.wrap=1 且声称高位为 1（{claim_raw:#04x}），计数器已绕回")
    if buffer_truncated:
        mismatches.append("缓冲本身截断")
    result["mismatches"] = mismatches

    wrap_detected = bool(mismatches) and (u8r["overruns_buffer"] or i8r["is_negative"])
    result["wrap_detected"] = wrap_detected
    if wrap_detected:
        result["reading"] = READING_WRAP_REVERSE
        result["claim"]["matches_buffer"] = False
        result["decision"] = {
            "merge_allowed": False,
            "policy": "B_draft_adjudicate",
            "arrival_window_added": 0,
            "arrival_formal_delta": 0,
            "route": "refuse_draft_then_adjudicate",
            "retainable_legal_segment": bool(legal["valid"]),
        }
    else:
        result["reading"] = READING_CLEAR
        result["claim"]["matches_buffer"] = not mismatches
        result["decision"] = {
            "merge_allowed": True,
            "policy": None,
            "arrival_window_added": 0,
            "arrival_formal_delta": 0,
            "route": "none",
            "retainable_legal_segment": bool(legal["valid"]),
        }
    return result


@lru_cache(maxsize=64)
def analyze_cached(stream_hex: str) -> dict[str, Any]:
    """对不可变样本的十六进制串做缓存解析（高压轮询热路径用）。"""
    return analyze_stream(bytes.fromhex(stream_hex))
