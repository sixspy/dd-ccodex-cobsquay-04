#!/usr/bin/env python3
"""生成 fixtures/wrap_cases.json —— QY-STUFF-WRAP-04 复现样本。

字节全部由主链路真实编码器（COBS -> SLIP）与 QY-FW-1 记录布局构造，
不手写“看起来像”的 hex；生成后立即用 wrap.analyzer 自检，断言
canonical 裁定与预期 oracle 一致，否则退出非零。

用法：
    python scripts/build_wrap_fixture.py
（脚本会自行把 backend/ 加入 sys.path，也可配合 PYTHONPATH=backend。）
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from cobsquay.stuffing.cobs import wrap_telemetry_cobs_slip  # noqa: E402
from cobsquay.wrap.analyzer import (  # noqa: E402
    CASE_ID,
    READING_WRAP_REVERSE,
    analyze_stream,
)
from cobsquay.wrap import POLICY_ID, POLICY_LABEL  # noqa: E402

FIXTURE_OUT = ROOT / "fixtures" / "wrap_cases.json"

# 未回绕的合法吊具段：一条可完整往返的 COBS+SLIP 帧，载荷即吊具标识。
LEGAL_LABEL = "HOIST-QY-04"
LEGAL_PAYLOAD = LEGAL_LABEL.encode("utf-8")

# 回绕声称字节：8 位填充计数器绕回后的低字节。
# u8 正向读法 = 255（超出 25B 缓冲）；i8 反向读法 = -1（反向长度）。
CLAIM_RAW = 0xFF
CLAIM_WIDTH = 8
FLAGS_WRAP_REVERSE = 0x01
BERTH_ID = 1
CASE_NO = 4

# 回绕填充尾：三组 SLIP 转义对（DB DD = 字面 ESC 的填充字节）+
# 两次回绕声称回声 FF + 一个裸 END 与 0x00，共 10B，不属于任何吊具段。
WRAP_TAIL = bytes(
    [
        0xDB, 0xDD,
        0xDB, 0xDD,
        0xDB, 0xDD,
        CLAIM_RAW, CLAIM_RAW,
        0xC0, 0x00,
    ]
)


def build_stream() -> tuple[bytes, bytes]:
    legal_frame = wrap_telemetry_cobs_slip(LEGAL_PAYLOAD)
    buffer = legal_frame + WRAP_TAIL
    header = bytes(
        [
            ord("Q"), ord("Y"),
            0x01,              # QY-FW-1 schema
            CASE_NO,
            BERTH_ID,
            FLAGS_WRAP_REVERSE,
            CLAIM_WIDTH,
            CLAIM_RAW,
            len(buffer),       # buffer_len = 25
        ]
    )
    return header + buffer, legal_frame


def main() -> int:
    stream, legal_frame = build_stream()
    analysis = analyze_stream(stream)

    # —— 生成即自检：字节构造必须真的触发 canonical 回绕裁定 ——
    assert analysis["wrap_detected"] is True, analysis
    assert analysis["reading"] == READING_WRAP_REVERSE, analysis["reading"]
    assert analysis["case_id"] == CASE_ID
    assert analysis["decision"]["merge_allowed"] is False
    legal = analysis["legal_segment"]
    assert legal["valid"] is True, legal["decode_error"]
    assert legal["payload_hex"] == LEGAL_PAYLOAD.hex()
    assert legal["frame_hex"] == legal_frame.hex()
    assert analysis["claim"]["u8"] == 255
    assert analysis["claim"]["signed_i8"] == -1
    assert analysis["buffer"]["declared_len"] == len(legal_frame) + len(WRAP_TAIL)

    fixture = {
        "policy": POLICY_ID,
        "policy_label": POLICY_LABEL,
        "generated_by": "scripts/build_wrap_fixture.py",
        "cases": [
            {
                "case_id": CASE_ID,
                "cut_id": 4,
                "title": "北岸干线 · 填充字节数回绕声称反向长度",
                "berth_id": BERTH_ID,
                "lane": "北岸干线",
                "berth_code": "B-A1",
                "hoist_label": LEGAL_LABEL,
                "frame_version_id": 1,
                "stream_format": "QY-FW-1",
                "stream_hex": stream.hex(),
                "description": (
                    "填充字节计数器绕回，声称字节 FF 被读成反向长度 -1 / "
                    "正向 255，与 25 字节缓冲对不上；回绕部分不是新吊具数据，"
                    "缓冲前缀的合法 COBS+SLIP 帧是裁定后唯一可保留段。"
                ),
                "oracle": {
                    "claim_raw_hex": f"{CLAIM_RAW:02x}",
                    "claim_u8": 255,
                    "claim_i8": -1,
                    "claim_direction": "backward",
                    "buffer_len": len(legal_frame) + len(WRAP_TAIL),
                    "legal_frame_hex": legal_frame.hex(),
                    "legal_payload_hex": LEGAL_PAYLOAD.hex(),
                    "legal_payload_text": LEGAL_LABEL,
                    "wrap_tail_len": len(WRAP_TAIL),
                    "reading": READING_WRAP_REVERSE,
                    "arrival": {"state": "held", "window_added": 0, "formal_delta": 0},
                    "after_retain": {
                        "state": "adjudicated_legal",
                        "window_added": 1,
                        "formal_delta": 1,
                        "retained_segments": 1,
                    },
                },
            }
        ],
    }

    FIXTURE_OUT.write_text(
        json.dumps(fixture, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"WROTE {FIXTURE_OUT}")
    print(f"stream_len={len(stream)} stream_hex={stream.hex()}")
    print(f"legal_frame={legal_frame.hex()} payload={LEGAL_PAYLOAD.hex()}")
    print("SELF-CHECK PASS: canonical wrap verdict matches oracle")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
