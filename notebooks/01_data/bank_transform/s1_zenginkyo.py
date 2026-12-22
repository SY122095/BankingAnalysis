"""
S1 全銀協「全国銀行財務諸表分析」の読込（raw → staging）

各行別ファイル kobetsu{NN}.xls(x) のレイアウト（FY2014〜FY2025 で共通を確認済み）
    - シート: 都市銀行／地方銀行１／地方銀行２／地方銀行Ⅱ／信託・その他 ×（単体）（連結）、信託財産、コード表
    - 列1 に Ref.Code（単体 A015…L900 の大文字、連結 a010…h850 の小文字）。科目名は列2〜6 に階層で入る
    - 銀行は6列ごとに横に並ぶ。銀行名セル「0001　みずほ銀行」の列 c に対し、当期計数は c+1 列
    - 貸借対照表と損益計算書で銀行名の行が2回出る（BSブロック・PLブロック）
    - 表記: 「－」= ゼロ、「0」= 1百万円未満、単位は百万円

科目の対応付けは科目名ではなく Ref.Code で行う（configs/mapping/zenginkyo_items.csv）。
"""
from __future__ import annotations

import re
import unicodedata
from pathlib import Path

import numpy as np
import pandas as pd

from .io_utils import FY_BASE, FY_TO, RAW_DIR, logger, source_id_of

SOURCE = "S1"
CODE_RE = re.compile(r"^(?:[A-L]\d{3}|[a-l]\d{3})$")
NAME_RE = re.compile(r"^(\d{4})[\s　]+(.+)$")
DASHES = {"－", "-", "―", "‐", "ー", "—", "–"}

# シート名（スコープ除く）→ 全銀協の業態区分
SHEET_GROUP = {
    "都市銀行": "都市銀行",
    "地方銀行１": "地方銀行",
    "地方銀行２": "地方銀行",
    "地方銀行Ⅱ": "第二地銀協地銀",
    "信託・その他": "信託・その他",
}


# ---------------------------------------------------------------------------
# 値の変換
# ---------------------------------------------------------------------------
def to_number(v) -> tuple[float | None, bool]:
    """全銀協の表記を数値にする。戻り値は (値, below_unit)。

    「－」→ 0（ゼロ）、数値の 0 →（1百万円未満）0 と below_unit=True、「△」「▲」→ 負号。
    """
    if v is None or (isinstance(v, float) and np.isnan(v)):
        return None, False
    if isinstance(v, (int, float, np.integer, np.floating)):
        f = float(v)
        return f, f == 0.0
    s = unicodedata.normalize("NFKC", str(v)).strip().replace(",", "")
    if s == "":
        return None, False
    if s in DASHES:
        return 0.0, False
    s = s.replace("△", "-").replace("▲", "-")
    try:
        f = float(s)
    except ValueError:
        return None, False
    return f, f == 0.0


# ---------------------------------------------------------------------------
# 各行別 BS・PL（kobetsu）
# ---------------------------------------------------------------------------
def find_kobetsu_file(fiscal_year: int, period: str = "FY") -> Path | None:
    """展開済みの kobetsu ファイルを探す。未展開なら ZIP を展開する。"""
    base = RAW_DIR / SOURCE / f"{fiscal_year}_{period}"
    hits = sorted(base.glob("kobetsu*_extracted/*.xls*"))
    if not hits:
        zips = sorted(base.glob("kobetsu*.zip"))
        if not zips:
            return None
        from bank_ingest.zenginkyo import extract_zip
        extract_zip(zips[0])
        hits = sorted(base.glob("kobetsu*_extracted/*.xls*"))
    return hits[0] if hits else None


def _code_column(df: pd.DataFrame) -> int:
    """Ref.Code が最も多く入っている列を返す（通常は列1）。"""
    counts = {j: df[j].map(lambda v: isinstance(v, str) and bool(CODE_RE.match(v.strip()))).sum()
              for j in range(min(6, df.shape[1]))}
    return max(counts, key=counts.get)


