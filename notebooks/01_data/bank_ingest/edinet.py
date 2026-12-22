"""
S5 EDINET API v2 の取得（L3 持株会社連結・L2 補完, P1）

【事前準備（必須）】EDINET APIキー（Subscription-Key）の取得
    1. ブラウザで EDINET のポップアップを許可する
    2. アカウント作成: https://api.edinet-fsa.go.jp/api/auth/index.aspx?mode=1
       （メールアドレス認証）
    3. 多要素認証（SMS）を設定する
    4. APIキー発行画面: https://api.edinet-fsa.go.jp/WEEE0090.aspx でキーを発行
    5. 発行したキーを configs/.env の EDINET_API_KEY に設定（Gitに含めない）
    詳細は EDINET API仕様書（Version 2）2章。

仕様の要点
    - 書類一覧API: GET /api/v2/documents.json?date=YYYY-MM-DD&type=2&Subscription-Key=...
    - 書類取得API: GET /api/v2/documents/{docID}?type=N&Subscription-Key=...
        type 1=本文書・監査報告書(XBRL含むZIP) / 2=PDF / 3=代替書面・添付 / 4=英文 / 5=CSV(ZIP)
    - ファイル日付は直近の財務局営業日24時時点で10年を経過していない日付まで（10年制約）
      → FY2015 有報(2016年6月提出)は取得不可、FY2016 分も 2027年6月頃に取得不可になる
      → 取得した原ファイルは必ず保存し、再取得に依存しない
    - HTTP 200 でも本文JSONの status がエラーの場合がある。書類取得の成否は Content-Type で判定
"""
from __future__ import annotations

import io
import json
import os
import unicodedata
import zipfile
from datetime import date, timedelta

import pandas as pd

from .common import (
    RAW_DIR,
    SourceDocument,
    abs_path,
    download,
    http_get,
    logger,
    save_raw,
)

SOURCE = "S5"
BASE = "https://api.edinet-fsa.go.jp/api/v2"
EDINET_INTERVAL_SEC = 3.0
# EDINETコードリスト（ZIP内に EdinetcodeDlInfo.csv）。URLが変わった場合は
# EDINET トップ → 「EDINETコードリスト」から手動で取得し、data/raw/S5/codelist/ に置く
CODELIST_URL = "https://disclosure2dl.edinet-fsa.go.jp/searchdocument/codelist/Edinetcode.zip"

DOC_TYPE_NAMES = {
    "120": "有価証券報告書",
    "130": "訂正有価証券報告書",
    "160": "半期報告書",
    "170": "訂正半期報告書",
}


def _key() -> str:
    k = (os.getenv("EDINET_API_KEY") or "").strip()
    if not k:
        raise RuntimeError(
            "EDINET_API_KEY が未設定です。configs/.env に EDINET の Subscription-Key を設定してください。"
        )
    return k


def earliest_available(today: date | None = None) -> date:
    """書類一覧APIで指定できる最古の日付の目安（10年前の翌日）。営業日の厳密判定は省略。"""
    today = today or date.today()
    try:
        ten_years_ago = today.replace(year=today.year - 10)
    except ValueError:  # 2/29
        ten_years_ago = today.replace(year=today.year - 10, day=28)
    return ten_years_ago + timedelta(days=1)


def fiscal_year_of(period_end: str | None) -> int | None:
    """決算期末日から年度（4月始まり）を返す。例: 2026-03-31 -> 2025, 2025-09-30 -> 2025"""
    if not period_end:
        return None
    d = pd.Timestamp(period_end)
    return d.year - 1 if d.month <= 3 else d.year


# ---------------------------------------------------------------------------
# EDINETコードリスト
# ---------------------------------------------------------------------------
def fetch_codelist(refresh: bool = False) -> pd.DataFrame:
    """EDINETコードリストを取得（refresh=False なら取得済みを再利用）して DataFrame で返す。"""
    doc = download(CODELIST_URL, SOURCE, "codelist", skip_if_fetched=not refresh,
                   note="EDINETコードリスト")
    return read_codelist(abs_path(doc))


