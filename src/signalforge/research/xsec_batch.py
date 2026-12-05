"""個別株の短期・月次アイデアを共通土台で一括検証（事前登録）。

共通土台（bnf_kairi_flat / lowvol_pit と同じ「正しい方法」）
- ユニバース: 国内普通株（config/forward/universe.json。ETF・ETN・REITを除く）のうち、
  月末ごとに過去20営業日の売買代金平均で上位300（as-of）
- シグナルは当日終値まで、約定は翌営業日始値。100株単位・最大5銘柄・1銘柄20%・資金300万円
- 手数料0円＋片道スリッページ 0.05%（基準）/0.10%（2倍）
- 期間 2015-07-09〜（1321の比較可能期間）。前半〜2020-12-31／後半2021-01-01〜
- 比較: 1321 ローカル調整後終値の買い持ち

バリアント（結果を見る前に固定）
- X1_intraday_reversal : 直近5日の日中リターン（終値/始値−1）の合計が最も低い順。5営業日保有（Miwa の短期リバーサル分解）
- X2_highvol_1d_reversal: 過去20日ボラ上位20%の中で当日リターンが最も低い順。翌日の寄りで買い同日引けで売り（botter 報告）
- X3_cis_momentum      : 出来高が20日平均の2倍以上・終値が当日高値の98%以上の銘柄で当日リターンが最も高い順。3営業日保有（cis の順張り）
- X4_bnf_deep_kairi    : 終値が25日移動平均の80%以下（乖離率−20%以下）。乖離が深い順。終値が25日線を回復したら翌寄りで売り、最大10営業日
- X5_low_price         : 月末に株価が低い順（100円以上）。21営業日保有
- X6_residual_momentum : 月末に、ユニバース等ウェイト平均に対する残差の12-1か月累積÷残差の標準偏差が高い順。21営業日保有
合格基準（すべて必要）: 全期間年率>1321、前後半とも>1321、スリッページ2倍でも年率>1321、最大DD悪化5pt以内、
実現益上位3銘柄を除外しても年率>1321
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

from signalforge.research import bnf_kairi_flat as base
from signalforge.research import index_anomalies as ia

START = "2016-12-01"  # 2026-12-05 直近10年に変更（以前は 2015-07-09〜）
SPLIT = "2021-01-01"
LOT = 100
INITIAL_CASH = 3_000_000.0
MAX_POS = 5
POS_PCT = 0.20
SLIPPAGES = (0.0005, 0.0010)
VARIANTS = (
    "X1_intraday_reversal",
    "X2_highvol_1d_reversal",
    "X3_cis_momentum",
    "X4_bnf_deep_kairi",
    "X5_low_price",
    "X6_residual_momentum",
)


class Panel:
    """Dates × tickers matrices for the union of PIT members."""

    def __init__(self, frames: dict[str, pd.DataFrame], cal: pd.DatetimeIndex, members: dict[pd.Timestamp, list[str]]):
        tickers = sorted({t for v in members.values() for t in v})
        self.tickers = tickers
        self.cal = cal
        self.col = {t: i for i, t in enumerate(tickers)}

        def mat(field: str) -> np.ndarray:
            return np.column_stack(
                [frames[t][field].reindex(cal).to_numpy(dtype=float) for t in tickers]
            ) if tickers else np.empty((len(cal), 0))

        self.o, self.h, self.l, self.c, self.v = (mat(f) for f in ("open", "high", "low", "close", "volume"))
        # membership mask: ticker in the PIT universe active on each date
        self.member = np.zeros_like(self.c, dtype=bool)
        keys = sorted(members)
        for i, d in enumerate(cal):
            k = [m for m in keys if m <= d]
            if not k:
                continue
            for t in members[k[-1]]:
                self.member[i, self.col[t]] = True


def _rolling_mean(x: np.ndarray, w: int) -> np.ndarray:
    return pd.DataFrame(x).rolling(w).mean().to_numpy()


def scores(p: Panel, variant: str) -> tuple[np.ndarray, str]:
    """Score matrix (higher = buy first; NaN = not eligible) and the exit rule name."""
    c, o, h, v = p.c, p.o, p.h, p.v
    ret = c / np.vstack([np.full((1, c.shape[1]), np.nan), c[:-1]]) - 1.0
    if variant == "X1_intraday_reversal":
        intra = c / o - 1.0
        s = -pd.DataFrame(intra).rolling(5).sum().to_numpy()
        return s, "hold5"
    if variant == "X2_highvol_1d_reversal":
        vol20 = pd.DataFrame(ret).rolling(20).std().to_numpy()
        thr = np.nanquantile(np.where(p.member, vol20, np.nan), 0.8, axis=1, keepdims=True)
        s = np.where(vol20 >= thr, -ret, np.nan)
        return s, "intraday1"
    if variant == "X3_cis_momentum":
        vavg = _rolling_mean(v, 20)
        prev_vavg = np.vstack([np.full((1, v.shape[1]), np.nan), vavg[:-1]])
        cond = (v >= 2.0 * prev_vavg) & (c >= 0.98 * h) & (ret > 0)
        return np.where(cond, ret, np.nan), "hold3"
    if variant == "X4_bnf_deep_kairi":
        sma = _rolling_mean(c, 25)
        k = c / sma - 1.0
        return np.where(k <= -0.20, -k, np.nan), "bnf"
    if variant == "X5_low_price":
        return np.where(c >= 100, -c, np.nan), "monthly"
    if variant == "X6_residual_momentum":
        mkt = np.nanmean(np.where(p.member, ret, np.nan), axis=1, keepdims=True)
        r = pd.DataFrame(ret)
        m = pd.Series(mkt[:, 0])
        cov = r.mul(m, axis=0).rolling(252).mean() - r.rolling(252).mean().mul(m.rolling(252).mean(), axis=0)
        beta = cov.div(m.rolling(252).var(ddof=0), axis=0)
        resid = r - beta.mul(m, axis=0)
        cum = resid.shift(21).rolling(231).sum()
        sd = resid.shift(21).rolling(231).std()
        return (cum / sd).to_numpy(), "monthly"
    raise ValueError(variant)


def simulate(
    p: Panel,
    score: np.ndarray,
    exit_rule: str,
    *,
    start_i: int,
    slippage: float,
    exclude: set[int] | None = None,
    hold_days: int | None = None,
    exit_sma: int = 25,
    max_pos: int = MAX_POS,
    pos_pct: float = POS_PCT,
    sweep: np.ndarray | None = None,
    sweep_slippage: float = 0.0002,
) -> tuple[pd.Series, list[dict[str, Any]]]:
    """Long-only simulator.

    sweep: 日次リターン（cal と同じ長さ）。与えると現金を毎日その資産（例: 1321）で運用したものとみなす。
    現金を株の買付に回す／売却代金を戻すたびに sweep_slippage を片道で払う。
    hold_days / exit_sma / max_pos / pos_pct は既定値なら従来と同じ動き。
    """
    exclude = exclude or set()
    MAX_POS_ = max_pos  # noqa: N806
    n = len(p.cal)
    month_end = np.zeros(n, dtype=bool)
    per = p.cal.to_period("M")
    month_end[:-1] = per[:-1] != per[1:]
    month_end[-1] = True
    sma25 = _rolling_mean(p.c, exit_sma) if exit_rule == "bnf" else None
    if hold_days is None:
        hold_days = {"hold5": 5, "hold3": 3, "intraday1": 0, "bnf": 10, "monthly": 21}[exit_rule]
    sw = 0.0 if sweep is None else sweep_slippage

    cash = INITIAL_CASH
    pos: dict[int, dict[str, Any]] = {}
    pending_buys: list[int] = []
    exit_next_open: set[int] = set()
    last_px = np.full(p.c.shape[1], np.nan)
    trades: list[dict[str, Any]] = []
    eq = np.full(n, np.nan)

    def mark(i: int) -> float:
        tot = cash
        for j, ps in pos.items():
            px = p.c[i, j]
            if math.isfinite(px):
                last_px[j] = px
            tot += ps["sh"] * (last_px[j] if math.isfinite(last_px[j]) else ps["entry"])
        return tot

    def close_pos(j: int, px: float, i: int) -> None:
        nonlocal cash
        ps = pos.pop(j)
        proceeds = ps["sh"] * px * (1 - slippage)
        cash += proceeds * (1 - sw)
        trades.append({
            "ticker": p.tickers[j], "entry_i": ps["i"], "exit_i": i, "pnl": proceeds - ps["cost"],
            "shares": ps["sh"], "entry_px": ps["entry"], "exit_px": px * (1 - slippage), "cost": ps["cost"],
        })

    for i in range(start_i, n):
        # open: conditional exits from yesterday's close
        for j in list(exit_next_open):
            if j in pos:
                px = p.o[i, j] if math.isfinite(p.o[i, j]) else last_px[j]
                close_pos(j, px, i)
        exit_next_open.clear()
        # open: entries
        if pending_buys:
            eq_open = mark(i - 1) if i > 0 else cash
            for j in pending_buys:
                if len(pos) >= MAX_POS_ or j in pos:
                    continue
                op, hi, lo = p.o[i, j], p.h[i, j], p.l[i, j]
                if not (math.isfinite(op) and op > 0) or (hi > 0 and abs(hi - lo) / hi < 1e-6):
                    continue
                fill = op * (1 + slippage)
                sh = int(min(cash / (1 + sw), eq_open * pos_pct) // (fill * LOT)) * LOT
                if sh < LOT:
                    continue
                cash -= sh * fill * (1 + sw)
                pos[j] = {"sh": sh, "entry": fill, "cost": sh * fill, "i": i}
            pending_buys = []
        # close: time exits and data-gap exits
        for j in list(pos):
            ps = pos[j]
            age = i - ps["i"]
            px = p.c[i, j]
            if not math.isfinite(px):
                if age >= hold_days + 5:
                    close_pos(j, last_px[j] if math.isfinite(last_px[j]) else ps["entry"], i)
                continue
            if exit_rule == "intraday1" or age >= hold_days:
                close_pos(j, px, i)
            elif exit_rule == "bnf" and math.isfinite(sma25[i, j]) and px >= sma25[i, j]:
                exit_next_open.add(j)
        if sweep is not None and i > start_i and math.isfinite(sweep[i]):
            cash *= 1.0 + sweep[i]
        eq[i] = mark(i)
        # close: new signals (monthly variants only at month end)
        if exit_rule == "monthly" and not month_end[i]:
            continue
        free = MAX_POS_ - len(pos) + len(exit_next_open)
        if free <= 0 or i + 1 >= n:
            continue
        row = np.where(p.member[i], score[i], np.nan)
        order = [j for j in np.argsort(-np.nan_to_num(row, nan=-np.inf)) if math.isfinite(row[j]) and j not in pos and j not in exclude]
        pending_buys = order[: free * 3]  # extra candidates in case some fail lot/price checks

    s = pd.Series(eq[start_i:], index=p.cal[start_i:]).dropna()
    return s, trades


def _metrics(eq: pd.Series, split: pd.Timestamp) -> dict[str, float]:
    return ia.metrics(eq, split)


def common_stock_tickers(path: Path = Path("config/forward/universe.json")) -> set[str] | None:
    """Domestic common stocks (excludes ETFs/ETNs/REITs). None if the list is unavailable."""
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return {str(s["ticker"]) for s in doc.get("stocks", []) if s.get("ticker")}


def run(
    frames: dict[str, pd.DataFrame],
    bench: pd.DataFrame,
    *,
    start: str = START,
    split: str = SPLIT,
    stocks_only: set[str] | None = None,
) -> dict[str, Any]:
    if stocks_only is not None:
        frames = {t: f for t, f in frames.items() if t in stocks_only or t == "7203.T"}
    cal = frames["7203.T"].index
    # >= 2 years of warm-up: residual momentum needs 252 + 231 + 21 sessions
    cal = cal[cal >= pd.Timestamp(start) - pd.Timedelta(days=1100)]
    members = base.build_pit_members(frames, cal, n=base.UNIVERSE_N)
    p = Panel(frames, cal, members)
    start_i = int(np.searchsorted(cal.values, np.datetime64(pd.Timestamp(start))))
    sp = pd.Timestamp(split)
    b = bench.loc[bench.index >= cal[start_i], "close"]
    b_eq = INITIAL_CASH * b / b.iloc[0]
    bm = _metrics(b_eq, sp)
    results: list[dict[str, Any]] = [{"strategy": "1321_buy_hold", **bm}]
    gates: dict[str, Any] = {}
    for v in VARIANTS:
        sc, rule = scores(p, v)
        per: dict[float, dict[str, Any]] = {}
        for slip in SLIPPAGES:
            eq, trades = simulate(p, sc, rule, start_i=start_i, slippage=slip)
            m = {"strategy": v, "slippage_one_way_pct": round(slip * 100, 3), **_metrics(eq, sp),
                 **ia.trade_stats([t["pnl"] for t in trades])}
            if slip == SLIPPAGES[0]:
                by_t: dict[str, float] = {}
                for t in trades:
                    by_t[t["ticker"]] = by_t.get(t["ticker"], 0.0) + t["pnl"]
                top3 = [k for k, _ in sorted(by_t.items(), key=lambda kv: -kv[1])[:3]]
                ex_eq, _ = simulate(p, sc, rule, start_i=start_i, slippage=slip, exclude={p.col[t] for t in top3})
                m["ex_top3_cagr_pct"] = round(float(ia._cagr(ex_eq)), 2)
                m["top3"] = top3
            per[slip] = m
            results.append(m)
        r, r2 = per[SLIPPAGES[0]], per[SLIPPAGES[1]]
        g = {
            "1_cagr_beats_1321": bool(r["cagr_pct"] > bm["cagr_pct"]),
            "2_both_halves_beat_1321": bool(
                r["first_half_cagr_pct"] > bm["first_half_cagr_pct"] and r["second_half_cagr_pct"] > bm["second_half_cagr_pct"]
            ),
            "3_beats_at_2x_slippage": bool(r2["cagr_pct"] > bm["cagr_pct"]),
            "4_max_dd_within_5pt": bool(r["max_dd_pct"] >= bm["max_dd_pct"] - 5.0),
            "5_ex_top3_beats_1321": bool(r["ex_top3_cagr_pct"] > bm["cagr_pct"]),
        }
        gates[v] = {"gates": g, "passed": bool(all(g.values()))}
    return {
        "schema_version": 1,
        "generated_at": datetime.now(UTC).isoformat(),
        "method": {"period": f"{cal[start_i].date()}〜{cal[-1].date()}", "split": split, "universe_tickers": len(p.tickers), "doc": __doc__},
        "results": results,
        "gates": gates,
        "disclaimer": "本検証は研究目的で、投資助言ではありません。",
    }


def main() -> None:
    ap = argparse.ArgumentParser(description="Batch test of cross-sectional stock ideas on the PIT base")
    ap.add_argument("--output", type=Path, default=Path("data/published/xsec_batch_verification.json"))
    args = ap.parse_args()
    print("Loading OHLCV cache…")
    raw = base.load_all_ohlcv()
    frames = {}
    for t in list(raw):
        frames[t] = base.add_features(raw.pop(t))[["open", "high", "low", "close", "volume", "turnover_20"]]
    print(f"  {len(frames)} tickers")
    stocks = common_stock_tickers()
    print(f"  common-stock filter: {'on' if stocks else 'off'}")
    doc = run(frames, ia.load_1321(START), stocks_only=stocks)
    doc["method"]["stocks_only"] = bool(stocks)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(doc, ensure_ascii=False, indent=2, default=ia._json_default) + "\n", encoding="utf-8")
    for r in doc["results"]:
        extra = (f"  PF {r.get('profit_factor')}  win {r.get('win_rate')}  trades {r.get('trades', 0)}  "
                 f"ex-top3 {r.get('ex_top3_cagr_pct', '')}") if "trades" in r else ""
        print(
            f"{r['strategy']:<24} slip {r.get('slippage_one_way_pct', 0):.2f}%  CAGR {r['cagr_pct']:+6.2f}%  "
            f"H1 {r['first_half_cagr_pct']:+6.2f}%  H2 {r['second_half_cagr_pct']:+6.2f}%  Sharpe {r['sharpe']:.2f}  "
            f"DD {r['max_dd_pct']:.1f}%{extra}"
        )
    print(json.dumps({k: v["passed"] for k, v in doc["gates"].items()}, ensure_ascii=False))


if __name__ == "__main__":
    main()
