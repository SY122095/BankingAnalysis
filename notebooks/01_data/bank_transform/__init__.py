"""
Japanese Banking Analytics データ加工パッケージ（raw → staging → mart）

01_data_check.ipynb（受領データの確認）と 02_data_processing.ipynb（加工・分析用データ作成）から利用する。

modules:
    io_utils     : パス・出典ID（source_id）・保存（parquet / DuckDB）・DuckDB 照会
    s1_zenginkyo : S1 全銀協 各行別BS・PL、店舗数・役職員数、付属表（業態合計）の読込
    panel        : コード対応表の適用、導出項目、合併プロフォーマ、分析用パネル
    kpi          : KPI 計算（configs/metrics.yaml）、比較グループ中央値・外れ値フラグ
    master       : dim_bank・dim_group・dim_date
    market       : S2 日銀・S3 国債金利の読込、月次・年度集計
    macro        : S4 e-Stat の読込、年度集計、銀行×年度への付与
    edinet_xbrl  : S5 EDINET（type5 CSV）の読込、L3/L2 パネル
    external     : S6 IR手入力、S7 金融庁資料、政策金利イベント
    quality      : データ品質チェック（DQ01〜DQ15）
"""
# Windows では pandas（内部で pyarrow を読む）の後に duckdb を初めて import すると、
# parquet 書出し後の duckdb.connect でプロセスが落ちる（duckdb 1.3 / pandas 2.2 / pyarrow 16 で確認）。
# このため duckdb を最初に読み込む。ノートブックでも pandas より先に import すること。
import duckdb


from . import edinet_xbrl, external, io_utils, kpi, macro, market, master, panel, quality, s1_zenginkyo

__all__ = ["duckdb", "io_utils", "s1_zenginkyo", "panel", "kpi", "master", "market", "macro", "edinet_xbrl",
           "external", "quality"]
