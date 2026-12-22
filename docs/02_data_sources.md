# Japanese Banking Analytics データソースと取得方法

- 版：v1.0
- 作成日：2026年12月18日
- 関連文書：[01_要件定義書（最終版）](01_requirements_final.md)／[03_分析手法](03_analysis_methods.md)

本書は、要件定義書3章の取得要件を実装手順まで落とし込んだものです。ソースごとに「何が取れるか」「事前に準備するもの」「取得手順」「Pythonコード例」「注意点」をまとめます。コード例はすべて同じプロジェクト構成（`src/jba/ingest/`）に置く前提で書いています。

> **数値・仕様の確認日**：2026年12月18日。各サイトの仕様は変わることがあるため、実装時に各節末尾の一次資料を確認してください。

---

## 目次

1. [全体像と優先度](#1-全体像と優先度)
2. [事前準備（全ソース共通）](#2-事前準備全ソース共通)
3. [共通ユーティリティ（HTTP・保存・台帳）](#3-共通ユーティリティhttp保存台帳)
4. [S1 全銀協「全国銀行財務諸表分析」](#4-s1-全銀協全国銀行財務諸表分析)
5. [S2 日本銀行 時系列統計データ検索サイトAPI](#5-s2-日本銀行-時系列統計データ検索サイトapi)
6. [S3 財務省 国債金利情報](#6-s3-財務省-国債金利情報)
7. [S4 e-Stat API（マクロ・地域統計）](#7-s4-e-stat-apiマクロ地域統計)
8. [S5 EDINET API v2（持株会社連結・補完）](#8-s5-edinet-api-v2持株会社連結補完)
9. [S6 各行IR資料（手入力・半自動抽出）](#9-s6-各行ir資料手入力半自動抽出)
10. [S7 金融庁資料（検証用）](#10-s7-金融庁資料検証用)
11. [政策金利イベント（手動管理）](#11-政策金利イベント手動管理)
12. [取得スケジュールと運用](#12-取得スケジュールと運用)
13. [参照リンク集](#13-参照リンク集)

---

## 1. 全体像と優先度

| ID | ソース | 主に取るもの | 方式 | 認証 | 優先度 |
| --- | --- | --- | --- | --- | --- |
| S1 | 全銀協 全国銀行財務諸表分析 | 各行別 単体BS・PL（FY2015〜2025）、店舗数・役職員数 | Webページ解析＋Excel/ZIPダウンロード | 不要 | P0 |
| S2 | 日本銀行 時系列統計API | コールレート、預金金利、貸出約定平均金利、短観 | REST API（JSON/CSV） | 不要 | P0 |
| S3 | 財務省 国債金利情報 | 国債利回り（1〜40年） | CSVダウンロード | 不要 | P1 |
| S4 | e-Stat API | CPI、失業率、人口、事業所数 | REST API（JSON） | アプリケーションID | P1 |
| S5 | EDINET API v2 | 持株会社・銀行の有報／半期報告書（XBRL・CSV） | REST API | APIキー（Subscription-Key） | P1 |
| S6 | 各行IR | 自己資本比率、不良債権、与信費用、利回り、IRRBB | PDF＋手入力／半自動抽出 | 不要 | P0〜P2 |
| S7 | 金融庁 | 業態合計・地域銀行の機関別一覧（検証用） | Excelダウンロード | 不要 | P1 |

**基本方針**

1. 単体パネル（L1）は **S1 全銀協**を正とする。EDINETは10年より古い書類を取得できないため、FY2015〜2025を揃える主ソースにはしない。
2. どのソースも「原ファイルを無加工で保存 → 台帳（`source_document`）に記録 → 変換」の順で処理する。
3. 再取得に頼らない。一度取ったファイルは `data/raw/` に残し続ける。

---

## 2. 事前準備（全ソース共通）

### 2.1 アカウント・キー

| 準備するもの | 対象 | 取得手順の概要 | 保管場所 |
| --- | --- | --- | --- |
| EDINET APIキー（Subscription-Key） | S5 | ①ブラウザでEDINETのポップアップを許可 → ②[アカウント作成ページ](https://api.edinet-fsa.go.jp/api/auth/index.aspx?mode=1)でメールアドレス認証 → ③多要素認証（SMS） → ④[APIキー発行画面](https://api.edinet-fsa.go.jp/WEEE0090.aspx)で発行。詳細はEDINET API仕様書（Version 2）2章 | `.env` の `EDINET_API_KEY` |
| e-Stat アプリケーションID | S4 | e-Statでユーザー登録 → マイページの「API機能（アプリケーションID発行）」で発行。名称とURL（ローカル開発なら `http://localhost/`）を入力 | `.env` の `ESTAT_APP_ID` |
| （任意）GCPプロジェクト | 公開時 | Cloud Run・GCS・Secret Manager を使う場合のみ | — |

日銀API・財務省CSV・全銀協・金融庁は認証不要です。

### 2.2 開発環境

```bash
# Python 3.12 + uv を前提
uv init japanese-banking-analytics && cd japanese-banking-analytics
uv add httpx tenacity beautifulsoup4 lxml python-dotenv pyyaml \
       pandas polars pyarrow duckdb openpyxl xlrd pdfplumber pandera typer
uv add --dev pytest ruff mypy
```

`.env.example`（リポジトリに含める雛形。本物の `.env` は `.gitignore` に入れる）

```dotenv
EDINET_API_KEY=
ESTAT_APP_ID=
JBA_USER_AGENT="japanese-banking-analytics/0.1 (contact: your-mail@example.com)"
JBA_DATA_DIR=./data
```

### 2.3 設定ファイル

`config/banks.yaml`（銀行マスタの元。金融機関コードは全銀協の表と突き合わせて確定する）

```yaml
banks:
  - bank_id: MUFG_BK
    name: 三菱UFJ銀行
    fi_code: "0005"
    bank_type_jba: 都市銀行
    peer_group: G1
    holding_company: 三菱UFJフィナンシャル・グループ
    capital_basis: 国際統一基準
  - bank_id: RESONA_BK
    name: りそな銀行
    fi_code: "0010"
    bank_type_jba: 都市銀行
    peer_group: G2
    holding_company: りそなホールディングス
    capital_basis: 国内基準
    edinet_code: E03538
  - bank_id: HACHIJUNI_NAGANO
    name: 八十二長野銀行
    fi_code: "0143"
    bank_type_jba: 地方銀行
    peer_group: G3
    valid_from: 2026-01-01
    predecessor_ids: [HACHIJUNI_OLD, NAGANO_OLD]
  # …以下、要件定義書2.2の17行を同様に記載
```

> 金融機関コードは例示です。**必ず全銀協の各行別表の値で確定**してください（要件定義書 Q1・Q7）。

---

## 3. 共通ユーティリティ（HTTP・保存・台帳）

全ソースで使う取得関数です。礼儀ある取得（逐次・間隔・リトライ）、原ファイル保存、SHA-256による重複判定、台帳記録をまとめます。

```python
# src/jba/ingest/common.py
from __future__ import annotations

import hashlib
import json
import os
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

import httpx
from dotenv import load_dotenv
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

load_dotenv()
DATA_DIR = Path(os.getenv("JBA_DATA_DIR", "./data"))
USER_AGENT = os.getenv("JBA_USER_AGENT", "japanese-banking-analytics/0.1")
LEDGER = DATA_DIR / "raw" / "_source_document.jsonl"

_last_call: dict[str, float] = {}


def polite_wait(host: str, min_interval: float = 2.0) -> None:
    """同一ホストへの連続アクセスを min_interval 秒以上あける。"""
    elapsed = time.monotonic() - _last_call.get(host, 0.0)
    if elapsed < min_interval:
        time.sleep(min_interval - elapsed)
    _last_call[host] = time.monotonic()


class RetryableHTTPError(Exception):
    pass


@retry(
    retry=retry_if_exception_type((httpx.TransportError, RetryableHTTPError)),
    wait=wait_exponential(multiplier=2, min=2, max=60),
    stop=stop_after_attempt(5),
    reraise=True,
)
def http_get(url: str, params: dict | None = None, headers: dict | None = None,
             timeout: float = 60.0, min_interval: float = 2.0) -> httpx.Response:
    host = httpx.URL(url).host
    polite_wait(host, min_interval)
    h = {"User-Agent": USER_AGENT, "Accept-Encoding": "gzip"}
    h.update(headers or {})
    with httpx.Client(timeout=timeout, follow_redirects=True) as client:
        r = client.get(url, params=params, headers=h)
    if r.status_code in (429, 500, 502, 503, 504):
        raise RetryableHTTPError(f"{r.status_code} {url}")
    r.raise_for_status()
    return r


@dataclass
class SourceDocument:
    source_id: str
    source_system: str          # S1〜S7
    url: str
    file_path: str
    sha256: str
    size_bytes: int
    retrieved_at: str
    fiscal_year: int | None = None
    doc_id: str | None = None   # EDINET書類管理番号など
    note: str | None = None


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def save_raw(content: bytes, source_system: str, subdir: str, filename: str, url: str,
             fiscal_year: int | None = None, doc_id: str | None = None,
             note: str | None = None) -> SourceDocument:
    """原ファイルを data/raw/{source}/{subdir}/ に保存し、台帳へ1行追記する。
    同じハッシュのファイルが既にあれば保存せず既存レコードを返す（冪等）。"""
    digest = sha256_bytes(content)
    existing = find_by_hash(digest)
    if existing:
        return existing
    path = DATA_DIR / "raw" / source_system / subdir / filename
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    doc = SourceDocument(
        source_id=f"{source_system}-{digest[:12]}",
        source_system=source_system,
        url=url,
        file_path=str(path),
        sha256=digest,
        size_bytes=len(content),
        retrieved_at=datetime.now(timezone.utc).isoformat(),
        fiscal_year=fiscal_year,
        doc_id=doc_id,
        note=note,
    )
    LEDGER.parent.mkdir(parents=True, exist_ok=True)
    with LEDGER.open("a", encoding="utf-8") as f:
        f.write(json.dumps(asdict(doc), ensure_ascii=False) + "\n")
    return doc


def find_by_hash(digest: str) -> SourceDocument | None:
    if not LEDGER.exists():
        return None
    with LEDGER.open(encoding="utf-8") as f:
        for line in f:
            rec = json.loads(line)
            if rec["sha256"] == digest:
                return SourceDocument(**rec)
    return None
```

**ポイント**

- `_source_document.jsonl` は後で DuckDB に読み込んで `source_document` テーブルにします（`read_json_auto`）。
- 1ホストあたりの間隔は既定2秒です。日銀APIのように高頻度アクセスで遮断され得るソースは、さらに長くして構いません。

---

## 4. S1 全銀協「全国銀行財務諸表分析」

### 4.1 何が取れるか

- 2025年度は、都市銀行5行・地方銀行61行・第二地銀協地銀35行・信託銀行4行・SBI新生銀行・あおぞら銀行の計107行が対象（調査要項）。
- 業務報告書と決算状況表に基づく**銀行勘定（単体）の各行別BS・PL**、参考として**各行別の連結財務諸表**。単位は百万円。
- 年度ページは1998年度以前から公開されており、FY2015（平成27年度）以降も本決算・中間決算の両方がある。

FY2025ページで確認したファイル（ベースURL：`https://www.zenginkyo.or.jp/fileadmin/res/abstract/stats/year2_02/account2025_terminal/`）

| ファイル | 内容 | 本PJでの用途 |
| --- | --- | --- |
| `kobetsu37.zip` | 各行別 貸借対照表・損益計算書 | P0項目の主ソース |
| `shihon37.xlsx` | 資本金・店舗数・銀行代理業者数・役職員数一覧 | 店舗数・役職員数 |
| `hiritsu37.xlsx` | 銀行別諸比率表 | 預貸率等の検証 |
| `sogo37.xlsx` | 全国銀行総合財務諸表（業態別） | 業態合計の突合（DQ04） |
| `hendout37_*.xlsx`／`hendour37_*.xlsx` | 株主資本等変動計算書（単体／連結） | 期首純資産の確認 |
| `houkatsu37_*.xlsx` | 連結包括利益計算書 | 評価差額の変動 |
| `guidance_1.pdf`／`guidance_2.pdf`／`attention.pdf` | 調査要項・勘定科目の説明・注意事項 | 定義の根拠 |

### 4.2 事前準備

- 認証は不要。利用上の注意（掲載計数は各行の提出期限時点のもの、以後の訂正が反映されない場合がある）を読み、取得日を必ず台帳に残す。
- **最初に手作業で3年度分（FY2015・FY2020・FY2025）のファイルを開き、シート構成と科目名を確認**する。ここで `mapping/zenginkyo_items.csv` の初版を作る。

`mapping/zenginkyo_items.csv` の例

```csv
fiscal_year_from,fiscal_year_to,sheet_kind,source_label,item_id,sign
2015,2099,PL,資金運用収益,interest_income,1
2015,2099,PL,資金調達費用,interest_expense,1
2015,2099,PL,役務取引等収益,fee_income,1
2015,2099,PL,役務取引等費用,fee_expense,1
2015,2099,PL,信託報酬,trust_fees,1
2015,2099,PL,経常利益,ordinary_profit,1
2015,2099,PL,当期純利益,net_income,1
2015,2099,BS,貸出金,loans,1
2015,2099,BS,有価証券,securities,1
2015,2099,BS,現金預け金,cash_due,1
2015,2099,BS,預金,deposits,1
2015,2099,BS,譲渡性預金,ncd,1
2015,2099,BS,資産の部合計,total_assets,1
2015,2099,BS,純資産の部合計,net_assets,1
```

### 4.3 取得手順

1. 年度一覧ページ `https://www.zenginkyo.or.jp/stats/year2-02/` から、各年度ページ（`account{YYYY}-terminal/` 等）へのリンクを収集する。URLは組み立てず、リンクを拾う。
2. 年度ページのHTMLから `.xlsx` `.xls` `.zip` `.pdf` へのリンクを全件取得し、原ファイルを保存する。
3. ZIPを展開し、各行別BS・PLのExcelを読む。
4. シートごとに「科目名の列」「銀行の列（または行）」を特定し、縦持ち（銀行×科目×値）に変換する。
5. `mapping` で `item_id` に置き換え、未対応の科目名が出たら停止（DQ01）。

### 4.4 Pythonコード例

```python
# src/jba/ingest/zenginkyo.py
from __future__ import annotations

import io
import re
import zipfile
from urllib.parse import urljoin

import pandas as pd
from bs4 import BeautifulSoup

from jba.ingest.common import http_get, save_raw

INDEX_URL = "https://www.zenginkyo.or.jp/stats/year2-02/"
FILE_EXT = (".xlsx", ".xls", ".zip", ".pdf")


def list_year_pages(index_url: str = INDEX_URL) -> dict[str, str]:
    """年度一覧ページから {リンク文字列: URL} を返す。例：'2025年度決算' -> .../account2025-terminal/"""
    html = http_get(index_url).text
    soup = BeautifulSoup(html, "lxml")
    pages = {}
    for a in soup.select("a[href]"):
        text = a.get_text(strip=True)
        if re.search(r"(\d{4})年度.*決算", text):
            pages[text] = urljoin(index_url, a["href"])
    return pages


def fiscal_year_of(label: str) -> int:
    return int(re.search(r"(\d{4})年度", label).group(1))


def download_year(label: str, page_url: str) -> list:
    """年度ページ内の全ファイルを保存する。中間決算はサブディレクトリを分ける。"""
    fy = fiscal_year_of(label)
    period = "H1" if "中間" in label else "FY"
    soup = BeautifulSoup(http_get(page_url).text, "lxml")
    docs = []
    for a in soup.select("a[href]"):
        href = a["href"]
        if href.lower().endswith(FILE_EXT):
            url = urljoin(page_url, href)
            content = http_get(url).content
            docs.append(save_raw(content, "S1", f"{fy}_{period}", url.rsplit("/", 1)[-1],
                                 url, fiscal_year=fy, note=a.get_text(strip=True)))
    return docs


def iter_zip_excels(zip_path: str):
    """ZIP内のExcelを (ファイル名, bytes) で返す。日本語ファイル名の文字化けに対応。"""
    with zipfile.ZipFile(zip_path) as zf:
        for info in zf.infolist():
            name = info.filename
            if not (info.flag_bits & 0x800):  # UTF-8フラグなし → CP932で復元
                try:
                    name = name.encode("cp437").decode("cp932")
                except UnicodeError:
                    pass
            if name.lower().endswith((".xlsx", ".xls")):
                yield name, zf.read(info)


def find_header_row(raw: pd.DataFrame, keyword: str = "科目", max_rows: int = 20) -> int:
    """見出し行（keywordを含む行）を探す。全銀協のExcelは上部にタイトル行がある。"""
    for i in range(min(max_rows, len(raw))):
        if raw.iloc[i].astype(str).str.contains(keyword).any():
            return i
    raise ValueError(f"header row with '{keyword}' not found")


def sheet_to_long(xlsx_bytes: bytes, sheet_name: str | int, label_col: int = 0) -> pd.DataFrame:
    """1シートを (source_label, bank_label, value) の縦持ちに変換する。
    想定：行＝科目、列＝銀行。実ファイルが逆向きなら転置してから使う（1週目に確認）。"""
    raw = pd.read_excel(io.BytesIO(xlsx_bytes), sheet_name=sheet_name, header=None, dtype=object)
    h = find_header_row(raw)
    body = raw.iloc[h + 1:].copy()
    body.columns = [str(c).strip() for c in raw.iloc[h]]
    label = body.columns[label_col]
    long = body.melt(id_vars=[label], var_name="bank_label", value_name="value_raw")
    long = long.rename(columns={label: "source_label"})
    long["source_label"] = long["source_label"].astype(str).str.replace(r"\s", "", regex=True)
    long = long[long["source_label"].ne("nan") & long["bank_label"].ne("nan")]
    return long


def normalize_value(v) -> tuple[float | None, bool]:
    """全銀協の表記：「－」＝ゼロ、「0」＝1百万円未満。戻り値は (値, below_unit)。"""
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return None, False
    s = str(v).strip().replace(",", "")
    if s in {"－", "-", "―", "‐"}:
        return 0.0, False
    if s == "0":
        return 0.0, True
    s = s.replace("△", "-").replace("▲", "-")
    try:
        return float(s), False
    except ValueError:
        return None, False


def apply_mapping(long: pd.DataFrame, mapping: pd.DataFrame, fiscal_year: int,
                  sheet_kind: str) -> pd.DataFrame:
    m = mapping[(mapping.sheet_kind == sheet_kind)
                & (mapping.fiscal_year_from <= fiscal_year)
                & (mapping.fiscal_year_to >= fiscal_year)]
    out = long.merge(m[["source_label", "item_id", "sign"]], on="source_label", how="left")
    unknown = sorted(out.loc[out.item_id.isna(), "source_label"].unique())
    if unknown:
        # DQ01：未対応科目。mapping に追加するか、対象外として明示登録する
        raise ValueError(f"FY{fiscal_year} {sheet_kind}: unmapped labels {unknown[:20]}")
    vals = out["value_raw"].map(normalize_value)
    out["value"] = [v for v, _ in vals]
    out["below_unit"] = [b for _, b in vals]
    out["value"] = out["value"] * out["sign"]
    out["fiscal_year"] = fiscal_year
    return out[["fiscal_year", "bank_label", "item_id", "value", "below_unit"]]
```

使い方（初回は1年度だけで動作確認する）

```python
from jba.ingest import zenginkyo as z

pages = z.list_year_pages()
targets = {k: v for k, v in pages.items() if 2014 <= z.fiscal_year_of(k) <= 2025}
for label, url in sorted(targets.items()):
    z.download_year(label, url)
```

> FY2014の期末残も取るのは、FY2015の平均残高（期首・期末平均）を計算するためです。

### 4.5 注意点

- **ファイル名の番号は年度で変わる**（FY2025は「37」）。年度ページのリンクから拾うこと。
- 古い年度は `.xls` 形式の可能性がある。`xlrd` で読む。
- 銀行の識別は**金融機関コード**で行う。行名の表記揺れ（「（株）」の有無、合併後の改称）に依存しない。
- 業態合計（`sogo*.xlsx`）と自作の合計を突合し、差が0.1%を超えたら警告（DQ04）。
- 八十二長野銀行（2026年1月合併）のFY2025は、旧長野銀行分の取り込み期間を確認してプロフォーマを作る（要件定義書Q3）。

---

## 5. S2 日本銀行 時系列統計データ検索サイトAPI

### 5.1 何が取れるか

2026年2月18日に提供開始されたAPIで、統計データをJSON・CSVで取得できます。

| API | エンドポイント | 用途 |
| --- | --- | --- |
| コードAPI | `https://www.stat-search.boj.or.jp/api/v1/getDataCode` | 系列コードを指定してデータ取得 |
| 階層API | `https://www.stat-search.boj.or.jp/api/v1/getDataLayer` | DB内の階層を指定して一括取得 |
| メタデータAPI | `https://www.stat-search.boj.or.jp/api/v1/getMetadata` | DB内の系列コード・名称・単位・期間の一覧 |

本PJで使うDB

| DB | 内容 | 用途 |
| --- | --- | --- |
| FM01 | 無担保コールO/N物レート（日次） | 政策金利の実勢値 |
| IR01 | 基準割引率および基準貸付利率 | 参考 |
| IR02 | 預金種類別店頭表示金利の平均年利率等 | 預金βの推計 |
| IR03 | 定期預金の預入期間別平均金利 | 定期預金金利 |
| IR04 | 貸出約定平均金利 | 貸出βの推計（業態別系列を優先） |
| CO | 短観 | 業況判断DI・金融機関の貸出態度DI |

### 5.2 仕様の要点（API利用マニュアルより）

- パラメータ：`db`（必須）、`code`（コードAPIで必須。カンマ区切り・同一頻度のみ・**DB名を付けない**）、`startDate`／`endDate`（頻度に応じた形式。月次は `YYYYMM`）、`format`（`json` 既定／`csv`）、`lang`（`jp` 既定／`en`）、`startPosition`。パラメータ名は大文字小文字を区別しない。
- 上限：コードAPIは1リクエスト250系列。コード・階層APIとも1リクエスト60,000データ点（系列数×期間数）。階層APIは該当1,250系列まで。
- 上限を超えると出力に `NEXTPOSITION` が入るので、次のリクエストの `startPosition` に渡す。値がなければ取得完了。
- 応答の系列ごとの項目：`SERIES_CODE`、`NAME_OF_TIME_SERIES_J`、`UNIT_J`、`FREQUENCY`、`CATEGORY_J`、`LAST_UPDATE`、`SURVEY_DATES`、`VALUES`（欠損は `null`）。
- 処理結果：`STATUS`（200＝成功、400＝パラメータエラー、500＝想定外エラー、503＝DBアクセスエラー）、`MESSAGEID`、`MESSAGE`、`DATE`。
- 認証キーは不要。高頻度アクセスは遮断される場合がある。`Accept-Encoding: gzip` 推奨。更新は原則 日本時間8:50頃。

マニュアル掲載のリクエスト例

```text
https://www.stat-search.boj.or.jp/api/v1/getDataCode?db=FM01&code=STRDCLUCON,STRDCLUCONH,STRDCLUCONL&startDate=202501
https://www.stat-search.boj.or.jp/api/v1/getMetadata?db=pr01
```

### 5.3 事前準備

- 認証不要。**最初に `getMetadata` で各DBの系列一覧をCSV保存し、使う系列コードを `config/boj_series.yaml` に固定**する（系列名で検索して選ぶ）。

```yaml
# config/boj_series.yaml（コードは getMetadata の結果で確定させる）
daily:
  FM01:
    - STRDCLUCON      # 無担保コールO/N物 平均（マニュアル例のコード）
monthly:
  IR02: []            # 例：普通預金 店頭表示金利の平均（getMetadataで選定）
  IR04: []            # 例：貸出約定平均金利 国内銀行／都銀／地銀／第二地銀（ストック・新規）
quarterly:
  CO: []              # 例：業況判断DI、金融機関の貸出態度判断DI
```

### 5.4 Pythonコード例

```python
# src/jba/ingest/boj.py
from __future__ import annotations

import json

import pandas as pd

from jba.ingest.common import http_get, save_raw

BASE = "https://www.stat-search.boj.or.jp/api/v1"
MAX_SERIES_PER_CALL = 250
BOJ_INTERVAL_SEC = 5.0   # 遮断を避けるため長めに空ける


class BojApiError(RuntimeError):
    pass


def _check(payload: dict) -> None:
    status = int(payload.get("STATUS", 200))
    if status != 200:
        raise BojApiError(f"{status} {payload.get('MESSAGEID')} {payload.get('MESSAGE')}")


def get_metadata(db: str, lang: str = "jp") -> pd.DataFrame:
    """DB内の系列一覧（系列コード・名称・単位・頻度・期間）を取得し、原JSONも保存する。"""
    url = f"{BASE}/getMetadata"
    r = http_get(url, params={"db": db, "lang": lang, "format": "json"},
                 min_interval=BOJ_INTERVAL_SEC)
    payload = r.json()
    _check(payload)
    save_raw(r.content, "S2", f"metadata/{db}", f"{db}_metadata.json", str(r.url))
    rows = payload.get("RESULTSET", [])
    return pd.DataFrame(rows)


def get_data_code(db: str, codes: list[str], start: str | None = None,
                  end: str | None = None, lang: str = "jp") -> pd.DataFrame:
    """系列コードを指定して取得する。250系列ごとに分割し、NEXTPOSITION を辿る。
    戻り値は縦持ち：series_code, name, unit, frequency, date, value"""
    frames = []
    for i in range(0, len(codes), MAX_SERIES_PER_CALL):
        chunk = codes[i:i + MAX_SERIES_PER_CALL]
        position = None
        while True:
            params = {"db": db, "code": ",".join(chunk), "format": "json", "lang": lang}
            if start:
                params["startDate"] = start
            if end:
                params["endDate"] = end
            if position:
                params["startPosition"] = position
            r = http_get(f"{BASE}/getDataCode", params=params, min_interval=BOJ_INTERVAL_SEC)
            payload = r.json()
            _check(payload)
            save_raw(r.content, "S2", f"data/{db}",
                     f"{db}_{i:04d}_{position or 1}.json", str(r.url))
            frames.append(parse_series(payload))
            position = payload.get("NEXTPOSITION")
            if not position:
                break
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


def parse_series(payload: dict) -> pd.DataFrame:
    """応答JSONから系列ごとの SURVEY_DATES / VALUES を縦持ちに展開する。
    応答の入れ子構造は実レスポンスで確認し、ここだけ直せば済むように閉じ込めておく。"""
    out = []
    for s in payload.get("RESULTSET", []):
        vals = s.get("VALUES", {})
        dates = vals.get("SURVEY_DATES", [])
        values = vals.get("VALUES", [])
        out.append(pd.DataFrame({
            "series_code": s.get("SERIES_CODE"),
            "name": s.get("NAME_OF_TIME_SERIES_J") or s.get("NAME_OF_TIME_SERIES"),
            "unit": s.get("UNIT_J") or s.get("UNIT"),
            "frequency": s.get("FREQUENCY"),
            "last_update": s.get("LAST_UPDATE"),
            "date": dates,
            "value": values,
        }))
    return pd.concat(out, ignore_index=True) if out else pd.DataFrame()


def to_period_index(df: pd.DataFrame) -> pd.DataFrame:
    """SURVEY_DATES（例：'202501'、'20250131'、'2025Q1'形式など）を日付に変換する。"""
    def conv(x: str):
        x = str(x)
        if len(x) == 8 and x.isdigit():
            return pd.Timestamp(x)
        if len(x) == 6 and x.isdigit():
            return pd.Period(f"{x[:4]}-{x[4:]}", "M").to_timestamp("M")
        return pd.NaT
    df = df.copy()
    df["date"] = df["date"].map(conv)
    df["value"] = pd.to_numeric(df["value"], errors="coerce")
    return df
```

使い方

```python
from jba.ingest import boj

meta = boj.get_metadata("IR04")
cand = meta[meta["NAME_OF_TIME_SERIES_J"].str.contains("貸出約定平均金利", na=False)]
print(cand[["SERIES_CODE", "NAME_OF_TIME_SERIES_J", "FREQUENCY"]].head(30))

call = boj.get_data_code("FM01", ["STRDCLUCON"], start="20150401")
call = boj.to_period_index(call)
```

> `RESULTSET` などの入れ子のキー名は、マニュアルでは図示のみでした。**初回に実レスポンスを1件保存して `parse_series` を確定**させてください。キー名の差異はこの関数の中だけで吸収します。

### 5.5 注意点

- 系列コードにDB名を付けない（付けるとエラー）。1リクエストの系列は同一頻度に揃える。
- 金利系列は「新規」と「ストック」、業態別（国内銀行・都銀・地銀・第二地銀）で別系列。βの推計には業態別のストックと新規の両方を取る。
- 取得結果の `LAST_UPDATE` を保持し、更新が止まった系列を検知する（DQ10）。

---

## 6. S3 財務省 国債金利情報

### 6.1 何が取れるか

- 年限1〜10、15、20、25、30、40年の国債金利（半年複利の最終利回り、名目）を日次で公表。2002年8月1日以降のデータあり。基準日の翌営業日11時頃に更新。
- `jgbcm_all.csv`（過去分）と `jgbcm.csv`（当月分）の2ファイル。

### 6.2 事前準備

認証不要。文字コードはShift_JIS、1行目はタイトル行、基準日は和暦表記（例：`R8.12.17`）、欠損は「-」。

### 6.3 Pythonコード例

```python
# src/jba/ingest/mof_jgb.py
from __future__ import annotations

import io
import re

import pandas as pd

from jba.ingest.common import http_get, save_raw

URLS = {
    "all": "https://www.mof.go.jp/jgbs/reference/interest_rate/data/jgbcm_all.csv",
    "current": "https://www.mof.go.jp/jgbs/reference/interest_rate/jgbcm.csv",
}
ERA_BASE = {"S": 1925, "H": 1988, "R": 2018}


def wareki_to_date(s: str) -> pd.Timestamp:
    """'R8.12.17' -> 2026-12-17。S=昭和, H=平成, R=令和。"""
    m = re.match(r"([SHR])(\d+)\.(\d+)\.(\d+)", str(s).strip())
    if not m:
        return pd.NaT
    era, y, mo, d = m.groups()
    return pd.Timestamp(ERA_BASE[era] + int(y), int(mo), int(d))


def parse_jgb_csv(content: bytes) -> pd.DataFrame:
    df = pd.read_csv(io.BytesIO(content), skiprows=1, encoding="cp932")
    df = df.rename(columns={df.columns[0]: "date"})
    df["date"] = df["date"].map(wareki_to_date)
    long = df.melt(id_vars="date", var_name="tenor", value_name="yield_pct")
    long["tenor_years"] = long["tenor"].astype(str).str.extract(r"(\d+)").astype(float)
    long["yield_pct"] = pd.to_numeric(long["yield_pct"].replace("-", None), errors="coerce")
    return long.dropna(subset=["date", "tenor_years"])[["date", "tenor_years", "yield_pct"]]


def fetch_jgb() -> pd.DataFrame:
    frames = []
    for key, url in URLS.items():
        content = http_get(url).content
        save_raw(content, "S3", key, url.rsplit("/", 1)[-1], url)
        frames.append(parse_jgb_csv(content))
    df = pd.concat(frames).drop_duplicates(["date", "tenor_years"], keep="last")
    return df.sort_values(["date", "tenor_years"]).reset_index(drop=True)


def add_spreads(df: pd.DataFrame) -> pd.DataFrame:
    wide = df.pivot(index="date", columns="tenor_years", values="yield_pct")
    wide["spread_10y_2y"] = wide[10.0] - wide[2.0]
    return wide
```

### 6.4 注意点

- 年度集計（4月〜3月の平均・期末値）は分析側で行う。期末値は3月最終営業日の値を使う。
- 列名に全角文字や「年」が含まれるため、年限は数字を抽出して `tenor_years` にする。

---

## 7. S4 e-Stat API（マクロ・地域統計）

### 7.1 何が取れるか

| 指標 | 統計 | 頻度 | 留意点 |
| --- | --- | --- | --- |
| CPI（生鮮食品を除く総合） | 消費者物価指数（政府統計コード 00200573） | 月次 | **2026年8月21日公表分から2025年基準**。統計表IDと品目分類が2020年基準と異なる |
| 完全失業率（全国・都道府県） | 労働力調査 | 月次・四半期・年 | 都道府県別はモデル推計値 |
| 都道府県人口 | 人口推計 | 年次 | 10月1日現在 |
| 事業所数・企業数 | 経済センサス | 約5年周期 | 年次補間しない |
| 県内総生産 | 内閣府 県民経済計算（e-Stat外のExcelも可） | 年度 | 約2年のラグ |
| 実質GDP | 内閣府 国民経済計算（CSV） | 四半期 | 改定があるため取得時点（vintage）を記録 |

### 7.2 事前準備

- e-Statユーザー登録 → マイページでアプリケーションIDを発行（2.1参照）。
- 使う統計表IDを `getStatsList` で検索し、`config/estat_tables.yaml` に固定する。CPIは基準ごとに別のIDを持つ。

```yaml
# config/estat_tables.yaml（IDは getStatsList の結果で確定させる）
cpi:
  base2020: { statsDataId: "", cdCat01: "" }   # 2020年基準 生鮮食品を除く総合
  base2025: { statsDataId: "", cdCat01: "" }   # 2025年基準 生鮮食品を除く総合
unemployment_pref: { statsDataId: "" }
population_pref: { statsDataId: "" }
```

### 7.3 Pythonコード例

```python
# src/jba/ingest/estat.py
from __future__ import annotations

import os

import pandas as pd

from jba.ingest.common import http_get, save_raw

BASE = "https://api.e-stat.go.jp/rest/3.0/app/json"


def _app_id() -> str:
    app_id = os.getenv("ESTAT_APP_ID")
    if not app_id:
        raise RuntimeError("ESTAT_APP_ID が未設定です（.env を確認）")
    return app_id


def search_tables(search_word: str, stats_code: str | None = None, limit: int = 100) -> pd.DataFrame:
    """統計表を検索する。例：search_tables('生鮮食品を除く総合', '00200573')"""
    params = {"appId": _app_id(), "searchWord": search_word, "limit": limit}
    if stats_code:
        params["statsCode"] = stats_code
    payload = http_get(f"{BASE}/getStatsList", params=params).json()
    tables = payload["GET_STATS_LIST"]["DATALIST_INF"].get("TABLE_INF", [])
    if isinstance(tables, dict):
        tables = [tables]
    return pd.DataFrame([{
        "statsDataId": t["@id"],
        "title": t["TITLE"]["$"] if isinstance(t["TITLE"], dict) else t["TITLE"],
        "cycle": t.get("CYCLE"),
        "survey_date": t.get("SURVEY_DATE"),
        "updated": t.get("UPDATED_DATE"),
    } for t in tables])


def get_stats_data(stats_data_id: str, **filters) -> pd.DataFrame:
    """統計データを取得して縦持ちで返す。100,000件を超える場合は NEXT_KEY を辿る。
    filters 例：cdCat01='0161', cdArea='00000', cdTimeFrom='2015000101'"""
    params = {"appId": _app_id(), "statsDataId": stats_data_id,
              "metaGetFlg": "Y", "cntGetFlg": "N", **filters}
    rows, start = [], None
    while True:
        if start:
            params["startPosition"] = start
        r = http_get(f"{BASE}/getStatsData", params=params)
        payload = r.json()
        save_raw(r.content, "S4", stats_data_id, f"{stats_data_id}_{start or 1}.json", str(r.url))
        root = payload["GET_STATS_DATA"]
        if int(root["RESULT"]["STATUS"]) not in (0, 1):   # 0=正常, 1=該当データなし
            raise RuntimeError(root["RESULT"]["ERROR_MSG"])
        sd = root.get("STATISTICAL_DATA", {})
        values = sd.get("DATA_INF", {}).get("VALUE", [])
        if isinstance(values, dict):
            values = [values]
        rows.extend(values)
        start = sd.get("RESULT_INF", {}).get("NEXT_KEY")
        if not start:
            break
    df = pd.DataFrame(rows)
    if df.empty:
        return df
    df = df.rename(columns={"$": "value", "@time": "time", "@area": "area",
                            "@cat01": "cat01", "@unit": "unit"})
    df["value"] = pd.to_numeric(df["value"], errors="coerce")
    return df


def estat_time_to_period(code: str) -> pd.Period:
    """e-Statの時間コード 'YYYY00MMMM'（例：2026001010 = 2026年10月）を月次Periodに変換。"""
    s = str(code)
    year, month = int(s[:4]), int(s[-2:])
    return pd.Period(year=year, month=month, freq="M")
```

CPIの基準接続（2020年基準と2025年基準を重なり期間でつなぐ）

```python
def splice_index(old: pd.Series, new: pd.Series) -> pd.Series:
    """重なり期間の平均比で旧基準系列を新基準の水準に合わせ、新基準を優先して接続する。"""
    overlap = old.index.intersection(new.index)
    if len(overlap) == 0:
        raise ValueError("重なり期間がありません")
    ratio = new.loc[overlap].mean() / old.loc[overlap].mean()
    return pd.concat([old.loc[old.index < overlap.min()] * ratio, new]).sort_index()
```

### 7.4 注意点

- e-Statの統計表IDは基準改定や表の組み替えで変わる。IDを直書きせず `config` で管理し、取得失敗時はIDの変更を疑う。
- 時間コードの形式は統計により異なる（月次・四半期・年）。統計ごとに変換関数を用意する。
- 内閣府のGDP・県民経済計算はCSV/Excelの直接ダウンロード。改定前の値も残すため、取得日ごとにファイルを保存する。

---

## 8. S5 EDINET API v2（持株会社連結・補完）

### 8.1 何が取れるか

- 有価証券報告書（`docTypeCode=120`）、訂正有価証券報告書（`130`）、半期報告書などの本文・XBRL・PDF・CSV。
- 本PJでは **L3（持株会社連結：MUFG・SMFG・みずほFG・りそなHD・地銀持株会社）** と、**自ら開示書類を出している銀行（例：りそな銀行、EDINETコード E03538）のL2** の補完に使う。

### 8.2 仕様の要点（EDINET API仕様書 Version 2）

| 項目 | 内容 |
| --- | --- |
| 書類一覧API | `GET https://api.edinet-fsa.go.jp/api/v2/documents.json`、`date=YYYY-MM-DD`（必須）、`type=1`（メタデータのみ、既定）／`type=2`（提出書類一覧＋メタデータ）、`Subscription-Key` |
| 書類取得API | `GET https://api.edinet-fsa.go.jp/api/v2/documents/{docID}`、`type=1`（本文書・監査報告書＝XBRL含むZIP）／`2`（PDF）／`3`（代替書面・添付）／`4`（英文）／`5`（CSV）、`Subscription-Key` |
| 取得可能期間 | ファイル日付は**直近の財務局営業日24時時点で10年を経過していない日付まで**。有報の縦覧期間5年＋延長5年 |
| 主なレスポンス項目 | `docID`、`edinetCode`、`secCode`、`filerName`、`docTypeCode`、`ordinanceCode`、`periodStart`、`periodEnd`、`withdrawalStatus`、`xbrlFlag`、`csvFlag` |
| エラー | HTTP 200でも本文JSONの `status` がエラーのことがある。書類取得の成否は **Content-Type** で判定（ZIP／PDFならOK、JSONならエラー）。429は大量リクエスト時 |
| CSV形式 | `type=5` のCSVは**タブ区切り・UTF-16** |
| その他 | ブラウザのJavaScriptからは呼べない（CORS不可）。書類一覧は1分に1回程度しか更新されない |

### 8.3 事前準備

1. APIキーを発行（2.1参照）し、`.env` の `EDINET_API_KEY` に設定。
2. [EDINETコードリスト](https://disclosure2.edinet-fsa.go.jp/)（`EdinetcodeDlInfo.csv`）をダウンロードし、対象の持株会社・銀行のEDINETコードを `config/banks.yaml` に記入。
3. 金融庁の勘定科目リスト（「銀行・信託業」「銀行・信託業（特定取引勘定設置銀行）」）で、使う要素IDを `mapping/edinet_elements.csv` に記録。

### 8.4 取得手順

1. 対象期間（例：毎年5月15日〜7月15日の有報提出時期）の日付を1日ずつ書類一覧APIで取得。
2. `edinetCode` が対象で `docTypeCode` が `120`／`130`、`withdrawalStatus` が取下げでないものを抽出。
3. `csvFlag=1` なら `type=5`（CSV）、なければ `type=1`（XBRL ZIP）を取得して保存。
4. CSVを読み、`mapping/edinet_elements.csv` の要素IDだけを抽出して縦持ちに。

### 8.5 Pythonコード例

```python
# src/jba/ingest/edinet.py
from __future__ import annotations

import io
import os
import zipfile
from datetime import date, timedelta

import pandas as pd

from jba.ingest.common import http_get, save_raw

BASE = "https://api.edinet-fsa.go.jp/api/v2"
EDINET_INTERVAL_SEC = 3.0


def _key() -> str:
    k = os.getenv("EDINET_API_KEY")
    if not k:
        raise RuntimeError("EDINET_API_KEY が未設定です（.env を確認）")
    return k


def earliest_available(today: date | None = None) -> date:
    """書類一覧APIで指定できる最古の日付の目安（10年前の翌日）。営業日の厳密判定は省略。"""
    today = today or date.today()
    return date(today.year - 10, today.month, today.day) + timedelta(days=1)


def list_documents(d: date) -> pd.DataFrame:
    r = http_get(f"{BASE}/documents.json",
                 params={"date": d.isoformat(), "type": 2, "Subscription-Key": _key()},
                 min_interval=EDINET_INTERVAL_SEC)
    payload = r.json()
    status = str(payload.get("metadata", {}).get("status", payload.get("statusCode", "200")))
    if status != "200":
        raise RuntimeError(f"EDINET list error {d}: {payload}")
    return pd.DataFrame(payload.get("results", []))


def find_reports(edinet_codes: set[str], start: date, end: date,
                 doc_types: tuple[str, ...] = ("120", "130")) -> pd.DataFrame:
    """期間内の対象書類を集める。土日もファイル日付として指定可能だが空のことが多い。"""
    start = max(start, earliest_available())
    hits, d = [], start
    while d <= end:
        df = list_documents(d)
        if not df.empty:
            sel = df[df["edinetCode"].isin(edinet_codes)
                     & df["docTypeCode"].isin(doc_types)
                     & (df["withdrawalStatus"].astype(str) == "0")]
            hits.append(sel)
        d += timedelta(days=1)
    return pd.concat(hits, ignore_index=True) if hits else pd.DataFrame()


def download_document(doc_id: str, doc_type: int, fiscal_year: int | None = None):
    """type: 1=XBRL ZIP, 2=PDF, 5=CSV ZIP。Content-Type が JSON ならエラー。"""
    r = http_get(f"{BASE}/documents/{doc_id}",
                 params={"type": doc_type, "Subscription-Key": _key()},
                 min_interval=EDINET_INTERVAL_SEC)
    ctype = r.headers.get("Content-Type", "")
    if "json" in ctype:
        raise RuntimeError(f"EDINET document error {doc_id}: {r.text[:300]}")
    ext = {1: "zip", 2: "pdf", 5: "zip"}.get(doc_type, "bin")
    return save_raw(r.content, "S5", f"{fiscal_year or 'unknown'}",
                    f"{doc_id}_type{doc_type}.{ext}", str(r.url),
                    fiscal_year=fiscal_year, doc_id=doc_id)


def read_edinet_csv_zip(zip_path: str) -> pd.DataFrame:
    """type=5 のZIP内CSV（タブ区切り・UTF-16）をすべて読み結合する。"""
    frames = []
    with zipfile.ZipFile(zip_path) as zf:
        for name in zf.namelist():
            if name.lower().endswith(".csv"):
                raw = zf.read(name)
                df = pd.read_csv(io.BytesIO(raw), sep="\t", encoding="utf-16", dtype=str)
                df["source_file"] = name
                frames.append(df)
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


def extract_items(csv_df: pd.DataFrame, element_map: pd.DataFrame) -> pd.DataFrame:
    """要素IDで抽出し、当期・連結/個別を判別して縦持ちにする。
    列名（要素ID・コンテキストID・値など）は実ファイルで確認し必要に応じて調整する。"""
    col = {c: c for c in csv_df.columns}
    eid, ctx, val = "要素ID", "コンテキストID", "値"
    missing = [c for c in (eid, ctx, val) if c not in col]
    if missing:
        raise KeyError(f"CSVに想定列がありません: {missing}（実ファイルの列名で修正）")
    df = csv_df.merge(element_map, left_on=eid, right_on="element_id", how="inner")
    is_current = df[ctx].str.startswith(("CurrentYear", "CurrentYTD"))
    df = df[is_current].copy()
    df["scope"] = df[ctx].str.contains("NonConsolidatedMember").map({True: "NC", False: "C"})
    df["value"] = pd.to_numeric(df[val].str.replace(",", ""), errors="coerce")
    return df[["item_id", "scope", ctx, "value"]].rename(columns={ctx: "context_id"})
```

使い方

```python
from datetime import date
from jba.ingest import edinet

codes = {"E03538"}  # りそな銀行（例）。持株会社のEDINETコードは EdinetcodeDlInfo.csv で確認
docs = edinet.find_reports(codes, date(2026, 6, 1), date(2026, 6, 30))
for _, row in docs.iterrows():
    t = 5 if str(row["csvFlag"]) == "1" else 1
    edinet.download_document(row["docID"], t, fiscal_year=int(row["periodEnd"][:4]) - 1)
```

### 8.6 注意点

- **10年制約**：2026年12月時点でFY2015の有報（2016年6月提出）は範囲外。FY2016分も2027年6月頃に範囲外になるため、L3を使うなら早めに一括取得して保存する。
- 連結がデフォルトのコンテキスト、個別は `NonConsolidatedMember` が付く。前期比較値（`Prior1Year…`）を誤って取らない。
- 訂正有報（130）が出た年度は、最新の訂正値で上書きし、上書き前の値を履歴テーブルに残す。
- APIキーは利用状況によって無効化されることがあるため、節度ある間隔（本コードでは3秒）を守る。

---

## 9. S6 各行IR資料（手入力・半自動抽出）

### 9.1 何を取るか

| 項目 | 主な資料 | 優先度 | 備考 |
| --- | --- | --- | --- |
| 自己資本比率（国内基準／国際統一基準） | 決算短信・決算説明資料・第3の柱開示 | P1 | `basis` 列に基準を記録 |
| 金融再生法開示債権・不良債権比率 | 決算説明資料・ディスクロージャー誌 | P1 | 単体 |
| 与信関係費用 | 決算説明資料 | P0 | 行ごとに定義が微妙に違う。`definition_note` に記録 |
| 預金・貸出金の平均残高と利回り、総資金利ざや | 決算説明資料 | P1 | β推計の銀行別補正に使う |
| 有価証券の評価損益・残存期間別残高 | 有報注記・ディスクロージャー誌 | P1 | デュレーション推計 |
| IRRBB（ΔEVE・ΔNII） | 第3の柱開示 | P2 | 国内基準行は3シナリオ、国際統一基準行は6シナリオ |
| 業種別・地域別貸出 | ディスクロージャー誌 | P2 | — |

りそなHDは、HD連結と傘下行（連結・単体）の自己資本比率を同じ資料で公表しています（例：2026年8月7日公表の第1四半期末比率）。

### 9.2 手入力シートの設計（`manual_input/ir_values.csv`）

```csv
bank_id,fiscal_year,period_type,scope,item_id,value,unit,basis,source_url,page,definition_note,entered_by,verified
RESONA_BK,2025,FY,NC,capital_ratio,0.1220,ratio,国内基準,https://...,3,,sh,false
```

- `page` と `source_url` は必須。空欄があれば取り込みエラー。
- `verified=false` が残っていたら警告（DQ08）。2人目の確認（または日を改めた自己確認）で `true` にする。

### 9.3 Pythonコード例（PDFの表を候補として抽出）

```python
# src/jba/ingest/ir_pdf.py
from __future__ import annotations

import re

import pandas as pd
import pdfplumber


def find_pages(pdf_path: str, keyword: str) -> list[int]:
    """キーワードを含むページ番号（1始まり）を返す。"""
    hits = []
    with pdfplumber.open(pdf_path) as pdf:
        for i, page in enumerate(pdf.pages, start=1):
            if keyword in (page.extract_text() or ""):
                hits.append(i)
    return hits


def extract_tables(pdf_path: str, page_no: int) -> list[pd.DataFrame]:
    with pdfplumber.open(pdf_path) as pdf:
        tables = pdf.pages[page_no - 1].extract_tables()
    return [pd.DataFrame(t[1:], columns=t[0]) for t in tables if t and len(t) > 1]


def parse_jp_number(s) -> float | None:
    """'1,234'・'△12'・'▲0.5'・'12.3%' を数値へ。%は小数に直さない（単位列で管理）。"""
    if s is None:
        return None
    t = str(s).strip().replace(",", "").replace("%", "")
    t = t.replace("△", "-").replace("▲", "-")
    return float(t) if re.fullmatch(r"-?\d+(\.\d+)?", t) else None
```

抽出結果は**候補**として出力し、人が確認してから `ir_values.csv` に転記します。PDFの表構造は銀行・年度で異なるため、完全自動化は狙いません。

---

## 10. S7 金融庁資料（検証用）

| 資料 | 内容 | 形式 | 用途 |
| --- | --- | --- | --- |
| [銀行の決算の状況](https://www.fsa.go.jp/status/ginkou_kessan/) | 各行公表計数を金融庁が集計。主要行等はFY2001〜、地域銀行はFY2004〜FY2025 | Excel（主要行等 `04.xlsx`、地域銀行 `05.xlsx`）＋PDF | 業態合計との突合 |
| [主要行等の令和8年3月期決算の概要](https://www.fsa.go.jp/news/r7/ginkou/20260610-2/01.pdf) | グループ連結を国際統一基準行（メガ3・三井住友トラスト）と国内基準行（りそなHD・SBI新生・あおぞら）に分けて表示 | PDF | G1・G2の突合 |
| [中小・地域金融機関情報一覧](https://www.fsa.go.jp/policy/chusho/shihyou.html) | 地域銀行の**機関別**：店舗数・預金・貸出金・単体自己資本比率・不良債権比率・中小企業等向け貸出。2026年3月末時点の単年 | Excel | FY2025値の検証（DQ09） |

```python
# src/jba/ingest/fsa.py
import io

import pandas as pd

from jba.ingest.common import http_get, save_raw

FSA_FILES = {
    "major_banks": "https://www.fsa.go.jp/status/ginkou_kessan/04.xlsx",
    "regional_banks": "https://www.fsa.go.jp/status/ginkou_kessan/05.xlsx",
}


def fetch_fsa_excels() -> dict[str, dict[str, pd.DataFrame]]:
    out = {}
    for key, url in FSA_FILES.items():
        content = http_get(url).content
        save_raw(content, "S7", key, url.rsplit("/", 1)[-1], url)
        out[key] = pd.read_excel(io.BytesIO(content), sheet_name=None, header=None)
    return out
```

> 「中小・地域金融機関情報一覧」のExcelはファイル名が更新ごとに変わる可能性があるため、ページのリンクから取得してください（S1と同じ方法）。金額は単位未満切り捨て、「0」は単位未満の値あり、「－」は該当なしを意味します。

---

## 11. 政策金利イベント（手動管理）

政策金利の誘導目標は日次系列ではなく「決定」なので、日銀の公表文から手で登録します。FM01（実勢値）と突合して誤りを検知します。

```yaml
# config/policy_rate_events.yaml（抜粋。2024年3月以降の全会合を日銀公表文で確認して埋める）
- decision_date: 2025-12-19
  target_rate: 0.0075
  decision: 引上げ
  source_url: https://www.boj.or.jp/mopo/mpmdeci/state_2025/k251219a.htm
- decision_date: 2026-09-18
  target_rate: 0.0125
  decision: 引上げ
  source_url: https://www.boj.or.jp/about/press/kaiken_2026/kk260924a.pdf
- decision_date: 2026-12-18
  target_rate: 0.0150
  decision: 引上げ
  source_url: （日銀公表文のURLを登録）
```

```python
import pandas as pd
import yaml


def load_policy_events(path: str = "config/policy_rate_events.yaml") -> pd.DataFrame:
    ev = pd.DataFrame(yaml.safe_load(open(path, encoding="utf-8")))
    ev["decision_date"] = pd.to_datetime(ev["decision_date"])
    return ev.sort_values("decision_date")


def check_against_call_rate(events: pd.DataFrame, call: pd.DataFrame, tol: float = 0.0010) -> pd.DataFrame:
    """決定後20営業日のコールレート平均が誘導目標から tol（10bp）以上離れていないか確認する。"""
    rows = []
    call = call.set_index("date").sort_index()["value"] / 100  # % → 小数
    for _, e in events.iterrows():
        window = call.loc[e.decision_date:].iloc[1:21]
        if len(window):
            rows.append({"decision_date": e.decision_date, "target": e.target_rate,
                         "call_avg": window.mean(), "ok": abs(window.mean() - e.target_rate) < tol})
    return pd.DataFrame(rows)
```

---

## 12. 取得スケジュールと運用

| ソース | 定期取得 | タイミングの目安 |
| --- | --- | --- |
| S1 全銀協 | 年2回 | 本決算分：夏〜秋に公開（FY2025分は2026年8月までの提出計数に基づく）。中間分：翌年初めごろ。公開を確認してから取得 |
| S2 日銀API | 月次 | 毎月中旬（貸出約定平均金利などの公表後）。8:50更新を避け午後に実行 |
| S3 財務省 | 月次（必要なら日次） | 月初に前月分を確定取得 |
| S4 e-Stat | 月次 | CPI公表日の翌日など |
| S5 EDINET | 年1〜2回 | 有報：6月下旬〜7月、半期報告書：11月下旬〜12月 |
| S6 IR | 年2回 | 本決算5月・中間11月の決算説明資料公表後 |
| S7 金融庁 | 年2回 | 6月（本決算）・12月（中間）の公表後 |
| 政策金利イベント | 決定会合ごと | 会合当日に登録 |

**実行コマンド（例）**

```bash
uv run jba ingest --source zenginkyo --fy 2014-2025
uv run jba ingest --source boj --db FM01,IR02,IR04 --from 2015-04
uv run jba ingest --source mof_jgb
uv run jba ingest --source estat --table cpi
uv run jba ingest --source edinet --from 2016-12-19 --to 2026-12-18
uv run jba build && uv run jba check
```

**テスト方針**

- 取得関数は通信部分をモック化し、**保存済みの原ファイルを使って変換処理だけをテスト**する（`tests/fixtures/` に各ソースの小さなサンプルを置く）。
- 和暦変換、全銀協の「－」「0」表記、e-Statの時間コード、EDINET CSVの列判別は単体テストを必須にする。

---

## 13. 参照リンク集

### 13.1 全国銀行協会

- [全国銀行財務諸表分析（年度一覧）](https://www.zenginkyo.or.jp/stats/year2-02/)
- [2025年度決算ページ](https://www.zenginkyo.or.jp/stats/year2-02/account2025-terminal/)
- [2025年度 調査要項](https://www.zenginkyo.or.jp/fileadmin/res/abstract/stats/year2_02/account2025_terminal/guidance_1.pdf)／[勘定科目の説明](https://www.zenginkyo.or.jp/fileadmin/res/abstract/stats/year2_02/account2025_terminal/guidance_2.pdf)／[注意事項](https://www.zenginkyo.or.jp/fileadmin/res/abstract/stats/year2_02/account2025_terminal/attention.pdf)／[全国銀行概況](https://www.zenginkyo.or.jp/fileadmin/res/abstract/stats/year2_02/account2025_terminal/summary.pdf)

### 13.2 日本銀行

- [時系列統計データ検索サイト](https://www.stat-search.boj.or.jp/)
- [API利用マニュアル（PDF）](https://www.stat-search.boj.or.jp/info/api_manual.pdf)
- [APIサービス開始のお知らせ（2026年2月18日）](https://www.boj.or.jp/en/statistics/outline/notice_2026/not260218a.htm)
- [統計データの公表・掲載予定](https://www.boj.or.jp/statistics/outline/)
- [金融政策決定会合 公表文一覧](https://www.boj.or.jp/mopo/mpmdeci/index.htm)

### 13.3 財務省

- [国債金利情報](https://www.mof.go.jp/jgbs/reference/interest_rate/)
- [国債金利情報の提供について（PDF）](https://www.mof.go.jp/jgbs/reference/interest_rate/p220226_1.pdf)

### 13.4 e-Stat・内閣府

- [e-Stat API機能](https://www.e-stat.go.jp/api/)
- [API仕様 3.0版](https://www.e-stat.go.jp/api/en/node/166)
- [API お知らせ（CPI 2025年基準の統計表ID変更）](https://www.e-stat.go.jp/api/info-cat)
- [内閣府 経済社会総合研究所（国民経済計算・県民経済計算）](https://www.esri.cao.go.jp/)

### 13.5 金融庁・EDINET

- [EDINET](https://disclosure2.edinet-fsa.go.jp/)
- [EDINET API仕様書（Version 2）](https://disclosure2dl.edinet-fsa.go.jp/guide/static/disclosure/download/ESE140206.pdf)
- [EDINET APIキー発行画面](https://api.edinet-fsa.go.jp/WEEE0090.aspx)／[アカウント作成](https://api.edinet-fsa.go.jp/api/auth/index.aspx?mode=1)
- [EDINET API機能追加に係る利用者向け説明会資料（2023年5月）](https://disclosure2dl.edinet-fsa.go.jp/guide/EFT013/230501K0001/2/説明会資料.pdf)
- [EDINET よくある質問](https://disclosure2dl.edinet-fsa.go.jp/guide/static/disclosure/WZEK0090_001.html)
- [銀行の決算の状況](https://www.fsa.go.jp/status/ginkou_kessan/)
- [中小・地域金融機関情報一覧](https://www.fsa.go.jp/policy/chusho/shihyou.html)
- [主要行等の令和8年3月期決算の概要（PDF）](https://www.fsa.go.jp/news/r7/ginkou/20260610-2/01.pdf)
- [IRRBB金利ショック水準の修正に係る告示改正（2025年3月）](https://www.fsa.go.jp/news/r6/ginkou/20250331.html)

### 13.6 各行IR（G2の例）

- [りそなHD バーゼル3関連データ（自己資本関連）](https://www.resona-gr.co.jp/holdings/investors/ir/basel3/)
- [りそなHD 第1四半期末の自己資本比率（2026年8月7日）](https://www2.jpx.co.jp/disc/83080/140120260806513586.pdf)

### 13.7 ライブラリ

- [httpx](https://www.python-httpx.org/)／[tenacity](https://tenacity.readthedocs.io/)／[Beautiful Soup](https://www.crummy.com/software/BeautifulSoup/bs4/doc/)／[pandas](https://pandas.pydata.org/docs/)／[Polars](https://docs.pola.rs/)／[DuckDB](https://duckdb.org/docs/)／[pdfplumber](https://github.com/jsvine/pdfplumber)／[openpyxl](https://openpyxl.readthedocs.io/)／[pandera](https://pandera.readthedocs.io/)
