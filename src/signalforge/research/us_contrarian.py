"""前日のS&P500に対する1321日中の逆張り（事前登録）。

根拠: Iwanaga, "An empirical study of the contrarian strategy against US equities in the Japanese market",
Journal of Investment Strategies 12(2), 2023（前日S&P500が上昇なら日本の株価指数先物の翌日日中は下落しやすい。
日本固有の「異常夜間リターン」を加えると改善）。論文は先物、ここでは1321の寄り・引けで代用する。

事前登録（結果を見る前に固定）
- 期間: 2015-07-09〜（1321ローカルキャッシュ）。前半〜2020-12-31／後半2021-01-01〜
- シグナル: 日本の営業日 t に対し、日付が t より前で最も新しいS&P500（^GSPC）の終値→終値リターン
- U1_ls        : 日中のみ。S&P上昇→寄りで空売り・引けで買戻し、下落→寄りで買い・引けで売り（夜間は持たない）
- U2_long_only : 日中のみ。S&P下落日だけ寄りで買い・引けで売り
- U3_hold_skip : 買い持ち。ただしS&P上昇日は寄りで売り・引けで買い戻す
- U4_abnormal  : 買い持ち。ただし異常夜間リターン（寄りギャップ − β×S&Pリターン、βは過去252日の回帰で前日まで）
                 がプラスの日は寄りで売り・引けで買い戻す
- コスト: 手数料0円＋片道スリッページ 0.02%/0.04%/0.08%。空売りの貸株料は日計りのため0とする
- 合格基準は index_anomalies と同じ（年率・前後半とも買い持ち超え、コスト2倍でも超え、最大DD悪化5pt以内）
本検証は研究目的で、投資助言ではありません。
"""
from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from signalforge.data.cache import ParquetCache
from signalforge.research import index_anomalies as ia

VARIANTS = ("U1_ls", "U2_long_only", "U3_hold_skip", "U4_abnormal")
BETA_WINDOW = 252


def load_spx() -> pd.Series:
    df = ParquetCache().load("^GSPC", "1d")
    if df is None or df.empty:
        raise SystemExit("^GSPC not in cache")
    idx = pd.DatetimeIndex(df.index)
    df.index = idx.tz_convert("UTC").tz_localize(None) if idx.tz is not None else idx
    return df["close"].astype(float).sort_index()


def prior_us_return(jp_index: pd.DatetimeIndex, spx_close: pd.Series) -> pd.Series:
    """For each JP session, the latest S&P close-to-close return dated strictly before it."""
    ret = spx_close.pct_change().dropna()
    pos = np.searchsorted(ret.index.values, jp_index.values, side="left") - 1
    vals = np.where(pos >= 0, ret.to_numpy()[np.clip(pos, 0, None)], np.nan)
    return pd.Series(vals, index=jp_index)


def abnormal_overnight(df: pd.DataFrame, us: pd.Series) -> pd.Series:
    gap = df["open"] / df["close"].shift(1) - 1.0
    x, y = us, gap
    # rolling beta using data up to the previous session only
    cov = (x * y).rolling(BETA_WINDOW).mean() - x.rolling(BETA_WINDOW).mean() * y.rolling(BETA_WINDOW).mean()
    var = x.rolling(BETA_WINDOW).var(ddof=0)
    beta = (cov / var).shift(1)
    return gap - beta * x


def exposures(df: pd.DataFrame, us: pd.Series, variant: str) -> ia.Exposure:
    n = len(df)
    up = (us > 0).to_numpy()
    down = (us < 0).to_numpy()
    if variant == "U1_ls":
        return ia.Exposure(np.zeros(n), np.where(up, -1.0, np.where(down, 1.0, 0.0)))
    if variant == "U2_long_only":
        return ia.Exposure(np.zeros(n), np.where(down, 1.0, 0.0))
    if variant == "U3_hold_skip":
        return ia.Exposure(np.ones(n), np.where(up, 0.0, 1.0))
    if variant == "U4_abnormal":
        ab = abnormal_overnight(df, us).to_numpy()
        return ia.Exposure(np.ones(n), np.where(np.nan_to_num(ab, nan=-1.0) > 0, 0.0, 1.0))
    raise ValueError(variant)


