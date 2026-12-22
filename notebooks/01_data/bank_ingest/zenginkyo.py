"""
S1 全国銀行協会「全国銀行財務諸表分析」の取得（単体パネルの主ソース, P0）

手順（要件定義書 3.2 / データソース 4章）
    1. 年度一覧ページから年度ページ（account{YYYY}-terminal/ 等）のリンクを収集する（URLは組み立てない）
    2. 年度ページ内の .xlsx/.xls/.zip/.pdf を全件ダウンロードし data/raw/S1/{FY}_{FY|H1}/ に保存
    3. ZIP（kobetsu*.zip 等）を展開し、Excelのシート構成を確認できるようにする（未決事項 Q1）

認証不要。1ファイルごとに数秒待機し、取得済みファイルは再取得しない。
"""
from __future__ import annotations

import re
import zipfile
from pathlib import Path
from urllib.parse import urljoin

import pandas as pd
from bs4 import BeautifulSoup

from .common import (
    RAW_DIR,
    SourceDocument,
    collect_links,
    download,
    http_get,
    logger,
)

SOURCE = "S1"
INDEX_URL = "https://www.zenginkyo.or.jp/stats/year2-02/"
FILE_EXT = (".xlsx", ".xls", ".zip", ".pdf")
INTERVAL_SEC = 3.0

# 和暦（平成・令和）表記の年度ラベルにも対応する
_ERA_BASE = {"平成": 1988, "令和": 2018}


def _fy_from_text(text: str) -> int | None:
    m = re.search(r"(\d{4})\s*年度", text)
    if m:
        return int(m.group(1))
    m = re.search(r"(平成|令和)\s*(\d+|元)\s*年度", text)
    if m:
        y = 1 if m.group(2) == "元" else int(m.group(2))
        return _ERA_BASE[m.group(1)] + y
    return None


def _fy_from_href(href: str) -> int | None:
    m = re.search(r"account[_-]?(\d{4})", href)
    return int(m.group(1)) if m else None


def list_year_pages(index_url: str = INDEX_URL) -> pd.DataFrame:
    """年度一覧ページから年度ページの一覧を返す。

    戻り値の列: label, url, fiscal_year, period（FY=本決算 / H1=中間）
    """
    html = http_get(index_url, min_interval=INTERVAL_SEC).content
    soup = BeautifulSoup(html, "lxml")
    rows = []
    for a in soup.select("a[href]"):
        text = a.get_text(" ", strip=True)
        href = urljoin(index_url, a["href"])
        if "year2-02" not in href or href.rstrip("/") == index_url.rstrip("/"):
            continue
        fy = _fy_from_href(href) or _fy_from_text(text)
        if fy is None:
            continue
        is_interim = ("中間" in text) or ("interim" in href) or ("middle" in href)
        is_terminal = ("決算" in text) or ("terminal" in href)
        if not (is_interim or is_terminal):
            continue
        rows.append({
            "label": text,
            "url": href,
            "fiscal_year": fy,
            "period": "H1" if is_interim else "FY",
        })
    df = pd.DataFrame(rows, columns=["label", "url", "fiscal_year", "period"])
    df = df.drop_duplicates("url").sort_values(["fiscal_year", "period"]).reset_index(drop=True)
    if df.empty:
        logger.warning("年度ページが見つかりません。ページ構成が変わった可能性があります: %s", index_url)
    return df


def list_year_files(page_url: str) -> pd.DataFrame:
    """年度ページ内のファイルリンク一覧（text, url）を返す。"""
    return collect_links(page_url, exts=FILE_EXT, min_interval=INTERVAL_SEC)


def download_year(fiscal_year: int, period: str, page_url: str,
                  include_pdf: bool = True) -> list[SourceDocument]:
    """年度ページ内の全ファイルを data/raw/S1/{FY}_{period}/ に保存する。取得済みはスキップ。"""
    files = list_year_files(page_url)
    if not include_pdf:
        files = files[~files["url"].str.lower().str.endswith(".pdf")]
    # 年度ページ自体のHTMLも保存しておく（リンク文言＝ファイル内容の説明の根拠）
    docs = [download(page_url, SOURCE, f"{fiscal_year}_{period}", filename="_page.html",
                     skip_if_fetched=True, min_interval=INTERVAL_SEC,
                     fiscal_year=fiscal_year, note=f"年度ページ {period}")]
    logger.info("FY%s %s: %s ファイル", fiscal_year, period, len(files))
    for _, row in files.iterrows():
        try:
            docs.append(download(row["url"], SOURCE, f"{fiscal_year}_{period}",
                                 skip_if_fetched=True, min_interval=INTERVAL_SEC,
                                 fiscal_year=fiscal_year, note=row["text"]))
        except Exception as e:  # 1ファイルの失敗で年度全体を止めない
            logger.error("取得失敗 FY%s %s: %s (%s)", fiscal_year, row["url"], e, type(e).__name__)
    return docs


