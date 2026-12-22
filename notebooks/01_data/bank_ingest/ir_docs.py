"""
S6 各行IR資料の取得（自己資本比率・不良債権・与信費用・利回り・IRRBB 等, P0〜P2）

全銀協のBS・PLにない項目は各行の開示資料（決算説明資料・ディスクロージャー誌・
バーゼルⅢ第3の柱開示・決算短信）から取る。初期は手入力とし、出典URL・ページ番号を必須とする。

このモジュールの役割（取得まで）
    1. configs/ir_documents.yaml に列挙した IR資料（PDF等）を data/raw/S6/{bank_id}/{FY}/ に保存
    2. 手入力シート data/manual_input/ir_values.csv の雛形を作成（既存なら触らない）
    3. 手入力シートの必須列（source_url・page）の空欄を確認

PDFからの数値抽出（pdfplumber）・転記は取得後の工程で行う。
"""
from __future__ import annotations

import pandas as pd

from .common import DATA_DIR, SourceDocument, download, logger

SOURCE = "S6"
MANUAL_DIR = DATA_DIR / "manual_input"
IR_VALUES_CSV = MANUAL_DIR / "ir_values.csv"

IR_COLUMNS = [
    "bank_id", "fiscal_year", "period_type", "scope", "item_id", "value", "unit",
    "basis", "source_url", "page", "definition_note", "entered_by", "verified",
]
REQUIRED_COLUMNS = ["bank_id", "fiscal_year", "period_type", "scope", "item_id",
                    "value", "unit", "source_url", "page"]


def download_ir_documents(cfg: dict, only_bank_ids: list[str] | None = None) -> list[SourceDocument]:
    """configs/ir_documents.yaml の documents を順に取得する。url が空の行はスキップ。"""
    docs = []
    for d in cfg.get("documents") or []:
        url = (d.get("url") or "").strip()
        bank_id = d.get("bank_id") or "unknown"
        if not url:
            continue
        if only_bank_ids and bank_id not in only_bank_ids:
            continue
        fy = d.get("fiscal_year")
        subdir = f"{bank_id}/{fy or 'unknown'}"
        try:
            docs.append(download(url, SOURCE, subdir, skip_if_fetched=True,
                                 fiscal_year=fy, note=f"{d.get('doc_kind', '')} {d.get('title', '')}".strip()))
        except Exception as e:
            logger.error("IR資料の取得失敗 %s %s: %s", bank_id, url, e)
    return docs


def init_manual_sheet(overwrite: bool = False) -> None:
    """手入力シートの雛形（ヘッダーのみ）を作成する。既存ファイルは上書きしない。"""
    if IR_VALUES_CSV.exists() and not overwrite:
        logger.info("手入力シートは既に存在します: %s", IR_VALUES_CSV)
        return
    MANUAL_DIR.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(columns=IR_COLUMNS).to_csv(IR_VALUES_CSV, index=False, encoding="utf-8-sig")
    logger.info("手入力シートを作成: %s", IR_VALUES_CSV)


def check_manual_sheet() -> pd.DataFrame:
    """手入力シートの必須列の空欄・未確認（verified=false）を一覧にする。"""
    if not IR_VALUES_CSV.exists():
        logger.warning("手入力シートがありません: %s", IR_VALUES_CSV)
        return pd.DataFrame()
    df = pd.read_csv(IR_VALUES_CSV, dtype=str, encoding="utf-8-sig")
    issues = []
    for col in REQUIRED_COLUMNS:
        if col not in df.columns:
            issues.append({"row": None, "issue": f"列がありません: {col}"})
            continue
        for i in df.index[df[col].isna() | df[col].str.strip().eq("")]:
            issues.append({"row": i + 2, "issue": f"{col} が空欄"})  # +2: ヘッダー行と1始まり
    if "verified" in df.columns:
        for i in df.index[df["verified"].str.lower().ne("true")]:
            issues.append({"row": i + 2, "issue": "verified が true でない（DQ08）"})
    return pd.DataFrame(issues, columns=["row", "issue"])
