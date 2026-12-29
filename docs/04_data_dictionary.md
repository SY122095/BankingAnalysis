# mart データ定義書（data/mart/*.parquet）

## 共通ルール

| 項目 | 内容 |
|------|------|
| 金額 | 百万円 |
| 比率 | 小数（0.05 ＝ 5%） |
| 金利 | %（年率）。`policy_rate_daily.target_rate` のみ小数 |
| 年度 | `fiscal_year` は4月始まり（FY2025 ＝ 2025年4月〜2026年3月） |
| 符号 | 費用はプラス表示。損益はマイナスが損失。`credit_cost` はプラスが費用 |
| 欠損 | 補完していない |
| `avg(X)` | 期首（前年度末）と期末の平均 ＝ (X(t-1) + X(t)) / 2 |

## ファイル一覧

| ファイル | 区分 | 内容 | 1行の単位 |
|----------|------|------|-----------|
| `analysis_bank_year` | 分析用データセット | 分析の基本入力。財務項目・KPI・金利を1表にまとめたもの | 銀行 × 年度（FY2015〜2025） |
| `bank_financial_panel` | 銀行財務（単体） | 全銀協の各行別表から作った単体の財務項目（全項目・全系列） | 銀行 × 系列 × 年度 |
| `bank_financial_panel_consolidated` | 銀行財務（連結） | 全銀協の連結表から作った財務項目 | 銀行 × 系列 × 年度 |
| `bank_financial_panel_all` | 銀行財務（全銀行・単体） | 分析対象外も含む全銀協掲載の全銀行 | 金融機関コード × 年度 |
| `bank_kpi_wide` | KPI | 分析用系列の KPI | 銀行 × 年度 |
| `group_kpi_wide` | KPI（グループ連結） | FG/HD・単独上場行の連結財務諸表（有報）から計算した KPI と計算に使った項目 | グループ × 年度（FY2015〜2025） |
| `group_financial_panel` | グループ財務（有報） | FG/HD・単独上場行の有価証券報告書の連結値 | グループ × 年度 |
| `bank_consolidated_edinet` | グループ財務（有報） | HD傘下の銀行の有価証券報告書の値（補足） | 銀行 × 年度 |
| `rate_monthly` | 金利 | 日銀・国債金利の月次 | 系列 × 月 |
| `rate_fiscal_year` | 金利 | 日銀・国債金利の年度集計 | 系列 × 年度 |
| `policy_rate_daily` | 金利 | 政策金利（誘導目標）の日次 | 日 |
| `data_quality_log` | 品質管理 | データ品質チェックの結果 | チェック結果1件 |
| `pipeline_run` | 品質管理 | 加工処理の実行履歴 | 実行1回 |

---

## 1. analysis_bank_year（分析用データセット）

分析に使う系列だけを残した銀行 × 年度の表。合併した八十二長野銀行は、合併前の年度を旧八十二＋旧長野の合算（プロフォーマ）で持つ。
キー：`bank_id` × `fiscal_year`

