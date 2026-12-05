"""DUKE第2ステージ・シグナル固定で時点ユニバース質フィルタを比較。

シグナルは forward_test.duke_candidates に準拠（財務なし）。
市場ベンチは Yahoo調整が壊れている1321の代わりに ^N225 を使用。
ポートフォリオは BNF質比較と同じ: 300万・最大5・20%・100株・手数料0・slip 0.05%。
手仕舞い: max(入口×0.9, ボックス安値)、+20%で建値ストップ。最大保有252日。

本検証は研究目的で、投資助言ではありません。
"""
from __future__ import annotations

import argparse
import json
import math
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import numpy as np
import pandas as pd

from signalforge.research import bnf_kairi_flat as core
from signalforge.research.bnf_universe_quality import (
    SCENARIOS,
    UniverseSpec,
    build_pit_members_filtered,
    load_sector_map,
)


def add_duke_features(df: pd.DataFrame, market_close: pd.Series) -> pd.DataFrame:
    out = df.copy()
    c = out["close"].astype(float)
    h = out["high"].astype(float)
    l = out["low"].astype(float)
    v = out["volume"].astype(float)
    out["sma50"] = c.rolling(50).mean()
    out["sma150"] = c.rolling(150).mean()
    out["sma200"] = c.rolling(200).mean()
    out["sma200_lag21"] = out["sma200"].shift(21)
    out["hi252_prior"] = h.rolling(252).max().shift(1)
    out["lo252"] = l.rolling(252).min()
    out["hi252"] = h.rolling(252).max()
    out["box_low"] = l.shift(1).rolling(60).min()
    out["hi20_prior"] = h.shift(1).rolling(20).max()
    out["box_high60"] = h.shift(1).rolling(60).max()
    out["vol_ratio_prior"] = (v / v.rolling(20).mean()).shift(1)
    out["ret30"] = c.pct_change(30, fill_method=None)
    m = market_close.reindex(out.index).ffill()
    out["mkt_ret30"] = m.pct_change(30, fill_method=None)
    out["rs30"] = out["ret30"] - out["mkt_ret30"]
    out["turnover"] = c * v
    out["turnover_20"] = out["turnover"].rolling(20).mean()
    return out


def compute_duke_signal(feat: pd.DataFrame) -> pd.Series:
    """Vectorized DUKE stage2+break checks (market regime applied separately)."""
    c = feat["close"].astype(float)
    o = feat["open"].astype(float)
    s50 = feat["sma50"]
    s150 = feat["sma150"]
    s200 = feat["sma200"]
    s200p = feat["sma200_lag21"]
    hi = feat["hi252_prior"]
    box = feat["box_low"]
    box_hi = feat["box_high60"]
    hi20 = feat["hi20_prior"]
    volr = feat["vol_ratio_prior"]
    rs = feat["rs30"]
    lo252 = feat["lo252"]
    hi252 = feat["hi252"]
    day_tv = c * feat["volume"].astype(float)
    box_range_ok = (box_hi - box) / c.replace(0, np.nan) <= 0.4
    return (
        (c > s150)
        & (s150 > s200)
        & (c > s200)
        & (s200 > s200p)
        & (s50 > s150)
        & (s50 > s200)
        & (c >= lo252 * 1.25)
        & (c >= hi252 * 0.75)
        & (c >= s50 * 0.9)
        & (rs > 0)
        & (c > hi)
        & (hi20 < hi)
        & box_range_ok.fillna(False)
        & (volr >= 1.5)
        & (c > o)
        & (day_tv >= 5e8)
    ).fillna(False)