def run(df: pd.DataFrame, spx: pd.Series, *, split: str = ia.SPLIT) -> dict[str, Any]:
    sp = pd.Timestamp(split)
    us = prior_us_return(df.index, spx)
    results: list[dict[str, Any]] = []
    by_key: dict[tuple[str, float], dict[str, Any]] = {}
    bh = ia.simulate(df, ia.exposures(df, "V1_buy_hold"), slippage=ia.SLIPPAGE_GRID[0])
    base = ia.metrics(bh, sp)
    results.append({"strategy": "V1_buy_hold", "slippage_one_way_pct": 0.02, **base})
    for v in VARIANTS:
        exp = exposures(df, us, v)
        for slip in ia.SLIPPAGE_GRID:
            m = {
                "strategy": v,
                "slippage_one_way_pct": round(slip * 100, 3),
                **ia.metrics(ia.simulate(df, exp, slippage=slip), sp),
                "avg_abs_exposure": round(float(np.mean((np.abs(exp.e_on) + np.abs(exp.e_id)) / 2)), 3),
            }
            results.append(m)
            by_key[(v, slip)] = m
    gates: dict[str, Any] = {}
    for v in VARIANTS:
        r, r2 = by_key[(v, ia.SLIPPAGE_GRID[0])], by_key[(v, ia.SLIPPAGE_GRID[1])]
        g = {
            "1_cagr_beats_buy_hold": bool(r["cagr_pct"] > base["cagr_pct"]),
            "2_both_halves_beat_buy_hold": bool(
                r["first_half_cagr_pct"] > base["first_half_cagr_pct"]
                and r["second_half_cagr_pct"] > base["second_half_cagr_pct"]
            ),
            "3_beats_at_2x_slippage": bool(r2["cagr_pct"] > base["cagr_pct"]),
            "4_max_dd_within_5pt": bool(r["max_dd_pct"] >= base["max_dd_pct"] - 5.0),
        }
        gates[v] = {"gates": g, "passed": bool(all(g.values()))}
    # Diagnostics: mean intraday return conditional on the US sign (no costs).
    intra = df["close"] / df["open"] - 1.0
    diag = {
        "intraday_mean_pct_after_us_up": round(float(intra[us > 0].mean() * 100), 4),
        "intraday_mean_pct_after_us_down": round(float(intra[us < 0].mean() * 100), 4),
        "n_us_up": int((us > 0).sum()),
        "n_us_down": int((us < 0).sum()),
    }
    return {
        "schema_version": 1,
        "generated_at": datetime.now(UTC).isoformat(),
        "method": {"period": f"{df.index[0].date()}〜{df.index[-1].date()}", "split": split, "doc": __doc__},
        "diagnostics": diag,
        "results": results,
        "gates": gates,
        "disclaimer": "本検証は研究目的で、投資助言ではありません。",
    }


def main() -> None:
    ap = argparse.ArgumentParser(description="US-prior-day contrarian on 1321 intraday")
    ap.add_argument("--output", type=Path, default=Path("data/published/us_contrarian_verification.json"))
    args = ap.parse_args()
    doc = run(ia.load_1321(), load_spx())
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(doc, ensure_ascii=False, indent=2, default=ia._json_default) + "\n", encoding="utf-8")
    print(json.dumps(doc["diagnostics"], ensure_ascii=False))
    for r in doc["results"]:
        print(
            f"{r['strategy']:<14} slip {r['slippage_one_way_pct']:.2f}%  CAGR {r['cagr_pct']:+6.2f}%  "
            f"H1 {r['first_half_cagr_pct']:+6.2f}%  H2 {r['second_half_cagr_pct']:+6.2f}%  "
            f"Sharpe {r['sharpe']:.2f}  PF(日次) {r.get('profit_factor_daily')}  DD {r['max_dd_pct']:.1f}%"
        )
    print(json.dumps(doc["gates"], ensure_ascii=False))


if __name__ == "__main__":
    main()