def parse_kobetsu_sheet(df: pd.DataFrame) -> pd.DataFrame:
    """1シートを縦持ち（code, label, fi_code, bank_name, value_raw, row_no）に変換する。"""
    code_col = _code_column(df)
    # 銀行名セルの位置（行, 列）
    names = []
    for i in range(len(df)):
        for j in range(code_col + 2, df.shape[1]):
            v = df.iat[i, j]
            if isinstance(v, str):
                m = NAME_RE.match(v.strip())
                if m:
                    names.append((i, j, m.group(1), m.group(2).strip()))
    if not names:
        return pd.DataFrame()
    name_rows = sorted({n[0] for n in names})
    bounds = name_rows + [len(df)]
    rows = []
    for k, nr in enumerate(name_rows):
        banks = [(j, fi, nm) for i, j, fi, nm in names if i == nr]
        code_rows = [i for i in range(nr + 1, bounds[k + 1])
                     if isinstance(df.iat[i, code_col], str) and CODE_RE.match(df.iat[i, code_col].strip())]
        if not code_rows:
            continue
        # 当期計数の列: 銀行名の列 c か c+1 のうち値が多い方（実ファイルでは c+1）
        j0 = banks[0][0]
        filled = {off: sum(pd.notna(df.iat[i, j0 + off]) for i in code_rows if j0 + off < df.shape[1])
                  for off in (0, 1)}
        offset = max(filled, key=filled.get)
        for i in code_rows:
            code = df.iat[i, code_col].strip()
            labels = [str(df.iat[i, c]).strip() for c in range(code_col + 1, min(code_col + 6, df.shape[1]))
                      if pd.notna(df.iat[i, c]) and str(df.iat[i, c]).strip()]
            label = labels[0] if labels else ""
            for j, fi, nm in banks:
                rows.append((code, label, fi, nm, df.iat[i, j + offset], i))
    return pd.DataFrame(rows, columns=["code", "label", "fi_code", "bank_name", "value_raw", "row_no"])


def parse_kobetsu(path: str | Path, fiscal_year: int, period: str = "FY") -> pd.DataFrame:
    """kobetsu ファイル全体を縦持ちにする。

    列: fiscal_year, period_type, scope(NC/C), sheet, jba_group, fi_code, bank_name,
        code, label, value, below_unit, value_raw, row_no, source_id
    """
    path = Path(path)
    sheets = pd.read_excel(path, sheet_name=None, header=None, dtype=object)
    frames = []
    for sh, df in sheets.items():
        if "信託財産" in sh:
            continue
        m = re.match(r"^(.+?)（(単体|連結)）$", sh.strip())
        if not m:
            continue
        part = parse_kobetsu_sheet(df)
        if part.empty:
            logger.warning("FY%s %s: 銀行ブロックが見つかりません", fiscal_year, sh)
            continue
        part["sheet"] = sh
        part["scope"] = "NC" if m.group(2) == "単体" else "C"
        part["jba_group"] = SHEET_GROUP.get(m.group(1).strip(), m.group(1).strip())
        frames.append(part)
    if not frames:
        raise ValueError(f"各行別シートを読めませんでした: {path}")
    out = pd.concat(frames, ignore_index=True)
    conv = out["value_raw"].map(to_number)
    out["value"] = [v for v, _ in conv]
    out["below_unit"] = [b for _, b in conv]
    out["fiscal_year"] = fiscal_year
    out["period_type"] = period
    out["source_id"] = source_id_of(path)
    out["value_raw"] = out["value_raw"].map(lambda v: None if pd.isna(v) else str(v))
    cols = ["fiscal_year", "period_type", "scope", "sheet", "jba_group", "fi_code", "bank_name",
            "code", "label", "value", "below_unit", "value_raw", "row_no", "source_id"]
    return out[cols]


def load_kobetsu_years(fy_from: int = FY_BASE, fy_to: int = FY_TO, period: str = "FY") -> pd.DataFrame:
    """対象年度の kobetsu をすべて読み、縦持ちで結合する（stg_zenginkyo_item）。"""
    frames = []
    for fy in range(fy_from, fy_to + 1):
        p = find_kobetsu_file(fy, period)
        if p is None:
            logger.warning("FY%s: kobetsu ファイルがありません", fy)
            continue
        logger.info("FY%s: %s を読込", fy, p.name)
        frames.append(parse_kobetsu(p, fy, period))
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


