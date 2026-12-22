"""
データ品質チェック（要件定義書 4.4・8.1）→ data_quality_log

| ID   | チェック                                              | 重大度 |
|------|-------------------------------------------------------|--------|
| DQ01 | 全銀協の未対応コード（対応表に無い Ref.Code）の出現    | ERROR  |
| DQ02 | PL恒等式（経常収益・経常費用の内訳合計、経常利益）     | ERROR  |
| DQ03 | BS恒等式（資産＝負債＋純資産）                         | ERROR  |
| DQ04 | 業態合計と全銀協 付属表「損益状況」の差（項目別許容差）| WARN   |
| DQ05 | 前年比 ±50% 超の変動（合併年度を除く）                 | WARN   |
| DQ06 | 単体と連結の混在（分析用パネルの scope が複数）        | ERROR  |
| DQ07 | 中間決算値の本決算テーブルへの混入                     | ERROR  |
| DQ08 | 手入力値の verified=false・必須列の空欄                | WARN   |
| DQ09 | 金融庁一覧（FY2025）との預金・貸出金の差 0.5% 超       | WARN   |
| DQ10 | 日銀API系列の最終データ日が想定より古い                | WARN   |
| DQ11 | 範囲チェック（OHR 0.2〜1.5、自己資本比率 0.04〜0.30）  | WARN   |
| DQ12 | P0項目の欠損率 5% 以上（理由つき）                     | WARN   |
| DQ13 | 同一銀行・年度でのコード重複                           | WARN   |
| DQ14 | 対象行の掲載漏れ（金融機関コードが全銀協表に無い）     | ERROR  |
| DQ15 | 店舗数・役職員数表の行名照合漏れ（対象行）             | WARN   |
"""
from __future__ import annotations

from datetime import datetime

import numpy as np
import pandas as pd

TOL_MILLION = 1.0  # 恒等式の許容差（百万円）


class DQLog:
    """data_quality_log の行を集める。"""

    def __init__(self, run_id: str | None = None):
        self.run_id = run_id or datetime.now().strftime("%Y%m%d%H%M%S")
        self.rows: list[dict] = []

    def add(self, check: str, severity: str, message: str, bank_id=None, fiscal_year=None, item_id=None,
            value=None, expected=None):
        self.rows.append({"run_id": self.run_id, "check_name": check, "severity": severity,
                          "bank_id": bank_id, "fiscal_year": None if fiscal_year is None else int(fiscal_year),
                          "item_id": item_id, "value": value, "expected": expected, "message": message})

    def ok(self, check: str, message: str = "問題なし"):
        self.add(check, "INFO", message)

    def df(self) -> pd.DataFrame:
        return pd.DataFrame(self.rows, columns=["run_id", "check_name", "severity", "bank_id", "fiscal_year",
                                                "item_id", "value", "expected", "message"])

    def summary(self) -> pd.DataFrame:
        d = self.df()
        if d.empty:
            return d
        return (d.groupby(["check_name", "severity"]).size().unstack(fill_value=0)
                .reindex(columns=["ERROR", "WARN", "INFO"], fill_value=0))

    @property
    def n_errors(self) -> int:
        return int((self.df()["severity"] == "ERROR").sum()) if self.rows else 0


# ---------------------------------------------------------------------------
def dq01_unknown_codes(log: DQLog, unknown: pd.DataFrame):
    if unknown.empty:
        return log.ok("DQ01")
    for r in unknown.itertuples():
        log.add("DQ01", "ERROR", f"対応表に無いコード {r.scope}:{r.code}（{r.label}）年度={r.fiscal_years}"
                f" → configs/mapping/zenginkyo_items.csv に追加（使わない場合は item_id 空欄で登録）",
                item_id=r.code)


def _wide_codes(stg: pd.DataFrame, scope: str, codes: list[str]) -> pd.DataFrame:
    s = stg[(stg["scope"] == scope) & stg["code"].isin(codes)]
    w = s.pivot_table(index=["fi_code", "fiscal_year"], columns="code", values="value", aggfunc="first")
    return w.reindex(columns=codes)