| 列名 | 和名 | 概要 | 算出式・出典 |
|------|------|------|--------------|
| `bank_id` | 銀行ID | 銀行の識別子（例 MUFG_BK） | — |
| `fiscal_year` | 年度 | 4月始まりの年度 | — |
| `fi_code` | 金融機関コード | 全銀協の4桁コード。合算年度は `0143+0533` | — |
| `bank_name_master` | 銀行名 | 現在の正式名称 | — |
| `peer_group` | 比較グループ | G1 メガバンク／G2 りそな／G3 地方銀行／G4 第二地銀／G5 その他・信託 | — |
| `bank_type_jba` | 業態（全銀協） | 都市銀行／地方銀行／第二地銀協地銀／信託銀行／その他 | — |
| `jba_group` | 全銀協の掲載区分 | 全銀協の表で載っているシート（都市銀行／地方銀行／第二地銀協地銀／信託・その他） | — |
| `series_type` | 系列種別 | `actual` 実績／`proforma` 合併前を合算した系列 | — |
| `is_proforma` | プロフォーマか | プロフォーマ系列なら True | — |
| `proforma_partial` | 合併年度の部分合算 | 合併年度で旧行の損益が一部の期間しか入っていない（八十二長野 FY2025） | — |
| `merger_year` | 合併年度 | 合併した年度なら True | — |
| `total_assets` | 総資産 | 期末の資産合計（百万円） | 全銀協 D990 |
| `deposits` | 預金 | 期末残高（百万円） | 全銀協 A015 |
| `deposits_total` | 預金＋譲渡性預金 | 百万円 | `deposits + ncd` |
| `loans` | 貸出金 | 期末残高（百万円） | 全銀協 D395 |
| `securities` | 有価証券 | 期末残高（百万円） | 全銀協 D275 |
| `yen_bonds` | 円債 | 国内債券の合計（百万円） | `国債 + 地方債 + 短期社債 + 社債` |
| `jgb` | 国債 | 百万円 | 全銀協 D290 |
| `stocks` | 株式 | 百万円 | 全銀協 D350 |
| `securities_other` | その他の証券 | 外国証券・投資信託など（百万円） | `securities − yen_bonds − stocks` |
| `cash_due` | 現金預け金 | 現金と日銀・他行への預け金（百万円） | 全銀協 D005 |
| `net_assets` | 純資産 | 百万円 | 全銀協 B950 |
| `shareholders_equity` | 株主資本 | 資本金・剰余金などの合計（百万円） | 全銀協 B650 |
| `unrealized_gain_afs` | その他有価証券評価差額 | 保有有価証券の含み損益（税効果前、百万円） | 全銀協 H500 |
| `interest_income` | 資金運用収益 | 貸出金利息・有価証券利息配当金など（百万円） | 全銀協 E020 |
| `interest_expense` | 資金調達費用 | 預金利息など（百万円） | 全銀協 E350 |
| `nii` | 資金利益 | 利ざやで得た利益（百万円）。金銭の信託運用見合費用は未控除 | `interest_income − interest_expense` |
| `fee_income_net` | 役務取引等利益 | 手数料の純収益（百万円） | `役務取引等収益 − 役務取引等費用` |
| `trust_fees` | 信託報酬 | 百万円 | 全銀協 E330 |
| `bond_gains` | 国債等債券損益 | 債券の売却・償還・償却の損益（百万円） | `売却益 + 償還益 − 売却損 − 償還損 − 償却` |
| `gross_op_profit` | 業務粗利益 | 本業の粗利（百万円） | `nii + trust_fees + fee_income_net + 特定取引利益 + その他業務利益` |
| `expenses` | 経費 | 人件費・物件費・税金（臨時処理分を除く、百万円） | `gross_op_profit − real_op_profit` |
| `op_profit` | 業務純益 | 百万円 | 全銀協 K400 |
| `real_op_profit` | 実質業務純益 | 一般貸倒引当金繰入前の業務純益（百万円） | `op_profit + 一般貸倒引当金繰入額（推計）` |
| `core_op_profit` | コア業務純益 | 債券損益を除いた本業の利益（百万円） | `real_op_profit − bond_gains` |
| `core_op_profit_ex_it` | コア業務純益（除く投資信託解約損益） | 百万円。全銀協に無く、IR の手入力値のみ（現在は全て欠損） | IR 手入力 |
| `ordinary_profit` | 経常利益 | 百万円 | 全銀協 E800 |
| `net_income` | 当期純利益 | 百万円 | 全銀協 F850 |
| `credit_cost` | 与信関係費用 | 貸倒れに備えた費用（百万円）。プラスが費用 | IR 値があればその値、無ければ `貸倒引当金繰入額 − 戻入益 + 貸出金償却 − 償却債権取立益` |
| `credit_cost_source` | 与信関係費用の出典 | `S1近似`（全銀協からの近似）／`S6`（IR） | — |
| `npl_ratio` | 不良債権比率 | 小数 | `(破産更生等 + 危険 + 要管理) ÷ (同 + 正常債権)` |
| `capital_ratio` | 自己資本比率 | 規制上の比率（小数）。現在は地域銀行の FY2025 のみ | IR 手入力 ＞ 金融庁一覧 |
| `capital_ratio_source` | 自己資本比率の出典 | `S7`（金融庁）／`S6`（IR） | — |
| `branches` | 店舗数 | 国内の本支店＋出張所（店） | 全銀協 店舗数・役職員数一覧 |
| `employees` | 人員 | 職員数（役員を含まない、人） | 全銀協 店舗数・役職員数一覧 |
| `roe` | ROE | 小数 | `net_income / avg(net_assets)` |
| `roe_shareholders` | ROE（株主資本ベース） | 小数 | `net_income / avg(shareholders_equity)` |
| `roa` | ROA | 小数 | `net_income / avg(total_assets)` |
| `nim_proxy` | NIM（簡易） | 運用資産に対する資金利益（小数） | `nii / avg(loans + securities + cash_due)` |
| `core_roa` | コア業務純益率 | 小数。`core_op_profit_ex_it` が無い年はコア業務純益で代替 | `core_op_profit_ex_it / avg(total_assets)` |
| `ohr` | OHR | 経費率（小数）。低いほど効率的 | `expenses / gross_op_profit` |
| `core_ohr` | コアOHR | 債券損益を除いた OHR（小数） | `expenses / (gross_op_profit − bond_gains)` |
| `gp_per_employee` | 従業員当たり業務粗利益 | 百万円/人 | `gross_op_profit / avg(employees)` |
| `fee_ratio` | 役務利益比率 | 業務粗利益に占める手数料の割合（小数） | `(fee_income_net + trust_fees) / gross_op_profit` |
| `ldr` | 預貸率 | 小数 | `loans / (deposits + 譲渡性預金)` |
| `sec_ratio` | 有価証券比率 | 小数 | `securities / total_assets` |
| `cash_ratio` | 現金預け金比率 | 小数 | `cash_due / total_assets` |
| `deposit_growth` | 預金成長率 | 前年比（小数） | `deposits(t) / deposits(t-1) − 1` |
| `loan_growth` | 貸出金成長率 | 前年比（小数） | `loans(t) / loans(t-1) − 1` |
| `credit_cost_ratio` | 与信費用率 | 小数。マイナスは戻入超過 | `credit_cost / avg(loans)` |
| `log_assets` | 規模 | 総資産の自然対数 | `ln(total_assets)` |
| `kpi_fallback` | KPI 代替フラグ | いずれかの KPI で代替値を使った年度なら True | — |
| `call_rate_avg` | コールレート（年度平均） | 無担保コール O/N 物（%） | 日銀 STRDCLUCON の年度平均 |
| `call_rate_end` | コールレート（年度末） | % | 同 3月の月末値 |
| `jgb_2y_avg` | 国債2年金利（年度平均） | % | 財務省 国債金利 |
| `jgb_10y_avg` | 国債10年金利（年度平均） | % | 財務省 国債金利 |
| `jgb_10y_end` | 国債10年金利（年度末） | % | 同 3月の月末値 |
| `jgb_10y_2y_avg` | 長短金利差（年度平均） | 10年 − 2年（%） | `JGB10Y − JGB2Y` の年度平均 |
| `loan_rate_new_domestic_avg` | 貸出約定平均金利・新規（年度平均） | 国内銀行の新規貸出の平均金利（%） | 日銀 DLLR2CIDBNL1 |
| `policy_rate_avg` | 政策金利（年度平均） | 日銀の誘導目標（%）。2024年3月以降のみ | `policy_rate_daily` の年度平均 × 100 |
| `policy_rate_end` | 政策金利（年度末） | % | 同 年度最終日 × 100 |
| `loan_rate_series` | 貸出金利の系列コード | 業態に対応する日銀の系列 | 都市銀行 DLLI2CI@01／地方銀行 @02／第二地銀 @03／その他 DLLR2CIDBST1 |
| `loan_rate_stock_avg` | 貸出約定平均金利・ストック（年度平均） | 業態別の貸出残高の平均金利（%） | `loan_rate_series` の年度平均 |

