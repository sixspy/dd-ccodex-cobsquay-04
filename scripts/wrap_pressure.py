#!/usr/bin/env python3
"""cobsquay-04 高压轮询「拒并」尾延迟压测（对活的 uvicorn 服务）。

登录一次取得 token，然后用多工作线程、每线程一个 keep-alive
``httpx.Client`` 持续轮询 ``POST /api/wrap/poll``（回绕决策热路径：
async 内存只读 + 令牌缓存，稳态零 SQL、永不并窗），按与后端同一百分位
口径统计 p50/p95/p99/max，对照预算裁决 PASS/FAIL。

预算以服务端 ``GET /api/wrap/budget`` 声明为准（默认 p99 100ms，可用
环境变量 ``WRAP_POLL_P99_BUDGET_MS`` 或 ``--budget-ms`` 覆盖）。

这是任务多目标约束的硬门：只过功能、p99 越线仍视为未完成。

用法：
    python scripts/wrap_pressure.py --base-url http://127.0.0.1:14814 \
        --concurrency 16 --requests 2000
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

import httpx  # noqa: E402

from cobsquay.wrap.budget import latency_summary  # noqa: E402

USERNAME = "quay01"
PASSWORD = "quay01"
CASE_ID = "QY-STUFF-WRAP-04"


def login(base_url: str) -> str:
    with httpx.Client(base_url=base_url, timeout=10) as client:
        r = client.post(
            "/api/auth/login", json={"username": USERNAME, "password": PASSWORD}
        )
        r.raise_for_status()
        return r.json()["token"]


def server_budget(base_url: str, token: str) -> float | None:
    try:
        with httpx.Client(base_url=base_url, timeout=10,
                          headers={"Authorization": f"Bearer {token}"}) as c:
            r = c.get("/api/wrap/budget")
            r.raise_for_status()
            return float(r.json()["p99_budget_ms"])
    except Exception:  # noqa: BLE001
        return None


def worker(base_url: str, token: str, case_id: str, per_worker: int) -> list[float]:
    samples: list[float] = []
    with httpx.Client(
        base_url=base_url,
        timeout=httpx.Timeout(15.0),
        headers={"Authorization": f"Bearer {token}"},
    ) as client:
        for _ in range(per_worker):
            t0 = time.perf_counter()
            r = client.post("/api/wrap/poll", json={"case_id": case_id})
            elapsed = (time.perf_counter() - t0) * 1000
            if r.status_code != 200:
                raise RuntimeError(f"poll HTTP {r.status_code}: {r.text[:200]}")
            body = r.json()
            if body.get("merge_allowed") is not False:
                raise RuntimeError(f"wrap poll must always reject merge, got {body}")
            samples.append(elapsed)
    return samples


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="http://127.0.0.1:14814")
    ap.add_argument("--concurrency", type=int, default=16)
    ap.add_argument("--requests", type=int, default=2000)
    ap.add_argument("--budget-ms", type=float, default=None)
    ap.add_argument("--case-id", default=CASE_ID)
    args = ap.parse_args()

    token = login(args.base_url)
    budget = args.budget_ms if args.budget_ms is not None else server_budget(args.base_url, token)
    print(f"[wrap-pressure] logged in as {USERNAME} against {args.base_url}")
    print(
        f"[wrap-pressure] concurrency={args.concurrency} requests={args.requests} "
        f"case={args.case_id} threaded keep-alive budget={budget or 'env/default'}"
    )

    per_worker = max(1, args.requests // args.concurrency)
    total = per_worker * args.concurrency

    # 预热：令牌缓存/镜像/连接池
    worker(args.base_url, token, args.case_id, 5)

    t_start = time.perf_counter()
    with ThreadPoolExecutor(max_workers=args.concurrency) as pool:
        chunks = list(
            pool.map(
                lambda _i: worker(args.base_url, token, args.case_id, per_worker),
                range(args.concurrency),
            )
        )
    wall = time.perf_counter() - t_start
    samples = [x for chunk in chunks for x in chunk]

    summary = latency_summary(samples, budget_ms=budget)
    summary["n"] = len(samples)
    summary["planned_total"] = total
    summary["wall_s"] = round(wall, 3)
    summary["throughput_rps"] = round(len(samples) / wall, 1)
    summary["mean_ms"] = round(statistics.fmean(samples), 3)

    print("[wrap-pressure] " + json.dumps(summary, ensure_ascii=False))
    if summary["pass"]:
        print(
            f"[wrap-pressure] PASS p99={summary['p99_ms']}ms <= budget "
            f"{summary['budget_p99_ms']}ms ({summary['throughput_rps']} rps)"
        )
        return 0
    print(
        f"[wrap-pressure] FAIL p99={summary['p99_ms']}ms > budget "
        f"{summary['budget_p99_ms']}ms —— 延迟越线，功能通过也算未完成"
    )
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
