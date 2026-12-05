"""全検証案のイザナミ形式レポートを作る。

  uv run python scripts/izanami_report.py --part index   # 1321 の持ち方（取引なし・日次の項目だけ）
  uv run python scripts/izanami_report.py --part stocks  # 個別株 X1〜X6（取引一覧つき）
  uv run python scripts/izanami_report.py --part ml      # 機械学習 M1/M2（時間がかかる）
  uv run python scripts/izanami_report.py --merge        # 3つをまとめて data/published/izanami_reports.json へ

各案とも初期資金300万円・基準スリッページ（1321系 0.02%、個別株 0.05%）・手数料0円。
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from signalforge.research import calendar_leverage as cl
from signalforge.research import index_anomalies as ia
from signalforge.research import izanami_report as iz
from signalforge.research import us_contrarian as uc

OUT_DIR = ROOT / "out" / "izanami"
PUBLISHED = ROOT / "data" / "published" / "izanami_reports.json"
TRADE_LIST_FOR = {"X4_bnf_deep_kairi", "X5_low_price"}
NAMES = {
    "V1_buy_hold": "1321買い持ち（基準）",
    "V2_overnight": "夜間だけ保有",
    "V3_gap_fade": "上窓1%以上の日だけ日中を休む",
    "V4_turn_of_month": "月替りだけ保有",
    "V5_vol_managed": "ボラ管理（15%目標・最大1.5倍）",
    "U3_hold_skip": "買い持ち＋前日S&P上昇日は日中を休む",
    "C1_halloween": "ハロウィン（11〜4月だけ保有）",
    "C2_trend_lowvol_2x": "トレンドかつ低ボラ時は2倍",
    "C4_constant_1_5x": "常に1.5倍（比較用）",
    "X1_intraday_reversal": "日中リターン逆張り（5日保有）",
    "X2_highvol_1d_reversal": "高ボラ株の翌日反転",
    "X3_cis_momentum": "cis型順張り（3日保有）",
    "X4_bnf_deep_kairi": "BNF型・深い乖離（25日線−20%以下）",
    "X5_low_price": "低位株（月次）",
    "X6_residual_momentum": "残差モメンタム（月次）",
    "M1_rank_5d": "機械学習ランキング（5日先）",
    "M2_rank_20d": "機械学習ランキング（20日先・月次）",
}


def log(msg: str) -> None:
    print(f"[{datetime.now(UTC):%H:%M:%S}] {msg}", flush=True)


def part_index() -> dict:
    df = ia.load_1321()
    out = {}
    for v in ia.VARIANTS:
        out[v] = iz.report(ia.simulate(df, ia.exposures(df, v), slippage=0.0002), None, initial=3_000_000.0)
    us = uc.prior_us_return(df.index, uc.load_spx())
    out["U3_hold_skip"] = iz.report(ia.simulate(df, uc.exposures(df, us, "U3_hold_skip"), slippage=0.0002), None, initial=3_000_000.0)
    for v in ("C1_halloween", "C2_trend_lowvol_2x", "C4_constant_1_5x"):
        out[v] = iz.report(ia.simulate(df, cl.exposures(df, v), slippage=0.0002), None, initial=3_000_000.0)
    return out


def _panel():
    from signalforge.research import bnf_kairi_flat as base
    from signalforge.research import xsec_batch as xb

    raw = base.load_all_ohlcv()
    stocks = xb.common_stock_tickers()
    frames = {}
    for t in list(raw):
        f = raw.pop(t)
        if stocks is None or t in stocks or t == "7203.T":
            frames[t] = base.add_features(f)[["open", "high", "low", "close", "volume", "turnover_20"]]
    cal = frames["7203.T"].index
    cal = cal[cal >= pd.Timestamp("2009-01-01")]
    members = base.build_pit_members(frames, cal, n=300)
    p = xb.Panel(frames, cal, members)
    frames.clear()
    si = int(np.searchsorted(cal.values, np.datetime64(pd.Timestamp(xb.START))))
    return p, si


def part_stocks() -> dict:
    from signalforge.research import xsec_batch as xb

    p, si = _panel()
    out = {}
    for v in xb.VARIANTS:
        log(v)
        sc, rule = xb.scores(p, v)
        eq, trades = xb.simulate(p, sc, rule, start_i=si, slippage=0.0005)
        out[v] = iz.report(eq, trades, initial=xb.INITIAL_CASH, cal=p.cal, include_trades=v in TRADE_LIST_FOR)
    return out


def part_ml() -> dict:
    from signalforge.research import ml_rank as mr
    from signalforge.research import xsec_batch as xb

    p, si = _panel()
    feats = mr.feature_cube(p)
    out = {}
    for name, (h, rule) in mr.TARGETS.items():
        log(name)
        pred, _ = mr.walk_forward(p, feats, mr.target(p, h), h, list(range(2015, p.cal[-1].year + 1)))
        eq, trades = xb.simulate(p, pred, rule, start_i=si, slippage=0.0005)
        out[name] = iz.report(eq, trades, initial=xb.INITIAL_CASH, cal=p.cal)
    return out


def merge() -> dict:
    strategies = {}
    for part in ("index", "stocks", "ml"):
        f = OUT_DIR / f"{part}.json"
        if f.exists():
            strategies.update(json.loads(f.read_text()))
    order = [k for k in NAMES if k in strategies]
    return {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "assumptions": "初期資金300万円・手数料0円・片道スリッページ 1321系0.02%／個別株0.05%。取引は手仕舞い日の年に計上。",
        "summary_labels": [list(x) for x in iz.SUMMARY_LABELS],
        "names": {k: NAMES[k] for k in order},
        "strategies": {k: strategies[k] for k in order},
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--part", choices=("index", "stocks", "ml"))
    ap.add_argument("--merge", action="store_true")
    a = ap.parse_args()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    if a.part:
        res = {"index": part_index, "stocks": part_stocks, "ml": part_ml}[a.part]()
        (OUT_DIR / f"{a.part}.json").write_text(json.dumps(res, ensure_ascii=False, default=ia._json_default))
        log(f"wrote {a.part}: {list(res)}")
    if a.merge:
        PUBLISHED.write_text(json.dumps(merge(), ensure_ascii=False, indent=1, default=ia._json_default) + "\n")
        log(f"wrote {PUBLISHED}")


if __name__ == "__main__":
    main()