---

## 2. bank_financial_panel（銀行財務・単体）

対象17行と合併前の旧行（八十二・長野）の単体の財務項目。実績系列とプロフォーマ系列の両方を持つ。FY2014〜2025。
キー：`bank_id` × `series_type` × `fiscal_year`。分析には `use_for_analysis = True` の行を使う。
1章（analysis_bank_year）と同じ名前の列は同じ意味。それ以外の列は次のとおり。

| 列名 | 和名 | 概要 | 算出式・出典 |
|------|------|------|--------------|
| `scope` | 単体/連結 | `NC`（単体） | — |
| `use_for_analysis` | 分析用系列 | True の行を使えば銀行 × 年度が1行になる | — |
| `is_base_year` | 基準年度 | FY2014（平均残高の期首用）なら True | — |
| `is_target` | 分析対象行 | 対象17行なら True | — |
| `is_predecessor` | 旧行 | 合併で消滅した行なら True | — |
| `bank_name` | 銀行名（原表記） | その年度の全銀協の表の名称 | — |
| `bank_type_fsa` | 業態（金融庁） | 主要行等／地域銀行 | — |
| `prefecture` | 本店所在地 | 都道府県 | — |
| `period_type` | 決算区分 | `FY`（本決算） | — |
| `unit` | 単位 | 百万円 | — |
| `n_components` | 合算行数 | プロフォーマで合算した旧行の数 | — |
| `source_id` / `source_id_shihon` | 出典ID | 原ファイルの ID（財務表 / 店舗・人員表） | — |
| `cash` | 現金 | 百万円 | 全銀協 D020 |
| `due_from_banks` | 預け金 | 日銀当座預金を含む（百万円） | 全銀協 D035 |
| `call_loans` | コールローン | 百万円 | 全銀協 D050 |
| `monetary_trust` | 金銭の信託 | 百万円 | 全銀協 D260 |
| `local_gov_bonds` | 地方債 | 百万円 | 全銀協 D305 |
| `short_term_corp_bonds` | 短期社債 | 百万円 | 全銀協 D320 |
| `corporate_bonds` | 社債（保有） | 百万円 | 全銀協 D335 |
| `loan_loss_reserve` | 貸倒引当金 | 資産の控除項目（マイナス表示、百万円） | 全銀協 D965 |
| `ncd` | 譲渡性預金 | 百万円 | 全銀協 A135 |
| `call_money` | コールマネー | 百万円 | 全銀協 A165 |
| `borrowed_money` | 借用金 | 百万円 | 全銀協 A345 |
| `bonds_payable` | 社債（発行） | 百万円 | 全銀協 A480 |
| `total_liabilities` | 負債合計 | 百万円 | 全銀協 A980 |
| `valuation_diff_afs` | その他有価証券評価差額金 | 純資産の部の値（税効果後、百万円） | 全銀協 B700 |
| `total_liab_net_assets` | 負債及び純資産合計 | 百万円 | 全銀協 C500 |
| `ordinary_income` | 経常収益 | 百万円 | 全銀協 E010 |
| `loan_interest` | 貸出金利息 | 百万円 | 全銀協 E030 |
| `securities_interest_div` | 有価証券利息配当金 | 百万円 | 全銀協 E040 |
| `due_from_interest` | 預け金利息 | 百万円 | 全銀協 E090 |
| `fee_income` | 役務取引等収益 | 手数料収入（百万円） | 全銀協 E120 |
| `fee_expense` | 役務取引等費用 | 支払手数料（百万円） | 全銀協 E500 |
| `trading_income` | 特定取引収益 | 百万円 | 全銀協 E150 |
| `trading_expense` | 特定取引費用 | 百万円 | 全銀協 E530 |
| `trading_income_net` | 特定取引利益 | 百万円 | `trading_income − trading_expense` |
| `other_op_income` | その他業務収益 | 百万円 | 全銀協 E200 |
| `other_op_expense` | その他業務費用 | 百万円 | 全銀協 E580 |
| `other_op_income_net` | その他業務利益 | 百万円 | `other_op_income − other_op_expense` |
| `bond_sale_gains` | 国債等債券売却益 | 百万円 | 全銀協 E230 |
| `bond_redemption_gains` | 国債等債券償還益 | 百万円 | 全銀協 E240 |
| `bond_sale_losses` | 国債等債券売却損 | 百万円 | 全銀協 E610 |
| `bond_redemption_losses` | 国債等債券償還損 | 百万円 | 全銀協 E620 |
| `bond_writeoffs` | 国債等債券償却 | 百万円 | 全銀協 E630 |
| `other_ordinary_income` | その他経常収益 | 百万円 | 全銀協 E270 |
| `reversal_loan_loss_reserve` | 貸倒引当金戻入益 | 百万円 | 全銀協 E280 |
| `recoveries_written_off` | 償却債権取立益 | 百万円 | 全銀協 E290 |
| `stock_sale_gains` | 株式等売却益 | 百万円 | 全銀協 E300 |
| `ordinary_expenses` | 経常費用 | 百万円 | 全銀協 E340 |
| `deposit_interest` | 預金利息 | 百万円 | 全銀協 E360 |
| `ncd_interest` | 譲渡性預金利息 | 百万円 | 全銀協 E370 |
| `operating_expenses_pl` | 営業経費（損益計算書） | 百万円。分析用の経費は `expenses` を使う | 全銀協 E680 |
| `other_ordinary_expenses` | その他経常費用 | 百万円 | 全銀協 E720 |
| `loan_loss_provision` | 貸倒引当金繰入額 | 百万円。取崩し超過の年は 0 | 全銀協 E730 |
| `loan_writeoffs` | 貸出金償却 | 百万円 | 全銀協 E740 |
| `stock_sale_losses` | 株式等売却損 | 百万円 | 全銀協 E750 |
| `stock_writeoffs` | 株式等償却 | 百万円 | 全銀協 E760 |
| `extraordinary_income` | 特別利益 | 百万円 | 全銀協 F050 |
| `extraordinary_losses` | 特別損失 | 百万円 | 全銀協 F250 |
| `pretax_income` | 税引前当期純利益 | 百万円 | 全銀協 F450 |
| `income_taxes_total` | 法人税等合計 | 百万円 | 全銀協 F700 |
| `net_income_total` | 当期純利益（非支配株主分を含む） | 連結のみ（単体では欠損） | 全銀協 f790 |
| `non_controlling_interests` | 非支配株主持分 | 連結のみ（単体では欠損） | 全銀協 b910 |
| `specific_provision_net` | 個別貸倒引当金純繰入額 | 百万円。マイナスは取崩し超過 | 全銀協 K800 |
| `dividends_paid` | 剰余金の配当 | 百万円（マイナス表示） | 全銀協 L300 |
| `general_reserve_balance` | 一般貸倒引当金残高 | 百万円 | 全銀協 G300 |
| `specific_reserve_balance` | 個別貸倒引当金残高 | 百万円 | 全銀協 G600 |
| `general_reserve_change` | 一般貸倒引当金残高の前年差 | 百万円 | `G300(t) − G300(t-1)` |
| `general_provision` | 一般貸倒引当金繰入額（推計） | 業務純益で差し引かれている額の推計（百万円） | 繰入額≦0 なら 0／都銀・信託は `general_reserve_change`／その他は `loan_loss_provision − specific_provision_net` |
| `general_provision_method` | 推計方法 | `取崩し(0)`／`残高前年差`／`繰入額−個別純繰入` | — |
| `credit_cost_s1` | 与信関係費用（全銀協からの近似） | 百万円 | `loan_loss_provision − reversal_loan_loss_reserve + loan_writeoffs − recoveries_written_off` |
| `npl_bankrupt` | 破産更生債権等 | 金融再生法開示債権（百万円） | 全銀協 J200 |
| `npl_doubtful` | 危険債権 | 百万円 | 全銀協 J400 |
| `npl_substandard` | 要管理債権 | 百万円 | 全銀協 J600 |
| `normal_claims` | 正常債権 | 百万円 | 全銀協 J800 |
| `npl_claims` | 不良債権合計 | 百万円 | `npl_bankrupt + npl_doubtful + npl_substandard` |
| `capital_ratio_basis` | 自己資本比率の基準 | 国内基準／国際統一基準 | — |
| `core_op_profit_ex_it_source` | コア業務純益（除く投信）の出典 | IR 値の確認状態 | — |
| `branches_total` | 店舗数（合計） | 国内・海外の合計（店） | 全銀協 店舗数一覧 |
| `branches_domestic_main` | 国内本支店数 | 店 | 同上 |
| `branches_domestic_sub` | 国内出張所数 | 店 | 同上 |
| `branches_overseas_main` | 海外支店数 | 店 | 同上 |
| `branches_overseas_sub` | 海外出張所数 | 店 | 同上 |
| `bank_agents` | 銀行代理業者数 | 先 | 同上 |
| `capital_stock` | 資本金 | 百万円 | 同上 |
| `officers` | 役員数 | 人 | 同上 |
| `staff` | 職員数 | 人（`employees` と同じ値） | 同上 |