def download_years(pages: pd.DataFrame, fy_from: int, fy_to: int,
                   periods: tuple[str, ...] = ("FY",),
                   include_pdf: bool = True) -> list[SourceDocument]:
    """list_year_pages() の結果から対象年度・期間を絞って一括取得する。"""
    target = pages[pages["fiscal_year"].between(fy_from, fy_to) & pages["period"].isin(periods)]
    missing = sorted(set(range(fy_from, fy_to + 1)) - set(target["fiscal_year"]))
    if missing:
        logger.warning("年度ページが見つからない年度: %s（一覧ページの別ページ/アーカイブを確認）", missing)
    docs: list[SourceDocument] = []
    for _, p in target.iterrows():
        docs += download_year(int(p["fiscal_year"]), p["period"], p["url"], include_pdf)
    return docs


# ---------------------------------------------------------------------------
# ZIP 展開とシート構成の確認（未決事項 Q1 の確認用）
# ---------------------------------------------------------------------------
def _decode_zip_name(info: zipfile.ZipInfo) -> str:
    """ZIP内の日本語ファイル名の文字化けを復元する（UTF-8フラグなし → CP932）。"""
    name = info.filename
    if not (info.flag_bits & 0x800):
        try:
            name = name.encode("cp437").decode("cp932")
        except UnicodeError:
            pass
    return name


def extract_zip(zip_path: str | Path, dest: str | Path | None = None) -> list[Path]:
    """ZIPを {zipと同じ場所}/{zip名}_extracted/ に展開する（原ZIPはそのまま残す）。"""
    zip_path = Path(zip_path)
    dest = Path(dest) if dest else zip_path.with_name(f"{zip_path.stem}_extracted")
    out = []
    with zipfile.ZipFile(zip_path) as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            name = _decode_zip_name(info)
            target = (dest / name).resolve()
            if not str(target).startswith(str(dest.resolve())):  # Zip Slip 対策
                logger.warning("不正なパスをスキップ: %s", name)
                continue
            if not target.exists():
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(zf.read(info))
            out.append(target)
    logger.info("展開: %s -> %s (%s files)", zip_path.name, dest, len(out))
    return out


def extract_all_zips(fiscal_years: list[int] | None = None, period: str = "FY") -> list[Path]:
    """data/raw/S1/ 配下の取得済みZIPをすべて展開する。"""
    out = []
    for z in sorted((RAW_DIR / SOURCE).glob(f"*_{period}/*.zip")):
        fy = int(z.parent.name.split("_")[0])
        if fiscal_years and fy not in fiscal_years:
            continue
        out += extract_zip(z)
    return out


def inspect_excel(path: str | Path, n_rows: int = 8) -> pd.DataFrame:
    """Excelのシート名・サイズ・先頭行を一覧にする（列構成の確認用。値の変換はしない）。"""
    path = Path(path)
    engine = "xlrd" if path.suffix.lower() == ".xls" else None
    sheets = pd.read_excel(path, sheet_name=None, header=None, dtype=object,
                           nrows=n_rows, engine=engine)
    rows = []
    for name, df in sheets.items():
        head = " | ".join(
            " ".join(str(v) for v in r if pd.notna(v))[:80] for r in df.head(n_rows).values
        )
        rows.append({"file": path.name, "sheet": name, "n_cols": df.shape[1], "head": head})
    return pd.DataFrame(rows)


def inspect_year(fiscal_year: int, period: str = "FY") -> pd.DataFrame:
    """指定年度の全Excel（ZIP展開後を含む）のシート構成を一覧にする。"""
    base = RAW_DIR / SOURCE / f"{fiscal_year}_{period}"
    frames = []
    for p in sorted(base.rglob("*")):
        if p.suffix.lower() in (".xlsx", ".xls"):
            try:
                frames.append(inspect_excel(p))
            except Exception as e:
                logger.error("読込失敗 %s: %s", p.name, e)
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
