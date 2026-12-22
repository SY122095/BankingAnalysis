"""
加工処理の共通部分（パス・出典ID・保存）

データ層（要件定義書 6.1）
    raw     : data/raw/          取得した原ファイル（00_data_collect で保存。ここでは読むだけ）
    staging : data/staging/      縦持ちに正規化した値（全件再生成）
    mart    : data/mart/         分析用パネル・KPI（全件再生成）
    DuckDB  : data/warehouse.duckdb  staging・mart・管理テーブルを同じ名前で登録
"""
from __future__ import annotations

import re
from pathlib import Path

import pandas as pd

from bank_ingest.common import (
    CONFIG_DIR,
    DATA_DIR,
    LEDGER,
    RAW_DIR,
    WAREHOUSE,
    ledger_df,
    load_config,
    logger,
)

STAGING_DIR = DATA_DIR / "staging"
MART_DIR = DATA_DIR / "mart"
MAPPING_DIR = CONFIG_DIR / "mapping"
MANUAL_DIR = DATA_DIR / "manual_input"

__all__ = [
    "CONFIG_DIR", "DATA_DIR", "LEDGER", "RAW_DIR", "WAREHOUSE", "ledger_df", "load_config", "logger",
    "STAGING_DIR", "MART_DIR", "MAPPING_DIR", "MANUAL_DIR", "FY_FROM", "FY_BASE", "FY_TO",
    "source_id_of", "reset_source_cache", "latest_dated_dir", "normalize_object_columns", "save_table", "load_table",
    "write_duckdb", "query_duckdb",
    "fy_end_date", "fiscal_year_of_date",
]

FY_FROM = 2015          # 本分析の初年度
FY_BASE = 2014          # 平均残高の期首用
FY_TO = 2025


# ---------------------------------------------------------------------------
# 出典ID（source_document.source_id）
# ---------------------------------------------------------------------------
_SOURCE_MAP: dict[str, str] | None = None


def source_id_of(path: str | Path) -> str | None:
    """原ファイルのパスから台帳の source_id を返す。

    ZIP を展開したファイル（xxx_extracted/ 配下）は元の ZIP の source_id を返す。
    """
    global _SOURCE_MAP
    if _SOURCE_MAP is None:
        led = ledger_df()
        _SOURCE_MAP = dict(zip(led["file_path"], led["source_id"])) if not led.empty else {}
    p = Path(path)
    try:
        rel = p.resolve().relative_to(DATA_DIR.resolve()).as_posix()
    except ValueError:
        return None
    if rel in _SOURCE_MAP:
        return _SOURCE_MAP[rel]
    m = re.match(r"(.+)/([^/]+)_extracted/.+$", rel)
    if m:
        return _SOURCE_MAP.get(f"{m.group(1)}/{m.group(2)}.zip")
    return None


def reset_source_cache() -> None:
    global _SOURCE_MAP
    _SOURCE_MAP = None


def latest_dated_dir(base: Path, must_contain: str | None = None) -> Path | None:
    """base 直下の YYYYMMDD 形式のフォルダのうち最新のものを返す。"""
    if not base.exists():
        return None
    dirs = sorted(d for d in base.iterdir() if d.is_dir() and re.fullmatch(r"\d{8}", d.name))
    if must_contain:
        dirs = [d for d in dirs if (d / must_contain).exists()]
    return dirs[-1] if dirs else None


# ---------------------------------------------------------------------------
# 保存
# ---------------------------------------------------------------------------
def normalize_object_columns(df: pd.DataFrame) -> pd.DataFrame:
    """object 列で型が混在するもの（数値と文字列、None と NaN など）を文字列にそろえたコピーを返す。

    parquet 化や DuckDB 取込で型推定に失敗しないようにするため。リスト列はそのまま残す。
    """
    out = df.copy()
    for c in out.columns:
        if out[c].dtype == object:
            non_null = out[c].dropna()
            if non_null.map(lambda v: isinstance(v, (list, tuple))).any():
                continue
            if len(non_null) and non_null.map(type).nunique() > 1:
                out[c] = out[c].map(lambda v: None if pd.isna(v) else str(v))
            elif out[c].isna().any():
                out[c] = out[c].where(out[c].notna(), None)
    return out


