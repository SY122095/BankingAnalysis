"""
外部・手入力ソースの読込

    S6 IR手入力         : data/manual_input/ir_values.csv → fact_bank_item_manual
    S7 金融庁一覧        : 中小・地域金融機関情報一覧（地域銀行の機関別, 単年）→ fsa_bank_snapshot
    S7 銀行の決算の状況  : 地域銀行の業態合計（3月期）→ fsa_regional_aggregate（突合の参考）
    政策金利イベント     : configs/policy_rate_events.yaml → fact_policy_rate_event
"""
from __future__ import annotations

import re
import unicodedata

import pandas as pd

from .io_utils import MANUAL_DIR, RAW_DIR, latest_dated_dir, source_id_of

IR_REQUIRED = ["bank_id", "fiscal_year", "period_type", "scope", "item_id", "value", "unit", "source_url", "page"]


# ---------------------------------------------------------------------------
# S6 IR手入力
# ---------------------------------------------------------------------------
def load_manual_ir() -> tuple[pd.DataFrame, pd.DataFrame]:
    """手入力シートを読み、型をそろえる。必須列が空の行は除外して問題一覧に出す。

    単位: unit が "%" の値は小数（ratio）に、"億円" は百万円に換算する。
    戻り値: (有効な行, 問題のある行の一覧)
    """
    path = MANUAL_DIR / "ir_values.csv"
    if not path.exists():
        return pd.DataFrame(columns=IR_REQUIRED + ["verified"]), pd.DataFrame()
    df = pd.read_csv(path, dtype=str, encoding="utf-8-sig")
    if df.empty:
        return df, pd.DataFrame()
    issues = []
    for c in IR_REQUIRED:
        if c not in df.columns:
            df[c] = None
        bad = df[c].isna() | df[c].astype(str).str.strip().eq("")
        for i in df.index[bad]:
            issues.append({"row": i + 2, "bank_id": df.at[i, "bank_id"], "issue": f"{c} が空欄"})
    bad_rows = {x["row"] - 2 for x in issues}
    ok = df.drop(index=list(bad_rows)).copy()
    ok["fiscal_year"] = pd.to_numeric(ok["fiscal_year"], errors="coerce").astype("Int64")
    ok["value"] = pd.to_numeric(ok["value"].str.replace(",", ""), errors="coerce")
    unit = ok["unit"].str.strip()
    ok.loc[unit.isin(["%", "％", "pct"]), "value"] /= 100
    ok.loc[unit.isin(["%", "％", "pct"]), "unit"] = "ratio"
    ok.loc[unit.eq("億円"), "value"] *= 100
    ok.loc[unit.eq("億円"), "unit"] = "百万円"
    ok["verified"] = ok.get("verified", "false").astype(str).str.lower().eq("true")
    ok["source_system"] = "S6"
    return ok.reset_index(drop=True), pd.DataFrame(issues)


# ---------------------------------------------------------------------------
# S7 金融庁
# ---------------------------------------------------------------------------
def _norm(s) -> str:
    return re.sub(r"[\s　\n]", "", unicodedata.normalize("NFKC", str(s)))


def load_fsa_bank_snapshot() -> pd.DataFrame:
    """中小・地域金融機関情報一覧（地銀・第二地銀）を読む。

    ファイル名の年（例: 2026-1.xlsx → 2026年3月末 → FY2025）を年度とする。
    金額は億円（単位未満切り捨て）→ 百万円、比率は % → 小数に換算。
    """
    d = latest_dated_dir(RAW_DIR / "S7" / "chusho_shihyou")
    if d is None:
        return pd.DataFrame()
    target = None
    for f in sorted(d.glob("*.xls*")):
        xl = pd.ExcelFile(f)
        if any("地銀" in s for s in xl.sheet_names):
            target = f
            break
    if target is None:
        return pd.DataFrame()
    df = pd.read_excel(target, sheet_name=0, header=None, dtype=object)
    hdr = [_norm(v) for v in df.iloc[0]]

    def col(*keys):
        for j, h in enumerate(hdr):
            if all(k in h for k in keys):
                return j
        return None

    cols = {"bank_type_fsa_src": col("種別"), "prefecture": col("都道府県"), "fi_code": col("コード"),
            "bank_name": col("金融機関名"), "branches": col("店舗数"), "deposits_oku": col("預金"),
            "loans_oku": col("貸出金"), "capital_ratio_pct": col("自己資本比率"), "npl_ratio_pct": col("不良債権比率")}
    body = df.iloc[2:].copy()
    out = pd.DataFrame({k: body[j].values for k, j in cols.items() if j is not None})
    out = out[out["fi_code"].notna()]
    out["fi_code"] = out["fi_code"].map(lambda v: str(int(v)).zfill(4) if isinstance(v, (int, float)) else str(v).strip().zfill(4))
    for c in ("branches", "deposits_oku", "loans_oku", "capital_ratio_pct", "npl_ratio_pct"):
        if c in out:
            out[c] = pd.to_numeric(out[c], errors="coerce")
    out["deposits"] = out["deposits_oku"] * 100
    out["loans"] = out["loans_oku"] * 100
    out["capital_ratio"] = out["capital_ratio_pct"] / 100
    out["npl_ratio"] = out["npl_ratio_pct"] / 100
    y = re.search(r"(\d{4})", target.name)
    out["fiscal_year"] = int(y.group(1)) - 1 if y else None
    out["source_id"] = source_id_of(target)
    return out.reset_index(drop=True)