---

## 3. bank_financial_panel_consolidated（銀行財務・連結）

列は 2章（bank_financial_panel）と同じ。`scope = 'C'`（連結）。
全銀協の連結表に載っている項目（総資産・預金・貸出金・有価証券・純資産・経常収益・資金利益・業務粗利益・経常利益・当期純利益など）だけ値があり、それ以外は欠損。

| 列名 | 和名 | 連結での意味 | 出典 |
|------|------|--------------|------|
| `net_income` | 親会社株主に帰属する当期純利益 | 単体の当期純利益と定義が違う | 全銀協 f940 |
| `net_income_total` | 当期純利益（非支配株主分を含む） | — | 全銀協 f790 |
| `non_controlling_interests` | 非支配株主持分 | — | 全銀協 b910 |
| `general_provision` | — | 連結では意味を持たない（使わない） | — |

---

## 4. bank_financial_panel_all（全銀行・単体）

全銀協に載っている全銀行（約110行）の単体の値。分析対象外の銀行も含む。業態内の分布を見るときに使う。
キー：`fi_code` × `fiscal_year`。銀行IDや系列の列は無い。
列は 2章の財務項目・店舗人員・導出項目と同じ（`capital_ratio` など外部値の列は無い）。

---

## 5. bank_kpi_wide（KPI）