def read_codelist(path) -> pd.DataFrame:
    """EdinetcodeDlInfo.csv（ZIP可）を読む。CP932・1行目はタイトル行。列名はNFKC正規化する。"""
    with open(path, "rb") as f:
        content = f.read()
    if zipfile.is_zipfile(io.BytesIO(content)):
        with zipfile.ZipFile(io.BytesIO(content)) as zf:
            name = next(n for n in zf.namelist() if n.lower().endswith(".csv"))
            content = zf.read(name)
    df = pd.read_csv(io.BytesIO(content), encoding="cp932", skiprows=1, dtype=str)
    df.columns = [unicodedata.normalize("NFKC", c).strip() for c in df.columns]
    return df


def search_codelist(codelist: pd.DataFrame, keyword: str) -> pd.DataFrame:
    """提出者名で検索する（例: '三菱UFJ', 'りそな'）。名称はNFKC正規化して比較。"""
    name_col = next(c for c in codelist.columns if c.startswith("提出者名") and "英" not in c
                    and "ヨミ" not in c)
    norm = codelist[name_col].fillna("").map(lambda s: unicodedata.normalize("NFKC", s))
    kw = unicodedata.normalize("NFKC", keyword)
    cols = [c for c in codelist.columns
            if c in ("EDINETコード", "提出者種別", "上場区分", "連結の有無", "決算日",
                     name_col, "提出者業種", "証券コード")]
    return codelist.loc[norm.str.contains(kw, regex=False), cols]


# ---------------------------------------------------------------------------
# 書類一覧
# ---------------------------------------------------------------------------
def list_documents(d: date, use_cache: bool = True) -> pd.DataFrame:
    """指定日の提出書類一覧を返す。原JSONは data/raw/S5/lists/{YYYY}/{date}.json に保存し、
    取得済みの日付はファイルから読む（同じ日を何度もAPIに問い合わせない）。"""
    cache = RAW_DIR / SOURCE / "lists" / f"{d.year}" / f"{d.isoformat()}.json"
    if use_cache and cache.exists():
        payload = json.loads(cache.read_text(encoding="utf-8"))
    else:
        r = http_get(f"{BASE}/documents.json",
                     params={"date": d.isoformat(), "type": 2, "Subscription-Key": _key()},
                     min_interval=EDINET_INTERVAL_SEC)
        payload = r.json()
        status = str(payload.get("metadata", {}).get("status", payload.get("statusCode", "200")))
        if status != "200":
            msg = payload.get("metadata", {}).get("message") or payload.get("message")
            raise RuntimeError(f"EDINET list error {d}: status={status} {msg}")
        save_raw(r.content, SOURCE, f"lists/{d.year}", f"{d.isoformat()}.json", str(r.url),
                 note="書類一覧")
    return pd.DataFrame(payload.get("results", []))


def find_reports(edinet_codes: set[str], start: date, end: date,
                 doc_types: tuple[str, ...] = ("120", "130")) -> pd.DataFrame:
    """期間内の対象書類を集める（1日ずつ書類一覧APIを呼ぶ）。"""
    lo = earliest_available()
    if start < lo:
        logger.warning("開始日 %s は10年制約の範囲外のため %s に補正します", start, lo)
        start = lo
    end = min(end, date.today())
    hits, d = [], start
    n_days = (end - start).days + 1
    logger.info("EDINET 書類一覧: %s 〜 %s（%s 日分）", start, end, n_days)
    while d <= end:
        try:
            df = list_documents(d)
        except Exception as e:
            logger.error("書類一覧の取得失敗 %s: %s", d, e)
            df = pd.DataFrame()
        if not df.empty and "edinetCode" in df.columns:
            sel = df[df["edinetCode"].isin(edinet_codes)
                     & df["docTypeCode"].astype(str).isin(doc_types)
                     & (df["withdrawalStatus"].astype(str) == "0")]
            if not sel.empty:
                hits.append(sel.assign(list_date=d.isoformat()))
        d += timedelta(days=1)
    if not hits:
        return pd.DataFrame()
    out = pd.concat(hits, ignore_index=True)
    out["fiscal_year"] = out["periodEnd"].map(fiscal_year_of)
    out["doc_type_name"] = out["docTypeCode"].astype(str).map(DOC_TYPE_NAMES)
    return out