def dq02_pl_identity(log: DQLog, stg: pd.DataFrame, fi_codes: set[str] | None = None):
    """単体PL: 経常収益＝内訳合計、経常費用＝内訳合計、経常利益＝経常収益−経常費用。"""
    rev = ["E020", "E120", "E150", "E200", "E270", "E330"]
    exp = ["E350", "E500", "E530", "E580", "E680", "E720"]
    w = _wide_codes(stg, "NC", ["E010", "E340", "E800"] + rev + exp)
    if fi_codes:
        w = w[w.index.get_level_values(0).isin(fi_codes)]
    # 各科目は百万円未満を端数処理して掲載されるため、許容差は「足し合わせる科目数 × 1百万円」
    checks = {
        "経常収益": (w["E010"], w[rev].fillna(0).sum(axis=1), len(rev)),
        "経常費用": (w["E340"], w[exp].fillna(0).sum(axis=1), len(exp)),
        "経常利益": (w["E800"], w["E010"] - w["E340"], 2),
    }
    n = 0
    for name, (a, b, k) in checks.items():
        diff = (a - b).abs()
        for (fi, fy), d in diff[diff > TOL_MILLION * k].items():
            log.add("DQ02", "ERROR", f"{name}の恒等式が不一致（差 {d:,.0f} 百万円）", bank_id=fi, fiscal_year=fy,
                    value=float(a.loc[(fi, fy)]), expected=float(b.loc[(fi, fy)]))
            n += 1
    if n == 0:
        log.ok("DQ02", f"{len(w)} 銀行年度で一致")


def dq03_bs_identity(log: DQLog, stg: pd.DataFrame, fi_codes: set[str] | None = None):
    w = _wide_codes(stg, "NC", ["A980", "B950", "C500", "D990"])
    if fi_codes:
        w = w[w.index.get_level_values(0).isin(fi_codes)]
    n = 0
    for name, a, b in [("負債＋純資産", w["A980"] + w["B950"], w["C500"]), ("資産合計", w["D990"], w["C500"])]:
        diff = (a - b).abs()
        for (fi, fy), d in diff[diff > TOL_MILLION * 2].items():
            log.add("DQ03", "ERROR", f"BS恒等式（{name}）が不一致（差 {d:,.0f} 百万円）", bank_id=fi, fiscal_year=fy)
            n += 1
    if n == 0:
        log.ok("DQ03", f"{len(w)} 銀行年度で一致")


# DQ04 の許容差（相対差）。全銀協の各行別表から直接集計できる項目は 0.1%（要件 4.4-3）。
# 資金利益・業務粗利益は金銭の信託運用見合費用が各行別表に無く未控除のため 0.5%。
# 一般貸倒引当金繰入額を残高の前年差で近似する項目は 3%（一般貸引繰入額そのものは比較しない）。
DQ04_TOL = {
    "op_profit": 0.001, "ordinary_profit": 0.001, "net_income": 0.001, "bond_gains": 0.001,
    "nii": 0.005, "gross_op_profit": 0.005,
    "real_op_profit": 0.03, "expenses": 0.03, "core_op_profit": 0.03,
}


def dq04_benchmark(log: DQLog, all_panel: pd.DataFrame, bench: pd.DataFrame,
                   tol: dict | None = None) -> pd.DataFrame:
    """全掲載行の単体値を業態別に合計し、付属表「損益状況」（億円, FY2016以降）と比べる。

    付属表の業態合計には合併行の旧行分が含まれる等の注記があり、完全一致はしない（WARN 扱い）。
    """
    tol = tol or DQ04_TOL
    if bench.empty:
        log.add("DQ04", "WARN", "付属表（損益状況）を読めなかったため突合をスキップ")
        return pd.DataFrame()
    grp_map = {"都市銀行": "都市銀行", "地方銀行": "地方銀行", "第二地銀協地銀": "地方銀行Ⅱ"}
    items = sorted(set(bench["item_id"]) & set(all_panel.columns) & set(tol))
    a = all_panel[all_panel["jba_group"].isin(grp_map)].copy()
    a["bench_group"] = a["jba_group"].map(grp_map)
    own = a.groupby(["fiscal_year", "bench_group"])[items].sum(min_count=1).stack().rename("own").reset_index()
    own.columns = ["fiscal_year", "jba_group", "item_id", "own"]
    own["own_oku"] = own["own"] / 100
    b = bench.copy()
    b["jba_group"] = b["jba_group"].str.replace("第二地方銀行", "地方銀行Ⅱ").str.replace("地方銀行II", "地方銀行Ⅱ")
    cmp_ = own.merge(b[["fiscal_year", "jba_group", "item_id", "value_oku"]], on=["fiscal_year", "jba_group", "item_id"])
    cmp_["diff_oku"] = cmp_["own_oku"] - cmp_["value_oku"]
    cmp_["diff_rate"] = cmp_["diff_oku"] / cmp_["value_oku"].abs().where(cmp_["value_oku"] != 0)
    cmp_["tolerance"] = cmp_["item_id"].map(tol)
    # 億円の丸め（±1億円）を超え、かつ相対差が許容差を超えたら WARN
    bad = cmp_[(cmp_["diff_oku"].abs() > 1) & (cmp_["diff_rate"].abs() > cmp_["tolerance"])]
    for r in bad.itertuples():
        log.add("DQ04", "WARN", f"{r.jba_group} {r.item_id}: 自作合計 {r.own_oku:,.0f} 億円 / 全銀協 {r.value_oku:,.0f} 億円"
                f"（差 {r.diff_rate:+.2%}、許容 {r.tolerance:.1%}）", fiscal_year=r.fiscal_year, item_id=r.item_id,
                value=r.own_oku, expected=r.value_oku)
    if bad.empty:
        log.ok("DQ04", f"{len(cmp_)} 件の業態合計が許容差内")
    return cmp_