分析用系列・単体の KPI。キー：`bank_id` × `series_type` × `fiscal_year`。
KPI の列（`roe`〜`log_assets`）は 1章と同じ。それ以外は次のとおり。

| 列名 | 和名 | 概要 | 算出式・出典 |
|------|------|------|--------------|
| `bank_id` / `series_type` / `fiscal_year` | — | 1章と同じ | — |
| `scope` | 単体/連結 | `NC` | — |
| `npl_ratio` | 不良債権比率 | 1章と同じ | — |
| `capital_ratio` | 自己資本比率 | 1章と同じ | — |

---

## 6. group_financial_panel（グループ財務・有報）

FG/HD（例 三菱UFJフィナンシャル・グループ）と単独上場行の、有価証券報告書の連結値。キー：`group_id` × `fiscal_year`。

| 列名 | 和名 | 概要 | 算出式・出典 |
|------|------|------|--------------|
| `layer` | 階層 | `L3`（グループ全体） | — |
| `group_id` | グループID | 例 MUFG_G | — |
| `fiscal_year` | 年度 | — | — |
| `edinet_code` | EDINETコード | その年度に値を取った提出会社。静岡・京都は FG 設立で途中から FG に切り替わる | — |
| `total_assets` | 総資産額 | 百万円 | 有報 主要な経営指標等 |
| `net_assets` | 純資産額 | 百万円 | 同上 |
| `ordinary_income` | 経常収益 | 百万円 | 同上 |
| `ordinary_profit` | 経常利益 | 百万円 | 同上 |
| `net_income` | 親会社株主に帰属する当期純利益 | 百万円 | 同上 |
| `comprehensive_income` | 包括利益 | 百万円 | 同上 |
| `cash_equivalents` | 現金及び現金同等物 | 期末残高（百万円） | 同上 |
| `trust_fees` | 信託報酬 | 百万円。開示している会社のみ | 同上 |
| `equity_to_asset_ratio` | 自己資本比率（会計上） | 小数。規制上の自己資本比率ではない | 同上 |
| `roe_disclosed` | 自己資本利益率（開示値） | 小数 | 同上 |
| `bps` | 1株当たり純資産 | 円 | 同上 |
| `eps` | 1株当たり当期純利益 | 円 | 同上 |
| `from_prior_report` | 前期値で補完 | その年度の有報が無く、翌年度の有報の前期の値を使ったなら True | — |

