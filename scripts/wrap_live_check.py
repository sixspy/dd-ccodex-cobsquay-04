#!/usr/bin/env python3
"""cobsquay-04 活服务端到端验收（必须对运行中的 uvicorn 跑，禁止只看源码）。

按当班唯一口径乙路径核验 QY-STUFF-WRAP-04 的完整闭环：
  登录 → 口径单选 → 刀4 probe/到达双零 → 拒帧廊草稿可见 →
  并发到达去重 → 并发裁定只并一次合法段 → 三处终态同源一致 →
  五个收工页面所需 API/静态资源全部 200。

可重复运行：若样本已裁定，脚本改为核验幂等终态与「恰好一条」。

用法：
    python scripts/wrap_live_check.py --base-url http://127.0.0.1:14814
"""

from __future__ import annotations

import argparse
import concurrent.futures
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

import httpx  # noqa: E402

USERNAME = "quay01"
PASSWORD = "quay01"
CASE_ID = "QY-STUFF-WRAP-04"


class Report:
    def __init__(self) -> None:
        self.failures: list[str] = []
        self.checks = 0

    def check(self, cond: bool, msg: str) -> None:
        self.checks += 1
        mark = "PASS" if cond else "FAIL"
        print(f"  [{mark}] {msg}")
        if not cond:
            self.failures.append(msg)

    def ok(self, msg: str) -> None:
        self.check(True, msg)


def login(base_url: str) -> str:
    r = httpx.post(
        f"{base_url}/api/auth/login",
        json={"username": USERNAME, "password": PASSWORD},
        timeout=10,
    )
    r.raise_for_status()
    return r.json()["token"]


def call(base_url: str, token: str, method: str, path: str, body: dict | None = None):
    headers = {"Authorization": f"Bearer {token}"}
    r = httpx.request(method, f"{base_url}{path}", json=body, headers=headers, timeout=20)
    return r


