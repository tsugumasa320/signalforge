"""LightGBM による銘柄ランキング（JPX Kaggle 型）のウォークフォワード検証（事前登録）。

事前登録（結果を見る前に固定）
- ユニバース・約定・資金・コストは xsec_batch と同じ（国内普通株・月次の売買代金上位300・翌日始値・100株・最大5銘柄）
- 特徴量（終値時点で既知・日ごとにユニバース内で順位を0〜1に正規化）:
  1/5/20/60日リターン、20日ボラ、当日の日中リターン、当日の夜間リターン、25日乖離、52週高値からの距離、
  20日平均売買代金（対数）、出来高/20日平均
- 目的変数: M1=翌日始値→5営業日後終値のリターン、M2=翌日始値→20営業日後終値のリターン（いずれも日ごとの順位）
- 学習: 予測する年の前年末から目的変数の期間＋5営業日を空け、それ以前（2010年〜）の全データで毎年学習し直す
- モデル: LGBMRegressor(n_estimators=300, learning_rate=0.03, num_leaves=31, min_child_samples=500,
  subsample=0.8, subsample_freq=1, colsample_bytree=0.8, random_state=0)
- 売買: M1=予測上位を買い5営業日保有（毎日空き枠を補充）、M2=月末に予測上位5を買い21営業日保有
- 合格基準は xsec_batch と同じ5つ。参考として年ごとの情報係数（予測と実績の順位相関）を出す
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

from signalforge.research import bnf_kairi_flat as base
from signalforge.research import index_anomalies as ia
from signalforge.research import xsec_batch as xb

FEATURES = ("r1", "r5", "r20", "r60", "vol20", "intra1", "overnight1", "kairi25", "dist52h", "log_turnover20", "vol_ratio")
TARGETS = {"M1_rank_5d": (5, "hold5"), "M2_rank_20d": (20, "monthly")}
TRAIN_START = "2010-01-01"
PARAMS = {"n_estimators": 300, "learning_rate": 0.03, "num_leaves": 31, "min_child_samples": 500,
          "subsample": 0.8, "subsample_freq": 1, "colsample_bytree": 0.8, "random_state": 0, "verbose": -1}


def _shift(x: np.ndarray, k: int) -> np.ndarray:
    out = np.full_like(x, np.nan)
    if k > 0:
        out[k:] = x[:-k]
    elif k < 0:
        out[:k] = x[-k:]
    return out


def _roll(x: np.ndarray, w: int, how: str) -> np.ndarray:
    df = pd.DataFrame(x).rolling(w, min_periods=w)
    return getattr(df, how)().to_numpy(dtype=np.float32)


def feature_cube(p: xb.Panel) -> dict[str, np.ndarray]:
    c, o, v = p.c, p.o, p.v
    prev = _shift(c, 1)
    ret1 = c / prev - 1
    f = {
        "r1": ret1,
        "r5": c / _shift(c, 5) - 1,
        "r20": c / _shift(c, 20) - 1,
        "r60": c / _shift(c, 60) - 1,
        "vol20": _roll(ret1, 20, "std"),
        "intra1": c / o - 1,
        "overnight1": o / prev - 1,
        "kairi25": c / _roll(c, 25, "mean") - 1,
        "dist52h": c / _roll(c, 252, "max") - 1,
        "log_turnover20": np.log(np.maximum(_roll(c * v, 20, "mean"), 1.0)),
        "vol_ratio": v / _roll(v, 20, "mean"),
    }
    out = {}
    for k, x in f.items():
        x = np.where(p.member, x, np.nan)
        out[k] = pd.DataFrame(x).rank(axis=1, pct=True).to_numpy(dtype=np.float32)
    return out


def target(p: xb.Panel, horizon: int) -> np.ndarray:
    fwd = _shift(p.c, -horizon) / _shift(p.o, -1) - 1
    fwd = np.where(p.member, fwd, np.nan)
    return pd.DataFrame(fwd).rank(axis=1, pct=True).to_numpy(dtype=np.float32)


def walk_forward(p: xb.Panel, feats: dict[str, np.ndarray], y: np.ndarray, horizon: int, years: list[int]) -> tuple[np.ndarray, dict[str, float]]:
    """Yearly re-fit on member rows only (long format keeps memory small)."""
    from lightgbm import LGBMRegressor

    ti, ji = np.nonzero(p.member)
    X = np.column_stack([feats[k][ti, ji] for k in FEATURES]).astype(np.float32)
    yl = y[ti, ji]
    pred = np.full(y.shape, np.nan, dtype=np.float32)
    ics: dict[str, float] = {}
    dates = p.cal
    t0 = int(np.searchsorted(dates.values, np.datetime64(pd.Timestamp(TRAIN_START))))
    finite_x = np.isfinite(X).all(axis=1)
    for yr in years:
        test_lo = int(np.searchsorted(dates.values, np.datetime64(pd.Timestamp(f"{yr}-01-01"))))
        test_hi = int(np.searchsorted(dates.values, np.datetime64(pd.Timestamp(f"{yr + 1}-01-01"))))
        train_hi = test_lo - horizon - 5
        if train_hi <= t0 + 250 or test_lo >= len(dates):
            continue
        tr = (ti >= t0) & (ti < train_hi) & finite_x & np.isfinite(yl)
        model = LGBMRegressor(**PARAMS)
        model.fit(X[tr], yl[tr])
        te = (ti >= test_lo) & (ti < test_hi) & finite_x
        if te.any():
            pred[ti[te], ji[te]] = model.predict(X[te])
        daily = []
        for t in range(test_lo, test_hi):
            a, b2 = pred[t], y[t]
            m = np.isfinite(a) & np.isfinite(b2)
            if m.sum() > 30:
                daily.append(pd.Series(a[m]).rank().corr(pd.Series(b2[m]).rank()))
        ics[str(yr)] = round(float(np.nanmean(daily)), 4) if daily else float("nan")
        del model
    return pred, ics


def run(frames: dict[str, pd.DataFrame], bench: pd.DataFrame, *, start: str = xb.START, split: str = xb.SPLIT) -> dict[str, Any]:
    cal = frames["7203.T"].index
    cal = cal[cal >= pd.Timestamp("2009-01-01")]
    members = base.build_pit_members(frames, cal, n=base.UNIVERSE_N)
    p = xb.Panel(frames, cal, members)
    frames.clear()  # release per-ticker frames; everything needed is in the panel
    feats = feature_cube(p)
    start_i = int(np.searchsorted(cal.values, np.datetime64(pd.Timestamp(start))))
    sp = pd.Timestamp(split)
    b = bench.loc[bench.index >= cal[start_i], "close"]
    bm = ia.metrics(xb.INITIAL_CASH * b / b.iloc[0], sp)
    years = list(range(pd.Timestamp(start).year, cal[-1].year + 1))
    results: list[dict[str, Any]] = [{"strategy": "1321_buy_hold", **bm}]
    gates: dict[str, Any] = {}
    ics_all: dict[str, Any] = {}
    for name, (h, rule) in TARGETS.items():
        y = target(p, h)
        pred, ics = walk_forward(p, feats, y, h, years)
        ics_all[name] = ics
        per = {}
        for slip in xb.SLIPPAGES:
            eq, trades = xb.simulate(p, pred, rule, start_i=start_i, slippage=slip)
            m = {"strategy": name, "slippage_one_way_pct": round(slip * 100, 3), **ia.metrics(eq, sp),
                 **ia.trade_stats([t["pnl"] for t in trades])}
            if slip == xb.SLIPPAGES[0]:
                by_t: dict[str, float] = {}
                for t in trades:
                    by_t[t["ticker"]] = by_t.get(t["ticker"], 0.0) + t["pnl"]
                top3 = [k for k, _ in sorted(by_t.items(), key=lambda kv: -kv[1])[:3]]
                ex, _ = xb.simulate(p, pred, rule, start_i=start_i, slippage=slip, exclude={p.col[t] for t in top3})
                m["ex_top3_cagr_pct"] = round(float(ia._cagr(ex)), 2)
            per[slip] = m
            results.append(m)
        r, r2 = per[xb.SLIPPAGES[0]], per[xb.SLIPPAGES[1]]
        g = {
            "1_cagr_beats_1321": bool(r["cagr_pct"] > bm["cagr_pct"]),
            "2_both_halves_beat_1321": bool(r["first_half_cagr_pct"] > bm["first_half_cagr_pct"]
                                            and r["second_half_cagr_pct"] > bm["second_half_cagr_pct"]),
            "3_beats_at_2x_slippage": bool(r2["cagr_pct"] > bm["cagr_pct"]),
            "4_max_dd_within_5pt": bool(r["max_dd_pct"] >= bm["max_dd_pct"] - 5.0),
            "5_ex_top3_beats_1321": bool(r["ex_top3_cagr_pct"] > bm["cagr_pct"]),
        }
        gates[name] = {"gates": g, "passed": bool(all(g.values()))}
    return {"schema_version": 1, "generated_at": datetime.now(UTC).isoformat(),
            "method": {"period": f"{cal[start_i].date()}〜{cal[-1].date()}", "split": split, "features": list(FEATURES),
                       "params": PARAMS, "doc": __doc__},
            "information_coefficient_by_year": ics_all, "results": results, "gates": gates,
            "disclaimer": "本検証は研究目的で、投資助言ではありません。"}


def main() -> None:
    ap = argparse.ArgumentParser(description="LightGBM walk-forward ranking (PIT base)")
    ap.add_argument("--output", type=Path, default=Path("data/published/ml_rank_verification.json"))
    args = ap.parse_args()
    raw = base.load_all_ohlcv()
    frames = {t: base.add_features(raw.pop(t))[["open", "high", "low", "close", "volume", "turnover_20"]] for t in list(raw)}
    stocks = xb.common_stock_tickers()
    if stocks:
        frames = {t: f for t, f in frames.items() if t in stocks or t == "7203.T"}
    doc = run(frames, ia.load_1321(xb.START))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(doc, ensure_ascii=False, indent=2, default=ia._json_default) + "\n", encoding="utf-8")
    print(json.dumps(doc["information_coefficient_by_year"], ensure_ascii=False))
    for r in doc["results"]:
        print(f"{r['strategy']:<14} slip {r.get('slippage_one_way_pct', 0):.2f}%  CAGR {r['cagr_pct']:+6.2f}%  "
              f"H1 {r['first_half_cagr_pct']:+6.2f}%  H2 {r['second_half_cagr_pct']:+6.2f}%  Sharpe {r['sharpe']:.2f}  "
              f"DD {r['max_dd_pct']:.1f}%  PF {r.get('profit_factor', r.get('profit_factor_daily'))}  "
              f"trades {r.get('trades', '')}  ex-top3 {r.get('ex_top3_cagr_pct', '')}")
    print(json.dumps({k: v["passed"] for k, v in doc["gates"].items()}))


if __name__ == "__main__":
    main()
