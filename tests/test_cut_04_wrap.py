"""cobsquay-04 / QY-STUFF-WRAP-04 专项测试。

覆盖当班唯一口径（乙路径 B_draft_adjudicate）：
* 纯分析器：回绕声称（u8=255 / i8=-1）与缓冲对不上，canonical 禁并；
* 到达即双零：确认窗零增、正式册零增，回绕段进拒帧廊草稿；
* 裁定后幂等：只保留未回绕合法吊具段一次，三处表面同源一致；
* 争用：并发到达/并发裁定不可能两路读法同时并窗；
* 高压轮询延迟护栏与静态页面资源。
"""

from __future__ import annotations

import concurrent.futures
import time

import pytest
from fastapi.testclient import TestClient

from cobsquay import db
from cobsquay.app import create_app
from cobsquay.wrap.analyzer import CASE_ID, analyze_stream
from cobsquay.wrap.budget import latency_summary
from cobsquay.wrap.catalog import get_case
from cobsquay.wrap.service import WrapWindowService

CASE_DEF = get_case(CASE_ID)
STREAM_HEX = CASE_DEF["stream_hex"]
ORACLE = CASE_DEF["oracle"]
LEGAL_PAYLOAD = ORACLE["legal_payload_hex"]


def _client_headers() -> tuple[TestClient, dict[str, str]]:
    client = TestClient(create_app())
    res = client.post(
        "/api/auth/login", json={"username": "quay01", "password": "quay01"}
    )
    assert res.status_code == 200, res.text
    return client, {"Authorization": "Bearer " + res.json()["token"]}


# --------------------------------------------------------------------------- #
# 1. 纯字节分析：样本必须真的是回绕记录，且结论来自字节本身
# --------------------------------------------------------------------------- #
def test_fixture_sample_oracle():
    analysis = analyze_stream(bytes.fromhex(STREAM_HEX))
    assert analysis["ok"] is True
    assert analysis["wrap_detected"] is True
    assert analysis["reading"] == "wrap_reverse_length"
    assert analysis["case_id"] == CASE_ID
    assert analysis["claim"]["u8"] == ORACLE["claim_u8"] == 255
    assert analysis["claim"]["signed_i8"] == ORACLE["claim_i8"] == -1
    assert analysis["claim"]["direction"] == "backward"
    assert analysis["buffer"]["declared_len"] == ORACLE["buffer_len"] == 25
    legal = analysis["legal_segment"]
    assert legal["valid"] is True
    assert legal["frame_hex"] == ORACLE["legal_frame_hex"]
    assert legal["payload_hex"] == LEGAL_PAYLOAD
    assert analysis["buffer"]["wrap_tail_len"] == ORACLE["wrap_tail_len"]
    assert analysis["mismatches"]


def test_two_naive_readings_are_never_canonical():
    analysis = analyze_stream(bytes.fromhex(STREAM_HEX))
    readings = analysis["readings"]
    assert readings["u8_forward"]["accepted"] is False
    assert readings["i8_reverse"]["accepted"] is False
    assert readings["canonical"]["accepted"] is True
    assert analysis["decision"]["merge_allowed"] is False
    assert analysis["decision"]["arrival_window_added"] == 0
    assert analysis["decision"]["arrival_formal_delta"] == 0


def test_plain_valid_frame_is_not_wrap():
    from cobsquay.stuffing.cobs import wrap_telemetry_cobs_slip

    frame = wrap_telemetry_cobs_slip(b"QCARGO-112")
    analysis = analyze_stream(frame)
    assert analysis["wrap_detected"] is False
    assert analysis["reading"] == "clear"


# --------------------------------------------------------------------------- #
# 2. 口径与占位契约
# --------------------------------------------------------------------------- #
def test_policy_is_single_choice_b():
    client, headers = _client_headers()
    res = client.get("/api/wrap/policy", headers=headers)
    assert res.status_code == 200
    body = res.json()
    assert body["issue_id"] == "cobsquay-04"
    assert body["sample_case_id"] == CASE_ID
    assert body["policy"] == "B_draft_adjudicate"
    assert body["single_choice"] is True
    assert "乙" in body["policy_label"]
    assert body["poll_p99_budget_ms"] > 0


def test_bare_cut4_probe_still_pending_contract():
    client, headers = _client_headers()
    res = client.post("/api/cuts/4/probe", headers=headers, json={})
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "pending"
    assert body["writes_formal"] is False


def test_unauthenticated_wrap_rejected():
    client = TestClient(create_app())
    assert client.get("/api/wrap/cases").status_code == 401
    assert client.post("/api/wrap/poll", json={}).status_code == 401


