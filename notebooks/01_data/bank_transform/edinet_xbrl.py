"""
EDINET 有価証券報告書（XBRL→CSV, type=5）の読込（S5）

CSV（ZIP内 XBRL_TO_CSV/jpcrp*.csv, タブ区切り・UTF-16）の列（実ファイルで確認）
    要素ID, 項目名, コンテキストID, 相対年度, 連結・個別, 期間・時点, ユニットID, 単位, 値
ファイル名: jpcrp030000-asr-001_{EDINETコード}-000_{期末日}_{回次}_{提出日}.csv

主に「主要な経営指標等の推移（…SummaryOfBusinessResults）」の要素を使う。
    - 連結はコンテキストに _NonConsolidatedMember が無いもの、個別は付くもの
    - 当期（CurrentYear…）に加え、前1〜4期（Prior{n}Year…）の値も入っている
      → 10年制約で取得できない FY2015 の値を FY2016 の有報の前期値で補える
    - 訂正報告書（130）は提出日が新しい方を優先する

出力
    fact_edinet_item       : 書類 × 年度 × スコープ × 項目（staging）
    group_financial_panel  : L3（グループ最上位の連結）グループ × 年度（mart）
    bank_consolidated_edinet: L2（HD傘下銀行の連結・単体の補完）銀行 × 年度（mart）
"""
from __future__ import annotations

import io
import re
import zipfile
from pathlib import Path

import pandas as pd

from .io_utils import MAPPING_DIR, RAW_DIR, logger, source_id_of
from .master import assigned_filer

CTX_RE = re.compile(r"^(CurrentYear|Prior(\d)Year)(Instant|Duration)(_NonConsolidatedMember)?$")
FNAME_RE = re.compile(r"_(E\d{5})-\d{3}_(\d{4}-\d{2}-\d{2})_(\d{2})_(\d{4}-\d{2}-\d{2})\.csv$")


def load_element_map() -> pd.DataFrame:
    return pd.read_csv(MAPPING_DIR / "edinet_elements.csv", encoding="utf-8")


def _fy(period_end: str) -> int:
    d = pd.Timestamp(period_end)
    return d.year - 1 if d.month <= 3 else d.year


def parse_csv_zip(path: Path, element_map: pd.DataFrame) -> pd.DataFrame:
    """type=5 の ZIP を読み、対応表にある要素だけを縦持ちで返す。"""
    with zipfile.ZipFile(path) as zf:
        names = [n for n in zf.namelist() if n.lower().endswith(".csv") and "jpcrp" in n]
        if not names:
            return pd.DataFrame()
        name = names[0]
        df = pd.read_csv(io.BytesIO(zf.read(name)), sep="\t", encoding="utf-16", dtype=str)
    m = FNAME_RE.search(name)
    if not m:
        logger.warning("ファイル名から期末日を読めません: %s", name)
        return pd.DataFrame()
    edinet_code, period_end, _, submit_date = m.groups()
    df["local"] = df["要素ID"].str.split(":").str[-1]
    rows = []
    for e in element_map.itertuples():
        hit = df[df["local"].str.match(e.element_pattern, na=False)]
        for r in hit.itertuples(index=False):
            cm = CTX_RE.match(str(r[2]))  # コンテキストID
            if not cm:
                continue  # セグメント等の別メンバーは使わない
            rel = 0 if cm.group(1) == "CurrentYear" else int(cm.group(2))
            raw = str(r[8]).strip()
            try:
                val = float(raw.replace(",", ""))
            except ValueError:
                continue  # 「－」など
            unit = str(r[6])
            if unit == "JPY":
                val, unit_out = val / 1e6, "百万円"
            elif unit == "pure":
                unit_out = "ratio"
            else:
                unit_out = unit
            rows.append({"edinet_code": edinet_code, "period_end": period_end, "submit_date": submit_date,
                         "report_fy": _fy(period_end), "rel_year": rel, "fiscal_year": _fy(period_end) - rel,
                         "scope": "NC" if cm.group(4) else "C", "item_id": e.item_id,
                         "element_id": r[0], "context_id": r[2], "value": val, "unit": unit_out})
    out = pd.DataFrame(rows)
    if not out.empty:
        out["doc_id"] = path.name.split("_")[0]
        out["source_id"] = source_id_of(path)
    return out