def dq05_yoy(log: DQLog, panel: pd.DataFrame, items: list[str] | None = None, threshold: float = 0.5):
    items = items or ["total_assets", "deposits", "loans", "securities", "net_assets", "cash_due",
                      "gross_op_profit", "expenses"]
    p = panel[(panel["scope"] == "NC") & ~panel["merger_year"].fillna(False)].sort_values(["bank_id", "series_type", "fiscal_year"])
    n = 0
    for it in [i for i in items if i in p.columns]:
        chg = p.groupby(["bank_id", "series_type"])[it].pct_change(fill_method=None)
        hit = p.loc[chg.abs() > threshold]
        for r, c in zip(hit.itertuples(), chg[chg.abs() > threshold]):
            log.add("DQ05", "WARN", f"{it} の前年比 {c:+.1%}（{r.series_type}）", bank_id=r.bank_id,
                    fiscal_year=r.fiscal_year, item_id=it, value=float(getattr(r, it)))
            n += 1
    if n == 0:
        log.ok("DQ05")


def dq06_scope(log: DQLog, panel_main: pd.DataFrame):
    scopes = set(panel_main["scope"].unique())
    if len(scopes) > 1:
        log.add("DQ06", "ERROR", f"分析用パネルに複数のスコープが混在: {scopes}")
    else:
        log.ok("DQ06", f"scope={scopes}")


def dq07_period(log: DQLog, panel_main: pd.DataFrame):
    pts = set(panel_main["period_type"].unique())
    if pts != {"FY"}:
        log.add("DQ07", "ERROR", f"本決算テーブルに FY 以外の period_type: {pts}")
    else:
        log.ok("DQ07")


def dq08_manual(log: DQLog, manual: pd.DataFrame, issues: pd.DataFrame):
    for r in (issues.itertuples() if issues is not None and not issues.empty else []):
        log.add("DQ08", "WARN", f"手入力シート {r.row} 行目: {r.issue}", bank_id=r.bank_id)
    if manual is not None and not manual.empty:
        for r in manual[~manual["verified"]].itertuples():
            log.add("DQ08", "WARN", "verified=false（未確認の手入力値）", bank_id=r.bank_id,
                    fiscal_year=r.fiscal_year, item_id=r.item_id, value=r.value)
    if (manual is None or manual.empty) and (issues is None or issues.empty):
        log.add("DQ08", "INFO", "手入力値はまだありません（自己資本比率・与信関係費用・投信解約損益は未入力）")


def dq09_fsa(log: DQLog, panel_main: pd.DataFrame, fsa: pd.DataFrame, tol: float = 0.005) -> pd.DataFrame:
    if fsa is None or fsa.empty:
        log.add("DQ09", "WARN", "金融庁一覧が読めなかったため突合をスキップ")
        return pd.DataFrame()
    p = panel_main[panel_main["use_for_analysis"] & (panel_main["scope"] == "NC")]
    m = p.merge(fsa[["fi_code", "fiscal_year", "deposits", "loans", "npl_ratio"]],
                on=["fi_code", "fiscal_year"], suffixes=("", "_fsa"))
    rows = []
    for r in m.itertuples():
        for it in ("deposits", "loans"):
            own, ref = getattr(r, it), getattr(r, f"{it}_fsa")
            # 金融庁一覧は億円単位で切り捨てのため、預金は譲渡性預金を含むかどうかも併せて確認
            cands = {it: own}
            if it == "deposits":
                cands["deposits_total"] = r.deposits_total
            best = min(cands.items(), key=lambda kv: abs(kv[1] - ref) if pd.notna(kv[1]) else np.inf)
            rate = (best[1] - ref) / ref if ref else np.nan
            rows.append({"bank_id": r.bank_id, "fiscal_year": r.fiscal_year, "item_id": it, "matched_item": best[0],
                         "own": best[1], "fsa": ref, "diff_rate": rate})
            if pd.notna(rate) and abs(rate) > tol:
                log.add("DQ09", "WARN", f"{it}: 全銀協 {best[1]:,.0f} / 金融庁 {ref:,.0f} 百万円（差 {rate:+.2%}）",
                        bank_id=r.bank_id, fiscal_year=r.fiscal_year, item_id=it)
    out = pd.DataFrame(rows)
    if not out.empty and (out["diff_rate"].abs() <= tol).all():
        log.ok("DQ09", f"{len(out)} 件が差 {tol:.1%} 以内")
    return out


