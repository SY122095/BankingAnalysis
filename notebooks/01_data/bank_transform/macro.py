"""
マクロ・地域統計の読込（S4 e-Stat）と年度集計

    fact_macro        : 指標 × 地域 × 期間（原頻度）          → staging
    macro_fiscal_year : 指標 × 地域 × 年度                    → mart
    macro_bank_year   : 銀行（本店所在都道府県）× 年度 × 指標 → mart（パネル分析の地域経済変数）

e-Stat の getStatsData 応答は data/raw/S4/data/{取得日}/{表名}/*.json に保存されている前提
（00_data_collect の 4-3 で取得）。未取得の場合は空の DataFrame を返す。
内閣府（GDP・県民経済計算）のファイルはレイアウトが表ごとに異なるため、取得後に個別に読込処理を追加する。
"""
from __future__ import annotations

import json
import re

import pandas as pd

from .io_utils import RAW_DIR, fiscal_year_of_date, latest_dated_dir, logger, source_id_of

PREF_CODES = {
    "北海道": "01", "青森県": "02", "岩手県": "03", "宮城県": "04", "秋田県": "05", "山形県": "06", "福島県": "07",
    "茨城県": "08", "栃木県": "09", "群馬県": "10", "埼玉県": "11", "千葉県": "12", "東京都": "13", "神奈川県": "14",
    "新潟県": "15", "富山県": "16", "石川県": "17", "福井県": "18", "山梨県": "19", "長野県": "20", "岐阜県": "21",
    "静岡県": "22", "愛知県": "23", "三重県": "24", "滋賀県": "25", "京都府": "26", "大阪府": "27", "兵庫県": "28",
    "奈良県": "29", "和歌山県": "30", "鳥取県": "31", "島根県": "32", "岡山県": "33", "広島県": "34", "山口県": "35",
    "徳島県": "36", "香川県": "37", "愛媛県": "38", "高知県": "39", "福岡県": "40", "佐賀県": "41", "長崎県": "42",
    "熊本県": "43", "大分県": "44", "宮崎県": "45", "鹿児島県": "46", "沖縄県": "47",
}


def estat_time(code: str) -> tuple[pd.Timestamp | None, str]:
    """e-Stat の時間コード（YYYY00MMNN 等）を (期末日, 頻度) に変換する。

    2025000000 → 年、2025000101 → 2025年1月、2025000103 → 1〜3月（四半期）、2025100000 → 年度 など
    """
    s = re.sub(r"\D", "", str(code))
    if len(s) != 10:
        return None, "unknown"
    y, kind, m1, m2 = int(s[:4]), s[4:6], int(s[6:8]), int(s[8:10])
    if m1 == 0 and m2 == 0:
        if kind == "10":  # 年度
            return pd.Timestamp(y + 1, 3, 31), "fiscal_year"
        return pd.Timestamp(y, 12, 31), "year"
    if m1 == m2:
        return pd.Period(f"{y}-{m1:02d}", "M").to_timestamp("M"), "month"
    return pd.Period(f"{y}-{m2:02d}", "M").to_timestamp("M"), "range"


def parse_estat_file(path, indicator_id: str) -> pd.DataFrame:
    payload = json.loads(open(path, encoding="utf-8").read())
    root = payload.get("GET_STATS_DATA", {})
    sd = root.get("STATISTICAL_DATA", {})
    values = sd.get("DATA_INF", {}).get("VALUE", [])
    if isinstance(values, dict):
        values = [values]
    if not values:
        return pd.DataFrame()
    # 分類名（CLASS_INF）
    names = {}
    objs = sd.get("CLASS_INF", {}).get("CLASS_OBJ", [])
    for o in (objs if isinstance(objs, list) else [objs]):
        cls = o.get("CLASS", [])
        for c in (cls if isinstance(cls, list) else [cls]):
            names[(o.get("@id"), c.get("@code"))] = c.get("@name")
    df = pd.DataFrame(values).rename(columns=lambda c: "value" if c == "$" else c.lstrip("@"))
    df["value"] = pd.to_numeric(df["value"], errors="coerce")
    for dim in [c for c in df.columns if c in ("area", "cat01", "cat02", "cat03", "tab", "time")]:
        df[f"{dim}_name"] = df[dim].map(lambda v, d=dim: names.get((d, v)))
    conv = df["time"].map(estat_time)
    df["period_end"] = [t for t, _ in conv]
    df["frequency"] = [f for _, f in conv]
    df["indicator_id"] = indicator_id
    df["stats_data_id"] = sd.get("TABLE_INF", {}).get("@id")
    df["source_id"] = source_id_of(path)
    return df


