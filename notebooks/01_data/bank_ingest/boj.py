"""
S2 日本銀行 時系列統計データ検索サイトAPI の取得（P0）

    コードAPI    : https://www.stat-search.boj.or.jp/api/v1/getDataCode
    階層API      : https://www.stat-search.boj.or.jp/api/v1/getDataLayer
    メタデータAPI: https://www.stat-search.boj.or.jp/api/v1/getMetadata

仕様の要点（API利用マニュアルより）
    - 認証キー不要。高頻度アクセスは遮断される場合があるため間隔を長めにとる
    - code はカンマ区切り・同一頻度のみ・DB名を前置しない。1リクエスト250系列まで
    - 1リクエスト 60,000 データ点まで。超えると NEXTPOSITION が返る → startPosition に渡す
    - STATUS: 200=成功, 400=パラメータエラー, 500=想定外エラー, 503=DBアクセスエラー

注意: 応答JSONの入れ子のキー名はマニュアルでは図示のみ。初回の実レスポンスを確認し、
      差異は _records() / parse_series() の中だけで吸収する。
"""
from __future__ import annotations

import pandas as pd

from .common import http_get, logger, save_raw, today_str

SOURCE = "S2"
BASE = "https://www.stat-search.boj.or.jp/api/v1"
MAX_SERIES_PER_CALL = 250
BOJ_INTERVAL_SEC = 5.0   # 遮断を避けるため長めに空ける


class BojApiError(RuntimeError):
    pass


def _check(payload: dict) -> None:
    status = payload.get("STATUS", 200)
    try:
        status = int(status)
    except (TypeError, ValueError):
        status = 200
    if status != 200:
        raise BojApiError(f"{status} {payload.get('MESSAGEID')} {payload.get('MESSAGE')}")


def _records(payload: dict) -> list[dict]:
    """系列レコードのリストを取り出す（キー名の揺れをここで吸収）。"""
    for key in ("RESULTSET", "resultset", "DATA", "data"):
        v = payload.get(key)
        if isinstance(v, list):
            return v
        if isinstance(v, dict):
            for vv in v.values():
                if isinstance(vv, list):
                    return vv
    return []


# ---------------------------------------------------------------------------
# メタデータ（系列コードの選定用）
# ---------------------------------------------------------------------------
def get_metadata(db: str, lang: str = "jp") -> pd.DataFrame:
    """DB内の系列一覧（系列コード・名称・単位・頻度・期間）を取得し、原JSONも保存する。"""
    url = f"{BASE}/getMetadata"
    r = http_get(url, params={"db": db, "lang": lang, "format": "json"},
                 min_interval=BOJ_INTERVAL_SEC)
    payload = r.json()
    _check(payload)
    save_raw(r.content, SOURCE, f"metadata/{today_str()}", f"{db}_metadata_{lang}.json",
             str(r.url), note=f"BOJ metadata {db}")
    df = pd.DataFrame(_records(payload))
    if "SERIES_CODE" in df.columns:  # 見出し行（階層名のみの行）を除く
        df = df[df["SERIES_CODE"].astype(str).str.strip().ne("") & df["SERIES_CODE"].notna()]
    df.insert(0, "DB", db)
    return df.reset_index(drop=True)


def search_metadata(meta: pd.DataFrame, keyword: str,
                    name_col: str = "NAME_OF_TIME_SERIES_J") -> pd.DataFrame:
    """メタデータを系列名のキーワードで絞り込む（正規表現可）。"""
    col = name_col if name_col in meta.columns else next(
        (c for c in meta.columns if c.startswith("NAME_OF_TIME_SERIES")), None)
    if col is None:
        raise KeyError(f"系列名の列が見つかりません: {list(meta.columns)}")
    cols = [c for c in ["DB", "SERIES_CODE", col, "UNIT_J", "FREQUENCY",
                        "START_OF_THE_TIME_SERIES", "END_OF_THE_TIME_SERIES",
                        "LAST_UPDATE"] if c in meta.columns]
    return meta.loc[meta[col].astype(str).str.contains(keyword, na=False, regex=True), cols]