def load_edinet(element_map: pd.DataFrame | None = None) -> pd.DataFrame:
    """data/raw/S5/docs/**/*_type5.zip をすべて読む（fact_edinet_item）。"""
    em = element_map if element_map is not None else load_element_map()
    files = sorted((RAW_DIR / "S5" / "docs").glob("*/*/*_type5.zip"))
    if not files:
        logger.warning("EDINET の CSV（type5）がありません")
        return pd.DataFrame()
    idx_path = RAW_DIR / "S5" / "report_index.csv"
    idx = pd.read_csv(idx_path, dtype=str) if idx_path.exists() else pd.DataFrame(columns=["docID", "docTypeCode"])
    frames = []
    for f in files:
        try:
            frames.append(parse_csv_zip(f, em))
        except Exception as e:
            logger.error("EDINET CSV の読込失敗 %s: %s", f.name, e)
    out = pd.concat([x for x in frames if not x.empty], ignore_index=True)
    out = out.merge(idx[["docID", "docTypeCode"]].rename(columns={"docID": "doc_id", "docTypeCode": "doc_type"}),
                    on="doc_id", how="left")
    # 同じ要素が複数行ある場合（同一コンテキスト）は1件に
    out = out.drop_duplicates(["doc_id", "item_id", "context_id", "fiscal_year", "scope"])
    logger.info("EDINET: %s 書類, %s 行", out["doc_id"].nunique(), f"{len(out):,}")
    return out


def _pick(fact: pd.DataFrame) -> pd.DataFrame:
    """同じ（年度・スコープ・項目）の候補から1件を選ぶ。

    優先: 当期の値（rel_year 小）→ 提出日が新しい（訂正報告書を優先）
    """
    f = fact.sort_values(["rel_year", "submit_date"], ascending=[True, False])
    out = f.drop_duplicates(["fiscal_year", "scope", "item_id"], keep="first").copy()
    out["from_prior_report"] = out["rel_year"] > 0
    return out


def build_group_panel(fact: pd.DataFrame, filers: pd.DataFrame, layer: str = "L3",
                      fy_from: int = 2015, fy_to: int = 2025) -> pd.DataFrame:
    """グループ（L3）または銀行（L2）× 年度の縦持ちパネルを作る。年度ごとに割り当てた提出元の値を使う。"""
    f = filers[filers["layer"] == layer]
    rows = []
    for gid in f["group_id"].unique():
        for fy in range(fy_from, fy_to + 1):
            code = assigned_filer(f, gid, fy)
            if code is None:
                continue
            cand = fact[(fact["edinet_code"] == code) & (fact["fiscal_year"] == fy)]
            if cand.empty:
                continue
            p = _pick(cand)
            p["group_id"] = gid
            rows.append(p)
    if not rows:
        return pd.DataFrame()
    out = pd.concat(rows, ignore_index=True)
    out["layer"] = layer
    cols = ["layer", "group_id", "fiscal_year", "scope", "item_id", "value", "unit", "edinet_code", "doc_id",
            "doc_type", "submit_date", "rel_year", "from_prior_report", "element_id", "source_id"]
    return out[cols].sort_values(["group_id", "fiscal_year", "scope", "item_id"]).reset_index(drop=True)


def group_panel_wide(long: pd.DataFrame, scope: str = "C") -> pd.DataFrame:
    """L3/L2 パネルを横持ちに（行=グループ×年度、列=項目）。前期値で補った年度は from_prior_report=True。"""
    if long.empty:
        return long
    l = long[long["scope"] == scope]
    w = l.pivot_table(index=["layer", "group_id", "fiscal_year"], columns="item_id", values="value", aggfunc="first")
    w.columns.name = None
    flags = l.groupby(["layer", "group_id", "fiscal_year"]).agg(
        from_prior_report=("from_prior_report", "any"), edinet_code=("edinet_code", "first"))
    return w.join(flags).reset_index()
