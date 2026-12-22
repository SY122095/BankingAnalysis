"""
金利データの読込（S2 日銀API・S3 財務省 国債金利）と集計

    fact_rate         : 系列 × 日付（原頻度。日次・週次・月次）            → staging
    dim_rate_series   : 系列の名称・単位・頻度・最終更新日                 → staging
    rate_monthly      : 月次（日次・週次は月中平均と月末値）                → mart
    rate_fiscal_year  : 年度（4月〜3月）の平均と年度末値                    → mart

日銀JSONの構造（実ファイルで確認）
    RESULTSET[].{SERIES_CODE, NAME_OF_TIME_SERIES_J, UNIT_J, FREQUENCY, CATEGORY_J, LAST_UPDATE,
                 VALUES.{SURVEY_DATES[], VALUES[]}}
    SURVEY_DATES は整数。日次・週次 YYYYMMDD、月次 YYYYMM。欠損は null
"""
from __future__ import annotations

import io
import json
import re

import pandas as pd

from .io_utils import RAW_DIR, fiscal_year_of_date, latest_dated_dir, source_id_of

ERA_BASE = {"S": 1925, "H": 1988, "R": 2018}


# ---------------------------------------------------------------------------
# S2 日銀
# ---------------------------------------------------------------------------
def _boj_date(v) -> pd.Timestamp | None:
    if v is None:
        return None
    s = str(v)
    if re.fullmatch(r"\d{8}", s):
        return pd.Timestamp(s)
    if re.fullmatch(r"\d{6}", s):
        return pd.Period(f"{s[:4]}-{s[4:]}", "M").to_timestamp("M")
    m = re.fullmatch(r"(\d{4})0?([1-4])", s) if len(s) == 5 else None  # 四半期 YYYYQ（念のため）
    if m:
        return pd.Period(f"{m.group(1)}Q{m.group(2)}", "Q").to_timestamp("Q")
    return None


def parse_boj_file(path) -> tuple[pd.DataFrame, pd.DataFrame]:
    """日銀APIの応答JSON1ファイルを (データ縦持ち, 系列情報) に変換する。"""
    payload = json.loads(open(path, encoding="utf-8").read())
    db = payload.get("PARAMETER", {}).get("DB")
    data, meta = [], []
    for s in payload.get("RESULTSET", []):
        vals = s.get("VALUES") or {}
        dates, values = vals.get("SURVEY_DATES") or [], vals.get("VALUES") or []
        meta.append({"series_code": s.get("SERIES_CODE"), "db": db, "name": s.get("NAME_OF_TIME_SERIES_J"),
                     "unit": s.get("UNIT_J"), "frequency": s.get("FREQUENCY"), "category": s.get("CATEGORY_J"),
                     "last_update": s.get("LAST_UPDATE")})
        for d, v in zip(dates, values):
            if d is None:
                continue
            data.append((s.get("SERIES_CODE"), db, _boj_date(d), str(d), v, s.get("FREQUENCY")))
    df = pd.DataFrame(data, columns=["series_code", "db", "date", "date_raw", "value", "frequency"])
    df["value"] = pd.to_numeric(df["value"], errors="coerce")
    df["source_id"] = source_id_of(path)
    return df, pd.DataFrame(meta)


