"""
S4 e-Stat API（マクロ・地域統計）と内閣府統計ファイルの取得（P1）

【事前準備（必須）】e-Stat アプリケーションIDの取得
    1. https://www.e-stat.go.jp/ でユーザー登録（メールアドレス認証）
    2. ログイン → マイページ →「API機能（アプリケーションID発行）」
    3. 名称（任意）と URL（ローカル開発なら http://localhost/ ）を入力して発行
    4. 発行された ID を configs/.env の ESTAT_APP_ID に設定（Gitに含めない）

統計表IDは基準改定（CPI は 2026年8月公表分から 2025年基準）や表の組み替えで変わるため、
直書きせず configs/estat_tables.yaml で管理する。まず search_tables() で検索して ID を確定する。
"""
from __future__ import annotations

import os

import pandas as pd

from .common import (
    SourceDocument,
    collect_links,
    download,
    http_get,
    logger,
    save_raw,
    sha256_bytes,
    today_str,
)

SOURCE = "S4"
BASE = "https://api.e-stat.go.jp/rest/3.0/app/json"
ESTAT_INTERVAL_SEC = 2.0


def _app_id() -> str:
    app_id = (os.getenv("ESTAT_APP_ID") or "").strip()
    if not app_id:
        raise RuntimeError(
            "ESTAT_APP_ID が未設定です。configs/.env に e-Stat のアプリケーションIDを設定してください。"
        )
    return app_id


def _text(v):
    """e-Stat JSON の {'@code':..., '$': ...} 形式から文字列を取り出す。"""
    if isinstance(v, dict):
        return v.get("$") or v.get("@code")
    return v


# ---------------------------------------------------------------------------
# 統計表の検索（統計表IDの確定用）
# ---------------------------------------------------------------------------
def search_tables(search_word: str, stats_code: str | None = None,
                  limit: int = 100, save: bool = True) -> pd.DataFrame:
    """統計表を検索する。例: search_tables('生鮮食品を除く総合', '00200573')"""
    params = {"appId": _app_id(), "searchWord": search_word, "limit": limit}
    if stats_code:
        params["statsCode"] = stats_code
    r = http_get(f"{BASE}/getStatsList", params=params, min_interval=ESTAT_INTERVAL_SEC)
    payload = r.json()
    root = payload["GET_STATS_LIST"]
    if int(root["RESULT"]["STATUS"]) not in (0, 1, 2):
        raise RuntimeError(f"e-Stat getStatsList error: {root['RESULT'].get('ERROR_MSG')}")
    if save:
        save_raw(r.content, SOURCE, f"search/{today_str()}",
                 f"statslist_{stats_code or 'all'}_{sha256_bytes(search_word.encode())[:8]}.json",
                 str(r.url), note=f"getStatsList: {search_word}")
    tables = root.get("DATALIST_INF", {}).get("TABLE_INF", [])
    if isinstance(tables, dict):
        tables = [tables]
    return pd.DataFrame([{
        "statsDataId": t.get("@id"),
        "stat_name": _text(t.get("STAT_NAME")),
        "title": _text(t.get("TITLE")),
        "cycle": t.get("CYCLE"),
        "survey_date": t.get("SURVEY_DATE"),
        "open_date": t.get("OPEN_DATE"),
        "updated": t.get("UPDATED_DATE"),
    } for t in tables])


def get_meta_info(stats_data_id: str) -> dict[str, pd.DataFrame]:
    """統計表のメタ情報（分類コード一覧: cat01, area, time 等）を取得する。
    cdCat01 などの絞り込みコードを調べるのに使う。"""
    params = {"appId": _app_id(), "statsDataId": stats_data_id}
    r = http_get(f"{BASE}/getMetaInfo", params=params, min_interval=ESTAT_INTERVAL_SEC)
    payload = r.json()
    save_raw(r.content, SOURCE, f"meta/{today_str()}", f"{stats_data_id}_meta.json",
             str(r.url), note="getMetaInfo")
    objs = payload["GET_META_INFO"]["METADATA_INF"]["CLASS_INF"]["CLASS_OBJ"]
    if isinstance(objs, dict):
        objs = [objs]
    out = {}
    for o in objs:
        cls = o.get("CLASS", [])
        if isinstance(cls, dict):
            cls = [cls]
        out[o["@id"]] = pd.DataFrame(cls).rename(columns=lambda c: c.lstrip("@"))
    return out


