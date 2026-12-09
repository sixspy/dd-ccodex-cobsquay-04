"""QY 填充回绕样本目录（fixtures/wrap_cases.json 的只读访问层）。

样本是复现条件的唯一出处：``QY-STUFF-WRAP-04`` 的字节由
``scripts/build_wrap_fixture.py`` 用主链路真实编码器生成，
分析器再从字节本身复核声称与缓冲，而不是直接相信 JSON 里的结论。
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from cobsquay.wrap import POLICY_ID

FIXTURE_PATH = Path(__file__).resolve().parents[3] / "fixtures" / "wrap_cases.json"


@lru_cache(maxsize=1)
def load_catalog() -> dict[str, Any]:
    with FIXTURE_PATH.open("r", encoding="utf-8") as f:
        data = json.load(f)
    data.setdefault("policy", POLICY_ID)
    return data


def all_cases() -> list[dict[str, Any]]:
    return list(load_catalog().get("cases", []))


def get_case(case_id: str) -> dict[str, Any] | None:
    for case in all_cases():
        if case.get("case_id") == case_id:
            return case
    return None


def flagship_case() -> dict[str, Any]:
    case = get_case("QY-STUFF-WRAP-04")
    if case is None:  # pragma: no cover - 夹具缺失属于部署事故
        raise FileNotFoundError(f"wrap fixture missing QY-STUFF-WRAP-04 at {FIXTURE_PATH}")
    return case
