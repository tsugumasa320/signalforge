"""1321のカレンダー・レバレッジ系アイデア（事前登録）。

根拠
- ハロウィン（10月末〜4月末だけ保有）: DZH調べ（マネックス経由）1996〜2024年で年率4.19%（通年保有2.31%）
- レバレッジは低ボラのトレンド局面で複利が有利、横ばい局面で不利（nk225-lab の1570理論値と実績の比較）
  1570の手元データは2021-04に異常値があり2026-10で止まっているため、1321の2倍保有（信用金利年3%）で代用する。

事前登録（結果を見る前に固定）
- 期間 2015-07-09〜（1321ローカル調整後）。前半〜2020-12-31／後半2021-01-01〜。判定・調整は引け
- C1_halloween          : 10月最終営業日の引け〜4月最終営業日の引けだけ1倍、それ以外は現金
- C2_trend_lowvol_2x    : 1321終値>200日平均 かつ 過去20日の年率ボラ<20% なら2倍、それ以外は1倍
- C3_trend_lowvol_2x_cash: 同条件なら2倍、それ以外は現金
- C4_constant_1_5x      : 常に1.5倍（C2のタイミングに価値があるかを見るための対照）
- コストは index_anomalies と同じ（片道0.02%/0.04%/0.08%、1倍超に年3%）。合格基準も同じ4つ
本検証は研究目的で、投資助言ではありません。
"""
from __future__ import annotations

import argparse
import json
import math
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from signalforge.research import index_anomalies as ia

VARIANTS = ("C1_halloween", "C2_trend_lowvol_2x", "C3_trend_lowvol_2x_cash", "C4_constant_1_5x")


def exposures(df: pd.DataFrame, variant: str) -> ia.Exposure:
    n = len(df)
    if variant == "C1_halloween":
        months = df.index.month
        per = df.index.to_period("M")
        last_of_month = np.r_[per[:-1] != per[1:], True]
        hold_after = np.zeros(n, dtype=bool)
        state = False
        for i in range(n):
            if last_of_month[i] and months[i] == 10:
                state = True
            elif last_of_month[i] and months[i] == 4:
                state = False
            hold_after[i] = state
        held = np.r_[0.0, hold_after[:-1].astype(float)]
        return ia.Exposure(held.copy(), held.copy())
    c = df["close"]
    trend = (c > c.rolling(200).mean()).to_numpy()
    vol = (c.pct_change().rolling(20).std() * math.sqrt(252)).to_numpy()
    calm = np.nan_to_num(vol, nan=1.0) < 0.20
    ok = trend & calm & ~np.isnan(c.rolling(200).mean().to_numpy())
    if variant == "C2_trend_lowvol_2x":
        after = np.where(ok, 2.0, 1.0)
    elif variant == "C3_trend_lowvol_2x_cash":
        after = np.where(ok, 2.0, 0.0)
    elif variant == "C4_constant_1_5x":
        after = np.full(n, 1.5)
    else:
        raise ValueError(variant)
    held = np.r_[0.0, after[:-1]]
    return ia.Exposure(held.copy(), held.copy())


def run(df: pd.DataFrame, *, split: str = ia.SPLIT) -> dict[str, Any]:
    sp = pd.Timestamp(split)
    base_eq = ia.simulate(df, ia.exposures(df, "V1_buy_hold"), slippage=ia.SLIPPAGE_GRID[0])
    base = ia.metrics(base_eq, sp)
    results: list[dict[str, Any]] = [{"strategy": "V1_buy_hold", "slippage_one_way_pct": 0.02, **base}]
    by: dict[tuple[str, float], dict[str, Any]] = {}
    for v in VARIANTS:
        exp = exposures(df, v)
        for slip in ia.SLIPPAGE_GRID:
            m = {"strategy": v, "slippage_one_way_pct": round(slip * 100, 3), **ia.metrics(ia.simulate(df, exp, slippage=slip), sp),
                 "avg_exposure": round(float(exp.e_id.mean()), 3)}
            results.append(m)
            by[(v, slip)] = m
    gates: dict[str, Any] = {}
    for v in VARIANTS:
        r, r2 = by[(v, ia.SLIPPAGE_GRID[0])], by[(v, ia.SLIPPAGE_GRID[1])]
        g = {
            "1_cagr_beats_buy_hold": bool(r["cagr_pct"] > base["cagr_pct"]),
            "2_both_halves_beat_buy_hold": bool(r["first_half_cagr_pct"] > base["first_half_cagr_pct"]
                                                and r["second_half_cagr_pct"] > base["second_half_cagr_pct"]),
            "3_beats_at_2x_slippage": bool(r2["cagr_pct"] > base["cagr_pct"]),
            "4_max_dd_within_5pt": bool(r["max_dd_pct"] >= base["max_dd_pct"] - 5.0),
        }
        gates[v] = {"gates": g, "passed": bool(all(g.values()))}
    return {"schema_version": 1, "generated_at": datetime.now(UTC).isoformat(),
            "method": {"period": f"{df.index[0].date()}〜{df.index[-1].date()}", "split": split, "doc": __doc__},
            "results": results, "gates": gates, "disclaimer": "本検証は研究目的で、投資助言ではありません。"}


def main() -> None:
    ap = argparse.ArgumentParser(description="1321 calendar / leverage ideas")
    ap.add_argument("--output", type=Path, default=Path("data/published/calendar_leverage_verification.json"))
    args = ap.parse_args()
    doc = run(ia.load_1321())
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(doc, ensure_ascii=False, indent=2, default=ia._json_default) + "\n", encoding="utf-8")
    for r in doc["results"]:
        print(f"{r['strategy']:<24} slip {r['slippage_one_way_pct']:.2f}%  CAGR {r['cagr_pct']:+6.2f}%  H1 {r['first_half_cagr_pct']:+6.2f}%  "
              f"H2 {r['second_half_cagr_pct']:+6.2f}%  Sharpe {r['sharpe']:.2f}  PF(日次) {r.get('profit_factor_daily')}  DD {r['max_dd_pct']:.1f}%  exp {r.get('avg_exposure', 1)}")
    print(json.dumps({k: v["passed"] for k, v in doc["gates"].items()}))


if __name__ == "__main__":
    main()
