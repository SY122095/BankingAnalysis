"""
KPI の計算（要件定義書 4.2。定義は configs/metrics.yaml）

- 残高を分母に使う指標は期首・期末の単純平均。前年度の値は同じ系列（bank_id × series_type × scope）から取る
- FY2014 は期首残の計算用。KPI は FY2015 以降を出力する
- 外れ値は年度ごとの横断で |z| > 4 または IQR の3倍超を is_outlier とする（削除しない）
- 比較グループ（peer_group）の中央値と偏差を付ける（要件 5.1）
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .io_utils import FY_FROM, load_config

SERIES = ["bank_id", "series_type", "scope"]


def load_metrics() -> dict:
    return load_config("metrics.yaml")


def _terms(spec: list[str]) -> list[tuple[int, str]]:
    out = []
    for t in spec or []:
        t = str(t).strip()
        out.append((-1, t[1:]) if t.startswith("-") else (1, t.lstrip("+")))
    return out


def _sum_terms(w: pd.DataFrame, terms: list[tuple[int, str]]) -> pd.Series:
    s = pd.Series(0.0, index=w.index)
    ok = pd.Series(True, index=w.index)
    for sign, c in terms:
        col = w[c] if c in w.columns else pd.Series(np.nan, index=w.index)
        ok &= col.notna()
        s = s + sign * col.fillna(0)
    return s.where(ok)


def _with_prev(w: pd.DataFrame, cols: list[str], keys: list[str]) -> pd.DataFrame:
    cols = [c for c in dict.fromkeys(cols) if c in w.columns]
    prev = w[keys + ["fiscal_year"] + cols].copy()
    prev["fiscal_year"] += 1
    prev = prev.rename(columns={c: f"{c}__prev" for c in cols})
    return w.merge(prev, on=keys + ["fiscal_year"], how="left")


def compute_kpis(panel: pd.DataFrame, metrics_cfg: dict | None = None, keys: list[str] = SERIES,
                 fy_from: int = FY_FROM) -> pd.DataFrame:
    """パネル（横持ち）から KPI を計算し、縦持ち（keys, fiscal_year, metric_id, value, fallback）で返す。"""
    cfg = (metrics_cfg or load_metrics())["metrics"]
    need = set()
    for m in cfg.values():
        for k in ("numerator", "denominator", "numerator_fallback"):
            need |= {c for _, c in _terms(m.get(k))}
        if m.get("item"):
            need.add(m["item"])
    w = _with_prev(panel, sorted(need), keys)
    prev = w.copy()
    prev.columns = [c.replace("__prev", "") if c.endswith("__prev") else f"{c}__cur" for c in w.columns]

    rows = []
    for mid, m in cfg.items():
        typ = m.get("type", "ratio")
        fallback = pd.Series(False, index=w.index)
        if typ == "item":
            val = w[m["item"]] if m["item"] in w.columns else pd.Series(np.nan, index=w.index)
        elif typ == "log":
            x = w[m["item"]]
            val = np.log(x.where(x > 0))
        elif typ == "growth":
            cur, pv = w[m["item"]], w.get(f"{m['item']}__prev")
            val = cur / pv - 1 if pv is not None else pd.Series(np.nan, index=w.index)
        else:
            num = _sum_terms(w, _terms(m["numerator"]))
            if m.get("numerator_fallback"):
                fb = _sum_terms(w, _terms(m["numerator_fallback"]))
                fallback = num.isna() & fb.notna()
                num = num.fillna(fb)
            den = _sum_terms(w, _terms(m["denominator"]))
            if m.get("denominator_avg"):
                den_prev = _sum_terms(prev, _terms(m["denominator"]))
                den = (den + den_prev) / 2
            val = num / den.where(den != 0)
        part = w[keys + ["fiscal_year"]].copy()
        part["metric_id"] = mid
        part["value"] = val.astype(float).replace([np.inf, -np.inf], np.nan)
        part["fallback"] = fallback.values
        rows.append(part)
    out = pd.concat(rows, ignore_index=True)
    return out[out["fiscal_year"] >= fy_from].reset_index(drop=True)


def add_peer_stats(kpi: pd.DataFrame, panel: pd.DataFrame, metrics_cfg: dict | None = None) -> pd.DataFrame:
    """分析対象系列（use_for_analysis）について、比較グループ中央値・偏差・外れ値フラグを付ける。"""
    cfg = metrics_cfg or load_metrics()
    zt = cfg.get("outlier", {}).get("z_threshold", 4.0)
    im = cfg.get("outlier", {}).get("iqr_multiplier", 3.0)
    attrs = panel[SERIES + ["fiscal_year", "peer_group", "use_for_analysis"]].drop_duplicates(SERIES + ["fiscal_year"])
    k = kpi.merge(attrs, on=SERIES + ["fiscal_year"], how="left")
    base = k[k["use_for_analysis"].fillna(False).astype(bool)]
    grp = base.groupby(["scope", "metric_id", "fiscal_year"])["value"]
    stats = pd.DataFrame({"cs_mean": grp.mean(), "cs_std": grp.std(), "q1": grp.quantile(0.25),
                          "q3": grp.quantile(0.75)}).reset_index()
    peer = (base.groupby(["scope", "metric_id", "fiscal_year", "peer_group"])["value"].median()
            .rename("peer_median").reset_index())
    k = k.merge(stats, on=["scope", "metric_id", "fiscal_year"], how="left")
    k = k.merge(peer, on=["scope", "metric_id", "fiscal_year", "peer_group"], how="left")
    k["deviation_from_peer"] = k["value"] - k["peer_median"]
    z = (k["value"] - k["cs_mean"]) / k["cs_std"]
    iqr = k["q3"] - k["q1"]
    k["is_outlier"] = (z.abs() > zt) | (k["value"] < k["q1"] - im * iqr) | (k["value"] > k["q3"] + im * iqr)
    k["is_outlier"] = k["is_outlier"].fillna(False)
    return k.drop(columns=["cs_mean", "cs_std", "q1", "q3"])


def kpi_wide(kpi: pd.DataFrame, keys: list[str] = SERIES) -> pd.DataFrame:
    """KPI を横持ち（行=系列×年度、列=KPI）にする。"""
    w = kpi.pivot_table(index=keys + ["fiscal_year"], columns="metric_id", values="value", aggfunc="first")
    w.columns.name = None
    return w.reset_index()


def dim_metric(metrics_cfg: dict | None = None) -> pd.DataFrame:
    """dim_metric テーブル（要件 6.2）。"""
    cfg = (metrics_cfg or load_metrics())["metrics"]
    rows = []
    for mid, m in cfg.items():
        typ = m.get("type", "ratio")
        if typ == "ratio":
            num = " + ".join(m["numerator"]).replace("+ -", "- ")
            den = " + ".join(m["denominator"]).replace("+ -", "- ")
            formula = f"({num}) / " + (f"avg({den})" if m.get("denominator_avg") else f"({den})")
        elif typ == "growth":
            formula, num, den = f"{m['item']}_t / {m['item']}_(t-1) - 1", m["item"], m["item"]
        elif typ == "log":
            formula, num, den = f"ln({m['item']})", m["item"], ""
        else:
            formula, num, den = m["item"], m["item"], ""
        rows.append({"metric_id": mid, "metric_name": m.get("name"), "category": m.get("category"),
                     "unit": m.get("unit"), "formula": formula, "numerator_ids": num,
                     "denominator_ids": den, "avg_method": "期首期末平均" if m.get("denominator_avg") else "期末",
                     "fallback": ", ".join(m.get("numerator_fallback", []) or []), "note": m.get("note")})
    return pd.DataFrame(rows)
