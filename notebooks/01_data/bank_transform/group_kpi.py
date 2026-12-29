"""
FG/HD（L3：グループ最上位の連結）単位の KPI（S5 EDINET）

- 有価証券報告書の連結財務諸表（jppfs の銀行業科目）から、単体パネルと同じ項目IDで値を取る
  （対応表は configs/mapping/edinet_fs_elements.csv）
- KPI の式は configs/metrics.yaml を共用する。連結財務諸表で作れない項目を使う KPI は出力しない
    core_roa / core_ohr : コア業務純益・国債等債券損益が連結PLに無い
    credit_cost_ratio   : 貸出金償却が連結PLの標準科目に無く、与信関係費用を組み立てられない
    npl_ratio / capital_ratio : 財務諸表の科目ではない（IR・金融庁資料で別途取得）
- 連結ベースの項目定義（単体との違い）
    gross_op_profit = 資金利益 + 信託報酬 + 役務取引等利益 + 特定取引利益 + その他業務利益（連結粗利益）
    nii             = 資金運用収益 − 資金調達費用（金銭の信託運用見合費用は控除しない）
    expenses        = 営業経費（臨時処理分を含む）
    net_income      = 親会社株主に帰属する当期純利益
- FY2015 の期首残（FY2014 期末）は連結BSから取れないため、総資産・純資産は
  「主要な経営指標等の推移」の前期以前の値で補う（その他の残高の平均は FY2015 が欠損になる）

出力
    group_kpi_wide : グループ × 年度（mart）。KPI と計算に使った連結項目を横持ち
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import edinet_xbrl as ex
from . import kpi as kp
from .io_utils import FY_BASE, FY_FROM, FY_TO, MAPPING_DIR, load_table

KEYS = ["layer", "group_id"]
EXCLUDED_METRICS = ["core_roa", "core_ohr", "credit_cost_ratio", "npl_ratio", "capital_ratio"]
ITEM_COLS = ["total_assets", "net_assets", "shareholders_equity", "loans", "deposits", "ncd", "securities",
             "cash_due", "interest_income", "interest_expense", "nii", "trust_fees", "fee_income_net",
             "trading_profit", "other_op_profit", "gross_op_profit", "expenses", "ordinary_profit", "net_income",
             "employees"]


def load_fs_element_map() -> pd.DataFrame:
    return pd.read_csv(MAPPING_DIR / "edinet_fs_elements.csv", encoding="utf-8")


def _diff(w: pd.DataFrame, plus: str, minus: str, required: bool) -> pd.Series:
    """plus − minus。required=False の項目は、両方とも無い年を 0 とする（特定取引の無い行など）。"""
    p = w.get(plus, pd.Series(np.nan, index=w.index))
    m = w.get(minus, pd.Series(np.nan, index=w.index))
    if required:
        return p - m
    both_missing = p.isna() & m.isna()
    return (p.fillna(0) - m.fillna(0)).where(~both_missing, 0.0)


def derive_items(w: pd.DataFrame) -> pd.DataFrame:
    """連結財務諸表の科目から、KPI に使う項目（資金利益・連結粗利益など）を作る。"""
    w = w.copy()
    for col, fb in [("total_assets", "s_total_assets"), ("net_assets", "s_net_assets"),
                    ("net_income", "s_net_income")]:
        if fb in w.columns:
            w[col] = w[col].fillna(w[fb]) if col in w.columns else w[fb]
    w["nii"] = _diff(w, "interest_income", "interest_expense", required=True)
    w["fee_income_net"] = _diff(w, "fee_income", "fee_expense", required=True)
    w["trading_profit"] = _diff(w, "trading_income", "trading_expense", required=False)
    w["other_op_profit"] = _diff(w, "other_op_income", "other_op_expense", required=False)
    w["trust_fees"] = w.get("trust_fees", pd.Series(np.nan, index=w.index)).fillna(0.0)
    w["ncd"] = w.get("ncd", pd.Series(np.nan, index=w.index)).fillna(0.0)
    w["gross_op_profit"] = w["nii"] + w["trust_fees"] + w["fee_income_net"] + w["trading_profit"] + w["other_op_profit"]
    return w


def build_group_kpi(filers: pd.DataFrame | None = None, groups: pd.DataFrame | None = None,
                    fy_from: int = FY_FROM, fy_to: int = FY_TO) -> pd.DataFrame:
    """L3 グループ × 年度の KPI（横持ち）を作る。filers / groups を省略すると staging の dim_group* を読む。"""
    fact = ex.load_edinet(load_fs_element_map())
    filers = filers if filers is not None else load_table("staging", "dim_group_filer")
    groups = groups if groups is not None else load_table("staging", "dim_group")
    long = ex.build_group_panel(fact, filers, layer="L3", fy_from=FY_BASE, fy_to=fy_to)
    w = derive_items(ex.group_panel_wide(long, scope="C"))

    cfg = kp.load_metrics()
    cfg = {**cfg, "metrics": {k: v for k, v in cfg["metrics"].items() if k not in EXCLUDED_METRICS}}
    k = kp.compute_kpis(w, cfg, keys=KEYS, fy_from=fy_from)
    kw = kp.kpi_wide(k, keys=KEYS)

    items = w[KEYS + ["fiscal_year", "edinet_code", "from_prior_report"] +
              [c for c in ITEM_COLS if c in w.columns]]
    out = (kw.merge(items, on=KEYS + ["fiscal_year"], how="left")
             .merge(groups[["group_id", "group_name", "peer_group"]], on="group_id", how="left"))
    out = out[(out["fiscal_year"] >= fy_from) & (out["fiscal_year"] <= fy_to)]
    metric_cols = [c for c in kw.columns if c not in KEYS + ["fiscal_year"]]
    lead = KEYS + ["group_name", "peer_group", "fiscal_year"]
    rest = [c for c in out.columns if c not in lead + metric_cols]
    return out[lead + sorted(metric_cols) + rest].sort_values(["group_id", "fiscal_year"]).reset_index(drop=True)