def concurrent_posts(base_url: str, token: str, path: str, body: dict, n: int):
    def one(_i: int):
        with httpx.Client(base_url=base_url, timeout=20,
                          headers={"Authorization": f"Bearer {token}"}) as c:
            r = c.post(path, json=body)
            return r.status_code, r.json() if r.content else {}

    with concurrent.futures.ThreadPoolExecutor(max_workers=n) as pool:
        return list(pool.map(one, range(n)))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="http://127.0.0.1:14814")
    args = ap.parse_args()
    rep = Report()
    base = args.base_url.rstrip("/")

    print(f"=== cobsquay-04 live check against {base} ===")
    try:
        token = login(base)
    except Exception as exc:  # noqa: BLE001
        print(f"FATAL: 无法登录/连接服务：{exc}")
        print("请先启动：PYTHONPATH=backend /tmp/cq-venv/bin/uvicorn cobsquay.app:app "
              "--host 127.0.0.1 --port 14814")
        return 3
    print("[1] 登录与口径")
    me = call(base, token, "GET", "/api/auth/me")
    rep.check(me.status_code == 200 and me.json()["username"] == USERNAME, "登录 quay01 成功 /api/auth/me")

    pol = call(base, token, "GET", "/api/wrap/policy").json()
    rep.check(pol.get("policy") == "B_draft_adjudicate", "口径单选 = B_draft_adjudicate（乙路径）")
    rep.check(pol.get("single_choice") is True, "接口声明 single_choice=true，无甲乙切换")
    rep.check(pol.get("issue_id") == "cobsquay-04", "issue_id=cobsquay-04")

    print("[2] 样本与到达前基线")
    detail = call(base, token, "GET", f"/api/wrap/cases/{CASE_ID}").json()
    rep.check(detail.get("case_id") == CASE_ID, f"样本 {CASE_ID} 可读取")
    analysis = detail.get("analysis") or {}
    rep.check(analysis.get("wrap_detected") is True, "分析器从字节判定 wrap_detected=true")
    rep.check(analysis.get("reading") == "wrap_reverse_length", "canonical 读法=wrap_reverse_length")
    legal_payload = (analysis.get("legal_segment") or {}).get("payload_hex")
    rep.check(bool(legal_payload), "canonical 提取出未回绕合法段载荷")
    initial_state = detail.get("state")
    print(f"    initial state = {initial_state}")

    print("[3] 刀4 probe 到达（含 case_id 入口）")
    if initial_state == "awaiting_arrival":
        probe = call(base, token, "POST", "/api/cuts/4/probe", {"case_id": CASE_ID})
        rep.check(probe.status_code == 200, f"POST /api/cuts/4/probe 200 ({probe.status_code})")
        pj = probe.json()
        rep.check(pj.get("status") == "wrap_held_draft", f"probe 状态 wrap_held_draft（实际 {pj.get('status')}）")
        rep.check(pj.get("writes_formal") is False, "probe 本次不写正式册 writes_formal=false")
        rep.check(pj.get("window_added") == 0, "到达瞬间确认窗零增")
        rep.check(pj.get("surfaces_consistent") is True, "probe 回报三处同源一致")

        detail = call(base, token, "GET", f"/api/wrap/cases/{CASE_ID}").json()
        rep.check(detail["state"] == "held", "案件状态 held（停住待裁定）")
        rep.check(detail["window_added"] == 0, "确认窗 window_added=0")
        rep.check(detail["ledger"]["delta"] == 0, "正式册相对基线 delta=0")
        rep.check(detail["consistency"]["consistent"] is True, "到达态 consistency=true")

        refuse = call(base, token, "GET", "/api/refuse/list").json()
        drafts = [r for r in refuse["items"] if r.get("case_id") == CASE_ID]
        rep.check(len(drafts) == 1 and drafts[0]["status"] == "draft",
                  "回绕段以草稿进入拒帧廊且仅一条")

        formal = call(base, token, "GET", "/api/hoist/formal?berth_id=1").json()
        qy = [r for r in formal["items"] if r["hoist_label"] == "HOIST-QY-04"]
        rep.check(not qy, "到达后正式吊次册无 HOIST-QY-04（册面零增）")

        print("[4] 并发到达去重（12 路）")
        arrives = concurrent_posts(base, token, "/api/wrap/arrive", {"case_id": CASE_ID}, 12)
        rep.check(all(s == 200 for s, _ in arrives), "12 路并发到达全部 200")
        refuse = call(base, token, "GET", "/api/refuse/list").json()
        drafts = [r for r in refuse["items"] if r.get("case_id") == CASE_ID]
        rep.check(len(drafts) == 1, f"并发到达后草稿仍只有 1 条（实际 {len(drafts)}）")
    elif initial_state == "rejected":
        rep.check(False, "样本处于 rejected 终态，与乙路径保留验收冲突，请用全新库重跑")
        _summary(rep)
        return 4
    else:
        rep.ok(f"样本已处于 {initial_state}，跳过到达段，直接核验裁定/幂等")

    print("[5] 并发裁定争用（16 路 retain_legal）")
    rulings = concurrent_posts(
        base, token, "/api/wrap/adjudicate",
        {"case_id": CASE_ID, "decision": "retain_legal"}, 16,
    )
    bodies = [b for _, b in rulings]
    rep.check(all(s == 200 for s, _ in rulings), "16 路并发裁定全部 HTTP 200")
    if initial_state == "awaiting_arrival":
        winners = [b for b in bodies if b.get("ok") and not b.get("idempotent")]
        rep.check(len(winners) == 1, f"首次裁定时恰好 1 路生效（实际 {len(winners)}）——两路读法不得同时并窗")
    else:
        idempotent = [b for b in bodies if b.get("idempotent")]
        rep.check(len(idempotent) == 16, f"终态后 16 路重复裁定全部幂等返回（实际 {len(idempotent)}），不二次写册")
    entry_ids = {b.get("formal_entry_id") for b in bodies if b.get("formal_entry_id")}
    rep.check(len(entry_ids) == 1, f"所有裁定指向同一正式条目 {entry_ids}")

    print("[6] 终态三处同源")
    detail = call(base, token, "GET", f"/api/wrap/cases/{CASE_ID}").json()
    rep.check(detail["state"] == "adjudicated_legal", f"终态 adjudicated_legal（实际 {detail['state']}）")
    rep.check(detail["window_added"] == 1, "确认窗只保留 1 个未回绕合法段 window_added=1")
    rep.check(detail["consistency"]["consistent"] is True, "终态 consistency=true（缺一处即假绿）")
    for c in detail["consistency"]["checks"]:
        rep.check(c["ok"], f"一致性检查：{c['name']}")

    formal = call(base, token, "GET", "/api/hoist/formal?berth_id=1").json()
    qy = [r for r in formal["items"] if r["hoist_label"] == "HOIST-QY-04"]
    rep.check(len(qy) == 1, f"正式册 HOIST-QY-04 恰好 1 条（实际 {len(qy)}）")
    if qy:
        rep.check(qy[0]["payload_hex"] == legal_payload,
                  f"册面载荷 == canonical 合法段 {legal_payload}（回绕字节未成吊次）")
        rep.check(qy[0]["berth_code"] == "B-A1", "条目归属北岸干线 B-A1")

    refuse = call(base, token, "GET", "/api/refuse/list").json()
    drafts = [r for r in refuse["items"] if r.get("case_id") == CASE_ID]
    rep.check(len(drafts) == 1 and drafts[0]["status"] == "adjudicated_legal",
              "拒帧廊草稿终态=adjudicated_legal，与窗/册同源")

    cases = call(base, token, "GET", "/api/wrap/cases").json()
    item = next((i for i in cases["items"] if i["case_id"] == CASE_ID), None)
    rep.check(item is not None and item["consistent"] is True, "/api/wrap/cases 列表同源标记一致")

    print("[7] 收工页面数据面与静态资源（五个可见页面）")
    page_apis = [
        ("/api/auth/me", "登录态"),
        ("/api/hoist/berths", "投喂/沙箱-泊位"),
        ("/api/hoist/feeds", "沙箱-近期投喂"),
        ("/api/hoist/formal", "正式吊次册"),
        ("/api/refuse/list", "拒帧廊"),
        ("/api/lineperf/board", "线速稳定板"),
        ("/api/cuts/", "沙箱-十五刀列表"),
    ]
    for path, label in page_apis:
        r = call(base, token, "GET", path)
        rep.check(r.status_code == 200, f"页面数据 {label} {path} -> 200")
    for asset in ["/", "/assets/js/views.js", "/assets/js/api.js",
                  "/assets/js/app.js", "/assets/js/vendor/vue.global.prod.js",
                  "/assets/css/main.css"]:
        r = httpx.get(f"{base}{asset}", timeout=10)
        rep.check(r.status_code == 200, f"静态资源 {asset} -> 200")

    return _summary(rep)


def _summary(rep: Report) -> int:
    print(f"=== {rep.checks - len(rep.failures)}/{rep.checks} checks passed ===")
    if rep.failures:
        print("FAILURES:")
        for f in rep.failures:
            print(" - " + f)
        return 1
    print("LIVE CHECK PASS：cobsquay-04 乙路径闭环、并发唯一并窗、三处同源全部成立")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
