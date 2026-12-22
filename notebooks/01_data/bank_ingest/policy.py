"""
政策金利イベント（手動管理）

政策金利の誘導目標は日次系列ではなく「決定」なので、日銀の公表文から手で
configs/policy_rate_events.yaml に登録する。ここでは読込と入力チェックのみ行う
（FM01 の実勢値との突合は 01_data_check で行う）。
"""
from __future__ import annotations

import pandas as pd

from .common import load_config

REQUIRED = ["decision_date", "target_rate", "decision", "source_url"]


def load_policy_events(name: str = "policy_rate_events.yaml") -> pd.DataFrame:
    ev = pd.DataFrame(load_config(name).get("events") or [])
    if ev.empty:
        return ev
    ev["decision_date"] = pd.to_datetime(ev["decision_date"], errors="coerce")
    if "effective_date" in ev.columns:
        ev["effective_date"] = pd.to_datetime(ev["effective_date"], errors="coerce")
    return ev.sort_values("decision_date").reset_index(drop=True)


def check_policy_events(ev: pd.DataFrame) -> pd.DataFrame:
    """必須項目の空欄・未確認（verified=false）を一覧にする。"""
    issues = []
    for i, r in ev.iterrows():
        for c in REQUIRED:
            if c not in ev.columns or pd.isna(r.get(c)) or str(r.get(c)).strip() == "":
                issues.append({"index": i, "issue": f"{c} が空欄"})
        if not bool(r.get("verified", False)):
            issues.append({"index": i, "issue": "verified が true でない（日銀公表文で確認）"})
    return pd.DataFrame(issues, columns=["index", "issue"])