def precompute_duke_signals(
    frames: dict[str, pd.DataFrame],
    market: pd.DataFrame,
) -> tuple[dict[str, pd.DataFrame], pd.Series]:
    mclose = market["close"].astype(float)
    m_sma200 = mclose.rolling(200).mean()
    market_bull = (mclose > m_sma200) & mclose.notna() & m_sma200.notna()

    out_frames: dict[str, pd.DataFrame] = {}
    n = len(frames)
    for i, (ticker, df) in enumerate(frames.items(), start=1):
        if ticker in ("1321.T", "1306.T"):
            continue
        feat = add_duke_features(df, mclose)
        feat["duke_signal"] = compute_duke_signal(feat)
        out_frames[ticker] = feat
        if i % 500 == 0:
            print(f"  features {i}/{n}")
    return out_frames, market_bull


def simulate_duke(
    frames: dict[str, pd.DataFrame],
    calendar: pd.DatetimeIndex,
    members: dict[pd.Timestamp, list[str]],
    market_bull: pd.Series,
    *,
    start: pd.Timestamp,
    end: pd.Timestamp,
    oos_start: pd.Timestamp,
    sector_map: dict[str, str],
    sector_limit: int,
    scenario_id: str,
) -> core.RunResult:
    cash = core.INITIAL_CASH
    positions: dict[str, core.Position] = {}
    pending_exit: dict[str, str] = {}
    trades: list[core.Trade] = []
    equity_rows: list[dict[str, Any]] = []
    breakeven: set[str] = set()
    cal = calendar[(calendar >= start) & (calendar <= end)]

    me_keys = sorted(members)
    me_ns = np.array([int(pd.Timestamp(k).value) for k in me_keys], dtype=np.int64) if me_keys else np.array([], dtype=np.int64)

    def univ_for(day: pd.Timestamp) -> set[str]:
        if len(me_keys) == 0:
            return set()
        j = int(np.searchsorted(me_ns, int(pd.Timestamp(day).value), side="right") - 1)
        if j < 0:
            return set()
        return set(members[me_keys[j]])

    def sector_count() -> dict[str, int]:
        counts: dict[str, int] = {}
        for t in positions:
            sec = sector_map.get(t, "")
            counts[sec] = counts.get(sec, 0) + 1
        return counts

    for i, day in enumerate(cal):
        univ = univ_for(day)
        bull = bool(market_bull.reindex([day]).fillna(False).iloc[0]) if day in market_bull.index else False

        for ticker, reason in list(pending_exit.items()):
            df = frames.get(ticker)
            if df is None or day not in df.index:
                continue
            exit_px = float(df.loc[day]["open"]) * (1 - core.SLIPPAGE)
            cash = core._close_position(positions, trades, cash, cal, ticker, day, exit_px, reason)
            pending_exit.pop(ticker, None)
            breakeven.discard(ticker)

        for ticker, pos in list(positions.items()):
            if ticker in pending_exit:
                continue
            df = frames.get(ticker)
            if df is None or day not in df.index:
                continue
            row = df.loc[day]
            open_px = float(row["open"])
            high = float(row["high"])
            low = float(row["low"])
            hold = i - pos.entry_i
            # trail to breakeven after +20%
            if ticker not in breakeven and high >= pos.entry_price * 1.2:
                pos.stop = max(pos.stop, pos.entry_price)
                breakeven.add(ticker)
            if low <= pos.stop:
                exit_px = min(open_px, pos.stop) * (1 - core.SLIPPAGE)
                cash = core._close_position(positions, trades, cash, cal, ticker, day, exit_px, "stop")
                breakeven.discard(ticker)
            elif hold >= 252:
                pending_exit[ticker] = "max_hold_next_open"

        if i > 0 and bull:
            prev = cal[i - 1]
            candidates: list[tuple[float, str, float, float]] = []  # turnover, ticker, open, box
            for ticker in univ:
                if ticker in positions or ticker in pending_exit:
                    continue
                df = frames.get(ticker)
                if df is None or prev not in df.index or day not in df.index:
                    continue
                prev_row = df.loc[prev]
                if not bool(prev_row.get("duke_signal", False)):
                    continue
                open_px = float(df.loc[day]["open"])
                if open_px <= 0 or not math.isfinite(open_px):
                    continue
                hi = float(df.loc[day]["high"])
                lo = float(df.loc[day]["low"])
                if hi > 0 and abs(hi - lo) / hi < 1e-6:
                    continue
                box = float(prev_row["box_low"])
                tv = float(prev_row["turnover"])
                candidates.append((tv, ticker, open_px, box))
            candidates.sort(reverse=True)  # higher turnover first (forward-like)
            equity_now = cash + sum(
                p.shares * float(frames[t].loc[day]["close"])
                for t, p in positions.items()
                if t in frames and day in frames[t].index
            )
            sec_counts = sector_count()
            for _tv, ticker, open_px, box in candidates:
                if len(positions) >= core.MAX_POS:
                    break
                if sector_limit > 0:
                    sec = sector_map.get(ticker, "")
                    if sec_counts.get(sec, 0) >= sector_limit:
                        continue
                budget = min(cash, equity_now * core.POS_PCT)
                fill = open_px * (1 + core.SLIPPAGE)
                shares = int(budget // (fill * core.LOT)) * core.LOT
                if shares < core.LOT:
                    continue
                cost = shares * fill
                if cost > cash + 1e-6:
                    continue
                cash -= cost
                stop = max(fill * 0.9, box if math.isfinite(box) else fill * 0.9)
                positions[ticker] = core.Position(
                    ticker=ticker,
                    shares=shares,
                    entry_price=fill,
                    entry_i=i,
                    stop=stop,
                    cost=cost,
                )
                if sector_limit > 0:
                    sec = sector_map.get(ticker, "")
                    sec_counts[sec] = sec_counts.get(sec, 0) + 1

        mark = cash + sum(
            p.shares * float(frames[t].loc[day]["close"])
            for t, p in positions.items()
            if t in frames and day in frames[t].index
        )
        equity_rows.append({"date": str(day.date()), "equity": mark})

    if len(cal):
        day = cal[-1]
        for ticker in list(positions):
            df = frames[ticker]
            px = float(df.loc[day]["close"]) * (1 - core.SLIPPAGE) if day in df.index else positions[ticker].entry_price
            cash = core._close_position(positions, trades, cash, cal, ticker, day, px, "forced_eod")
        if equity_rows:
            equity_rows[-1]["equity"] = cash

    eq = pd.Series({pd.Timestamp(r["date"]): float(r["equity"]) for r in equity_rows}).sort_index()
    pnls = [t.pnl_pct for t in trades]
    wins = [p for p in pnls if p > 0]
    oos = eq[eq.index >= oos_start]
    avg_univ = float(np.mean([len(v) for v in members.values()])) if members else 0.0
    return core.RunResult(
        strategy=scenario_id,
        start=str(eq.index[0].date()) if len(eq) else "",
        end=str(eq.index[-1].date()) if len(eq) else "",
        cagr_pct=core.cagr(eq),
        total_return_pct=(float(eq.iloc[-1] / eq.iloc[0]) - 1) * 100 if len(eq) else 0.0,
        sharpe=core.sharpe(eq),
        max_dd_pct=core.max_dd(eq),
        trades=len(trades),
        win_rate=(len(wins) / len(pnls)) if pnls else 0.0,
        expectancy_pct=(float(np.mean(pnls)) if pnls else 0.0),
        oos_sharpe=core.sharpe(oos) if len(oos) > 20 else 0.0,
        notes=[
            f"avg_universe_size={avg_univ:.1f}",
            f"sector_limit={sector_limit}",
            "signal=duke_stage2_no_fund",
            "market_bench=^N225",
            "exit=box_or_10pct_then_breakeven",
        ],
        equity=[{"date": str(k.date()), "equity": float(v)} for k, v in eq.items()],
    )


def run_comparison(
    *,
    start: str = "2008-01-04",
    end: str = "2026-11-30",
    oos_start: str = "2020-01-01",
    scenarios: list[UniverseSpec] | None = None,
    progress: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    log = progress or (lambda _m: None)
    log("Loading OHLCV…")
    raw = core.load_all_ohlcv(min_bars=300)
    if "7203.T" not in raw:
        raise SystemExit("7203.T missing")
    log(f"  {len(raw)} tickers")
    log("Nikkei market…")
    market = core.load_nikkei_close(start, (pd.Timestamp(end) + pd.Timedelta(days=5)).strftime("%Y-%m-%d"))
    log("DUKE features + signals…")
    frames, market_bull = precompute_duke_signals(raw, market)
    start_ts, end_ts, oos_ts = pd.Timestamp(start), pd.Timestamp(end), pd.Timestamp(oos_start)
    cal = raw["7203.T"].index
    cal = cal[(cal >= start_ts) & (cal <= end_ts)]
    # align market_bull to calendar
    market_bull = market_bull.reindex(cal).ffill().fillna(False)
    sector_map = load_sector_map()

    bh = core.simulate_buyhold(market, start=start_ts, end=end_ts, oos_start=oos_ts, label="nikkei225_hold_price")

    rows: list[dict[str, Any]] = []
    for spec in scenarios or SCENARIOS:
        log(f"Scenario {spec.id}…")
        members = build_pit_members_filtered(frames, cal, spec)
        res = simulate_duke(
            frames,
            cal,
            members,
            market_bull,
            start=start_ts,
            end=end_ts,
            oos_start=oos_ts,
            sector_map=sector_map,
            sector_limit=spec.sector_limit,
            scenario_id=spec.id,
        )
        row = core.result_to_dict(res)
        row["label"] = spec.label
        row["spec"] = asdict(spec)
        row["vs_nikkei_cagr"] = round(res.cagr_pct - bh.cagr_pct, 2)
        rows.append(row)
        log(
            f"  CAGR {res.cagr_pct:.2f}% Sharpe {res.sharpe:.2f} DD {res.max_dd_pct:.1f}% "
            f"trades {res.trades} exp {res.expectancy_pct:.2f}%"
        )

    rows_sorted = sorted(rows, key=lambda r: r["sharpe"], reverse=True)
    return {
        "schema_version": 1,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "purpose": "DUKE第2ステージ（財務なし）シグナル固定・時点ユニバース質フィルタ比較",
        "period": f"{start}〜{end}",
        "signal": "forward_test.duke_candidates 準拠。市場ゲート・RSは^N225。5分割ピラミッドは未再現（一括20%）。",
        "benchmark": core.result_to_dict(bh),
        "external_reference_duke_flat_cagr": 11.3,
        "external_reference_1321_div_cagr": 12.2,
        "scenarios": rows_sorted,
        "best_by_sharpe": rows_sorted[0]["strategy"] if rows_sorted else None,
        "best_by_cagr": max(rows, key=lambda r: r["cagr_pct"])["strategy"] if rows else None,
        "disclaimer": "本検証は研究目的で、投資助言ではありません。",
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2008-01-04")
    ap.add_argument("--end", default="2026-11-30")
    ap.add_argument("--oos-start", default="2020-01-01")
    ap.add_argument(
        "--output",
        type=Path,
        default=Path("data/published/duke_universe_quality_comparison.json"),
    )
    ap.add_argument("--quick", action="store_true")
    args = ap.parse_args()
    scenarios = SCENARIOS
    if args.quick:
        scenarios = [
            s
            for s in SCENARIOS
            if s.id
            in {
                "top100",
                "top300",
                "top500",
                "top300_px500",
                "top300_tv5e8",
                "top200_px500_tv5e8",
                "top300_sector2",
            }
        ]
    doc = run_comparison(
        start=args.start,
        end=args.end,
        oos_start=args.oos_start,
        scenarios=scenarios,
        progress=print,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"benchmark": doc["benchmark"], "scenarios": doc["scenarios"]}, ensure_ascii=False, indent=2))
    print(f"Wrote {args.output}")


if __name__ == "__main__":
    main()