def save_table(df: pd.DataFrame, layer: str, name: str) -> Path:
    """data/{staging|mart}/{name}.parquet に保存する（全件上書き）。"""
    base = {"staging": STAGING_DIR, "mart": MART_DIR}[layer]
    base.mkdir(parents=True, exist_ok=True)
    path = base / f"{name}.parquet"
    out = normalize_object_columns(df)
    out.to_parquet(path, index=False)
    logger.info("保存 %s/%s.parquet (%s rows)", layer, name, f"{len(out):,}")
    return path


def load_table(layer: str, name: str) -> pd.DataFrame:
    base = {"staging": STAGING_DIR, "mart": MART_DIR}[layer]
    return pd.read_parquet(base / f"{name}.parquet")


_DUCKDB_LOADER = r"""
import sys, json
import duckdb                      # 最初に読み込む（pyarrow より先）
db_path, manifest = sys.argv[1], sys.argv[2]
tables = json.load(open(manifest, encoding="utf-8"))
with duckdb.connect(db_path) as con:
    for name, path in tables.items():
        p = path.replace("'", "''")
        con.execute(f'CREATE OR REPLACE TABLE "{name}" AS SELECT * FROM read_parquet(\'{p}\')')
        n = con.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0]
        print(f"{name}\t{n}")
"""


def write_duckdb(tables: dict[str, pd.DataFrame], db_path: Path = WAREHOUSE) -> None:
    """DataFrame を DuckDB にテーブルとして登録する（同名テーブルは作り直す）。

    表をいったん一時 parquet に書き、別プロセスの Python で DuckDB に取り込む。
    Windows では pandas（pyarrow）を先に読み込んだプロセスで duckdb.connect が落ちることがあるため
    （duckdb 1.3 / pyarrow 16 で確認）、読込順に依存しないようにプロセスを分けている。
    """
    import json
    import subprocess
    import sys
    import tempfile

    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="jba_duckdb_") as tmp:
        manifest = {}
        for name, df in tables.items():
            p = Path(tmp) / f"{name}.parquet"
            normalize_object_columns(df).to_parquet(p, index=False)
            manifest[name] = p.as_posix()
        mpath = Path(tmp) / "manifest.json"
        mpath.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
        res = subprocess.run([sys.executable, "-c", _DUCKDB_LOADER, str(db_path), str(mpath)],
                             capture_output=True, text=True, encoding="utf-8")
    if res.returncode != 0:
        raise RuntimeError(f"DuckDB への書き込みに失敗しました（code={res.returncode}）\n{res.stderr[-2000:]}")
    for line in res.stdout.splitlines():
        name, n = line.split("\t")
        logger.info("DuckDB %s: %s rows", name, f"{int(n):,}")


_DUCKDB_QUERY = r"""
import sys
import duckdb                      # 最初に読み込む（pyarrow より先）
db_path, sql, out = sys.argv[1], sys.argv[2], sys.argv[3]
with duckdb.connect(db_path, read_only=True) as con:
    con.execute(f"COPY ({sql}) TO '{out}' (FORMAT PARQUET)")
"""


def query_duckdb(sql: str, db_path: Path = WAREHOUSE) -> pd.DataFrame:
    """DuckDB に読み取り専用で SQL を投げ、結果を DataFrame で返す（write_duckdb と同じ理由で別プロセス）。"""
    import subprocess
    import sys
    import tempfile

    with tempfile.TemporaryDirectory(prefix="jba_duckdb_") as tmp:
        out = (Path(tmp) / "result.parquet").as_posix()
        res = subprocess.run([sys.executable, "-c", _DUCKDB_QUERY, str(db_path), sql, out],
                             capture_output=True, text=True, encoding="utf-8")
        if res.returncode != 0:
            raise RuntimeError(f"DuckDB の照会に失敗しました（code={res.returncode}）\n{res.stderr[-2000:]}")
        return pd.read_parquet(out)


def fy_end_date(fiscal_year: int) -> pd.Timestamp:
    """年度末日（FY2025 -> 2026-03-31）。"""
    return pd.Timestamp(fiscal_year + 1, 3, 31)


def fiscal_year_of_date(d) -> int:
    """日付から年度（4月始まり）を返す。"""
    d = pd.Timestamp(d)
    return d.year - 1 if d.month <= 3 else d.year
