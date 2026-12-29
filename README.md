# Japanese Banking Analytics

国内銀行の収益性・健全性・効率性を **FY2015〜FY2025 の11年分の統一パネル** で比較し、金利上昇局面における資金利益（NII）の変化を銀行別に推計する Python ベースの分析プロジェクトです。

## 目的

1. **現状分析**：銀行別・業態別に ROE / ROA / NIM / OHR などを同一定義で比較する
2. **要因分析**：収益性の差を、事業構造（預貸率・有価証券比率・役務比率）、効率性、信用コスト、金利環境に分解する
3. **シナリオ分析**：政策金利・長期金利の変化に対する NII と有価証券評価損益の感応度を銀行別に推計する

## 分析対象

- **期間**：FY2015〜FY2025（2016年3月期〜2026年3月期）の本決算
- **分析単位**：銀行単体（L1）を基本とし、銀行連結（L2）と持株会社連結（L3）を補助的に使う
- **対象行（MVP：17行）**

| 比較グループ | 銀行 |
| --- | --- |
| G1 メガバンク | 三菱UFJ・三井住友・みずほ |
| G2 りそな | りそな・埼玉りそな |
| G3 地方銀行 | 横浜・千葉・福岡・静岡・群馬・八十二長野・京都 |
| G4 第二地銀 | 北洋・名古屋・東京スター |
| G5 その他・信託 | あおぞら・三井住友信託 |

対象行の定義は [configs/banks.yaml](configs/banks.yaml) で管理しています。合併行（八十二長野銀行など）は、旧行を合算したプロフォーマ系列も作成します。

## データソース

| ID | ソース | 主な取得内容 | 認証 |
| --- | --- | --- | --- |
| S1 | 全銀協「全国銀行財務諸表分析」 | 各行別 単体BS・PL（単体パネルの主ソース） | 不要 |
| S2 | 日本銀行 時系列統計データ検索サイト API | コールレート、預金金利、貸出約定平均金利 | 不要 |
| S3 | 財務省 国債金利情報 | 国債利回り（1〜40年） | 不要 |
| S4 | e-Stat API | CPI、失業率、人口などのマクロ・地域統計 | アプリケーションID |
| S5 | EDINET API v2 | 持株会社の有価証券報告書（XBRL・CSV） | APIキー |
| S6 | 各行IR資料 | 自己資本比率、不良債権など（手入力・半自動抽出） | 不要 |
| S7 | 金融庁資料 | 業態合計値（検証用） | 不要 |

取得方法と注意点の詳細は [docs/02_data_sources.md](docs/02_data_sources.md) にまとめています。

> 取得データはリポジトリに含めていません。下記の手順で各自取得してください。各データの利用にあたっては、それぞれの提供元の利用規約に従ってください。

## ディレクトリ構成

```
BankingAnalysis/
├── configs/                  # 設定ファイル
│   ├── .env.example          # APIキー等の雛形（.env にコピーして記入）
│   ├── banks.yaml            # 対象銀行マスタ
│   ├── ingest.yaml           # データ取得の実行設定
│   ├── metrics.yaml          # KPI定義
│   ├── *_series.yaml など     # 各ソースの取得対象定義
│   └── mapping/              # 科目マッピング（全銀協・EDINET）
├── data/                     # データ（manual_input 以外は Git 管理外）
│   ├── raw/                  # 取得した原データ（S1〜S7）
│   ├── staging/              # 整形済みテーブル（dim_* / fact_*）
│   ├── mart/                 # 分析用データセット
│   ├── manual_input/         # IR資料からの手入力値
│   └── warehouse.duckdb      # staging・mart・台帳を格納する DuckDB
├── docs/                     # 要件定義・データソース・分析手法・データ辞書
├── funcs/                    # 汎用関数（読込・前処理・特徴量・モデル・可視化）
├── notebooks/
│   ├── 01_data/              # データ取得・確認・加工
│   │   ├── bank_ingest/      # 取得モジュール（ソース別）
│   │   └── bank_transform/   # 加工モジュール（パネル・KPI・品質チェック）
│   ├── 11_eda/               # 探索的データ分析
│   ├── 21_hypothesis/        # 仮説検証
│   ├── 31_viz/               # 可視化
│   ├── 41_model/             # モデル構築
│   ├── 51_inference/         # 推論・評価
│   └── templates/            # ノートブックのテンプレート
├── processed_data/           # 前処理済みデータ（Git 管理外）
├── results/                  # 図表などの成果物（Git 管理外）
└── requirements.txt
```

## セットアップ

Python 3.12 で動作を確認しています。

```bash
git clone <このリポジトリのURL>
cd BankingAnalysis

python -m venv .venv
# Windows
.venv\Scripts\activate
# macOS / Linux
source .venv/bin/activate

pip install -r requirements.txt
```

### APIキーの設定

`configs/.env.example` を `configs/.env` にコピーし、値を記入します。`configs/.env` は Git 管理外です。

```bash
cp configs/.env.example configs/.env
```

| 変数 | 内容 |
| --- | --- |
| `EDINET_API_KEY` | EDINET API v2 の Subscription-Key（S5） |
| `ESTAT_APP_ID` | e-Stat API のアプリケーションID（S4） |
| `JBA_USER_AGENT` | HTTP リクエストの User-Agent（連絡先を記入） |
| `JBA_DATA_DIR` | データ保存先（空欄ならリポジトリ内の `data/`） |
| `JBA_MIN_INTERVAL_SEC` | 同一サイトへのリクエスト間隔（秒） |

## 実行手順

`notebooks/01_data/` のノートブックを順に実行します。

| 順番 | ノートブック | 内容 |
| --- | --- | --- |
| 1 | `00_data_collect.ipynb` | S1〜S7 と政策金利イベントを取得し、`data/raw/` に保存。取得記録は台帳 `source_document` に残す |
| 2 | `01_data_check.ipynb` | 台帳と実ファイルの突合、年度の網羅、恒等式などの受領確認 |
| 3 | `02_data_processing.ipynb` | マスタ・staging・mart を作成し、データ品質チェック（DQ01〜DQ15）を実行。結果を parquet と DuckDB に保存 |

その後、`11_eda/` 以降のノートブックで分析を行います。

## 主な出力（data/mart）

| ファイル | 内容 |
| --- | --- |
| `bank_financial_panel.parquet` | 銀行単体パネル（対象行 × FY2015〜2025） |
| `bank_kpi_wide.parquet` | KPI（横持ち） |
| `group_financial_panel.parquet` | 持株会社連結パネル（L3） |
| `group_kpi_wide.parquet` | FG/HD（L3）単位の KPI（グループ × 年度） |
| `rate_monthly.parquet` / `rate_fiscal_year.parquet` | 金利（月次・年度） |
| `analysis_bank_year.parquet` | 分析用データセット（銀行 × 年度） |
| `data_quality_log.parquet` | データ品質チェックの結果 |

各テーブルの定義は [docs/04_data_dictionary.md](docs/04_data_dictionary.md) を参照してください。

## ドキュメント

| ファイル | 内容 |
| --- | --- |
| [docs/01_requirements_final.md](docs/01_requirements_final.md) | 要件定義書 |
| [docs/02_data_sources.md](docs/02_data_sources.md) | データソースと取得方法 |
| [docs/03_analysis_methods.md](docs/03_analysis_methods.md) | 分析手法 |
| [docs/04_data_dictionary.md](docs/04_data_dictionary.md) | データ辞書 |

## 免責事項

本プロジェクトは公開情報に基づく分析であり、特定の銀行や金融商品への投資を勧めるものではありません。
