"""
マスタ（dim_bank・dim_group・dim_date）の作成（要件定義書 6.2）
"""
from __future__ import annotations

import pandas as pd

from .io_utils import load_config

DIM_BANK_COLS = [
    "bank_id", "bank_name", "fi_code", "bank_type_jba", "bank_type_fsa", "peer_group", "prefecture",
    "holding_company", "edinet_code", "sec_code", "capital_basis", "valid_from", "valid_to",
    "predecessor_ids", "successor_id", "planned_event", "planned_event_date", "is_target", "is_predecessor",
]


def build_dim_bank(banks_cfg: dict | None = None) -> pd.DataFrame:
    """configs/banks.yaml から dim_bank を作る（対象行＋合併前の旧行）。"""
    cfg = banks_cfg or load_config("banks.yaml")
    t = pd.DataFrame(cfg.get("banks", [])).assign(is_target=True, is_predecessor=False)
    p = pd.DataFrame(cfg.get("predecessors", [])).assign(is_target=False, is_predecessor=True)
    d = pd.concat([t, p], ignore_index=True).rename(columns={"name": "bank_name"})
    for c in DIM_BANK_COLS:
        if c not in d.columns:
            d[c] = None
    d["fi_code"] = d["fi_code"].astype(str).str.zfill(4)
    d["predecessor_ids"] = d["predecessor_ids"].map(lambda v: v if isinstance(v, list) else [])
    for c in ("valid_from", "valid_to", "planned_event_date"):
        d[c] = pd.to_datetime(d[c], errors="coerce")
    return d[DIM_BANK_COLS]


def dim_bank_for_db(dim_bank: pd.DataFrame) -> pd.DataFrame:
    """DuckDB・parquet 保存用（リスト列を文字列に）。"""
    d = dim_bank.copy()
    d["predecessor_ids"] = d["predecessor_ids"].map(lambda v: ",".join(v) if isinstance(v, list) else v)
    return d


def build_dim_group(l3_cfg: dict | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """configs/l3_filers.yaml から L3 グループと提出元（年度範囲つき）、L2 銀行の表を作る。"""
    cfg = l3_cfg or load_config("l3_filers.yaml")
    rows = []
    for g in cfg.get("l3_groups", []):
        for f in g.get("filers", []):
            rows.append({"group_id": g["group_id"], "group_name": g["name"], "peer_group": g.get("peer_group"),
                         "edinet_code": f["edinet_code"], "fy_from": f.get("fy_from"), "fy_to": f.get("fy_to"),
                         "layer": "L3"})
    for b in cfg.get("l2_banks", []):
        rows.append({"group_id": b["bank_id"], "group_name": b["bank_id"], "peer_group": None,
                     "edinet_code": b["edinet_code"], "fy_from": None, "fy_to": None, "layer": "L2"})
    filers = pd.DataFrame(rows)
    groups = filers.drop_duplicates("group_id")[["group_id", "group_name", "peer_group", "layer"]]
    return groups.reset_index(drop=True), filers


def assigned_filer(filers: pd.DataFrame, group_id: str, fiscal_year: int) -> str | None:
    f = filers[filers["group_id"] == group_id]
    for r in f.itertuples():
        lo = r.fy_from if pd.notna(r.fy_from) else -1
        hi = r.fy_to if pd.notna(r.fy_to) else 9999
        if lo <= fiscal_year <= hi:
            return r.edinet_code
    return None


def build_dim_date(start: str = "2014-04-01", end: str = "2027-03-31") -> pd.DataFrame:
    """月次の日付ディメンション（月末日・年度・上期/下期・年度内四半期）。"""
    d = pd.DataFrame({"date": pd.date_range(start, end, freq="ME")})
    d["fiscal_year"] = d["date"].map(lambda x: x.year - 1 if x.month <= 3 else x.year)
    d["fiscal_half"] = d["date"].dt.month.map(lambda m: "H1" if 4 <= m <= 9 else "H2")
    d["fiscal_quarter"] = d["date"].dt.month.map(lambda m: ((m - 4) % 12) // 3 + 1)
    d["year"] = d["date"].dt.year
    d["month"] = d["date"].dt.month
    return d