---

## 7. bank_consolidated_edinet（傘下銀行・有報）

HD傘下の銀行（例 三菱UFJ銀行）が自分で提出した有価証券報告書の値。補足用。
列は 6章と同じ。`layer` は `L2`、`group_id` は銀行ID。

---

## 8. rate_monthly（金利・月次）

キー：`series_code` × `date`

| 列名 | 和名 | 概要 | 算出式・出典 |
|------|------|------|--------------|
| `series_code` | 系列コード | 日銀の系列コード、国債は JGB10Y など | 日銀・財務省 |
| `date` | 月末日 | — | — |
| `avg` | 月平均 | % | その月の観測値の平均 |
| `eom` | 月末値 | % | その月の最後の観測値 |
| `n_obs` | 観測数 | その月の観測値の件数 | — |
| `frequency` | 元の頻度 | DAILY／WEEKLY(MONDAY)／MONTHLY | — |
| `source` | 出典 | S2 日銀／S3 財務省 | — |
| `fiscal_year` | 年度 | — | — |

主な系列：STRDCLUCON 無担保コール O/N 物、JGB2Y・JGB10Y 国債金利、JGB_10Y_2Y 10年−2年、DLLR2CIDBNL1 貸出約定平均金利（新規・国内銀行）、DLLI2CI@01〜03 同（ストック・都銀／地銀／第二地銀）。