# ---------------------------------------------------------------------------
# 統計データの取得
# ---------------------------------------------------------------------------
def get_stats_data(stats_data_id: str, tag: str | None = None, **filters) -> pd.DataFrame:
    """統計データを取得し、原JSONを保存して縦持ちで返す。NEXT_KEY を辿って全件取得する。

    filters 例: cdCat01='0161', cdArea='00000', cdTimeFrom='2015000101'
    """
    if not stats_data_id:
        raise ValueError("statsDataId が空です。configs/estat_tables.yaml を設定してください。")
    params = {"appId": _app_id(), "statsDataId": stats_data_id,
              "metaGetFlg": "Y", "cntGetFlg": "N", **{k: v for k, v in filters.items() if v}}
    rows, start, page = [], None, 1
    subdir = f"data/{today_str()}/{tag or stats_data_id}"
    while True:
        if start:
            params["startPosition"] = start
        r = http_get(f"{BASE}/getStatsData", params=params, min_interval=ESTAT_INTERVAL_SEC)
        payload = r.json()
        root = payload["GET_STATS_DATA"]
        status = int(root["RESULT"]["STATUS"])
        if status not in (0, 1, 2):   # 0=正常, 1=該当データなし, 2=一部正常
            raise RuntimeError(f"e-Stat error {stats_data_id}: {root['RESULT'].get('ERROR_MSG')}")
        save_raw(r.content, SOURCE, subdir, f"{stats_data_id}_p{page:03d}.json", str(r.url),
                 note=f"getStatsData {tag or ''}".strip())
        sd = root.get("STATISTICAL_DATA", {})
        values = sd.get("DATA_INF", {}).get("VALUE", [])
        if isinstance(values, dict):
            values = [values]
        rows.extend(values)
        start = sd.get("RESULT_INF", {}).get("NEXT_KEY")
        if not start:
            break
        page += 1
    df = pd.DataFrame(rows)
    if df.empty:
        logger.warning("%s: データ0件", stats_data_id)
        return df
    df = df.rename(columns=lambda c: "value" if c == "$" else c.lstrip("@"))
    return df


def fetch_from_config(cfg: dict) -> dict[str, pd.DataFrame]:
    """configs/estat_tables.yaml の tables を順に取得する。statsDataId が空の表はスキップ。"""
    out = {}
    for name, t in (cfg.get("tables") or {}).items():
        sid = (t or {}).get("statsDataId")
        if not sid:
            logger.warning("e-Stat %s: statsDataId 未設定のためスキップ", name)
            continue
        filters = {k: v for k, v in t.items()
                   if k not in ("statsDataId", "description", "search_word", "stats_code")}
        logger.info("e-Stat %s (%s) を取得", name, sid)
        out[name] = get_stats_data(sid, tag=name, **filters)
    return out


def estat_time_to_period(code: str) -> pd.Period:
    """e-Statの月次時間コード 'YYYY00MMMM'（例: 2026001010 = 2026年10月）を Period に変換。"""
    s = str(code)
    return pd.Period(year=int(s[:4]), month=int(s[-2:]), freq="M")


# ---------------------------------------------------------------------------
# 内閣府（国民経済計算・県民経済計算）: ページのリンクからファイルを取得
# ---------------------------------------------------------------------------
def fetch_cao_files(cfg: dict) -> list[SourceDocument]:
    """configs/estat_tables.yaml の cao_pages に従い、内閣府ページのファイルを取得する。

    改定前の値（vintage）も残すため、取得日ごとのサブディレクトリに保存する。
    """
    docs = []
    for name, p in (cfg.get("cao_pages") or {}).items():
        page_url = (p or {}).get("page_url")
        if not page_url:
            logger.warning("内閣府 %s: page_url 未設定のためスキップ", name)
            continue
        links = collect_links(page_url, exts=tuple(p.get("exts", [".csv", ".xlsx", ".xls"])),
                              href_pattern=p.get("href_pattern"))
        logger.info("内閣府 %s: %s ファイル", name, len(links))
        for _, row in links.iterrows():
            docs.append(download(row["url"], SOURCE, f"cao/{name}/{today_str()}",
                                 skip_if_fetched=False, note=row["text"]))
    return docs