def load_estat(tables_cfg: dict) -> pd.DataFrame:
    """configs/estat_tables.yaml の表名ごとに、最新取得日のJSONを読み fact_macro にする。"""
    base = RAW_DIR / "S4" / "data"
    if not base.exists():
        logger.warning("e-Stat のデータが未取得です（data/raw/S4/data がありません）")
        return pd.DataFrame()
    frames = []
    for name in (tables_cfg.get("tables") or {}):
        d = latest_dated_dir(base, must_contain=name)
        if d is None:
            logger.warning("e-Stat %s: 未取得", name)
            continue
        for f in sorted((d / name).glob("*.json")):
            part = parse_estat_file(f, name)
            if not part.empty:
                part["vintage_date"] = pd.Timestamp(d.name)
                frames.append(part)
    if not frames:
        return pd.DataFrame()
    out = pd.concat(frames, ignore_index=True)
    out["area_code"] = out.get("area", pd.Series("00000", index=out.index)).fillna("00000")
    out["base_year"] = out["indicator_id"].str.extract(r"base(\d{4})")[0]
    return out


def splice_index(old: pd.Series, new: pd.Series) -> pd.Series:
    """重なり期間の平均比で旧基準系列を新基準の水準にそろえ、新基準を優先して接続する。"""
    overlap = old.index.intersection(new.index)
    if len(overlap) == 0:
        raise ValueError("重なり期間がありません")
    ratio = new.loc[overlap].mean() / old.loc[overlap].mean()
    return pd.concat([old.loc[old.index < overlap.min()] * ratio, new]).sort_index()


def splice_cpi(fact_macro: pd.DataFrame, old_id: str = "cpi_base2020", new_id: str = "cpi_base2025",
               out_id: str = "cpi_core_spliced") -> pd.DataFrame:
    """CPI（生鮮食品を除く総合）の2020年基準と2025年基準を接続した系列を作る（全国・月次）。"""
    def series(i):
        s = fact_macro[(fact_macro["indicator_id"] == i) & (fact_macro["frequency"] == "month")
                       & (fact_macro["area_code"] == "00000")]
        return s.groupby("period_end")["value"].first()
    old, new = series(old_id), series(new_id)
    if old.empty or new.empty:
        return pd.DataFrame()
    sp = splice_index(old, new).rename("value").reset_index()
    sp["indicator_id"], sp["area_code"], sp["frequency"], sp["base_year"] = out_id, "00000", "month", "2025"
    return sp


def to_fiscal_year(fact_macro: pd.DataFrame) -> pd.DataFrame:
    """年度集計。月次は年度平均（12か月そろった年度のみ is_complete）、年・年度値はその年度に割り当てる。

    暦年の値（人口推計の10月1日現在など）は、その暦年を含む年度（同じ年の4月始まり）に割り当てる。
    """
    if fact_macro.empty:
        return pd.DataFrame()
    f = fact_macro.dropna(subset=["period_end", "value"]).copy()
    keys = ["indicator_id", "area_code"] + [c for c in ("cat01",) if c in f.columns]
    f["fiscal_year"] = f.apply(
        lambda r: r["period_end"].year if r["frequency"] == "year"
        else fiscal_year_of_date(r["period_end"]), axis=1)
    g = f.groupby(keys + ["fiscal_year", "frequency"], dropna=False)
    out = g.agg(value=("value", "mean"), n_obs=("value", "size")).reset_index()
    out["is_complete"] = (out["frequency"] != "month") | (out["n_obs"] >= 12)
    return out


def to_bank_year(macro_fy: pd.DataFrame, dim_bank: pd.DataFrame) -> pd.DataFrame:
    """銀行の本店所在都道府県の地域指標を銀行×年度に付ける（成長率も計算）。"""
    if macro_fy.empty:
        return pd.DataFrame()
    m = macro_fy.copy()
    m["pref_code"] = m["area_code"].astype(str).str[:2]
    m = m[m["area_code"].astype(str).str.endswith("000") & (m["pref_code"] != "00")]
    banks = dim_bank[dim_bank["is_target"]][["bank_id", "prefecture"]].copy()
    banks["pref_code"] = banks["prefecture"].map(PREF_CODES)
    out = banks.merge(m, on="pref_code", how="inner").sort_values(["bank_id", "indicator_id", "fiscal_year"])
    out["growth"] = out.groupby(["bank_id", "indicator_id"])["value"].pct_change(fill_method=None)
    return out