def load_boj(as_of: str | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """data/raw/S2/data/{取得日}/{DB}/*.json を読む。DBごとに最新の取得日を使う。

    戻り値: (fact_rate 形式のデータ, dim_rate_series)
    """
    base = RAW_DIR / "S2" / "data"
    if not base.exists():
        return pd.DataFrame(), pd.DataFrame()
    dbs = sorted({p.name for d in base.iterdir() if d.is_dir() for p in d.iterdir() if p.is_dir()})
    frames, metas = [], []
    for db in dbs:
        d = (base / as_of) if as_of else latest_dated_dir(base, must_contain=db)
        if d is None or not (d / db).exists():
            continue
        for f in sorted((d / db).glob("*.json")):
            df, meta = parse_boj_file(f)
            df = df.dropna(subset=["value"])  # 値の無い行（廃止系列・週次の空欄）は先に落とす
            if not df.empty:
                frames.append(df)
            metas.append(meta.assign(retrieved=d.name))
    data = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
    meta = pd.concat(metas, ignore_index=True) if metas else pd.DataFrame()
    if data.empty:
        return data, meta
    data = data.dropna(subset=["date"]).drop_duplicates(["series_code", "date"], keep="last")
    # 値がすべて欠損の系列（廃止系列など）は落とす
    alive = data.groupby("series_code")["value"].apply(lambda s: s.notna().any())
    data = data[data["series_code"].isin(alive[alive].index)]
    meta = meta.drop_duplicates("series_code", keep="last")
    meta = meta[meta["series_code"].isin(alive[alive].index)]
    stats = data.dropna(subset=["value"]).groupby("series_code")["date"].agg(first_date="min", last_date="max")
    meta = meta.merge(stats, left_on="series_code", right_index=True, how="left")
    meta["source"] = "S2"
    data["source"] = "S2"
    return data.reset_index(drop=True), meta.reset_index(drop=True)


# ---------------------------------------------------------------------------
# S3 財務省 国債金利
# ---------------------------------------------------------------------------
def wareki_to_date(s) -> pd.Timestamp:
    m = re.match(r"([SHR])(\d+)\.(\d+)\.(\d+)", str(s).strip())
    if not m:
        return pd.NaT
    era, y, mo, d = m.groups()
    return pd.Timestamp(ERA_BASE[era] + int(y), int(mo), int(d))


def parse_jgb_csv(path) -> pd.DataFrame:
    """国債金利CSV（CP932・1行目タイトル・和暦・欠損「-」）を縦持ちにする。"""
    text = open(path, "rb").read().decode("cp932", errors="replace")
    df = pd.read_csv(io.StringIO(text), skiprows=1, dtype=str)
    df = df.rename(columns={df.columns[0]: "date_raw"})
    df["date"] = df["date_raw"].map(wareki_to_date)
    df = df.dropna(subset=["date"])  # 末尾の注記行を除く
    long = df.melt(id_vars=["date_raw", "date"], var_name="tenor", value_name="value")
    long["tenor_years"] = pd.to_numeric(long["tenor"].str.extract(r"(\d+)")[0], errors="coerce")
    long["value"] = pd.to_numeric(long["value"].replace({"-": None, "－": None}), errors="coerce")
    long = long.dropna(subset=["tenor_years"])
    long["tenor_years"] = long["tenor_years"].astype(int)
    long["series_code"] = "JGB" + long["tenor_years"].astype(str) + "Y"
    long["source_id"] = source_id_of(path)
    return long[["series_code", "tenor_years", "date", "date_raw", "value", "source_id"]]


def load_jgb(start: str = "2002-08-01") -> tuple[pd.DataFrame, pd.DataFrame]:
    """最新取得日の jgbcm_all.csv（過去分）と jgbcm.csv（当月分）を結合する。10年−2年スプレッドも作る。"""
    d = latest_dated_dir(RAW_DIR / "S3")
    if d is None:
        return pd.DataFrame(), pd.DataFrame()
    frames = [parse_jgb_csv(f) for f in [d / "jgbcm_all.csv", d / "jgbcm.csv"] if f.exists()]
    data = pd.concat(frames, ignore_index=True).drop_duplicates(["series_code", "date"], keep="last")
    data = data[data["date"] >= pd.Timestamp(start)]
    wide = data.pivot_table(index="date", columns="tenor_years", values="value")
    if {2, 10} <= set(wide.columns):
        sp = (wide[10] - wide[2]).rename("value").reset_index()
        sp["series_code"], sp["tenor_years"], sp["date_raw"] = "JGB_10Y_2Y", None, None
        sp["source_id"] = data["source_id"].iloc[-1]
        data = pd.concat([data, sp], ignore_index=True)
    data["db"], data["frequency"], data["source"] = "MOF_JGB", "DAILY", "S3"
    meta = (data.groupby("series_code", as_index=False)
            .agg(first_date=("date", "min"), last_date=("date", "max")))
    meta["name"] = meta["series_code"].map(lambda c: "国債金利 10年−2年スプレッド" if c == "JGB_10Y_2Y"
                                           else f"国債金利 {c[3:-1]}年（半年複利・名目）")
    meta["unit"], meta["frequency"], meta["db"], meta["source"] = "年％", "DAILY", "MOF_JGB", "S3"
    meta["retrieved"] = d.name
    return data.drop(columns=["tenor_years"]).reset_index(drop=True), meta


# ---------------------------------------------------------------------------
# 集計（月次・年度）
# ---------------------------------------------------------------------------
def to_monthly(fact_rate: pd.DataFrame) -> pd.DataFrame:
    """月次に集計する。日次・週次は月中平均（avg）と月末最終値（eom）、月次はそのまま。"""
    f = fact_rate.dropna(subset=["value"]).copy()
    f["month"] = f["date"].dt.to_period("M").dt.to_timestamp("M")
    g = f.sort_values("date").groupby(["series_code", "month"])
    out = g.agg(avg=("value", "mean"), eom=("value", "last"), n_obs=("value", "size"),
                frequency=("frequency", "first"), source=("source", "first")).reset_index()
    out["fiscal_year"] = out["month"].map(fiscal_year_of_date)
    return out.rename(columns={"month": "date"})


def to_fiscal_year(monthly: pd.DataFrame, min_months: int = 12) -> pd.DataFrame:
    """年度（4月〜3月）の平均と年度末値（3月の月末値）。月数が足りない年度は is_complete=False。"""
    g = monthly.sort_values("date").groupby(["series_code", "fiscal_year"])
    out = g.agg(fy_avg=("avg", "mean"), fy_end=("eom", "last"), n_months=("avg", "size"),
                last_month=("date", "max")).reset_index()
    out["is_complete"] = (out["n_months"] >= min_months) & (out["last_month"].dt.month == 3)
    out["fy_change"] = out.groupby("series_code")["fy_end"].diff()
    return out


def stale_series(meta: pd.DataFrame, as_of: pd.Timestamp | None = None) -> pd.DataFrame:
    """最終データ日が想定より古い系列（DQ10）。日次10日・週次21日・月次100日超を古いとみなす。"""
    as_of = as_of or pd.Timestamp.today().normalize()
    lim = {"DAILY": 10, "MONTHLY": 100}
    m = meta.copy()
    m["max_lag_days"] = m["frequency"].map(lambda f: 21 if str(f).startswith("WEEKLY") else lim.get(str(f), 100))
    m["lag_days"] = (as_of - pd.to_datetime(m["last_date"])).dt.days
    return m[m["lag_days"] > m["max_lag_days"]]