def find_reports_by_windows(edinet_codes: set[str], windows: list[dict],
                            year_from: int, year_to: int) -> pd.DataFrame:
    """提出時期のウィンドウ（例: 有報は 6/1〜7/15）だけを年ごとに走査する。

    windows の要素: {start: "06-01", end: "07-15", doc_types: ["120", "130"]}
    全日走査（10年×365日）を避けて API 呼び出し回数を抑える。
    """
    frames = []
    for y in range(year_from, year_to + 1):
        for w in windows:
            s = date.fromisoformat(f"{y}-{w['start']}")
            e = date.fromisoformat(f"{y}-{w['end']}")
            if e < earliest_available() or s > date.today():
                continue
            frames.append(find_reports(edinet_codes, s, e, tuple(str(t) for t in w["doc_types"])))
    frames = [f for f in frames if not f.empty]
    return pd.concat(frames, ignore_index=True).drop_duplicates("docID") if frames else pd.DataFrame()


# ---------------------------------------------------------------------------
# 書類取得
# ---------------------------------------------------------------------------
def download_document(doc_id: str, doc_type: int, fiscal_year: int | None = None,
                      edinet_code: str | None = None) -> SourceDocument | None:
    """書類を取得して保存する。type: 1=XBRL ZIP, 2=PDF, 5=CSV ZIP。

    保存先: data/raw/S5/docs/{fiscal_year}/{edinet_code}/{docID}_type{N}.{ext}
    既に保存済みならAPIを呼ばない。
    """
    ext = {1: "zip", 2: "pdf", 3: "zip", 4: "zip", 5: "zip"}.get(doc_type, "bin")
    subdir = f"docs/{fiscal_year or 'unknown'}/{edinet_code or 'unknown'}"
    fname = f"{doc_id}_type{doc_type}.{ext}"
    if (RAW_DIR / SOURCE / subdir / fname).exists():
        logger.info("取得済みのためスキップ: %s", fname)
        return None
    r = http_get(f"{BASE}/documents/{doc_id}",
                 params={"type": doc_type, "Subscription-Key": _key()},
                 min_interval=EDINET_INTERVAL_SEC, timeout=180.0)
    ctype = r.headers.get("Content-Type", "")
    if "json" in ctype.lower():
        try:
            msg = r.json()
        except ValueError:
            msg = r.text[:300]
        raise RuntimeError(f"EDINET document error {doc_id} type={doc_type}: {msg}")
    return save_raw(r.content, SOURCE, subdir, fname, str(r.url),
                    fiscal_year=fiscal_year, doc_id=doc_id,
                    note=f"{edinet_code} type={doc_type}")


def download_reports(reports: pd.DataFrame, prefer_csv: bool = True,
                     also_xbrl: bool = True, also_pdf: bool = False) -> list[SourceDocument]:
    """find_reports の結果をまとめて取得する。

    - csvFlag=1 なら type=5（CSV）を取得（XBRL から変換済みで扱いやすい）
    - also_xbrl=True なら type=1（XBRL ZIP）も保存（CSVがない書類・将来の再解析用）
    - also_pdf=True なら type=2（PDF）も保存（目視確認用）
    """
    docs = []
    for _, row in reports.iterrows():
        types = []
        if prefer_csv and str(row.get("csvFlag")) == "1":
            types.append(5)
        if also_xbrl and str(row.get("xbrlFlag")) == "1":
            types.append(1)
        if also_pdf and str(row.get("pdfFlag")) == "1":
            types.append(2)
        if not types:
            types = [1]
        for t in types:
            try:
                fy = row.get("fiscal_year")
                fy = int(fy) if pd.notna(fy) else None
                d = download_document(row["docID"], t, fy, row.get("edinetCode"))
                if d:
                    docs.append(d)
            except Exception as e:
                logger.error("書類取得失敗 %s type=%s: %s", row["docID"], t, e)
    return docs


def save_report_index(reports: pd.DataFrame) -> None:
    """取得対象書類の一覧を data/raw/S5/report_index.csv に追記保存する（再取得の手掛かり）。"""
    if reports.empty:
        return
    path = RAW_DIR / SOURCE / "report_index.csv"
    path.parent.mkdir(parents=True, exist_ok=True)
    cols = [c for c in ["docID", "edinetCode", "secCode", "filerName", "docTypeCode",
                        "doc_type_name", "periodStart", "periodEnd", "fiscal_year",
                        "submitDateTime", "xbrlFlag", "csvFlag", "pdfFlag", "list_date"]
            if c in reports.columns]
    new = reports[cols]
    if path.exists():
        old = pd.read_csv(path, dtype=str)
        new = pd.concat([old, new.astype(str)]).drop_duplicates("docID", keep="last")
    new.to_csv(path, index=False, encoding="utf-8-sig")
    logger.info("書類インデックス: %s 件 (%s)", len(new), path)