def bank_list(stg: pd.DataFrame) -> pd.DataFrame:
    """年度ごとの掲載銀行一覧（金融機関コード・行名・業態シート）。"""
    return (stg[stg["scope"] == "NC"]
            .groupby(["fiscal_year", "fi_code"], as_index=False)
            .agg(bank_name=("bank_name", "first"), jba_group=("jba_group", "first"),
                 sheet=("sheet", "first")))


# ---------------------------------------------------------------------------
# 店舗数・役職員数（shihon / sihon）
# ---------------------------------------------------------------------------
def find_shihon_file(fiscal_year: int, period: str = "FY") -> Path | None:
    base = RAW_DIR / SOURCE / f"{fiscal_year}_{period}"
    hits = sorted(list(base.glob("shihon*.xls*")) + list(base.glob("sihon*.xls*")))
    return hits[0] if hits else None


def _norm_name(s: str) -> str:
    s = unicodedata.normalize("NFKC", str(s))
    s = re.sub(r"[\s　]", "", s)
    s = s.replace("株式会社", "").replace("(株)", "")
    return re.sub(r"銀行$", "", s)


# 列位置（FY2015・FY2025 の実ファイルで確認。見出しの検証に失敗したら止める）
SHIHON_COLS = {
    "capital_stock": 3,            # 資本金（百万円）
    "branches_total": 4,           # 店舗数 計（国内＋海外）
    "branches_domestic_main": 5,   # 国内 本支店
    "branches_domestic_sub": 6,    # 国内 出張所
    "branches_overseas_main": 7,   # 海外 支店
    "branches_overseas_sub": 8,    # 海外 出張所
    "bank_agents": 9,              # 銀行代理業者数
    "officers": 11,                # 会社役員数 計
    "staff": 14,                   # 職員数
}


def parse_shihon(path: str | Path, fiscal_year: int, name_to_fi: dict[str, str]) -> tuple[pd.DataFrame, list[str]]:
    """店舗数・役職員数一覧を縦持ちにする。行名は略称のため、同年度の各行別表の行名で照合する。

    戻り値: (縦持ち DataFrame, 照合できなかった行名のリスト)
    """
    path = Path(path)
    df = pd.read_excel(path, sheet_name=0, header=None, dtype=object)
    flat = df.fillna("").astype(str).map(lambda s: re.sub(r"[\s　]", "", s))
    hdr = next((i for i in range(min(15, len(df))) if flat.iloc[i].str.contains("銀行名").any()), None)
    if hdr is None:
        raise ValueError(f"見出し行（銀行名）が見つかりません: {path.name}")
    header_text = "".join(flat.iloc[hdr:hdr + 3, SHIHON_COLS["staff"]])
    if "職員" not in header_text or "資本金" not in "".join(flat.iloc[hdr:hdr + 3, SHIHON_COLS["capital_stock"]]):
        raise ValueError(f"列構成が想定と異なります（職員数・資本金の列）: {path.name}")
    name_col = int(flat.iloc[hdr].str.contains("銀行名").idxmax())
    rows, unmatched = [], []
    for i in range(hdr + 1, len(df)):
        name = df.iat[i, name_col]
        if not isinstance(name, str) or not name.strip():
            continue
        n = _norm_name(name)
        if re.search(r"計|平均|合計|注|※", n):
            continue
        staff, _ = to_number(df.iat[i, SHIHON_COLS["staff"]])
        if staff is None:
            continue
        fi = name_to_fi.get(n)
        if fi is None:
            unmatched.append(name.strip())
            continue
        for item, col in SHIHON_COLS.items():
            v, below = to_number(df.iat[i, col])
            rows.append({"fiscal_year": fiscal_year, "fi_code": fi, "bank_name_src": name.strip(),
                         "item_id": item, "value": v, "below_unit": below})
    out = pd.DataFrame(rows)
    if not out.empty:
        out["source_id"] = source_id_of(path)
    return out, unmatched


