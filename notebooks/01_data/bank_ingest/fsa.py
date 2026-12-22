"""
S7 金融庁資料の取得（検証用, P1）

    - 銀行の決算の状況          : 主要行等 FY2001〜 / 地域銀行 FY2004〜 の業態合計（Excel）
    - 中小・地域金融機関情報一覧 : 地域銀行の機関別データ（2026年3月末の単年スナップショット）
    - 主要行等の決算概要（PDF）  : G1（国際統一基準）・G2（国内基準）の突合用

ファイル名は更新ごとに変わる可能性があるため、ページのリンクから取得する（URLを組み立てない）。
金額は単位未満切り捨て、「0」は単位未満の値あり、「－」は該当なし。
"""
from __future__ import annotations

import pandas as pd

from .common import SourceDocument, collect_links, download, logger, today_str

SOURCE = "S7"


def list_page_files(page_url: str, exts: tuple[str, ...] = (".xlsx", ".xls"),
                    href_pattern: str | None = None) -> pd.DataFrame:
    """ページ内のファイルリンク一覧を返す（取得前の確認用）。"""
    return collect_links(page_url, exts=exts, href_pattern=href_pattern)


def fetch_pages(cfg: dict) -> list[SourceDocument]:
    """configs/fsa_sources.yaml の pages を順に処理し、該当ファイルを取得日ごとに保存する。"""
    docs = []
    for name, p in (cfg.get("pages") or {}).items():
        links = collect_links(p["page_url"], exts=tuple(p.get("exts", [".xlsx", ".xls"])),
                              href_pattern=p.get("href_pattern"))
        logger.info("金融庁 %s: %s ファイル", name, len(links))
        # 原ページのHTMLも保存（リンク文言＝ファイルの説明）
        docs.append(download(p["page_url"], SOURCE, f"{name}/{today_str()}", filename="_page.html",
                             skip_if_fetched=False, note=f"{name} ページ"))
        for _, row in links.iterrows():
            try:
                docs.append(download(row["url"], SOURCE, f"{name}/{today_str()}",
                                     skip_if_fetched=False, note=row["text"]))
            except Exception as e:
                logger.error("取得失敗 %s: %s", row["url"], e)
    return docs


def fetch_files(cfg: dict) -> list[SourceDocument]:
    """configs/fsa_sources.yaml の files（URL直接指定のPDF等）を取得する。"""
    docs = []
    for name, f in (cfg.get("files") or {}).items():
        url = (f or {}).get("url")
        if not url:
            continue
        docs.append(download(url, SOURCE, f"{name}", skip_if_fetched=True,
                             fiscal_year=f.get("fiscal_year"), note=f.get("title")))
    return docs
