"""
Japanese Banking Analytics データ取得パッケージ（notebooks/01_data/00_data_collect.ipynb から利用）

modules:
    common    : HTTP取得（間隔・リトライ）、原ファイル保存、台帳（source_document）
    zenginkyo : S1 全銀協 全国銀行財務諸表分析（単体BS・PL, P0）
    boj       : S2 日本銀行 時系列統計データ検索サイトAPI（P0）
    mof_jgb   : S3 財務省 国債金利情報（P1）
    estat     : S4 e-Stat API・内閣府統計（P1, ESTAT_APP_ID 必須）
    edinet    : S5 EDINET API v2（P1, EDINET_API_KEY 必須）
    ir_docs   : S6 各行IR資料・手入力シート（P0〜P2）
    fsa       : S7 金融庁資料（検証用, P1）
    policy    : 政策金利イベント（手動管理）
"""
# duckdb は pandas より先に読み込む（Windows で後から読むと duckdb.connect が落ちることがある。
# 詳細は bank_transform/__init__.py の注記）
import duckdb

from . import boj, common, edinet, estat, fsa, ir_docs, mof_jgb, policy, zenginkyo

__all__ = ["duckdb", "common", "zenginkyo", "boj", "mof_jgb", "estat", "edinet", "ir_docs", "fsa", "policy"]
