"""
データ取得の共通ユーティリティ（全ソース共通）

要件定義書 3.9「共通の取得要件」を実装する。
    - 冪等性        : 原ファイルは SHA-256 で重複判定し、同じ内容は二重保存しない
    - 原ファイル保存: data/raw/{source}/{subdir}/{filename} に無加工で保存（上書き禁止）
    - 台帳          : data/raw/_source_document.jsonl に URL・取得日時・ハッシュ・サイズを記録
    - 礼儀ある取得  : 同一ホストへは逐次・最小間隔あり、指数バックオフ付きリトライ（最大5回）
    - 秘密情報      : APIキー（EDINET Subscription-Key / e-Stat appId）は configs/.env で管理し、
                      台帳・ログ・例外メッセージに出さない（URLから除去する）
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Iterable
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

import httpx
import pandas as pd
import yaml
from bs4 import BeautifulSoup
from dotenv import load_dotenv
from tenacity import (
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

# ---------------------------------------------------------------------------
# パス・環境変数
# ---------------------------------------------------------------------------
# このファイル: <ROOT>/notebooks/01_data/bank_ingest/common.py
PROJECT_ROOT = Path(__file__).resolve().parents[3]
CONFIG_DIR = PROJECT_ROOT / "configs"
ENV_PATH = CONFIG_DIR / ".env"

load_dotenv(ENV_PATH)

DATA_DIR = Path(os.getenv("JBA_DATA_DIR") or (PROJECT_ROOT / "data")).resolve()
RAW_DIR = DATA_DIR / "raw"
LEDGER = RAW_DIR / "_source_document.jsonl"
WAREHOUSE = DATA_DIR / "warehouse.duckdb"

USER_AGENT = os.getenv("JBA_USER_AGENT") or "japanese-banking-analytics/0.1"
DEFAULT_INTERVAL_SEC = float(os.getenv("JBA_MIN_INTERVAL_SEC") or 2.0)

JST = timezone(timedelta(hours=9))

logger = logging.getLogger("bank_ingest")
if not logger.handlers:
    _h = logging.StreamHandler()
    _h.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s", "%H:%M:%S"))
    logger.addHandler(_h)
    logger.setLevel(logging.INFO)
# httpx は INFO レベルでリクエストURL（APIキーを含む）を出すため抑止する
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)


def today_str() -> str:
    """取得日（日本時間）を YYYYMMDD で返す。時点で変わるソースのサブディレクトリ名に使う。"""
    return datetime.now(JST).strftime("%Y%m%d")


def load_config(name: str) -> dict:
    """configs/ 配下の YAML を読み込む。例: load_config('banks.yaml')"""
    with open(CONFIG_DIR / name, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def env_status() -> pd.DataFrame:
    """必要な環境変数が設定済みかを（値を表示せずに）確認する。"""
    keys = {
        "EDINET_API_KEY": "S5 EDINET（必須）",
        "ESTAT_APP_ID": "S4 e-Stat（必須）",
        "JBA_USER_AGENT": "全ソース（連絡先を入れる）",
        "JBA_DATA_DIR": "保存先（未設定ならプロジェクト直下の data/）",
    }
    rows = []
    for k, use in keys.items():
        v = os.getenv(k) or ""
        ok = bool(v.strip())
        if k == "JBA_USER_AGENT" and "example.com" in v:
            ok = False
        rows.append({"変数": k, "用途": use, "設定済み": ok})
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# 秘密情報のマスキング
# ---------------------------------------------------------------------------
SECRET_PARAMS = {"subscription-key", "appid"}


def redact_url(url: str) -> str:
    """URLのクエリから APIキー類を除去する（台帳・ログ用）。"""
    parts = urlsplit(str(url))
    q = [(k, ("***" if k.lower() in SECRET_PARAMS else v)) for k, v in parse_qsl(parts.query)]
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(q), parts.fragment))


def _redact_text(text: str) -> str:
    for k in ("Subscription-Key", "appId"):
        text = re.sub(rf"({k}=)[^&\s'\"]+", r"\1***", text, flags=re.IGNORECASE)
    return text


# ---------------------------------------------------------------------------
# HTTP 取得（逐次・間隔・リトライ）
# ---------------------------------------------------------------------------
_last_call: dict[str, float] = {}
_client: httpx.Client | None = None


def _get_client() -> httpx.Client:
    global _client
    if _client is None:
        _client = httpx.Client(follow_redirects=True, timeout=60.0)
    return _client


def polite_wait(host: str, min_interval: float = DEFAULT_INTERVAL_SEC) -> None:
    """同一ホストへの連続アクセスを min_interval 秒以上あける。"""
    elapsed = time.monotonic() - _last_call.get(host, 0.0)
    if elapsed < min_interval:
        time.sleep(min_interval - elapsed)
    _last_call[host] = time.monotonic()


class RetryableHTTPError(Exception):
    """429・5xx などリトライで回復し得るエラー。"""


class FetchError(Exception):
    """リトライしないHTTPエラー（4xx等）。メッセージはAPIキーをマスク済み。"""


@retry(
    retry=retry_if_exception_type((httpx.TransportError, RetryableHTTPError)),
    wait=wait_exponential(multiplier=2, min=2, max=60),
    stop=stop_after_attempt(5),
    reraise=True,
)
def http_get(
    url: str,
    params: dict | None = None,
    headers: dict | None = None,
    timeout: float = 60.0,
    min_interval: float = DEFAULT_INTERVAL_SEC,
) -> httpx.Response:
    """GETリクエスト。429/5xx は指数バックオフで最大5回リトライする。"""
    host = httpx.URL(url).host
    polite_wait(host, min_interval)
    h = {"User-Agent": USER_AGENT, "Accept-Encoding": "gzip"}
    h.update(headers or {})
    try:
        r = _get_client().get(url, params=params, headers=h, timeout=timeout)
    except httpx.TransportError as e:
        logger.warning("通信エラー（リトライします）: %s %s", type(e).__name__, redact_url(url))
        raise
    if r.status_code in (429, 500, 502, 503, 504):
        logger.warning("HTTP %s（リトライします）: %s", r.status_code, redact_url(str(r.url)))
        raise RetryableHTTPError(f"{r.status_code} {redact_url(str(r.url))}")
    if r.status_code >= 400:
        raise FetchError(f"HTTP {r.status_code} {redact_url(str(r.url))}: {_redact_text(r.text[:300])}")
    return r


# ---------------------------------------------------------------------------
# 原ファイル保存と台帳（source_document）
# ---------------------------------------------------------------------------
@dataclass
class SourceDocument:
    source_id: str
    source_system: str          # S1〜S7
    url: str                    # APIキーはマスク済み
    file_path: str              # data/ からの相対パス
    sha256: str
    size_bytes: int
    retrieved_at: str           # ISO8601（UTC）
    fiscal_year: int | None = None
    doc_id: str | None = None   # EDINET書類管理番号など
    note: str | None = None


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _iter_ledger() -> Iterable[dict]:
    if not LEDGER.exists():
        return
    with LEDGER.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                yield json.loads(line)


def find_by_hash(digest: str) -> SourceDocument | None:
    for rec in _iter_ledger():
        if rec["sha256"] == digest:
            return SourceDocument(**rec)
    return None


def find_by_url(url: str) -> SourceDocument | None:
    """同じURL（マスク後）で既に取得済みのレコードを返す（最新のもの）。"""
    target = redact_url(url)
    hit = None
    for rec in _iter_ledger():
        if rec["url"] == target:
            hit = rec
    return SourceDocument(**hit) if hit else None


def raw_path(source_system: str, subdir: str, filename: str) -> Path:
    return RAW_DIR / source_system / subdir / filename


def save_raw(
    content: bytes,
    source_system: str,
    subdir: str,
    filename: str,
    url: str,
    fiscal_year: int | None = None,
    doc_id: str | None = None,
    note: str | None = None,
) -> SourceDocument:
    """原ファイルを data/raw/{source}/{subdir}/ に保存し、台帳へ1行追記する。

    - 同じハッシュのファイルが既にあれば保存せず既存レコードを返す（冪等）。
    - 同名で内容が異なるファイルがある場合は上書きせず、ファイル名にハッシュ接尾辞を付ける。
    """
    digest = sha256_bytes(content)
    existing = find_by_hash(digest)
    if existing:
        logger.info("既存と同一内容のためスキップ: %s", existing.file_path)
        return existing

    filename = re.sub(r'[\\/:*?"<>|]', "_", filename)
    path = raw_path(source_system, subdir, filename)
    if path.exists():
        path = path.with_name(f"{path.stem}__{digest[:8]}{path.suffix}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)

    doc = SourceDocument(
        source_id=f"{source_system}-{digest[:12]}",
        source_system=source_system,
        url=redact_url(url),
        file_path=path.relative_to(DATA_DIR).as_posix(),
        sha256=digest,
        size_bytes=len(content),
        retrieved_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        fiscal_year=fiscal_year,
        doc_id=doc_id,
        note=note,
    )
    LEDGER.parent.mkdir(parents=True, exist_ok=True)
    with LEDGER.open("a", encoding="utf-8") as f:
        f.write(json.dumps(asdict(doc), ensure_ascii=False) + "\n")
    logger.info("保存: %s (%s bytes)", doc.file_path, f"{doc.size_bytes:,}")
    return doc


def abs_path(doc: SourceDocument | str) -> Path:
    """台帳の相対パス（または SourceDocument）を絶対パスに変換する。"""
    rel = doc.file_path if isinstance(doc, SourceDocument) else doc
    return DATA_DIR / rel


def download(
    url: str,
    source_system: str,
    subdir: str,
    filename: str | None = None,
    skip_if_fetched: bool = True,
    min_interval: float = DEFAULT_INTERVAL_SEC,
    **meta,
) -> SourceDocument:
    """URLを取得して原ファイル保存する。

    skip_if_fetched=True の場合、同じURLを取得済みなら通信しない（キャッシュ）。
    時点で内容が変わるファイル（当月CSV等）は skip_if_fetched=False で呼ぶ。
    """
    if skip_if_fetched:
        prev = find_by_url(url)
        if prev and abs_path(prev).exists():
            logger.info("取得済みのためスキップ: %s", prev.file_path)
            return prev
    r = http_get(url, min_interval=min_interval)
    name = filename or urlsplit(str(r.url)).path.rsplit("/", 1)[-1] or "index.html"
    return save_raw(r.content, source_system, subdir, name, url, **meta)


# ---------------------------------------------------------------------------
# Webページからファイルリンクを収集
# ---------------------------------------------------------------------------
def collect_links(
    page_url: str,
    exts: tuple[str, ...] = (".xlsx", ".xls", ".zip", ".pdf", ".csv"),
    href_pattern: str | None = None,
    min_interval: float = DEFAULT_INTERVAL_SEC,
) -> pd.DataFrame:
    """ページ内のファイルリンクを (text, url) で返す。URLは組み立てずリンクから拾う。"""
    html = http_get(page_url, min_interval=min_interval).content
    soup = BeautifulSoup(html, "lxml")
    rows = []
    for a in soup.select("a[href]"):
        href = a["href"].strip()
        url = urljoin(page_url, href)
        path = urlsplit(url).path.lower()
        if exts and not path.endswith(exts):
            continue
        if href_pattern and not re.search(href_pattern, url):
            continue
        rows.append({"text": a.get_text(" ", strip=True), "url": url})
    return pd.DataFrame(rows, columns=["text", "url"]).drop_duplicates("url").reset_index(drop=True)


# ---------------------------------------------------------------------------
# 台帳の参照・DuckDB への登録
# ---------------------------------------------------------------------------
def ledger_df() -> pd.DataFrame:
    """台帳（source_document）を DataFrame で返す。"""
    rows = list(_iter_ledger())
    return pd.DataFrame(rows)


def ledger_to_duckdb(db_path: Path = WAREHOUSE) -> int:
    """台帳を DuckDB の source_document テーブルとして作り直す。登録件数を返す。"""
    import duckdb

    if not LEDGER.exists():
        logger.warning("台帳がまだありません: %s", LEDGER)
        return 0
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with duckdb.connect(str(db_path)) as con:
        con.execute(
            "CREATE OR REPLACE TABLE source_document AS "
            "SELECT * FROM read_json_auto(?, format='newline_delimited')",
            [LEDGER.as_posix()],
        )
        n = con.execute("SELECT COUNT(*) FROM source_document").fetchone()[0]
    logger.info("DuckDB source_document: %s 件 (%s)", n, db_path)
    return n