---

## 9. rate_fiscal_year（金利・年度）

キー：`series_code` × `fiscal_year`

| 列名 | 和名 | 概要 | 算出式・出典 |
|------|------|------|--------------|
| `series_code` | 系列コード | 8章と同じ | — |
| `fiscal_year` | 年度 | — | — |
| `fy_avg` | 年度平均 | % | 月平均の年度平均 |
| `fy_end` | 年度末値 | % | 3月の月末値 |
| `n_months` | 月数 | その年度のデータの月数 | — |
| `last_month` | 最終月 | その年度の最後の月 | — |
| `is_complete` | 年度がそろっているか | 12か月そろっていれば True | — |
| `fy_change` | 年度末値の前年差 | %ポイント | `fy_end(t) − fy_end(t-1)` |

---

## 10. policy_rate_daily（政策金利・日次）

| 列名 | 和名 | 概要 | 算出式・出典 |
|------|------|------|--------------|
| `date` | 日付 | — | — |
| `target_rate` | 政策金利（誘導目標） | **小数**（0.0025 ＝ 0.25%）。2024年3月より前は欠損 | `configs/policy_rate_events.yaml` |

---

## 11. data_quality_log（品質チェック結果）

| 列名 | 和名 | 概要 |
|------|------|------|
| `run_id` | 実行ID | 加工処理の実行ごとの ID |
| `check_name` | チェックID | DQ01 未対応の科目コード／DQ02 損益の恒等式／DQ03 貸借の恒等式／DQ04 業態合計との照合／DQ05 前年比 ±50% 超／DQ06 単体連結の混在／DQ07 中間決算の混入／DQ08 手入力値／DQ09 金融庁一覧との照合／DQ10 更新が止まった金利系列／DQ11 KPI の範囲外／DQ12 必須項目の欠損／DQ13 科目コードの重複／DQ14 対象行の掲載漏れ／DQ15 店舗・人員の照合漏れ |
| `severity` | 重大度 | ERROR（保存しない）／WARN（注意）／INFO（問題なし） |
| `bank_id` | 銀行ID | 対象の銀行 |
| `fiscal_year` | 年度 | 対象の年度 |
| `item_id` | 項目 | 対象の項目・KPI・系列 |
| `value` | 値 | チェックした値 |
| `expected` | 期待値 | 比較相手の値 |
| `message` | 内容 | 説明 |

---

## 12. pipeline_run（実行履歴）