def load_fsa_regional_aggregate() -> pd.DataFrame:
    """銀行の決算の状況（地域銀行・3月期）の業態合計を縦持ちにする（億円）。"""
    d = latest_dated_dir(RAW_DIR / "S7" / "ginkou_kessan")
    if d is None:
        return pd.DataFrame()
    for f in sorted(d.glob("*.xls*")):
        xl = pd.ExcelFile(f)
        sheet = next((s for s in xl.sheet_names if "地域銀行" in s and "3月" in s), None)
        if sheet is None:
            continue
        df = pd.read_excel(f, sheet_name=sheet, header=None, dtype=object)
        hdr_row = 2
        years = {}
        for j, v in df.iloc[hdr_row].items():
            if pd.isna(v):
                continue
            ts = pd.to_datetime(str(v).replace("/", "-") + ("-01" if re.fullmatch(r"\d{4}/\d{1,2}", str(v)) else ""),
                                errors="coerce")
            if pd.notna(ts):
                years[j] = ts.year - 1 if ts.month <= 3 else ts.year
        rows = []
        for i in range(hdr_row + 1, len(df)):
            label = next((str(df.iat[i, c]).strip() for c in range(0, 4) if pd.notna(df.iat[i, c])), "")
            if not label or label.startswith("*") or label.startswith("（"):
                if rows:
                    break  # 最初の表（損益）だけを読む
                continue
            for j, fy in years.items():
                v = pd.to_numeric(df.iat[i, j], errors="coerce")
                if pd.notna(v):
                    rows.append({"label": label, "fiscal_year": fy, "value_oku": float(v)})
        out = pd.DataFrame(rows)
        if not out.empty:
            out["source_id"] = source_id_of(f)
            out["file"] = f.name
        return out
    return pd.DataFrame()


# ---------------------------------------------------------------------------
# 政策金利イベント
# ---------------------------------------------------------------------------
def load_policy_events() -> pd.DataFrame:
    from bank_ingest.policy import load_policy_events as _load
    ev = _load()
    if ev.empty:
        return ev
    if "effective_date" not in ev.columns:
        ev["effective_date"] = pd.NaT
    ev["effective_date"] = ev["effective_date"].fillna(ev["decision_date"] + pd.Timedelta(days=1))
    if "verified" not in ev.columns:
        ev["verified"] = False
    ev["verified"] = ev["verified"].fillna(False).astype(bool)
    cols = ["decision_date", "effective_date", "target_rate", "decision", "source_url", "verified"]
    return ev[[c for c in cols if c in ev.columns] + [c for c in ev.columns if c not in cols]]


def policy_rate_daily(events: pd.DataFrame, start: str = "2015-04-01", end: str | None = None) -> pd.DataFrame:
    """誘導目標を日次に展開する（効力発生日から次の変更まで同じ値）。2024年3月より前は欠損。"""
    if events.empty:
        return pd.DataFrame()
    end = end or pd.Timestamp.today().normalize()
    days = pd.DataFrame({"date": pd.date_range(start, end, freq="D")})
    ev = events.sort_values("effective_date")[["effective_date", "target_rate"]]
    out = pd.merge_asof(days, ev, left_on="date", right_on="effective_date", direction="backward")
    return out.drop(columns="effective_date")