# ---------------------------------------------------------------------------
# データ取得
# ---------------------------------------------------------------------------
def get_data_code(db: str, codes: list[str], start: str | None = None,
                  end: str | None = None, lang: str = "jp",
                  tag: str | None = None) -> pd.DataFrame:
    """系列コードを指定して取得する。250系列ごとに分割し、NEXTPOSITION を辿る。

    原JSONは data/raw/S2/data/{取得日}/{db}/ に保存する。
    戻り値は縦持ち: series_code, name, unit, frequency, last_update, date, value
    """
    codes = [c.strip() for c in codes if str(c).strip()]
    if not codes:
        logger.warning("%s: 系列コードが空のためスキップ", db)
        return pd.DataFrame()
    frames = []
    subdir = f"data/{today_str()}/{db}"
    for i in range(0, len(codes), MAX_SERIES_PER_CALL):
        chunk = codes[i:i + MAX_SERIES_PER_CALL]
        position = None
        page = 1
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
            fname = f"{db}_{tag + '_' if tag else ''}chunk{i // MAX_SERIES_PER_CALL:03d}_p{page:03d}.json"
            save_raw(r.content, SOURCE, subdir, fname, str(r.url), note=f"BOJ {db} {len(chunk)} series")
            frames.append(parse_series(payload))
            position = payload.get("NEXTPOSITION")
            if not position:
                break
            page += 1
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


def parse_series(payload: dict) -> pd.DataFrame:
    """応答JSONから系列ごとの SURVEY_DATES / VALUES を縦持ちに展開する（確認用）。"""
    out = []
    for s in _records(payload):
        vals = s.get("VALUES", {}) or {}
        if isinstance(vals, dict):
            dates = vals.get("SURVEY_DATES", []) or []
            values = vals.get("VALUES", []) or []
        else:  # [{SURVEY_DATES:..., VALUES:...}, ...] 形式の場合
            dates = [v.get("SURVEY_DATES") for v in vals]
            values = [v.get("VALUES") for v in vals]
        if not isinstance(dates, list):
            dates, values = [dates], [values]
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


def fetch_from_config(cfg: dict, meta_cache: dict[str, pd.DataFrame] | None = None) -> pd.DataFrame:
    """configs/boj_series.yaml の定義どおりに取得する。

    cfg["series"] の各要素:
        db: DB名, frequency: daily/monthly/quarterly, codes: [..] または "all"
    codes: "all" の場合はメタデータの全系列を頻度ごとに分けて取得する（短観など巨大DBでは使わない）。
    """
    start_dates: dict = cfg.get("start_date", {})
    end_date = cfg.get("end_date")
    meta_cache = meta_cache if meta_cache is not None else {}
    frames = []
    for item in cfg.get("series", []):
        db = item["db"]
        freq = item.get("frequency", "monthly")
        start = str(item.get("start_date") or start_dates.get(freq) or "") or None
        codes = item.get("codes") or []
        if codes == "all":
            meta = meta_cache.get(db)
            if meta is None:
                meta = meta_cache[db] = get_metadata(db)
            if "FREQUENCY" in meta.columns:
                # 頻度ごとにリクエストを分ける（同一頻度のみ指定可のため）
                for fq, g in meta.groupby("FREQUENCY"):
                    logger.info("%s: 頻度 %s の %s 系列を取得", db, fq, len(g))
                    frames.append(get_data_code(db, g["SERIES_CODE"].tolist(), start, end_date,
                                                tag=str(fq)))
                continue
            codes = meta["SERIES_CODE"].tolist()
        frames.append(get_data_code(db, list(codes), start, end_date))
    frames = [f for f in frames if not f.empty]
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
