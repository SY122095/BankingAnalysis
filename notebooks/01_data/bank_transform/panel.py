"""
銀行別パネルの作成（staging → mart）

1. apply_mapping   : 全銀協の Ref.Code → 項目ID（configs/mapping/zenginkyo_items.csv）
2. raw_wide        : 金融機関コード × 年度 × スコープ の横持ち（原データ項目）
3. build_series    : 対象行の系列を作る
                     - 実績系列（is_proforma=False）: 金融機関コードの各年度の値
                     - プロフォーマ系列（is_proforma=True）: 合併前の年度は旧行の合算（要件 2.5）
4. add_derived     : 原データ項目から導出項目を計算（業務粗利益・経費・コア業務純益 など）
5. overlay_external: IR手入力（S6）・金融庁一覧（S7）の値を重ねる（自己資本比率・与信関係費用 等）

導出項目の定義（全銀協の業態合計で検証済み。差は DQ04 で毎回確認する）
    資金利益        nii                 = 資金運用収益 − 資金調達費用
                                          （金銭の信託運用見合費用は各行別表に無く未控除。業態計で 0.0〜0.2% 過小）
    業務粗利益      gross_op_profit     = 資金利益 + 信託報酬 + 役務取引等利益 + 特定取引利益 + その他業務利益
    国債等債券損益  bond_gains          = 売却益 + 償還益 − 売却損 − 償還損 − 償却
    一般貸引繰入額  general_provision   = 業務純益に含まれる一般貸倒引当金繰入額の推計（PL に単独科目が無い）
                                          繰入額≦0 の行は 0／都銀・信託は残高の前年差／他は 繰入額−個別純繰入
    実質業務純益    real_op_profit      = 業務純益 + 一般貸倒引当金繰入額
    経費            expenses            = 業務粗利益 − 実質業務純益（臨時処理分を除く経費に相当）
    コア業務純益    core_op_profit      = 実質業務純益 − 国債等債券損益
    与信関係費用    credit_cost_s1      = 貸倒引当金繰入額 − 戻入益 + 貸出金償却 − 償却債権取立益（近似）
    不良債権比率    npl_ratio           = 再生法開示債権（破産更生＋危険＋要管理）÷（同＋正常債権）
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .io_utils import FY_BASE, MAPPING_DIR, fy_end_date

KEY = ["bank_id", "series_type", "scope", "fiscal_year"]

# 一般貸倒引当金繰入額を残高の前年差で推計する業態（全銀協のシート区分 jba_group）
MAJOR_GROUPS = ["都市銀行", "信託・その他"]

# 要件 4.1 の P0 項目（欠損率チェック DQ12 の対象）
P0_ITEMS = [
    "gross_op_profit", "nii", "interest_income", "interest_expense", "fee_income_net", "bond_gains",
    "expenses", "core_op_profit", "core_op_profit_ex_it", "ordinary_profit", "net_income", "credit_cost",
    "total_assets", "net_assets", "deposits", "loans", "securities", "cash_due", "branches", "employees",
]

# 外部ソース（S6/S7）の値で上書き・補完する項目
OVERRIDE_ITEMS = ["credit_cost", "core_op_profit_ex_it", "capital_ratio"]

DEFINITION_NOTES = {
    "nii": "資金運用収益−資金調達費用（金銭の信託運用見合費用は未控除）",
    "gross_op_profit": "資金利益＋信託報酬＋役務取引等利益＋特定取引利益＋その他業務利益",
    "bond_gains": "国債等債券 売却益＋償還益−売却損−償還損−償却",
    "general_provision": "業務純益に含まれる一般貸引繰入の推計（繰入額≦0→0／都銀・信託は残高前年差／他は繰入額−個別純繰入）",
    "real_op_profit": "業務純益＋一般貸倒引当金繰入額",
    "expenses": "業務粗利益−実質業務純益（臨時処理分を除く経費に相当）",
    "core_op_profit": "実質業務純益−国債等債券損益",
    "credit_cost_s1": "貸倒引当金繰入額−戻入益＋貸出金償却−償却債権取立益（全銀協からの近似）",
    "npl_ratio": "再生法開示債権÷（同＋正常債権）",
    "branches": "国内店舗（本支店＋出張所）",
    "employees": "職員数（全銀協 一覧表）",
}


# ---------------------------------------------------------------------------
# 1. コード対応表の適用
# ---------------------------------------------------------------------------
def load_mapping() -> pd.DataFrame:
    m = pd.read_csv(MAPPING_DIR / "zenginkyo_items.csv", dtype={"code": str}, encoding="utf-8-sig")
    m["item_id"] = m["item_id"].fillna("")
    return m


def apply_mapping(stg: pd.DataFrame, mapping: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """縦持ちの全銀協データに項目IDを付ける。

    戻り値: (項目IDが付いた行, 対応表に無いコード一覧＝DQ01)
    """
    keys = mapping[["scope", "code"]].drop_duplicates()
    known = stg.merge(keys.assign(_known=True), on=["scope", "code"], how="left")
    unknown = (known[known["_known"].isna()]
               .groupby(["scope", "code", "label"], as_index=False)
               .agg(fiscal_years=("fiscal_year", lambda s: sorted(s.unique().tolist())),
                    n=("value", "size")))
    used = mapping[mapping["item_id"] != ""][["scope", "code", "item_id", "fy_from", "fy_to"]]
    out = stg.merge(used, on=["scope", "code"], how="inner")
    out = out[(out["fiscal_year"] >= out["fy_from"]) & (out["fiscal_year"] <= out["fy_to"])]
    # 同一銀行・年度・コードが重複する場合は先に出た行を採用（DQ13 で報告）
    out = out.sort_values("row_no").drop_duplicates(["fi_code", "fiscal_year", "scope", "item_id"], keep="first")
    return out.drop(columns=["fy_from", "fy_to"]), unknown


def duplicated_codes(stg: pd.DataFrame) -> pd.DataFrame:
    """同一銀行・年度・スコープで同じコードが複数回出る箇所（DQ13）。"""
    d = stg[stg.duplicated(["fi_code", "fiscal_year", "scope", "code"], keep=False)]
    return d.groupby(["fiscal_year", "scope", "code", "label"], as_index=False).agg(n_banks=("fi_code", "nunique"))


# ---------------------------------------------------------------------------
# 2. 原データ項目の横持ち
# ---------------------------------------------------------------------------
def raw_wide(items: pd.DataFrame, shihon: pd.DataFrame | None = None) -> pd.DataFrame:
    """（金融機関コード, 年度, スコープ）× 項目 の横持ちを作る。店舗数・役職員数は単体に付ける。"""
    w = items.pivot_table(index=["fi_code", "fiscal_year", "scope"], columns="item_id",
                          values="value", aggfunc="first")
    w.columns.name = None
    w = w.reset_index()
    src = (items.groupby(["fi_code", "fiscal_year", "scope"], as_index=False)
           .agg(source_id=("source_id", "first"), bank_name=("bank_name", "first"),
                jba_group=("jba_group", "first")))
    w = w.merge(src, on=["fi_code", "fiscal_year", "scope"], how="left")
    if shihon is not None and not shihon.empty:
        s = shihon.pivot_table(index=["fi_code", "fiscal_year"], columns="item_id", values="value", aggfunc="first")
        s.columns.name = None
        s = s.reset_index()
        s["branches"] = s[["branches_domestic_main", "branches_domestic_sub"]].sum(axis=1, min_count=1)
        s["employees"] = s["staff"]
        s["scope"] = "NC"
        sid = shihon.groupby(["fi_code", "fiscal_year"], as_index=False).agg(source_id_shihon=("source_id", "first"))
        w = w.merge(s.merge(sid, on=["fi_code", "fiscal_year"]), on=["fi_code", "fiscal_year", "scope"], how="left")
    return w


# ---------------------------------------------------------------------------
# 3. 系列（実績・プロフォーマ）
# ---------------------------------------------------------------------------
def _merge_fy(valid_from) -> int | None:
    """合併の有効日を含む年度（2026-01-01 → FY2025）。"""
    if valid_from is None or (isinstance(valid_from, float) and np.isnan(valid_from)):
        return None
    d = pd.Timestamp(valid_from)
    return d.year - 1 if d.month <= 3 else d.year


def build_series(rw: pd.DataFrame, dim_bank: pd.DataFrame) -> pd.DataFrame:
    """対象行（dim_bank）の実績系列とプロフォーマ系列を作る（原データ項目のみ。導出前）。

    - 対象行（is_target）: 金融機関コードの全年度を実績系列とする（存続行の実績系列）
    - 旧行（is_predecessor）: valid_to の年度まで
    - predecessor_ids を持つ行: 合併年度より前は旧行の合算をプロフォーマ系列とする
      合併年度以降はプロフォーマ＝実績（合併年度は旧行の期中分がPLに一部しか入らないため
      proforma_partial=True）
    """
    num_cols = [c for c in rw.columns if c not in ("fi_code", "fiscal_year", "scope", "source_id",
                                                   "bank_name", "jba_group", "source_id_shihon")]
    frames = []
    fi_to_bank = dim_bank.set_index("bank_id")["fi_code"].to_dict()
    for b in dim_bank.itertuples():
        own = rw[rw["fi_code"] == b.fi_code].copy()
        if getattr(b, "is_predecessor", False) and pd.notna(getattr(b, "valid_to", None)):
            own = own[own["fiscal_year"].map(fy_end_date) <= pd.Timestamp(b.valid_to)]
        own["bank_id"] = b.bank_id
        own["series_type"] = "actual"
        own["is_proforma"] = False
        frames.append(own)

        preds = b.predecessor_ids if isinstance(b.predecessor_ids, (list, tuple)) else []
        if not preds:
            continue
        mfy = _merge_fy(b.valid_from)
        pred_fis = [fi_to_bank.get(p) for p in preds if fi_to_bank.get(p)]
        before = rw[rw["fi_code"].isin(pred_fis) & (rw["fiscal_year"] < (mfy or 9999))]
        pf = (before.groupby(["fiscal_year", "scope"], as_index=False)[num_cols].sum(min_count=1))
        cnt = before.groupby(["fiscal_year", "scope"]).size().rename("n_components").reset_index()
        pf = pf.merge(cnt, on=["fiscal_year", "scope"])
        pf["source_id"] = before.groupby(["fiscal_year", "scope"])["source_id"].first().values
        after = rw[(rw["fi_code"] == b.fi_code) & (rw["fiscal_year"] >= (mfy or 9999))].copy()
        after["n_components"] = 1
        pf = pd.concat([pf, after], ignore_index=True)
        pf["fi_code"] = "+".join(pred_fis)
        pf.loc[pf["fiscal_year"] >= (mfy or 9999), "fi_code"] = b.fi_code
        pf["bank_id"] = b.bank_id
        pf["series_type"] = "proforma"
        pf["is_proforma"] = True
        pf["proforma_partial"] = pf["fiscal_year"] == mfy
        frames.append(pf)
    out = pd.concat(frames, ignore_index=True)
    out["proforma_partial"] = out.get("proforma_partial", False)
    out["proforma_partial"] = out["proforma_partial"].eq(True)
    return out


# ---------------------------------------------------------------------------
# 4. 導出項目
# ---------------------------------------------------------------------------
def _col(w: pd.DataFrame, c: str) -> pd.Series:
    return w[c] if c in w.columns else pd.Series(np.nan, index=w.index)


def add_derived(w: pd.DataFrame, keys: list[str]) -> pd.DataFrame:
    """原データ項目から導出項目を計算する。keys は系列を識別する列（年度を除く）。"""
    w = w.copy()
    exists = _col(w, "total_assets").notna() | _col(w, "ordinary_income").notna()

    def f0(c):  # 行があるのに科目が無い場合は 0 とみなす（全銀協は全科目を掲載）
        return _col(w, c).where(~exists, _col(w, c).fillna(0))

    w["nii"] = _col(w, "interest_income") - _col(w, "interest_expense")
    w["fee_income_net"] = f0("fee_income") - f0("fee_expense")
    w["trading_income_net"] = f0("trading_income") - f0("trading_expense")
    w["other_op_income_net"] = f0("other_op_income") - f0("other_op_expense")
    w["gross_op_profit"] = w["nii"] + f0("trust_fees") + w["fee_income_net"] + w["trading_income_net"] + w["other_op_income_net"]
    w["bond_gains"] = (f0("bond_sale_gains") + f0("bond_redemption_gains")
                       - f0("bond_sale_losses") - f0("bond_redemption_losses") - f0("bond_writeoffs"))
    w.loc[w["scope"] != "NC", "bond_gains"] = np.nan  # 連結表には内訳が無い

    # 一般貸倒引当金繰入額（業務純益の内訳として計上された額）。各行別表に単独科目が無いため推計する。
    #   - 貸倒引当金繰入額（E730）が 0 以下（＝全体で取崩し、戻入益に計上）の行は 0
    #   - 都銀・信託: 一般貸倒引当金残高の前年差（E730 に特定海外債権引当勘定等が混在するため）
    #   - 地銀・第二地銀ほか: 貸倒引当金繰入額 − 個別貸倒引当金純繰入額
    #   業態合計で付属表と比べた平均絶対誤差（FY2016-2025）: 地銀 1億円, 第二地銀 3億円, 都銀 36億円
    if "general_reserve_balance" in w.columns:
        prev = w[keys + ["fiscal_year", "general_reserve_balance"]].copy()
        prev["fiscal_year"] += 1
        prev = prev.rename(columns={"general_reserve_balance": "_grb_prev"})
        w = w.merge(prev, on=keys + ["fiscal_year"], how="left")
        w["general_reserve_change"] = w["general_reserve_balance"] - w["_grb_prev"]
        w = w.drop(columns="_grb_prev")
    else:
        w["general_reserve_change"] = np.nan
    exists = _col(w, "total_assets").notna() | _col(w, "ordinary_income").notna()  # merge 後に取り直す
    llp = f0("loan_loss_provision")
    major = _col(w, "jba_group").isin(MAJOR_GROUPS)
    w["general_provision"] = np.where(
        llp <= 0, 0.0,
        np.where(major, w["general_reserve_change"], llp - f0("specific_provision_net")))
    w["general_provision"] = w["general_provision"].where(exists & llp.notna())
    w["general_provision_method"] = np.select(
        [w["general_provision"].isna(), llp <= 0, major],
        [None, "取崩し(0)", "残高前年差"], default="繰入額−個別純繰入")
    w["real_op_profit"] = _col(w, "op_profit") + w["general_provision"]
    w["expenses"] = w["gross_op_profit"] - w["real_op_profit"]
    w["core_op_profit"] = w["real_op_profit"] - w["bond_gains"]
    # 与信関係費用（近似）: 貸倒引当金繰入額 − 貸倒引当金戻入益 + 貸出金償却 − 償却債権取立益
    #   （貸出債権売却損・偶発損失引当金繰入等は各行別表で区分できないため含まない）
    w["credit_cost_s1"] = (llp - f0("reversal_loan_loss_reserve")
                           + f0("loan_writeoffs") - f0("recoveries_written_off"))
    w.loc[w["scope"] != "NC", ["real_op_profit", "expenses", "core_op_profit", "credit_cost_s1"]] = np.nan

    npl = _col(w, "npl_bankrupt") + _col(w, "npl_doubtful") + _col(w, "npl_substandard")
    w["npl_claims"] = npl
    w["npl_ratio"] = npl / (npl + _col(w, "normal_claims"))
    w["yen_bonds"] = f0("jgb") + f0("local_gov_bonds") + f0("short_term_corp_bonds") + f0("corporate_bonds")
    w["securities_other"] = _col(w, "securities") - w["yen_bonds"] - f0("stocks")
    w.loc[w["scope"] != "NC", ["yen_bonds", "securities_other"]] = np.nan
    w["deposits_total"] = _col(w, "deposits") + f0("ncd")
    # 投資信託解約損益は全銀協に無い → IR値（S6）で補完。無ければ欠損のまま
    if "core_op_profit_ex_it" not in w.columns:
        w["core_op_profit_ex_it"] = np.nan
    # 与信関係費用: 既定は全銀協からの近似。IR値があれば overlay_external で上書き
    w["credit_cost"] = w["credit_cost_s1"]
    w["credit_cost_source"] = np.where(w["credit_cost"].notna(), "S1近似", None)
    return w


# ---------------------------------------------------------------------------
# 5. 外部ソースの重ね合わせ（S6 IR手入力・S7 金融庁一覧）
# ---------------------------------------------------------------------------
def overlay_external(panel: pd.DataFrame, manual: pd.DataFrame, fsa_bank: pd.DataFrame,
                     dim_bank: pd.DataFrame) -> pd.DataFrame:
    """IR手入力値（bank_id 単位）と金融庁一覧（金融機関コード単位, FY2025）を重ねる。

    優先順位: S6 IR（verified=true）> S6 IR（未確認）> S7 金融庁一覧 > S1 近似
    プロフォーマ系列の合併前年度には比率（自己資本比率など）を付けない。
    """
    p = panel.copy()
    for c in ("capital_ratio", "capital_ratio_basis", "capital_ratio_source", "core_op_profit_ex_it_source"):
        if c not in p.columns:
            p[c] = np.nan if not c.endswith(("_basis", "_source")) else None

    # S7: 金融庁 中小・地域金融機関情報一覧（自己資本比率は単体・国内基準）
    if fsa_bank is not None and not fsa_bank.empty:
        fi_to_bank = dim_bank.dropna(subset=["fi_code"]).query("is_target").set_index("fi_code")["bank_id"]
        f = fsa_bank.assign(bank_id=fsa_bank["fi_code"].map(fi_to_bank)).dropna(subset=["bank_id"])
        for r in f.itertuples():
            m = (p["bank_id"] == r.bank_id) & (p["fiscal_year"] == r.fiscal_year) & (p["scope"] == "NC")
            if pd.notna(r.capital_ratio):
                p.loc[m, "capital_ratio"] = r.capital_ratio
                p.loc[m, "capital_ratio_basis"] = "国内基準（金融庁一覧）"
                p.loc[m, "capital_ratio_source"] = "S7"

    # S6: IR手入力（未確認→確認済みの順に上書きして、確認済みを優先）
    if manual is not None and not manual.empty:
        mm = manual[manual["period_type"] == "FY"].sort_values("verified")
        for r in mm.itertuples():
            m = (p["bank_id"] == r.bank_id) & (p["fiscal_year"] == r.fiscal_year) & (p["scope"] == r.scope)
            if r.item_id not in p.columns:
                p[r.item_id] = np.nan
            if r.item_id in ("capital_ratio", "npl_ratio") or r.item_id.endswith("_ratio"):
                m &= ~(p["is_proforma"] & (p["fi_code"].astype(str).str.contains(r"\+")))
            p.loc[m, r.item_id] = r.value
            src = "S6" + ("" if r.verified else "（未確認）")
            if r.item_id == "credit_cost":
                p.loc[m, "credit_cost_source"] = src
            elif r.item_id == "capital_ratio":
                p.loc[m, "capital_ratio_source"] = src
                p.loc[m, "capital_ratio_basis"] = r.basis
            elif r.item_id == "core_op_profit_ex_it":
                p.loc[m, "core_op_profit_ex_it_source"] = src
    return p


# ---------------------------------------------------------------------------
# パネル全体
# ---------------------------------------------------------------------------
def build_target_panel(rw: pd.DataFrame, dim_bank: pd.DataFrame, manual: pd.DataFrame | None = None,
                       fsa_bank: pd.DataFrame | None = None) -> pd.DataFrame:
    """対象行の分析用パネル（単体・連結、実績・プロフォーマ）を作る。"""
    s = build_series(rw, dim_bank)
    s = add_derived(s, keys=["bank_id", "series_type", "scope"])
    s = overlay_external(s, manual, fsa_bank, dim_bank)
    # 付帯情報とフラグ
    attrs = dim_bank.set_index("bank_id")
    for c in ("bank_name", "peer_group", "bank_type_jba", "bank_type_fsa", "prefecture", "is_target", "is_predecessor"):
        if c in attrs.columns:
            s[c if c != "bank_name" else "bank_name_master"] = s["bank_id"].map(attrs[c])
    s["is_base_year"] = s["fiscal_year"] == FY_BASE
    s["period_type"] = "FY"
    s["unit"] = "百万円"
    # 合併年度フラグ（実績系列で旧行の取り込みがある年度）
    mfy = attrs["valid_from"].map(_merge_fy) if "valid_from" in attrs.columns else pd.Series(dtype=float)
    s["merger_year"] = s["fiscal_year"] == s["bank_id"].map(mfy)
    # 分析に使う系列: プロフォーマ系列がある行はプロフォーマ、無ければ実績（要件 2.5）
    has_pf = set(s.loc[s["is_proforma"], "bank_id"])
    s["use_for_analysis"] = np.where(s["bank_id"].isin(has_pf), s["is_proforma"], ~s["is_proforma"])
    s.loc[s["is_predecessor"].fillna(False).astype(bool), "use_for_analysis"] = False
    lead = KEY + ["is_proforma", "fi_code", "bank_name_master", "peer_group", "bank_type_jba",
                  "use_for_analysis", "is_base_year", "merger_year", "proforma_partial"]
    lead = [c for c in lead if c in s.columns]
    rest = [c for c in s.columns if c not in lead]
    return s[lead + rest].sort_values(KEY).reset_index(drop=True)


def build_all_banks_panel(rw: pd.DataFrame) -> pd.DataFrame:
    """全銀協の全掲載行（単体・実績）のパネル。対象行の拡張（30〜40行）や業態内分布の参照用。"""
    w = rw[rw["scope"] == "NC"].copy()
    w = add_derived(w, keys=["fi_code", "scope"])
    return w.sort_values(["fi_code", "fiscal_year"]).reset_index(drop=True)


def panel_to_long(panel: pd.DataFrame, items: list[str]) -> pd.DataFrame:
    """パネルを fact_bank_item（縦持ち）に戻す（要件 6.2）。"""
    cols = [c for c in items if c in panel.columns]
    long = panel.melt(id_vars=KEY + ["is_proforma", "period_type", "source_id"], value_vars=cols,
                      var_name="item_id", value_name="value").dropna(subset=["value"])
    long["unit"] = np.where(long["item_id"].str.endswith("_ratio"), "ratio", "百万円")
    long.loc[long["item_id"].isin(["branches", "employees", "staff", "officers", "bank_agents"]) |
             long["item_id"].str.startswith("branches_"), "unit"] = "件・人"
    long["definition_note"] = long["item_id"].map(DEFINITION_NOTES)
    return long.reset_index(drop=True)