def load_shihon_years(stg_kobetsu: pd.DataFrame, fy_from: int = FY_BASE, fy_to: int = FY_TO) -> tuple[pd.DataFrame, pd.DataFrame]:
    """店舗数・役職員数を年度分読む。戻り値: (縦持ち, 照合できなかった行名の一覧)"""
    banks = bank_list(stg_kobetsu)
    frames, misses = [], []
    for fy in range(fy_from, fy_to + 1):
        p = find_shihon_file(fy)
        if p is None:
            logger.warning("FY%s: 店舗数・役職員数ファイルがありません", fy)
            continue
        b = banks[banks["fiscal_year"] == fy]
        name_to_fi = {_norm_name(n): fi for n, fi in zip(b["bank_name"], b["fi_code"])}
        part, unmatched = parse_shihon(p, fy, name_to_fi)
        frames.append(part)
        misses += [{"fiscal_year": fy, "bank_name_src": u} for u in unmatched]
    out = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
    return out, pd.DataFrame(misses, columns=["fiscal_year", "bank_name_src"])


# ---------------------------------------------------------------------------
# 付属表「損益状況」（業態合計のベンチマーク。DQ04 用）
# ---------------------------------------------------------------------------
# 付属表の行見出し → 項目ID（国内・国際に分かれる資金利益などは合算する）
HUZOKU_ITEMS = {
    "業務粗利益": "gross_op_profit",
    "資金利益": "nii",
    "経費（△）": "expenses",
    "実質業務純益": "real_op_profit",
    "うち国債等債券関係損益": "bond_gains",
    "コア業務純益": "core_op_profit",
    "除く投資信託解約損益": "core_op_profit_ex_it",
    "一般貸倒引当金繰入額（△）": "general_provision",
    "業務純益": "op_profit",
    "経常利益": "ordinary_profit",
    "当期純利益": "net_income",
}


def find_huzoku_file(fiscal_year: int, period: str = "FY") -> Path | None:
    base = RAW_DIR / SOURCE / f"{fiscal_year}_{period}"
    hits = sorted(base.glob("huzoku*.xls*"))
    return hits[0] if hits else None


def parse_huzoku_pl(path: str | Path, fiscal_year: int) -> pd.DataFrame:
    """付属表から「損益状況」シートを探し、業態別の主要損益（億円）を縦持ちで返す。

    列: fiscal_year, jba_group, item_id, value_oku（億円）, label
    """
    path = Path(path)
    sheets = pd.read_excel(path, sheet_name=None, header=None, dtype=object)
    target = None
    for sh, df in sheets.items():
        head = "".join(df.head(3).fillna("").astype(str).values.ravel())
        if "損益状況" in re.sub(r"[\s　]", "", head):
            target = df
            break
    if target is None:
        logger.warning("FY%s: 付属表に「損益状況」が見つかりません", fiscal_year)
        return pd.DataFrame()
    flat = target.fillna("").astype(str).map(lambda s: re.sub(r"[\s　]", "", s))
    grp_row = next((i for i in range(min(8, len(flat))) if flat.iloc[i].str.contains("全国銀行").any()), None)
    if grp_row is None:
        return pd.DataFrame()
    groups = {j: v for j, v in flat.iloc[grp_row].items() if v and "銀行" in v}
    rows = []
    for i in range(grp_row + 2, len(flat)):
        label = next((flat.iat[i, c] for c in range(0, 4) if flat.iat[i, c]), "")
        item = HUZOKU_ITEMS.get(label)
        if item is None:
            continue
        for j, g in groups.items():
            v, _ = to_number(target.iat[i, j])
            if v is not None:
                rows.append({"fiscal_year": fiscal_year, "jba_group": g, "item_id": item,
                             "value_oku": v, "label": label})
    out = pd.DataFrame(rows)
    if out.empty:
        return out
    # 国内・国際の2行に分かれる項目（資金利益など）は合算
    out = out.groupby(["fiscal_year", "jba_group", "item_id"], as_index=False).agg(
        value_oku=("value_oku", "sum"), label=("label", "first"))
    out["source_id"] = source_id_of(path)
    return out


def load_huzoku_years(fy_from: int = FY_BASE, fy_to: int = FY_TO) -> pd.DataFrame:
    frames = []
    for fy in range(fy_from, fy_to + 1):
        p = find_huzoku_file(fy)
        if p is None:
            continue
        try:
            frames.append(parse_huzoku_pl(p, fy))
        except Exception as e:  # 付属表は突合用。読めなくても本体は止めない
            logger.warning("FY%s 付属表の読込失敗: %s", fy, e)
    frames = [f for f in frames if not f.empty]
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
