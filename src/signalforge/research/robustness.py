"""ロバスト性（頑健性）の評価基準（2026-12-05 制定、結果を見る前に固定）。3項目すべて満たしたら「ロバスト」。

① 過剰最適化の確率 PBO < 0.5
   Bailey, Borwein, López de Prado, Zhu (2017) "The Probability of Backtest Overfitting",
   Journal of Computational Finance 20(4)。条件をずらした全組み合わせの日次損益を16ブロックに分け、
   半分の期間で一番良かった組み合わせが、残り半分の期間で中央値以下になる割合（CSCV）。
   0.5 はでたらめに選んだのと同じで、それ以上なら「選んだ設定は選ばなかった設定より悪くなりやすい」＝過去に合わせすぎ。
② 試行回数で割り引いたシャープレシオ DSR ≥ 0.95
   Bailey & López de Prado (2014) "The Deflated Sharpe Ratio", Journal of Portfolio Management 40(5)。
   これまでに試した戦略の数（N）と、損益の歪み・裾の厚さを考えても「本当のSharpeが0より大きい」確率。
   0.95 は通常の統計の信頼度。N は記録している試行の総数（多めに数える）。
③ 損益分岐コスト ≥ 片道0.3%
   期待値が0になる片道コスト。これは文献の基準ではなく、実際の売買コストの見積もり
   （小型株で1回100万円を売買すると片道0.2〜0.3%程度は値段が動きうる）。

条件をずらした成績の表（台地か山か）は、判定には使わず説明として載せる。
"""
from __future__ import annotations

import itertools
import math
from statistics import NormalDist
from typing import Any

import numpy as np

THRESHOLDS = {"pbo": 0.5, "dsr": 0.95, "breakeven_cost": 0.003}
LABELS = {
    "pbo": "① 過剰最適化の確率（PBO）",
    "dsr": "② 試行回数で割り引いたSharpe（DSR）",
    "breakeven_cost": "③ 損益分岐コスト（片道）",
}
EULER = 0.5772156649
_N = NormalDist()