# --------------------------------------------------------------------------- #
# 3. 到达：双零 + 拒帧廊草稿 + 三表面同源
# --------------------------------------------------------------------------- #
def test_arrive_holds_zero_and_creates_refuse_draft():
    client, headers = _client_headers()

    before = client.get(f"/api/wrap/cases/{CASE_ID}", headers=headers).json()
    assert before["state"] == "awaiting_arrival"
    assert before["consistency"]["consistent"] is True

    probe = client.post(
        "/api/cuts/4/probe", headers=headers, json={"case_id": CASE_ID}
    )
    assert probe.status_code == 200, probe.text
    p = probe.json()
    assert p["status"] == "wrap_held_draft"
    assert p["writes_formal"] is False
    assert p["merge_allowed"] is False
    assert p["window_added"] == 0
    assert p["surfaces_consistent"] is True

    detail = client.get(f"/api/wrap/cases/{CASE_ID}", headers=headers).json()
    assert detail["state"] == "held"
    assert detail["window_added"] == 0
    assert detail["ledger"]["baseline_count"] == detail["ledger"]["current_count"] == 0
    assert detail["ledger"]["delta"] == 0
    assert detail["consistency"]["consistent"] is True
    assert all(c["ok"] for c in detail["consistency"]["checks"])

    formal = client.get("/api/hoist/formal?berth_id=1", headers=headers).json()
    assert not [r for r in formal["items"] if r["hoist_label"] == "HOIST-QY-04"]

    refuse = client.get("/api/refuse/list", headers=headers).json()
    draft = [r for r in refuse["items"] if r.get("case_id") == CASE_ID]
    assert len(draft) == 1
    assert draft[0]["status"] == "draft"
    assert draft[0]["reason_code"] == "stuff_wrap_reverse_length"
    assert "回绕" in draft[0]["display_status"]

    poll = client.post("/api/wrap/poll", headers=headers, json={"case_id": CASE_ID})
    assert poll.status_code == 200
    assert poll.json()["merge_allowed"] is False
    assert poll.json()["state"] == "held"


# --------------------------------------------------------------------------- #
# 4. 裁定保留：恰好一次，三处终态同源
# --------------------------------------------------------------------------- #
def test_adjudicate_retain_writes_legal_segment_once():
    client, headers = _client_headers()
    arrive = client.post("/api/wrap/arrive", headers=headers, json={"case_id": CASE_ID})
    assert arrive.status_code == 200 and arrive.json()["state"] == "held"

    ruling = client.post(
        "/api/wrap/adjudicate",
        headers=headers,
        json={"case_id": CASE_ID, "decision": "retain_legal"},
    )
    assert ruling.status_code == 200, ruling.text
    r = ruling.json()
    assert r["ok"] is True and r["idempotent"] is False
    assert r["state"] == "adjudicated_legal"
    assert r["window_added"] == 1
    assert r["retained_segments"] == 1
    assert r["sequence_no"] == 1  # 全新测试库，北岸干线基线为空
    entry_id = r["formal_entry_id"]

    # 重复裁定：幂等，不产生第二条
    again = client.post(
        "/api/wrap/adjudicate",
        headers=headers,
        json={"case_id": CASE_ID, "decision": "retain_legal"},
    ).json()
    assert again["idempotent"] is True
    assert again["formal_entry_id"] == entry_id
    assert again["sequence_no"] == 1

    formal = client.get("/api/hoist/formal?berth_id=1", headers=headers).json()
    qy_rows = [r for r in formal["items"] if r["hoist_label"] == "HOIST-QY-04"]
    assert len(qy_rows) == 1
    assert qy_rows[0]["payload_hex"] == LEGAL_PAYLOAD
    assert qy_rows[0]["sequence_no"] == 1
    assert qy_rows[0]["version_label"] == "QUAY-v1"

    refuse = client.get("/api/refuse/list", headers=headers).json()
    draft = [r for r in refuse["items"] if r.get("case_id") == CASE_ID][0]
    assert draft["status"] == "adjudicated_legal"

    detail = client.get(f"/api/wrap/cases/{CASE_ID}", headers=headers).json()
    assert detail["state"] == "adjudicated_legal"
    assert detail["window_added"] == 1
    assert detail["ledger"]["delta"] == 1
    assert detail["consistency"]["consistent"] is True
    assert all(c["ok"] for c in detail["consistency"]["checks"])

    # 经刀4 probe 喂同一帧字节，也读到同一终态（同源入口）
    probe = client.post(
        "/api/cuts/4/probe", headers=headers, json={"frame_hex": STREAM_HEX}
    ).json()
    assert probe["wrap_detected"] is True
    assert probe["state"] == "adjudicated_legal"
    assert probe["formal_entry_id"] == entry_id
    assert probe["surfaces_consistent"] is True