| 列名 | 和名 | 概要 |
|------|------|------|
| `run_id` | 実行ID | — |
| `started_at` / `finished_at` | 開始・終了時刻 | UTC |
| `status` | 結果 | success／blocked_by_quality_gate（ERROR があり保存を止めた） |
| `notebook` | 実行ノートブック | — |
| `fy_from` / `fy_to` | 対象年度 | — |
| `n_tables` / `n_rows` | 保存した表数・行数 | — |
| `n_error` / `n_warn` | ERROR・WARN 件数 | — |
| `tables` | 保存した表 | カンマ区切り |

---

## 13. group_kpi_wide（KPI・グループ連結）

FG/HD（例 三菱UFJフィナンシャル・グループ）と単独上場行の、有価証券報告書の連結財務諸表から計算した KPI。キー：`group_id` × `fiscal_year`。
KPI の算出式は 1章と同じだが、元の項目は**連結**の値（単体の `bank_financial_panel` とは定義が違う項目がある）。
コア業務純益・国債等債券損益・与信関係費用が連結財務諸表に無いため、`core_roa`・`core_ohr`・`credit_cost_ratio` は無い。

| 列名 | 和名 | 概要 | 算出式・出典 |
|------|------|------|--------------|
| `layer` | 階層 | `L3`（グループ全体） | — |
| `group_id` | グループID | 例 MUFG_G | — |
| `group_name` | グループ名 | 例 三菱UFJフィナンシャル・グループ | — |
| `peer_group` | 比較グループ | 1章と同じ | — |
| `fiscal_year` | 年度 | — | — |
| `edinet_code` | EDINETコード | その年度に値を取った提出会社 | — |
| `from_prior_report` | 前期値で補完 | 翌年度の有報の前期の値を使ったなら True | — |
| `total_assets` | 資産合計（連結） | 百万円 | 有報 連結貸借対照表 |
| `net_assets` | 純資産合計（連結） | 非支配株主持分を含む（百万円） | 同上 |
| `shareholders_equity` | 株主資本（連結） | 百万円 | 同上 |
| `loans` | 貸出金（連結） | 百万円 | 同上 |
| `deposits` | 預金（連結） | 百万円 | 同上 |
| `ncd` | 譲渡性預金（連結） | 百万円 | 同上 |
| `securities` | 有価証券（連結） | 百万円 | 同上 |
| `cash_due` | 現金預け金（連結） | 百万円 | 同上 |
| `interest_income` | 資金運用収益（連結） | 百万円 | 有報 連結損益計算書 |
| `interest_expense` | 資金調達費用（連結） | 社債・CP の利息を含む（百万円） | 同上 |
| `nii` | 資金利益（連結） | 百万円 | `interest_income − interest_expense` |
| `trust_fees` | 信託報酬（連結） | 百万円 | 有報 連結損益計算書 |
| `fee_income_net` | 役務取引等利益（連結） | 百万円 | `役務取引等収益 − 役務取引等費用` |
| `trading_profit` | 特定取引利益（連結） | 百万円 | `特定取引収益 − 特定取引費用` |
| `other_op_profit` | その他業務利益（連結） | 百万円 | `その他業務収益 − その他業務費用` |
| `gross_op_profit` | 連結粗利益 | 百万円 | `nii + trust_fees + fee_income_net + trading_profit + other_op_profit` |
| `expenses` | 営業経費（連結） | 臨時処理分を含む（百万円）。単体の `expenses` とは定義が違う | 有報 連結損益計算書 |
| `ordinary_profit` | 経常利益（連結） | 百万円 | 同上 |
| `net_income` | 親会社株主に帰属する当期純利益 | 百万円 | 同上 |
| `employees` | 従業員数（連結） | 有報「従業員の状況」の連結従業員数（人）。単体の `employees`（職員数）とは定義が違う | 有報 |
| `roe` / `roe_shareholders` / `roa` / `nim_proxy` / `ohr` / `gp_per_employee` / `fee_ratio` / `ldr` / `sec_ratio` / `cash_ratio` / `deposit_growth` / `loan_growth` / `log_assets` | KPI | 算出式は 1章と同じ（上の連結項目で計算）。FY2015 は期首の残高が取れない項目があり、平均を使う KPI の一部が欠損 | 1章 |