def pbo_cscv(pnl: np.ndarray, blocks: int = 16) -> dict[str, Any]:
    """pnl: 日数×組み合わせ数 の日次損益。CSCV で PBO を出す（区間のSharpeで選ぶ）。"""
    t, n = pnl.shape
    if n < 2 or t < blocks * 5:
        return {"pbo": None}
    edges = np.linspace(0, t, blocks + 1).astype(int)
    s1 = np.array([pnl[a:b].sum(0) for a, b in itertools.pairwise(edges)])
    s2 = np.array([(pnl[a:b] ** 2).sum(0) for a, b in itertools.pairwise(edges)])
    cnt = np.diff(edges)

    def sharpe(m: np.ndarray) -> np.ndarray:
        c = cnt[m].sum()
        mu = s1[m].sum(0) / c
        var = s2[m].sum(0) / c - mu**2
        return mu / np.sqrt(np.maximum(var, 1e-18))

    below, losses, logits = 0, 0, []
    combos = list(itertools.combinations(range(blocks), blocks // 2))
    for is_idx in combos:
        mask = np.zeros(blocks, dtype=bool)
        mask[list(is_idx)] = True
        is_sr, oos_sr = sharpe(mask), sharpe(~mask)
        best = int(np.argmax(is_sr))
        rank = (oos_sr < oos_sr[best]).sum() + 1  # 1=最下位, n=最上位
        w = rank / (n + 1)
        logits.append(math.log(w / (1 - w)))
        below += int(w <= 0.5)
        losses += int(oos_sr[best] <= 0)
    # prob_loss: 同じ論文の「損失確率」。選んだ設定が残り半分の期間で損失（Sharpe≦0）になる割合（説明用）
    return {"pbo": round(below / len(combos), 3), "prob_loss": round(losses / len(combos), 3),
            "combinations": len(combos), "median_logit": round(float(np.median(logits)), 3)}


def deflated_sharpe(pnl: np.ndarray, n_trials: int, trial_sharpes: list[float]) -> dict[str, Any]:
    """pnl: 基本設定の日次損益。trial_sharpes: これまでの試行の日次Sharpe（年率でない）。"""
    x = np.asarray(pnl, dtype=float)
    x = x[np.isfinite(x)]
    if len(x) < 30 or x.std() == 0:
        return {"dsr": None}
    sr = float(x.mean() / x.std())
    z0 = (x - x.mean()) / x.std()
    g3, g4 = float((z0**3).mean()), float((z0**4).mean())
    v = float(np.var(trial_sharpes)) if len(trial_sharpes) > 1 else 0.0
    n = max(2, n_trials)
    sr0 = math.sqrt(v) * ((1 - EULER) * _N.inv_cdf(1 - 1 / n) + EULER * _N.inv_cdf(1 - 1 / (n * math.e)))
    denom = math.sqrt(max(1e-12, 1 - g3 * sr + (g4 - 1) / 4 * sr**2))
    z = (sr - sr0) * math.sqrt(len(x) - 1) / denom
    return {"dsr": round(float(_N.cdf(z)), 4), "sharpe_daily": round(sr, 4), "sharpe_annual": round(sr * math.sqrt(252), 3),
            "sr0_annual": round(sr0 * math.sqrt(252), 3), "skew": round(g3, 2), "kurtosis": round(g4, 2), "n_trials": n, "days": len(x)}


def breakeven_cost(exp_a: float, exp_b: float, slip_a: float, slip_b: float) -> float | None:
    """2つのコストでの期待値から、期待値が0になる片道コストを直線で求める。"""
    if exp_a is None or exp_b is None or slip_b == slip_a:
        return None
    slope = (exp_b - exp_a) / (slip_b - slip_a)
    if slope >= 0:
        return math.inf
    return slip_a - exp_a / slope


def ok_both_halves(h: dict[str, Any]) -> bool:
    return (h.get("h1", {}).get("expectancy_pct") or -1) > 0 and (h.get("h2", {}).get("expectancy_pct") or -1) > 0


def evaluate(pbo: dict[str, Any], dsr: dict[str, Any], be: float | None) -> dict[str, Any]:
    values = {"pbo": pbo.get("pbo"), "dsr": dsr.get("dsr"),
              "breakeven_cost": None if be is None else (round(be, 5) if math.isfinite(be) else 1.0)}
    checks = {
        "pbo": bool(values["pbo"] is not None and values["pbo"] < THRESHOLDS["pbo"]),
        "dsr": bool(values["dsr"] is not None and values["dsr"] >= THRESHOLDS["dsr"]),
        "breakeven_cost": bool(values["breakeven_cost"] is not None and values["breakeven_cost"] >= THRESHOLDS["breakeven_cost"]),
    }
    return {"values": values, "checks": checks, "robust": bool(all(checks.values())), "thresholds": THRESHOLDS,
            "pbo_detail": pbo, "dsr_detail": dsr}


def year_stats(trades: list[dict[str, Any]], cal) -> list[dict[str, Any]]:
    """年ごとの取引数と期待値（説明用）。"""
    by: dict[int, list[float]] = {}
    for t in trades:
        by.setdefault(cal[t["exit_i"]].year, []).append(t["ret"])
    return [{"year": y, "trades": len(v), "expectancy_pct": round(float(np.mean(v)), 5)} for y, v in sorted(by.items())]


def ex_top_expectancy(rets: list[float], share: float = 0.01) -> float | None:
    """利益の大きい上位 share の取引を除いた期待値（説明用）。"""
    if not rets:
        return None
    r = np.sort(np.asarray(rets))
    k = math.ceil(len(r) * share)
    rest = r[:-k] if k < len(r) else r[:0]
    return round(float(rest.mean()), 5) if len(rest) else None


def capm_alpha(r: np.ndarray, b: np.ndarray, lags: int = 5, periods: int = 245) -> dict[str, Any]:
    """日次リターン r を指数の日次リターン b に回帰し、α（年率）とそのt値（Newey-West、lags日）を出す（2026-12-05 追加）。
    r が NaN の日（ポジションなし）は除く。t≥3.0 を基準にする（Harvey, Liu & Zhu 2016, RFS）。"""
    r = np.asarray(r, dtype=float)
    b = np.asarray(b, dtype=float)
    ok = np.isfinite(r) & np.isfinite(b)
    r, b = r[ok], b[ok]
    n = len(r)
    if n < 60 or b.std() == 0:
        return {"alpha_annual": None, "t": None, "beta": None, "days": n}
    x = np.column_stack([np.ones(n), b])
    xtx_inv = np.linalg.inv(x.T @ x)
    coef = xtx_inv @ x.T @ r
    e = r - x @ coef
    xe = x * e[:, None]
    s = xe.T @ xe
    for k in range(1, lags + 1):
        w = 1 - k / (lags + 1)
        g = xe[k:].T @ xe[:-k]
        s += w * (g + g.T)
    cov = xtx_inv @ s @ xtx_inv
    se = math.sqrt(max(cov[0, 0], 1e-30))
    return {"alpha_annual": round(float(coef[0] * periods), 4), "t": round(float(coef[0] / se), 2),
            "beta": round(float(coef[1]), 3), "days": n}


def sharpe_stats(r: np.ndarray) -> dict[str, Any] | None:
    """DSR を後でまとめて計算するための日次 Sharpe と歪度・尖度。"""
    x = np.asarray(r, dtype=float)
    x = x[np.isfinite(x)]
    if len(x) < 30 or x.std() == 0:
        return None
    z = (x - x.mean()) / x.std()
    return {"sr": float(x.mean() / x.std()), "g3": float((z**3).mean()), "g4": float((z**4).mean()), "n": len(x)}


def dsr_from_stats(st: dict[str, Any], n_trials: int, trial_srs: list[float]) -> float | None:
    """sharpe_stats の結果から Deflated Sharpe Ratio（Bailey & López de Prado 2014）を出す。"""
    if not st:
        return None
    sr, g3, g4, n = st["sr"], st["g3"], st["g4"], st["n"]
    v = float(np.var(trial_srs)) if len(trial_srs) > 1 else 0.0
    nt = max(2, n_trials)
    sr0 = math.sqrt(v) * ((1 - EULER) * _N.inv_cdf(1 - 1 / nt) + EULER * _N.inv_cdf(1 - 1 / (nt * math.e)))
    denom = math.sqrt(max(1e-12, 1 - g3 * sr + (g4 - 1) / 4 * sr**2))
    return round(float(_N.cdf((sr - sr0) * math.sqrt(n - 1) / denom)), 4)
