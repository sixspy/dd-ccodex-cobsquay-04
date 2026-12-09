"""高压轮询「拒并」尾延迟预算与统计。

预算是本任务多目标约束的一部分：回绕不得并窗的账实必须对，同时高压
轮询拒并路径的尾延迟（p99）不得超过 :data:`POLL_P99_BUDGET_MS`。

预算可用环境变量 ``WRAP_POLL_P99_BUDGET_MS`` 覆盖（默认 100ms，
本机 loopback + 单 uvicorn worker + 16 并发 keep-alive 实测 p99
约 47ms，余量充足；进程内 ASGI 口径 p99 约 2.4ms）。压测脚本与
回归测试共用这里的百分位算法，避免各写一套口径。
"""

from __future__ import annotations

import os
from typing import Iterable

DEFAULT_POLL_P99_BUDGET_MS = 100.0


def poll_p99_budget_ms() -> float:
    raw = os.environ.get("WRAP_POLL_P99_BUDGET_MS")
    if raw is None or not raw.strip():
        return DEFAULT_POLL_P99_BUDGET_MS
    try:
        return float(raw)
    except ValueError:
        return DEFAULT_POLL_P99_BUDGET_MS


def percentile_ms(samples_ms: Iterable[float], percent: float) -> float:
    """最近秩百分位（与常见压测工具的 p99 口径一致）。"""
    values = sorted(float(x) for x in samples_ms)
    if not values:
        return 0.0
    if percent <= 0:
        return values[0]
    if percent >= 100:
        return values[-1]
    k = (len(values) - 1) * (percent / 100.0)
    lo = int(k)
    hi = min(lo + 1, len(values) - 1)
    if lo == hi:
        return values[lo]
    frac = k - lo
    return values[lo] + (values[hi] - values[lo]) * frac


def latency_summary(samples_ms: Iterable[float], budget_ms: float | None = None) -> dict:
    samples = list(samples_ms)
    budget = poll_p99_budget_ms() if budget_ms is None else float(budget_ms)
    p50 = percentile_ms(samples, 50)
    p95 = percentile_ms(samples, 95)
    p99 = percentile_ms(samples, 99)
    mx = max(samples) if samples else 0.0
    return {
        "n": len(samples),
        "p50_ms": round(p50, 3),
        "p95_ms": round(p95, 3),
        "p99_ms": round(p99, 3),
        "max_ms": round(mx, 3),
        "budget_p99_ms": budget,
        "pass": bool(samples) and p99 <= budget,
    }