def dq10_stale(log: DQLog, stale: pd.DataFrame):
    for r in stale.itertuples():
        log.add("DQ10", "WARN", f"{r.series_code}（{r.name}）の最終データ日 {pd.Timestamp(r.last_date).date()}"
                f"（{r.lag_days} 日前・頻度 {r.frequency}）。廃止系列なら boj_series.yaml から外す", item_id=r.series_code)
    if stale.empty:
        log.ok("DQ10")


def dq11_range(log: DQLog, kpi: pd.DataFrame, ranges: dict):
    n = 0
    base = kpi[kpi["use_for_analysis"].fillna(False).astype(bool)] if "use_for_analysis" in kpi else kpi
    for mid, (lo, hi) in ranges.items():
        k = base[(base["metric_id"] == mid) & base["value"].notna()]
        for r in k[(k["value"] < lo) | (k["value"] > hi)].itertuples():
            log.add("DQ11", "WARN", f"{mid}={r.value:.4f} が範囲 [{lo}, {hi}] の外（要確認）", bank_id=r.bank_id,
                    fiscal_year=r.fiscal_year, item_id=mid, value=r.value)
            n += 1
    if n == 0:
        log.ok("DQ11")


MISSING_REASON = {
    "core_op_profit_ex_it": "投資信託解約損益は全銀協の各行別表に無い。IR（S6）で入力する（KPIはコア業務純益で代替）",
    "capital_ratio": "全銀協に無い。S6（IR）手入力、FY2025の地域銀行は金融庁一覧（S7）で補完",
    "credit_cost": "全銀協に行が無い年度（合併前の旧行のみの年度など）は欠損",
    "expenses": "都銀・信託は一般貸倒引当金残高の前年値が要るため、初年度（FY2014）は欠損になり得る",
    "core_op_profit": "同上",
}


def dq12_missing(log: DQLog, panel_main: pd.DataFrame, items: list[str], fy_from: int = 2015,
                 threshold: float = 0.05) -> pd.DataFrame:
    p = panel_main[panel_main["use_for_analysis"] & (panel_main["fiscal_year"] >= fy_from)]
    rows = []
    for it in items:
        rate = p[it].isna().mean() if it in p.columns else 1.0
        rows.append({"item_id": it, "missing_rate": rate, "n": len(p), "reason": MISSING_REASON.get(it)})
        if rate >= threshold:
            log.add("DQ12", "WARN", f"P0項目 {it} の欠損率 {rate:.1%}。理由: {MISSING_REASON.get(it, '要確認')}",
                    item_id=it, value=rate)
    return pd.DataFrame(rows)


def dq13_duplicates(log: DQLog, dups: pd.DataFrame):
    for r in dups.itertuples():
        log.add("DQ13", "WARN", f"{r.scope}:{r.code}（{r.label}）が同一銀行内で重複（{r.n_banks} 行）。先に出た行を採用",
                fiscal_year=r.fiscal_year, item_id=r.code)
    if dups.empty:
        log.ok("DQ13")


def dq14_coverage(log: DQLog, stg: pd.DataFrame, dim_bank: pd.DataFrame, fy_from: int, fy_to: int):
    have = set(zip(stg.loc[stg["scope"] == "NC", "fi_code"], stg.loc[stg["scope"] == "NC", "fiscal_year"]))
    n = 0
    for b in dim_bank.itertuples():
        for fy in range(fy_from, fy_to + 1):
            if b.is_predecessor and pd.notna(b.valid_to) and pd.Timestamp(fy + 1, 3, 31) > b.valid_to:
                continue
            if (b.fi_code, fy) not in have:
                log.add("DQ14", "ERROR", f"金融機関コード {b.fi_code}（{b.bank_name}）が全銀協の各行別表に無い",
                        bank_id=b.bank_id, fiscal_year=fy)
                n += 1
    if n == 0:
        log.ok("DQ14", "対象行・旧行は全年度掲載あり")


def dq15_shihon(log: DQLog, unmatched: pd.DataFrame, panel_main: pd.DataFrame):
    p = panel_main[panel_main["use_for_analysis"] & (panel_main["scope"] == "NC")]
    miss = p[p["employees"].isna()] if "employees" in p.columns else p
    for r in miss.itertuples():
        log.add("DQ15", "WARN", "店舗数・役職員数が付いていない（一覧表の行名照合を確認）", bank_id=r.bank_id,
                fiscal_year=r.fiscal_year)
    if miss.empty:
        log.ok("DQ15", f"照合できなかった行名（対象外行を含む）: {len(unmatched)} 件")