def test_reject_ruling_is_terminal_and_keeps_zero():
    client, headers = _client_headers()
    client.post("/api/wrap/arrive", headers=headers, json={"case_id": CASE_ID})
    rej = client.post(
        "/api/wrap/adjudicate",
        headers=headers,
        json={"case_id": CASE_ID, "decision": "reject"},
    ).json()
    assert rej["ok"] is True and rej["state"] == "rejected"
    assert rej["window_added"] == 0

    formal = client.get("/api/hoist/formal?berth_id=1", headers=headers).json()
    assert not [r for r in formal["items"] if r["hoist_label"] == "HOIST-QY-04"]

    detail = client.get(f"/api/wrap/cases/{CASE_ID}", headers=headers).json()
    assert detail["consistency"]["consistent"] is True
    assert detail["refuse_draft"]["status"] == "rejected"

    # 终态不可改口：再想保留也被拒（口径/裁定终态不翻转）
    flip = client.post(
        "/api/wrap/adjudicate",
        headers=headers,
        json={"case_id": CASE_ID, "decision": "retain_legal"},
    ).json()
    assert flip["ok"] is False
    assert flip["error"] == "case_already_rejected"


# --------------------------------------------------------------------------- #
# 5. 争用：并发到达 / 并发裁定都只能落一个结局
# --------------------------------------------------------------------------- #
def test_concurrent_arrive_dedupes_case_and_draft():
    svc = WrapWindowService()
    with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
        results = list(
            pool.map(
                lambda _: svc.arrive(case_id=CASE_ID, actor="race"),
                range(12),
            )
        )
    assert all(r["state"] == "held" for r in results)
    with db.transaction() as conn:
        n_case = conn.execute(
            "SELECT COUNT(*) c FROM wrap_window_cases WHERE case_id=?", (CASE_ID,)
        ).fetchone()["c"]
        n_draft = conn.execute(
            "SELECT COUNT(*) c FROM refuse_frames WHERE draft_key=?",
            (f"wrap-draft:{CASE_ID}",),
        ).fetchone()["c"]
    assert n_case == 1
    assert n_draft == 1


def test_concurrent_adjudicate_merges_legal_segment_once():
    svc = WrapWindowService()
    svc.arrive(case_id=CASE_ID, actor="setup")

    def ruling(i: int) -> dict:
        return svc.adjudicate(case_id=CASE_ID, decision="retain_legal", actor=f"race-{i}")

    with concurrent.futures.ThreadPoolExecutor(max_workers=16) as pool:
        results = list(pool.map(ruling, range(16)))

    fresh = [r for r in results if not r.get("idempotent")]
    assert len(fresh) == 1, f"expected exactly one winner, got {len(fresh)}"
    entry_id = fresh[0]["formal_entry_id"]
    assert all(r.get("formal_entry_id") == entry_id for r in results)

    with db.transaction() as conn:
        rows = conn.execute(
            "SELECT id, sequence_no, payload_hex FROM formal_hoist_entries "
            "WHERE payload_hex=?",
            (LEGAL_PAYLOAD,),
        ).fetchall()
        case = conn.execute(
            "SELECT state, window_added, formal_entry_id FROM wrap_window_cases WHERE case_id=?",
            (CASE_ID,),
        ).fetchone()
    assert len(rows) == 1
    assert rows[0]["sequence_no"] == 1
    assert dict(case)["state"] == "adjudicated_legal"
    assert dict(case)["window_added"] == 1
    assert dict(case)["formal_entry_id"] == entry_id


# --------------------------------------------------------------------------- #
# 6. 高压轮询延迟护栏（TestClient 口径；真实 HTTP p99 50ms 由
#    scripts/wrap_pressure.py 对活服务把关）
# --------------------------------------------------------------------------- #
def test_poll_burst_latency_guard():
    client, headers = _client_headers()
    client.post("/api/wrap/arrive", headers=headers, json={"case_id": CASE_ID})
    # 预热（含连接/认证路径）
    for _ in range(10):
        client.post("/api/wrap/poll", headers=headers, json={"case_id": CASE_ID})
    samples = []
    for _ in range(120):
        t0 = time.perf_counter()
        res = client.post("/api/wrap/poll", headers=headers, json={"case_id": CASE_ID})
        samples.append((time.perf_counter() - t0) * 1000)
        assert res.status_code == 200
    summary = latency_summary(samples, budget_ms=250.0)
    assert summary["p99_ms"] < 250, summary


# --------------------------------------------------------------------------- #
# 7. 收工页面资源与线速板回归
# --------------------------------------------------------------------------- #
def test_index_and_wrap_assets_served():
    client = TestClient(create_app())
    index = client.get("/")
    assert index.status_code == 200
    assert 'id="app"' in index.text
    views = client.get("/assets/js/views.js")
    assert views.status_code == 200
    assert "WrapConsole" in views.text
    assert CASE_ID in views.text
    assert "/api/wrap/poll" in client.get("/assets/js/api.js").text
    vue = client.get("/assets/js/vendor/vue.global.prod.js")
    assert vue.status_code == 200 and "Vue" in vue.text[:200]


def test_lineperf_board_still_available():
    client, headers = _client_headers()
    res = client.get("/api/lineperf/board", headers=headers)
    assert res.status_code == 200
    body = res.json()
    assert len(body["samples"]) >= 3
    assert "aggregate" in body
