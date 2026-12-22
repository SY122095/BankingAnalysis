"""
S3 財務省 国債金利情報の取得（P1）

    - jgbcm_all.csv : 過去分（2002年8月1日〜前月末）
    - jgbcm.csv     : 当月分
    - Shift_JIS（CP932）、1行目はタイトル行、基準日は和暦（S/H/R＋年.月.日）、欠損は「-」
    - 基準日の翌営業日11時頃更新

内容が日々変わるため、取得日ごとのサブディレクトリ（data/raw/S3/{YYYYMMDD}/）に保存する。
"""
from __future__ import annotations

import io
import re

import pandas as pd

from .common import SourceDocument, abs_path, download, today_str

SOURCE = "S3"
URLS = {
    "all": "https://www.mof.go.jp/jgbs/reference/interest_rate/data/jgbcm_all.csv",
    "current": "https://www.mof.go.jp/jgbs/reference/interest_rate/jgbcm.csv",
}
ERA_BASE = {"S": 1925, "H": 1988, "R": 2018}


def fetch_jgb_raw(keys: tuple[str, ...] = ("all", "current")) -> dict[str, SourceDocument]:
    """国債金利CSVを取得して原ファイル保存する（毎回取得。内容が同じなら保存はスキップ）。"""
    sub = today_str()
    return {k: download(URLS[k], SOURCE, sub, skip_if_fetched=False, note=f"国債金利 {k}")
            for k in keys}


# ---------------------------------------------------------------------------
# 取得結果の確認用（読み込みのみ。年度集計などの加工は後工程）
# ---------------------------------------------------------------------------
def wareki_to_date(s: str) -> pd.Timestamp:
    """'R8.12.17' -> 2026-12-17。S=昭和, H=平成, R=令和。"""
    m = re.match(r"([SHR])(\d+)\.(\d+)\.(\d+)", str(s).strip())
    if not m:
        return pd.NaT
    era, y, mo, d = m.groups()
    return pd.Timestamp(ERA_BASE[era] + int(y), int(mo), int(d))


def read_jgb_csv(doc: SourceDocument) -> pd.DataFrame:
    """保存済みCSVを読み、日付を西暦に変換して返す（横持ちのまま）。"""
    content = abs_path(doc).read_bytes()
    df = pd.read_csv(io.BytesIO(content), skiprows=1, encoding="cp932", dtype=str)
    df = df.rename(columns={df.columns[0]: "date"})
    df["date"] = df["date"].map(wareki_to_date)
    return df.dropna(subset=["date"])
