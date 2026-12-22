# Japanese Banking Analytics 分析手法

- 版：v1.0
- 作成日：2026年12月18日
- 関連文書：[01_要件定義書（最終版）](01_requirements_final.md)／[02_データソースと取得方法](02_data_sources.md)

本書は、要件定義書5章の分析①〜④で使う手法を、**理論（なぜその手法か・何を仮定しているか）**と**Python実装**の両面から説明します。コード例は、0章の合成データ生成関数で作った `panel` を入力として、上から順に実行できるように書いています（実データに置き換えるときは `panel` の列名を揃えるだけです）。

> 記法：銀行を i（i = 1, …, N）、年度を t（t = 1, …, T）で表します。MVPは N = 17、T = 11（FY2015〜2025）で、観測数は最大187です。

---

## 目次

0. [準備：環境と合成データ](#0-準備環境と合成データ)
1. [KPIの計算と前処理](#1-kpiの計算と前処理)
2. [分析① 記述統計・比較・ROA分解](#2-分析-記述統計比較roa分解)
3. [分析② 次元削減とクラスタリング](#3-分析-次元削減とクラスタリング)
4. [分析③ パネルデータ分析](#4-分析-パネルデータ分析)
5. [分析③補助 機械学習とSHAP](#5-分析補助-機械学習とshap)
6. [分析④ 金利パススルー（β）の推計](#6-分析-金利パススルーβの推計)
7. [分析④ NIIシミュレーション（リプライシング・ギャップ）](#7-分析-niiシミュレーションリプライシングギャップ)
8. [分析④ 債券評価損益（デュレーション・コンベキシティ）](#8-分析-債券評価損益デュレーションコンベキシティ)
9. [不確実性の扱い：感度分析・ブートストラップ・モンテカルロ](#9-不確実性の扱い感度分析ブートストラップモンテカルロ)
10. [結果の解釈と報告のルール](#10-結果の解釈と報告のルール)
11. [参照リンク集](#11-参照リンク集)

---

## 0. 準備：環境と合成データ

```bash
uv add numpy pandas scipy statsmodels linearmodels scikit-learn lightgbm shap plotly
```

実データが揃う前でも手法を検証できるよう、構造を持った合成パネルを作ります。**真の係数が既知**なので、推定方法が正しく係数を復元できるかを確認できます。

```python
import numpy as np
import pandas as pd

RNG = np.random.default_rng(42)
GROUPS = {"G1": 3, "G2": 2, "G3": 7, "G4": 3, "G5": 2}  # MVP 17行


def make_synthetic_panel(seed: int = 42) -> pd.DataFrame:
    """銀行特性は銀行ごとにゆっくり動く（AR(1)）。ROAは前年度の特性に依存する（真の係数は既知）。"""
    rng = np.random.default_rng(seed)
    years = list(range(2014, 2026))          # 2014 はラグ用
    # 政策金利の年度平均（近似の合成値。実分析ではFM01から作る）
    policy = {y: (-0.0006 if y <= 2023 else {2024: 0.0010, 2025: 0.0060}[y]) for y in years}
    base = {  # peer_group別の水準：(log資産, 預貸率, 役務比率, コアOHR)
        "G1": (12.5, 0.65, 0.30, 0.60), "G2": (10.5, 0.80, 0.28, 0.62), "G3": (9.5, 0.75, 0.18, 0.68),
        "G4": (8.5, 0.85, 0.12, 0.78), "G5": (9.0, 0.70, 0.35, 0.65),
    }
    rows, bank_no = [], 0
    for grp, n in GROUPS.items():
        size0, ldr0, fee0, ohr0 = base[grp]
        for _ in range(n):
            bank_no += 1
            alpha = rng.normal(0, 0.0005)                      # 銀行固有の収益力（固定効果）
            size = size0 + rng.normal(0, 0.3)
            ldr, fee, ohr, ccr = ldr0, fee0, ohr0, 0.001
            prev = None
            for y in years:
                ldr = ldr0 + 0.6 * (ldr - ldr0) + rng.normal(0, 0.02)
                fee = fee0 + 0.6 * (fee - fee0) + rng.normal(0, 0.02)
                ohr = ohr0 + 0.6 * (ohr - ohr0) + rng.normal(0, 0.03)
                ccr = max(0.0, 0.001 + 0.5 * (ccr - 0.001) + rng.normal(0, 0.0006))
                sec = max(0.05, 0.30 - 0.2 * ldr + rng.normal(0, 0.02))
                year_shock = (y - 2020) * 0.00003 + (0.0004 if y >= 2024 else 0)
                roa = np.nan
                if prev is not None:
                    roa = (0.0020 + alpha + year_shock
                           + 0.0030 * (prev["fee_ratio"] - 0.2)          # 真の係数：+0.0030
                           - 0.0040 * (prev["core_ohr"] - 0.68)          # 真の係数：−0.0040
                           - 0.5 * prev["credit_cost_ratio"]             # 真の係数：−0.5
                           + rng.normal(0, 0.0002))
                cur = {"bank_id": f"B{bank_no:02d}", "peer_group": grp, "fiscal_year": y,
                       "log_assets": size + 0.01 * (y - 2015), "ldr": ldr, "sec_ratio": sec,
                       "fee_ratio": fee, "core_ohr": ohr, "credit_cost_ratio": ccr,
                       "roa": roa, "policy_rate": policy[y]}
                rows.append(cur)
                prev = cur
    df = pd.DataFrame(rows)
    return df   # FY2014 はラグ計算用（roa は欠損）


panel = make_synthetic_panel()
panel.head()
```

---

## 1. KPIの計算と前処理

### 1.1 フローとストックの整合

PL（フロー）は1年間の累計、BS（ストック）は期末時点の値です。比率の分母にBSを使うときは、**期首と期末の平均**を使います。期末値だけを使うと、期中に残高が急増した行の比率が過小になります。

ROEの例です。

```latex
ROE_{i,t} = \frac{NI_{i,t}}{\tfrac{1}{2}\left(E_{i,t-1} + E_{i,t}\right)}
```

### 1.2 実装（Polarsでの再計算）

```python
import polars as pl


def compute_kpis(bs_pl: pl.DataFrame) -> pl.DataFrame:
    """bs_pl：銀行×年度の横持ち（要件定義書4.1の item_id 列を持つ）。合併行はプロフォーマ系列を渡す。"""
    avg = lambda c: (pl.col(c) + pl.col(c).shift(1).over("bank_id")) / 2
    return (
        bs_pl.sort(["bank_id", "fiscal_year"])
        .with_columns(
            roe=pl.col("net_income") / avg("net_assets"),
            roa=pl.col("net_income") / avg("total_assets"),
            nim_proxy=pl.col("nii") / avg("earning_assets"),
            core_roa=pl.col("core_op_profit_ex_it") / avg("total_assets"),
            ohr=pl.col("expenses") / pl.col("gross_op_profit"),
            core_ohr=pl.col("expenses") / (pl.col("gross_op_profit") - pl.col("bond_gains")),
            fee_ratio=(pl.col("fee_income_net") + pl.col("trust_fees")) / pl.col("gross_op_profit"),
            ldr=pl.col("loans") / (pl.col("deposits") + pl.col("ncd")),
            sec_ratio=pl.col("securities") / pl.col("total_assets"),
            credit_cost_ratio=pl.col("credit_cost") / avg("loans"),
            log_assets=pl.col("total_assets").log(),
            loan_growth=pl.col("loans") / pl.col("loans").shift(1).over("bank_id") - 1,
        )
    )
```

> `earning_assets` は `loans + securities + cash_due` を事前に作っておきます。

### 1.3 外れ値：ウィンソライズ

外れ値を削除すると、銀行数が少ない本PJではサンプルが大きく減ります。代わりに**分位点で上下を切り詰める（ウィンソライズ）**ことで、極端な値の影響を抑えつつ観測を残します。

```python
def winsorize(s: pd.Series, lower: float = 0.01, upper: float = 0.99) -> pd.Series:
    lo, hi = s.quantile([lower, upper])
    return s.clip(lo, hi)


FEATURES = ["ldr", "sec_ratio", "fee_ratio", "core_ohr", "credit_cost_ratio"]
panel_w = panel.copy()
for c in FEATURES + ["roa"]:
    panel_w[c] = winsorize(panel_w[c])
```

**注意**：ウィンソライズの有無と分位点は、分析ごとに報告に明記します（要件定義書4.3）。

### 1.4 合併行のプロフォーマ

合併前の年度は旧行の数値を**合算**して存続行の系列とみなします。フロー（利益）・ストック（残高）とも単純合算、比率は合算後に計算し直します（比率の平均はとらない）。

```python
def proforma_sum(df: pd.DataFrame, successor: str, predecessors: list[str], until_fy: int) -> pd.DataFrame:
    pre = df[df.bank_id.isin(predecessors) & (df.fiscal_year <= until_fy)]
    num_cols = pre.select_dtypes("number").columns.drop("fiscal_year")
    agg = pre.groupby("fiscal_year")[num_cols].sum().reset_index()
    agg["bank_id"] = successor
    agg["is_proforma"] = True
    return agg
```

---

## 2. 分析① 記述統計・比較・ROA分解

### 2.1 比較グループの中央値と偏差

平均は外れ値に引っ張られるため、比較の基準には**中央値**を使います。比較の基準は業態ではなく `peer_group`（G1〜G5）です。

```python
med = panel_w.groupby(["peer_group", "fiscal_year"])["roa"].median().rename("roa_peer_median")
cmp_df = panel_w.join(med, on=["peer_group", "fiscal_year"])
cmp_df["roa_gap_bp"] = (cmp_df["roa"] - cmp_df["roa_peer_median"]) * 1e4
```

### 2.2 ROA分解（DuPont型の加法分解）

ROAを収益・費用の項目ごとに総資産で割ると、各項目の寄与に分けられます。

```latex
ROA = \underbrace{\frac{NII}{A}}_{\text{資金利益}} + \underbrace{\frac{Fee}{A}}_{\text{役務・信託}} + \underbrace{\frac{Other}{A}}_{\text{その他}} - \underbrace{\frac{Exp}{A}}_{\text{経費}} - \underbrace{\frac{CC}{A}}_{\text{与信費用}} - \underbrace{\frac{Tax + Extra}{A}}_{\text{税・特別損益}}
```

2行（または銀行とグループ中央値）の差は、各項の差の合計に一致します。これをウォーターフォール図で示すと「どの項目で差がついたか」が一目でわかります。

```python
def roa_decomposition(df: pd.DataFrame) -> pd.DataFrame:
    a = df["avg_total_assets"]
    out = pd.DataFrame({
        "nii": df["nii"] / a,
        "fee": (df["fee_income_net"] + df["trust_fees"]) / a,
        "other": (df["gross_op_profit"] - df["nii"] - df["fee_income_net"] - df["trust_fees"]) / a,
        "expenses": -df["expenses"] / a,
        "credit_cost": -df["credit_cost"] / a,
    })
    out["tax_extra"] = df["net_income"] / a - out.sum(axis=1)   # 残差として計算（恒等式が閉じる）
    return out


def decomposition_gap(dec: pd.DataFrame, i: int, j: int) -> pd.Series:
    """行 i と行 j の ROA 差を項目別に分解（bp）。合計は ROA の差に一致する。"""
    return (dec.iloc[i] - dec.iloc[j]) * 1e4
```

### 2.3 相関：横断相関とプール相関を区別する

全期間をプールした相関は「銀行間の差」と「年度間の変化」が混ざります。**年度ごとに横断相関を計算**し、その分布を見るのが基本です。分布が正規でない比率データが多いため、順位相関（スピアマン）を使います。

```python
from scipy.stats import spearmanr

yearly = []
for y, g in panel_w.dropna(subset=["roa"]).groupby("fiscal_year"):
    rho, p = spearmanr(g["core_ohr"], g["roa"])
    yearly.append({"fiscal_year": y, "rho": rho, "p": p})
yearly = pd.DataFrame(yearly)
print(yearly.describe())
```

**多重比較**：多数のKPIの組で相関を検定すると、偶然の有意が増えます。報告する検定が多い場合は Benjamini–Hochberg 法で偽発見率（FDR）を制御します（`statsmodels.stats.multitest.multipletests(method="fdr_bh")`）。

---

## 3. 分析② 次元削減とクラスタリング

### 3.1 標準化

特徴量の単位（比率・bp・対数）が違うため、各特徴量を平均0・分散1にします（z標準化）。しないと分散の大きい変数がPCAとK-meansを支配します。

```latex
z_{ij} = \frac{x_{ij} - \bar{x}_j}{s_j}
```

### 3.2 主成分分析（PCA）

**考え方**：相関の高い特徴量をまとめて、情報（分散）をなるべく失わずに少数の軸で表します。標準化データ Z の共分散行列（相関行列）R を固有値分解し、固有値の大きい順に固有ベクトルを主成分の軸とします。

```latex
R = \frac{1}{n-1} Z^\top Z = V \Lambda V^\top, \qquad \text{寄与率}_k = \frac{\lambda_k}{\sum_j \lambda_j}
```

- **主成分得点**：`Z V`。銀行を2次元に配置して可視化する。
- **負荷量（loadings）**：`V √Λ`。各主成分がどの特徴量と強く関係するかを示し、軸に意味を付ける（例：第1主成分＝「市場運用型↔貸出型」）。
- **成分数の決め方**：累積寄与率80%、または固有値1以上（カイザー基準）。

```python
from sklearn.decomposition import PCA
from sklearn.preprocessing import StandardScaler

CLUSTER_FEATURES = ["ldr", "sec_ratio", "fee_ratio", "core_ohr", "credit_cost_ratio", "roa"]
recent = (panel_w[panel_w.fiscal_year >= 2023]
          .groupby(["bank_id", "peer_group"])[CLUSTER_FEATURES + ["log_assets"]]
          .mean().reset_index())

X = StandardScaler().fit_transform(recent[CLUSTER_FEATURES])
pca = PCA().fit(X)
cum = np.cumsum(pca.explained_variance_ratio_)
n_comp = int(np.searchsorted(cum, 0.80) + 1)
scores = PCA(n_components=n_comp).fit_transform(X)
loadings = pd.DataFrame(pca.components_[:n_comp].T * np.sqrt(pca.explained_variance_[:n_comp]),
                        index=CLUSTER_FEATURES, columns=[f"PC{k+1}" for k in range(n_comp)])
print(cum.round(3)); print(loadings.round(2))
```

**規模の扱い**：規模（`log_assets`）は多くの特徴量と相関するため、入れると「大きい銀行／小さい銀行」に分かれがちです。本PJでは**クラスタリングに入れず、結果の解釈（クラスタごとの規模分布）に使います**。

### 3.3 K-means

**目的関数**：各点と所属クラスタの重心との距離の二乗和（クラスタ内平方和、WCSS）を最小化します。

```latex
\min_{C_1,\dots,C_k} \sum_{c=1}^{k} \sum_{x \in C_c} \lVert x - \mu_c \rVert^2
```

- 初期値に依存する局所解問題 → `k-means++` 初期化と `n_init` 回の再試行。
- 仮定：クラスタはおおむね球状で大きさが近い。外れ値に弱い（だからウィンソライズする）。

**kの選び方**

- エルボー法：k を増やしたときの WCSS の減り方が鈍る点。
- シルエット係数：点 i のクラスタ内平均距離 a(i) と最も近い他クラスタへの平均距離 b(i) から、

```latex
s(i) = \frac{b(i) - a(i)}{\max\{a(i), b(i)\}} \in [-1, 1]
```

平均シルエットが大きい k を選びます（0.5以上で明確、0.25未満は構造が弱い）。

```python
from sklearn.cluster import KMeans
from sklearn.metrics import silhouette_score

res = []
for k in range(2, 7):
    km = KMeans(n_clusters=k, n_init=50, random_state=0).fit(scores)
    res.append({"k": k, "wcss": km.inertia_, "silhouette": silhouette_score(scores, km.labels_)})
res = pd.DataFrame(res)
best_k = int(res.loc[res.silhouette.idxmax(), "k"])
labels = KMeans(n_clusters=best_k, n_init=50, random_state=0).fit_predict(scores)
recent["cluster"] = labels
print(res); print(pd.crosstab(recent.cluster, recent.peer_group))
```

### 3.4 階層クラスタリング（Ward法）で頑健性を確認

Ward法は、クラスタを併合したときの平方和の増加が最小になる組を順に併合します。K-meansと目的関数が近いため、**両者の分類が一致するか**で結果の頑健性を確認できます。一致度は調整ランド指数（ARI）で測ります（1＝完全一致、0≒偶然レベル）。

```python
from scipy.cluster.hierarchy import fcluster, linkage
from sklearn.metrics import adjusted_rand_score

Z = linkage(scores, method="ward")
labels_ward = fcluster(Z, t=best_k, criterion="maxclust")
print("ARI(KMeans, Ward) =", round(adjusted_rand_score(labels, labels_ward), 3))
```

### 3.5 安定性：シード・ブートストラップ

要件の合格基準（シードを変えても所属が80%以上一致）を確認します。さらに、銀行を復元抽出して再クラスタリングし、**同じクラスタに入る頻度（共所属行列）**を見ると、境界上の銀行がわかります。

```python
def seed_stability(scores: np.ndarray, k: int, seeds=range(20)) -> float:
    base = KMeans(n_clusters=k, n_init=10, random_state=0).fit_predict(scores)
    return float(np.mean([adjusted_rand_score(base, KMeans(n_clusters=k, n_init=10, random_state=s)
                                              .fit_predict(scores)) for s in seeds]))


def co_assignment(scores: np.ndarray, k: int, n_boot: int = 200, seed: int = 0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    n = len(scores)
    together, counted = np.zeros((n, n)), np.zeros((n, n))
    for _ in range(n_boot):
        idx = np.unique(rng.choice(n, n, replace=True))
        lab = KMeans(n_clusters=k, n_init=10, random_state=0).fit_predict(scores[idx])
        same = (lab[:, None] == lab[None, :]).astype(float)
        together[np.ix_(idx, idx)] += same
        counted[np.ix_(idx, idx)] += 1
    return np.divide(together, counted, out=np.zeros_like(together), where=counted > 0)


print("seed stability (mean ARI):", round(seed_stability(scores, best_k), 3))
```

**限界**：17行ではクラスタ構造の統計的な確からしさは低いです。MVPでは「仮説を立てるための分類」と位置づけ、30〜40行に拡張してから結論を出します。

---

## 4. 分析③ パネルデータ分析

### 4.1 なぜパネル分析か

同じ銀行を複数年観測すると、**時間を通じて変わらない銀行固有の要因**（経営文化、地盤の強さ、顧客基盤）を推定から除けます。単純な回帰（プールドOLS）では、これらの観測できない要因が説明変数と相関すると係数が偏ります（欠落変数バイアス）。

基本モデル（二元固定効果）：

```latex
y_{it} = \alpha_i + \lambda_t + \beta^\top x_{i,t-1} + \varepsilon_{it}
```

- α_i：銀行固定効果（銀行ごとの切片）。時間不変の要因を吸収。
- λ_t：年度固定効果。全行に共通する年度ショック（金利環境、景気、制度変更）を吸収。
- x_{i,t−1}：1期ラグの説明変数。同時決定（例：OHRとROAが同じ利益から計算される）を緩和する。

### 4.2 推定の仕組み（within変換）

固定効果モデルは、各変数から銀行平均と年度平均を引き、全体平均を足し戻した値で回帰するのと同じです（二元のwithin変換。バランスパネルの場合）。

```latex
\ddot{y}_{it} = y_{it} - \bar{y}_{i\cdot} - \bar{y}_{\cdot t} + \bar{y}_{\cdot\cdot}
```

このため、**時間不変の変数（業態ダミー等）や、全行共通の年度変数（政策金利そのもの）は固定効果と完全に共線になり、推定できません**。金利環境の影響は、銀行特性との交差項で見ます。

```latex
y_{it} = \alpha_i + \lambda_t + \beta^\top x_{i,t-1} + \gamma \,(S_{i,t-1} \times \Delta r_t) + \varepsilon_{it}
```

γ は「有価証券比率 S が高い銀行ほど、金利変化 Δr のときに ROA がどれだけ違う動きをするか」を表します。

### 4.3 標準誤差

同じ銀行の誤差は年度間で相関しやすい（系列相関）ため、通常の標準誤差は過小になります。**銀行単位のクラスタ頑健標準誤差**を使います。

- 注意：クラスタ数が少ない（17）と、クラスタ頑健SEも不安定です。補助として、年度でもクラスタする二方向クラスタ、または Driscoll–Kraay 標準誤差（銀行間の相関にも頑健）を併記し、結論が変わらないか確認します。さらにワイルド・クラスタ・ブートストラップが望ましいですが、MVPでは感度比較にとどめます。

### 4.4 ランダム効果とハウスマン検定

ランダム効果（RE）モデルは α_i を確率変数とみなし、「α_i は説明変数と無相関」と仮定します。仮定が正しければ固定効果より効率的です。ハウスマン検定は「FEとREの係数差がゼロ」を帰無仮説とし、棄却されればREの仮定が疑わしい（FEを採用）と判断します。

```latex
H = (\hat\beta_{FE} - \hat\beta_{RE})^\top \left[\widehat{Var}(\hat\beta_{FE}) - \widehat{Var}(\hat\beta_{RE})\right]^{-1} (\hat\beta_{FE} - \hat\beta_{RE}) \sim \chi^2_k
```

### 4.5 実装（linearmodels）

```python
from linearmodels.panel import PanelOLS, PooledOLS, RandomEffects, compare
from scipy import stats

df = panel_w.sort_values(["bank_id", "fiscal_year"]).copy()
for c in FEATURES:
    df[f"{c}_l1"] = df.groupby("bank_id")[c].shift(1)
df["d_rate"] = df.groupby("bank_id")["policy_rate"].diff()
df["sec_x_drate"] = df["sec_ratio_l1"] * df["d_rate"]
df = df.dropna().set_index(["bank_id", "fiscal_year"])

X_COLS = ["fee_ratio_l1", "core_ohr_l1", "credit_cost_ratio_l1", "ldr_l1", "sec_x_drate"]
y = df["roa"]
X = df[X_COLS]

fe = PanelOLS(y, X, entity_effects=True, time_effects=True).fit(
    cov_type="clustered", cluster_entity=True)
pooled = PooledOLS(y, X.assign(const=1.0)).fit(cov_type="clustered", cluster_entity=True)
re = RandomEffects(y, X.assign(const=1.0)).fit()
dk = PanelOLS(y, X, entity_effects=True, time_effects=True).fit(cov_type="kernel")  # Driscoll–Kraay

print(compare({"Pooled": pooled, "RE": re, "FE(2way)": fe, "FE(DK)": dk}))


def hausman(fe_res, re_res, cols):
    b = fe_res.params[cols] - re_res.params[cols]
    v = fe_res.cov.loc[cols, cols] - re_res.cov.loc[cols, cols]
    stat = float(b @ np.linalg.pinv(v) @ b)
    return stat, 1 - stats.chi2.cdf(stat, len(cols))


fe_plain = PanelOLS(y, X, entity_effects=True).fit()   # ハウスマン用（非頑健SE同士で比較）
print("Hausman (stat, p) =", hausman(fe_plain, re, ["fee_ratio_l1", "core_ohr_l1", "credit_cost_ratio_l1"]))
```

合成データでは、ROAが前年度の特性に依存するように作ってあるため、二元固定効果モデルで真の係数（fee_ratio：+0.0030、core_ohr：−0.0040、credit_cost_ratio：−0.5）に近い値が推定されることを確認できます。プールドOLSは銀行固有の収益力（α_i）を吸収できないため、係数がずれることも比較できます。

### 4.6 解釈上の注意

- **会計的な連動**：`core_ohr` と `roa` は同じ利益から計算されるため、係数は因果効果ではなく「会計上の関係の強さ」です。
- **逆因果**：収益力が高い銀行が貸出を伸ばす（ROA→成長）可能性があります。ラグ変数で緩和しますが、解消はしません。
- **サンプルサイズ**：17行×10年程度では、説明変数を増やしすぎると自由度が足りません。説明変数は5〜6個に絞ります。

---

## 5. 分析③補助 機械学習とSHAP

### 5.1 位置づけ

線形モデルは「関係が直線的」「交互作用は指定したものだけ」と仮定します。決定木系モデルで**非線形性や想定外の交互作用がないか探索**し、線形モデルの仮定をチェックします。観測数が少ないため、予測精度の競争はしません。

### 5.2 ランダムフォレスト

- **バギング**：ブートストラップ標本ごとに決定木を作り、予測を平均して分散を下げる。
- **特徴量のランダム選択**：各分岐で使える特徴量を一部に制限し、木同士の相関を下げる。
- **OOB誤差**：各木の学習に使われなかった標本で汎化誤差を推定できる。

### 5.3 勾配ブースティング（LightGBM）

前の木の残差（損失関数の勾配）を次の木で順に学習していく加法モデルです。

```latex
F_m(x) = F_{m-1}(x) + \eta \, h_m(x), \qquad h_m = \arg\min_h \sum_i L\big(y_i, F_{m-1}(x_i) + h(x_i)\big)
```

- η：学習率。小さいほど過学習しにくいが木が多く必要。
- LightGBMの特徴：ヒストグラムによる分岐探索、葉単位（leaf-wise）の成長。小標本では過学習しやすいため、`num_leaves` を小さく、`min_child_samples` を大きくし、正則化（`lambda_l2`）を入れる。

### 5.4 検証：leave-one-bank-out

同じ銀行の異なる年度は似ているため、ランダムに分割すると**同じ銀行の情報が学習と評価の両方に入り、精度を過大評価**します（リーク）。銀行単位でグループ分割します。

```python
import lightgbm as lgb
from sklearn.ensemble import RandomForestRegressor
from sklearn.metrics import mean_absolute_error
from sklearn.model_selection import LeaveOneGroupOut

ML_FEATURES = ["ldr", "sec_ratio", "fee_ratio", "core_ohr", "credit_cost_ratio", "log_assets"]
data = panel_w.dropna(subset=ML_FEATURES + ["roa"])
Xm, ym, groups = data[ML_FEATURES], data["roa"], data["bank_id"]

models = {
    "rf": lambda: RandomForestRegressor(n_estimators=500, min_samples_leaf=5, random_state=0),
    "lgbm": lambda: lgb.LGBMRegressor(n_estimators=300, learning_rate=0.03, num_leaves=7,
                                      min_child_samples=15, reg_lambda=1.0, verbose=-1, random_state=0),
}
logo = LeaveOneGroupOut()
for name, make in models.items():
    preds = pd.Series(index=data.index, dtype=float)
    for tr, te in logo.split(Xm, ym, groups):
        m = make().fit(Xm.iloc[tr], ym.iloc[tr])
        preds.iloc[te] = m.predict(Xm.iloc[te])
    print(name, "LOBO MAE (bp) =", round(mean_absolute_error(ym, preds) * 1e4, 2))
```

比較の基準として、同じ分割での線形回帰（OLS）の誤差も出し、木モデルが大きく改善しなければ「非線形性は弱い」と解釈します。

### 5.5 SHAP

**理論**：協力ゲーム理論のシャープレイ値を予測の説明に応用したものです。特徴量 j の寄与は、j を加えたときの予測の変化を、他の特徴量のあらゆる組み合わせについて重み付き平均したものです。

```latex
\phi_j = \sum_{S \subseteq F \setminus \{j\}} \frac{|S|!\,(|F|-|S|-1)!}{|F|!} \left[ f_{S \cup \{j\}}(x_{S \cup \{j\}}) - f_S(x_S) \right]
```

性質：各観測で「寄与の合計＝予測値−平均予測」（加法性）が成り立ちます。木モデルには高速な TreeSHAP が使えます。

**注意**：SHAPは「モデルが何に反応したか」の説明で、因果効果ではありません。相関の強い特徴量（例：`ldr` と `sec_ratio`）の間では寄与が分散・入れ替わることがあります。

```python
import shap

final = lgb.LGBMRegressor(n_estimators=300, learning_rate=0.03, num_leaves=7,
                          min_child_samples=15, reg_lambda=1.0, verbose=-1, random_state=0).fit(Xm, ym)
explainer = shap.TreeExplainer(final)
sv = explainer.shap_values(Xm)
importance = pd.Series(np.abs(sv).mean(axis=0), index=ML_FEATURES).sort_values(ascending=False)
print((importance * 1e4).round(2))   # 平均|SHAP|（bp）
# 図：shap.summary_plot(sv, Xm)、依存関係：shap.dependence_plot("fee_ratio", sv, Xm)
```

合成データでは、真のモデルに入っていない `log_assets` が上位に来ます。規模が比較グループ（＝銀行固有の収益力）と相関しているため、モデルが規模を手がかりにしているからです。**SHAPの重要度は因果ではない**ことを示す例として、レポートでもこの種の注意を書きます。

---

## 6. 分析④ 金利パススルー（β）の推計

### 6.1 定義

市場金利（政策金利・コールレート）が Δr 動いたとき、預金金利・貸出金利がどれだけ動くかの比率を**パススルー率（β）**と呼びます。

```latex
\beta_D = \frac{\Delta r_D}{\Delta r}, \qquad \beta_L = \frac{\Delta r_L}{\Delta r}
```

β_D が小さいほど、利上げ時に調達コストが上がりにくく、NIIが改善しやすくなります。個人・中小企業の流動性預金が厚い銀行（要件定義書のG2仮説）は β_D が小さいと予想されます。

### 6.2 推計方法

**(a) 累積β（局面比較）**：利上げ開始前の水準と直近の水準の差で計算します。単純ですが、遅れて反映される分を含めた「これまでの累積」を示します。

```latex
\beta^{cum}_D = \frac{r_D(T) - r_D(T_0)}{r(T) - r(T_0)}
```

**(b) 分布ラグ回帰**：反映の遅れを明示します。月次データで、

```latex
\Delta r_{D,t} = c + \sum_{k=0}^{K} \beta_k \, \Delta r_{t-k} + u_t, \qquad \beta^{LR} = \sum_{k=0}^{K} \beta_k
```

長期β（β^LR）を NII シミュレーションの「最終的な反映率」に、ラグ構造を「12か月以内の反映率」に使います。

**(c) 誤差修正モデル（ECM）**：預金金利と市場金利に長期均衡関係があると考え、短期の調整と長期の関係を分けて推計します。

```latex
\Delta r_{D,t} = c + \delta \Delta r_t - \kappa \,(r_{D,t-1} - \theta r_{t-1} - \mu) + u_t
```

θ が長期β、κ が均衡への調整速度です。

**注意（非対称性・局面依存）**：利上げ局面と利下げ局面で β は異なり、金利水準が低い時期（マイナス金利期）は預金金利が下限に張り付いて β がほぼ0になります。**推計期間は2024年3月の大規模緩和終了以降の利上げ局面**を中心にし、それ以前を含める場合は局面ダミーを入れます。

### 6.3 実装

```python
import statsmodels.api as sm


def make_synthetic_rates(seed: int = 1) -> pd.DataFrame:
    """月次の合成データ。2024/3以降に段階的利上げ、預金金利は β=0.3、遅れ3か月で反映。"""
    rng = np.random.default_rng(seed)
    idx = pd.period_range("2015-04", "2026-11", freq="M")
    policy = pd.Series(-0.001, index=idx)
    for start, lvl in [("2024-03", 0.0005), ("2024-07", 0.0025), ("2025-01", 0.005),
                       ("2025-12", 0.0075), ("2026-06", 0.010), ("2026-09", 0.0125)]:
        policy[policy.index >= pd.Period(start, "M")] = lvl
    dep = 0.001 + 0.3 * policy.clip(lower=0).shift(3).fillna(0) + rng.normal(0, 0.00005, len(idx))
    return pd.DataFrame({"call": policy.values, "deposit": dep.values}, index=idx)


rates = make_synthetic_rates()
d = rates.diff()
K = 6
lagged = pd.concat({f"dcall_l{k}": d["call"].shift(k) for k in range(K + 1)}, axis=1)
reg = pd.concat([d["deposit"].rename("ddep"), lagged], axis=1).dropna()
reg = reg[reg.index >= pd.Period("2024-03", "M")]          # 利上げ局面に限定
ols = sm.OLS(reg["ddep"], sm.add_constant(reg.drop(columns="ddep"))).fit(cov_type="HAC", cov_kwds={"maxlags": 3})
beta_lr = ols.params.filter(like="dcall").sum()
print("long-run deposit beta ≈", round(beta_lr, 3))

t0, t1 = pd.Period("2024-02", "M"), rates.index[-1]
beta_cum = (rates.loc[t1, "deposit"] - rates.loc[t0, "deposit"]) / (rates.loc[t1, "call"] - rates.loc[t0, "call"])
print("cumulative beta ≈", round(beta_cum, 3))
```

合成データ（真の β = 0.3、反映の遅れ3か月）では、長期βは約0.34と真値に近く推計されます。一方、累積βは約0.22と小さく出ます。直近の利上げがまだ預金金利に反映途中だからです。**利上げ直後の累積βは最終的なβを過小評価する**点に注意してください。

標準誤差は、月次データの系列相関に頑健な Newey–West（HAC）を使います。

**データの限界**：日銀の金利統計は業態別（国内銀行・都銀・地銀・第二地銀）で、銀行別ではありません。銀行別の β は、各行IRの預金・貸出利回りの年次変化から補正します（観測が少ないため、業態別 β を事前情報として縮小推定するのが妥当です）。

---

## 7. 分析④ NIIシミュレーション（リプライシング・ギャップ）

### 7.1 考え方

12か月の間に金利が更改される資産と負債の差（リプライシング・ギャップ）に、金利変化とパススルー率を掛けて、NIIの変化を近似します。

```latex
\Delta NII_{12m} = \Delta r \left[ \sum_{a \in \text{資産}} \beta_a \, s_a \, A_a \, w_a \;-\; \sum_{l \in \text{負債}} \beta_l \, s_l \, L_l \, w_l \right]
```

- s：12か月以内に金利更改を迎える比率（変動金利比率や満期構成から）
- w：更改のタイミングによる期間加重。月 m に更改されるなら、残り期間 (12 − m)/12 だけ効く（年央更改なら約0.5）
- **日銀当座預金**：付利金利は政策金利に連動するため、β = 1、s = 1、w ≈ 1（利上げ直後から全額）とみなす
- **2年目**：1年目に更改された分が通年で効き、新たな更改分が加わる。「一時的か構造的か」は1年目と2年目のΔNIIの比較で見る

### 7.2 実装

```python
from dataclasses import dataclass


@dataclass
class BucketAssumption:
    beta: float       # パススルー率
    share: float      # 12か月以内の更改比率
    timing: float     # 期間加重（年央更改 ≈ 0.5）


DEFAULT_ASSUMPTIONS = {
    # 業態別の仮定値の例（出典か「仮定」のラベルを付けて config/scenarios.yaml で管理）
    "G1": {"loans": BucketAssumption(0.60, 0.70, 0.6), "securities": BucketAssumption(1.0, 0.20, 0.5),
           "boj": BucketAssumption(1.0, 1.0, 1.0), "deposits": BucketAssumption(0.35, 1.0, 0.8)},
    "G2": {"loans": BucketAssumption(0.55, 0.65, 0.6), "securities": BucketAssumption(1.0, 0.15, 0.5),
           "boj": BucketAssumption(1.0, 1.0, 1.0), "deposits": BucketAssumption(0.25, 1.0, 0.8)},
}


def delta_nii(balances: dict[str, float], a: dict[str, BucketAssumption], d_rate: float,
              year: int = 1) -> dict[str, float]:
    """金利が d_rate 変化した後の year 年目（1年間）のNII変化。balances・戻り値とも億円。
    1年目：12か月内に更改される分(share)が timing の期間だけ効く。
    2年目：1年目の更改分が通年で効き、残り(1-share)のうちさらに share が timing だけ効く。"""
    def contrib(k: str) -> float:
        x = a[k]
        if year == 1:
            eff = x.share * x.timing
        else:
            eff = x.share + (1 - x.share) * x.share * x.timing
        return balances[k] * x.beta * eff * d_rate
    out = {k: contrib(k) for k in ["loans", "securities", "boj"]}
    out["deposits"] = -contrib("deposits")
    out["total"] = sum(out.values())
    return out


resona_like = {"loans": 400_000, "securities": 60_000, "boj": 150_000, "deposits": 550_000}  # 億円（例）
for scen, dr in {"B": 0.0025, "C": 0.0050, "E": -0.0025}.items():
    y1 = delta_nii(resona_like, DEFAULT_ASSUMPTIONS["G2"], dr, year=1)
    y2 = delta_nii(resona_like, DEFAULT_ASSUMPTIONS["G2"], dr, year=2)
    print(scen, "1年目", {k: round(v) for k, v in y1.items()}, "2年目 total", round(y2["total"]))
```

> 残高は例示です。実分析では `bank_financial_panel` のFY2025期末残を使います。

### 7.3 モデルの限界（必ず報告に書く）

- 残高は一定と仮定（バランスシートの静的仮定）。実際には利上げで預金が定期預金や他行へ流出・移動する。
- 固定金利貸出の更改時期、預金の残存期間、ヘッジ（金利スワップ）を反映していない。
- 信用コストの変化（利上げによる借り手の返済負担増）を含まない。
- これらの差は IRRBB 開示（ΔNII）との突合で大きさを確認する（要件定義書5.4 段階3）。

---

## 8. 分析④ 債券評価損益（デュレーション・コンベキシティ）

### 8.1 理論

債券価格 P を利回り y の関数とみなし、テイラー展開すると、

```latex
\frac{\Delta P}{P} \approx -D_{mod}\,\Delta y + \frac{1}{2}\,C\,(\Delta y)^2
```

- 修正デュレーション D_mod：利回りが1単位上がったときの価格の変化率（符号を除く）。マコーレー・デュレーション D_mac から `D_mod = D_mac / (1 + y/m)`（m は年あたり利払い回数）。
- コンベキシティ C：価格・利回り曲線の曲がり具合。金利変化が大きいとき（シナリオD：+100bp）は二次項が無視できない。

### 8.2 ポートフォリオのデュレーション推計

銀行は保有債券の銘柄を開示しないため、**残存期間別残高**（ディスクロージャー誌）から、各バケットの中央残存年数の国債を持っていると近似します。

```python
def bond_price(y: float, coupon: float, years: float, freq: int = 2) -> float:
    n = int(round(years * freq))
    c = coupon / freq
    disc = (1 + y / freq) ** -np.arange(1, n + 1)
    return float(c * disc.sum() + disc[-1])


def mod_duration_convexity(y: float, coupon: float, years: float, h: float = 1e-4):
    p0, pu, pd_ = bond_price(y, coupon, years), bond_price(y + h, coupon, years), bond_price(y - h, coupon, years)
    d_mod = (pd_ - pu) / (2 * h * p0)
    conv = (pu + pd_ - 2 * p0) / (h ** 2 * p0)
    return d_mod, conv


# 残存期間バケット（年）と残高（億円）の例。利回りは財務省の国債金利から該当年限を使う。
buckets = pd.DataFrame({
    "mid_years": [0.5, 2.0, 4.0, 7.5, 15.0],
    "balance": [8_000, 15_000, 12_000, 10_000, 5_000],
    "yield": [0.006, 0.010, 0.013, 0.017, 0.025],
})
dc = buckets.apply(lambda r: mod_duration_convexity(r["yield"], r["yield"], max(r["mid_years"], 0.5)), axis=1)
buckets["d_mod"], buckets["convexity"] = zip(*dc)
w = buckets.balance / buckets.balance.sum()
port_d, port_c = float((w * buckets.d_mod).sum()), float((w * buckets.convexity).sum())


def value_change(balance: float, d_mod: float, conv: float, dy: float) -> float:
    return balance * (-d_mod * dy + 0.5 * conv * dy ** 2)


print("portfolio D_mod =", round(port_d, 2))
for scen, dy in {"C(+30bp)": 0.003, "D(+100bp)": 0.010}.items():
    print(scen, "ΔV(億円) =", round(value_change(buckets.balance.sum(), port_d, port_c, dy)))
```

### 8.3 会計上の区分

| 保有区分 | 評価損益の扱い | 本PJでの表示 |
| --- | --- | --- |
| その他有価証券 | 時価評価し、差額は純資産（評価差額金）に計上。PLには出ない | 純資産への影響として表示 |
| 満期保有目的 | 償却原価。時価変動は財務諸表に出ない（注記のみ） | 参考値として別表示 |
| 売買目的（特定取引） | 時価変動がPLに出る | 対象行のみ |

国内基準行は、その他有価証券評価差額金を規制上の自己資本に算入しないなど、自己資本比率への影響の出方が国際統一基準行と異なります。自己資本比率への影響は「概算」と明記し、基準ごとの扱いを注記します。

---

## 9. 不確実性の扱い：感度分析・ブートストラップ・モンテカルロ

### 9.1 一変数感度（トルネード図）

各前提（β_D、β_L、s、D_mod）を±20%動かし、ΔNII の変化幅を並べます。どの前提が結果を最も左右するかがわかります。

```python
def tornado(balances, base: dict[str, BucketAssumption], d_rate: float, pct: float = 0.2) -> pd.DataFrame:
    rows = []
    base_total = delta_nii(balances, base, d_rate)["total"]
    for k, x in base.items():
        for field in ("beta", "share"):
            for sgn in (-1, 1):
                alt = {kk: BucketAssumption(**vars(vv)) for kk, vv in base.items()}
                setattr(alt[k], field, getattr(x, field) * (1 + sgn * pct))
                rows.append({"param": f"{k}.{field}", "dir": sgn,
                             "delta_vs_base": delta_nii(balances, alt, d_rate)["total"] - base_total})
    return pd.DataFrame(rows).pivot_table(index="param", columns="dir", values="delta_vs_base")


print(tornado(resona_like, DEFAULT_ASSUMPTIONS["G2"], 0.0025).round(0))
```

### 9.2 順位の頑健性

本PJの問いは「どの銀行が有利か」なので、値そのものより**順位**が前提でどれだけ動くかが重要です。前提を変えた全組み合わせで順位を計算し、各行の順位の範囲を示します。

### 9.3 ブートストラップ信頼区間

パネル回帰の係数やクラスタの安定性は、**銀行単位で復元抽出**（クラスタ・ブートストラップ）して分布を作ります。年度単位で抜くと銀行内の時系列構造が壊れるため、銀行ごと丸ごと抜きます。

```python
def cluster_bootstrap_coef(df: pd.DataFrame, n_boot: int = 300, seed: int = 0) -> pd.DataFrame:
    """銀行単位で復元抽出し、二元固定効果モデルの係数分布（2.5%・50%・97.5%）を返す。
    同じ銀行が複数回選ばれた場合は別の銀行IDとして扱う。"""
    rng = np.random.default_rng(seed)
    banks = df.index.get_level_values(0).unique()
    draws = []
    for _ in range(n_boot):
        parts = []
        for j, bank in enumerate(rng.choice(banks, len(banks), replace=True)):
            part = df.loc[[bank]].copy()
            part.index = pd.MultiIndex.from_arrays(
                [[f"{bank}_{j}"] * len(part), part.index.get_level_values(1)],
                names=df.index.names)
            parts.append(part)
        bd = pd.concat(parts)
        res = PanelOLS(bd["roa"], bd[X_COLS], entity_effects=True, time_effects=True).fit()
        draws.append(res.params)
    return pd.DataFrame(draws).quantile([0.025, 0.5, 0.975]).T


print(cluster_bootstrap_coef(df, n_boot=100).round(5))
```

### 9.4 モンテカルロ（前提の同時不確実性）

前提値に分布（例：β_D ~ 一様分布[0.15, 0.40]）を置き、乱数で多数回シミュレーションして ΔNII の分布（中央値と90%区間）を出します。前提間の相関（預金βが高い局面では貸出βも高い等）を入れる場合はコピュラや多変量正規を使いますが、MVPでは独立の一様分布で十分です。

```python
def monte_carlo_nii(balances, base, d_rate, n: int = 5000, seed: int = 0) -> pd.Series:
    rng = np.random.default_rng(seed)
    out = np.empty(n)
    for i in range(n):
        a = {k: BucketAssumption(**vars(v)) for k, v in base.items()}
        a["deposits"].beta = rng.uniform(0.15, 0.40)
        a["loans"].beta = rng.uniform(0.45, 0.75)
        a["loans"].share = rng.uniform(0.55, 0.80)
        out[i] = delta_nii(balances, a, d_rate)["total"]
    return pd.Series(out).quantile([0.05, 0.5, 0.95])


print(monte_carlo_nii(resona_like, DEFAULT_ASSUMPTIONS["G2"], 0.0025).round(0))
```

---

## 10. 結果の解釈と報告のルール

| ルール | 内容 |
| --- | --- |
| 因果と相関を分ける | パネル回帰・SHAPの結果は「関連」と書く。「〜が原因で」と書かない |
| 前提を併記する | シナリオ結果には β・s・D_mod の値と出典／「仮定」ラベルを必ず並べる |
| 不確実性を示す | 点推定だけでなく、信頼区間・感度幅・順位の範囲を示す |
| 定義差を明記する | 与信費用・自己資本比率（国内基準／国際統一基準）など、行間で定義が違う指標は注記する |
| 比較グループを守る | 自己資本比率は G1 と G2 を同じ軸で並べない。L1 と L3 を混ぜない |
| 小標本の限界 | 17行・約170観測であることを結論の冒頭に書く。クラスタは仮説扱い |
| 投資助言にしない | 「買い」「割安」などの表現を使わない |

**レポートの型（分析ごと）**

1. 問い（1文）
2. 結論（数字付き1〜3文）
3. 根拠の図表（1〜2点）
4. 前提と限界（箇条書き）
5. 次に確かめること

---

## 11. 参照リンク集

### 11.1 ライブラリの公式ドキュメント

- [linearmodels：Panel Data Models](https://bashtage.github.io/linearmodels/panel/introduction.html)（PanelOLS・RandomEffects・共分散推定）
- [statsmodels](https://www.statsmodels.org/stable/index.html)（OLS、HAC標準誤差、多重比較 `multipletests`）
- [scikit-learn：PCA](https://scikit-learn.org/stable/modules/decomposition.html#pca)／[Clustering](https://scikit-learn.org/stable/modules/clustering.html)／[Silhouette](https://scikit-learn.org/stable/modules/clustering.html#silhouette-coefficient)／[Cross-validation（GroupKFold・LeaveOneGroupOut）](https://scikit-learn.org/stable/modules/cross_validation.html#cross-validation-iterators-for-grouped-data)
- [SciPy：階層クラスタリング（linkage）](https://docs.scipy.org/doc/scipy/reference/generated/scipy.cluster.hierarchy.linkage.html)／[spearmanr](https://docs.scipy.org/doc/scipy/reference/generated/scipy.stats.spearmanr.html)
- [LightGBM：Parameters Tuning](https://lightgbm.readthedocs.io/en/latest/Parameters-Tuning.html)
- [SHAP documentation](https://shap.readthedocs.io/)
- [Polars](https://docs.pola.rs/)

### 11.2 手法の原典・解説

- Lundberg, S. & Lee, S.-I. (2017). [A Unified Approach to Interpreting Model Predictions](https://arxiv.org/abs/1705.07874)（SHAP）
- Lundberg, S. et al. (2020). [From local explanations to global understanding with explainable AI for trees](https://www.nature.com/articles/s42256-019-0138-9)（TreeSHAP）
- Ke, G. et al. (2017). [LightGBM: A Highly Efficient Gradient Boosting Decision Tree](https://papers.nips.cc/paper/6907-lightgbm-a-highly-efficient-gradient-boosting-decision-tree)
- Breiman, L. (2001). [Random Forests](https://link.springer.com/article/10.1023/A:1010933404324)
- Rousseeuw, P. J. (1987). [Silhouettes: A graphical aid to the interpretation and validation of cluster analysis](https://www.sciencedirect.com/science/article/pii/0377042787901257)
- Hausman, J. A. (1978). [Specification Tests in Econometrics](https://www.jstor.org/stable/1913827)
- Driscoll, J. C. & Kraay, A. C. (1998). [Consistent Covariance Matrix Estimation with Spatially Dependent Panel Data](https://www.jstor.org/stable/2646837)
- Cameron, A. C. & Miller, D. L. (2015). [A Practitioner's Guide to Cluster-Robust Inference](https://jhr.uwpress.org/content/50/2/317)
- Benjamini, Y. & Hochberg, Y. (1995). [Controlling the False Discovery Rate](https://www.jstor.org/stable/2346101)

### 11.3 銀行の金利リスク・規制

- Basel Committee on Banking Supervision (2016). [Interest rate risk in the banking book (IRRBB)](https://www.bis.org/bcbs/publ/d368.htm)
- Basel Committee (2024). [Recalibration of shocks for IRRBB](https://www.bis.org/bcbs/publ/d575.htm)
- [金融庁：IRRBB金利ショック水準の修正に係る告示改正（2025年3月）](https://www.fsa.go.jp/news/r6/ginkou/20250331.html)
- [日本銀行：金融システムレポート](https://www.boj.or.jp/research/brp/fsr/index.htm)（銀行の金利リスク・預金動向の分析）

### 11.4 本PJのデータ源（詳細は02を参照）

- [全国銀行協会：全国銀行財務諸表分析](https://www.zenginkyo.or.jp/stats/year2-02/)
- [日本銀行：時系列統計データ検索サイト API利用マニュアル](https://www.stat-search.boj.or.jp/info/api_manual.pdf)
- [財務省：国債金利情報](https://www.mof.go.jp/jgbs/reference/interest_rate/)
