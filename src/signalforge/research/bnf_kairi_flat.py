#!/usr/bin/env python3
"""BNF型25日乖離率のフラット条件近似検証。

条件（可能な範囲で独立フラット再検証に揃える）:
- 月次時点: 過去20営業日の売買代金平均で上位N銘柄を再選定
- シグナルは当日終値（EMA/乖離）、約定は翌日始値
- 資金300万円・最大5銘柄・1銘柄20%・100株単位
- 手数料0円 + 固定スリッページ（仮定値）
- 上場廃止シナリオ補正なし（実データがある銘柄のみ）
- 比較: 1321.T 終値保有（配当なし。配当込みは別途注記）

注意: イザナミ本家の張付き未約定・優先順揺らぎ40通り・段階スリッページは未再現。
本検証は研究目的で、投資助言ではありません。
"""
from __future__ import annotations

import argparse
import json
import math
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from signalforge.data.cache import ParquetCache


LOT = 100
INITIAL_CASH = 3_000_000.0
MAX_POS = 5
POS_PCT = 0.20
KAIRI_MAX = -3.0
UNIVERSE_N = 300
TURNOVER_LOOKBACK = 20
SLIPPAGE = 0.0005  # 片道 0.05%（仮定）
MAX_HOLD = 15
ATR_SL = 1.5
EMA_EXIT = True  # 終値がEMA25を回復したら手仕舞い


@dataclass
class Position:
    ticker: str
    shares: int
    entry_price: float
    entry_i: int  # index into calendar
    stop: float
    cost: float


@dataclass
class Trade:
    ticker: str
    entry_date: str
    exit_date: str
    entry_price: float
    exit_price: float
    shares: int
    pnl: float
    pnl_pct: float
    reason: str


@dataclass
class RunResult:
    strategy: str
    start: str
    end: str
    cagr_pct: float
    total_return_pct: float
    sharpe: float
    max_dd_pct: float
    trades: int
    win_rate: float
    expectancy_pct: float
    oos_sharpe: float
    notes: list[str] = field(default_factory=list)
    equity: list[dict[str, float | str]] = field(default_factory=list)


def _tz_naive(idx: pd.DatetimeIndex) -> pd.DatetimeIndex:
    if getattr(idx, "tz", None) is not None:
        return idx.tz_convert("UTC").tz_localize(None)
    return idx


def _sanitize_ohlcv(df: pd.DataFrame) -> pd.DataFrame:
    """Drop non-positive / non-finite OHLC bars (broken Yahoo adj for some ETFs)."""
    out = df.copy()
    out.index = _tz_naive(pd.DatetimeIndex(out.index))
    for col in ("open", "high", "low", "close", "volume"):
        if col not in out.columns:
            raise KeyError(col)
        out[col] = pd.to_numeric(out[col], errors="coerce")
    mask = (
        (out["close"] > 0)
        & (out["open"] > 0)
        & (out["high"] > 0)
        & (out["low"] > 0)
        & out["close"].notna()
        & out["open"].notna()
    )
    return out.loc[mask].sort_index()


def load_all_ohlcv(min_bars: int = 400) -> dict[str, pd.DataFrame]:
    cache = ParquetCache()
    out: dict[str, pd.DataFrame] = {}
    for p in sorted(cache.base.glob("*_1d.pkl")):
        ticker = p.name[: -len("_1d.pkl")]
        try:
            df = cache.load(ticker, "1d")
        except Exception:
            continue
        if df is None or len(df) < min_bars:
            continue
        try:
            df = _sanitize_ohlcv(df)
        except KeyError:
            continue
        if len(df) < min_bars:
            continue
        out[ticker] = df
    return out


def load_nikkei_close(start: str, end: str) -> pd.DataFrame:
    """Clean price benchmark (^N225). Yahoo ETF adj for 1321/1306 is unreliable."""
    import yfinance as yf

    df = yf.download("^N225", start=start, end=end, auto_adjust=True, progress=False)
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    out = pd.DataFrame(
        {
            "open": df["Open"],
            "high": df["High"],
            "low": df["Low"],
            "close": df["Close"],
            "volume": df["Volume"] if "Volume" in df.columns else 0,
        }
    )
    return _sanitize_ohlcv(out)


def add_features(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    close = out["close"].astype(float)
    out["ema25"] = close.ewm(span=25, adjust=False).mean()
    out["kairi"] = (close - out["ema25"]) / out["ema25"] * 100.0
    tr = pd.concat(
        [
            out["high"] - out["low"],
            (out["high"] - close.shift(1)).abs(),
            (out["low"] - close.shift(1)).abs(),
        ],
        axis=1,
    ).max(axis=1)
    out["atr14"] = tr.rolling(14).mean()
    out["turnover"] = close * out["volume"].astype(float)
    out["turnover_20"] = out["turnover"].rolling(TURNOVER_LOOKBACK).mean()
    return out


def month_ends(calendar: pd.DatetimeIndex) -> list[pd.Timestamp]:
    if len(calendar) == 0:
        return []
    s = pd.Series(np.arange(len(calendar)), index=calendar)
    last_pos = s.groupby(calendar.to_period("M")).max()
    return [pd.Timestamp(calendar[int(i)]) for i in last_pos.tolist()]


def build_pit_members(
    frames: dict[str, pd.DataFrame],
    calendar: pd.DatetimeIndex,
    n: int = UNIVERSE_N,
) -> dict[pd.Timestamp, list[str]]:
    """Monthly top-N by 20d turnover using as-of lookup (no future bars)."""
    ends = month_ends(calendar)
    # Precompute numpy arrays for fast searchsorted as-of
    series: list[tuple[str, np.ndarray, np.ndarray]] = []
    for ticker, df in frames.items():
        if ticker in ("1321.T", "1306.T"):
            continue
        tv = df["turnover_20"].to_numpy(dtype=float)
        if len(tv) < TURNOVER_LOOKBACK + 5:
            continue
        # 時刻の単位をナノ秒にそろえる（pandas 2 では秒単位の索引があり、asi8 が秒になると
        # 月末の値（ナノ秒）と比べて常に最終行を参照してしまう＝未来の売買代金でユニバースを決める不具合があった）
        ts = pd.DatetimeIndex(df.index).as_unit("ns").asi8
        series.append((ticker, ts, tv))

    members: dict[pd.Timestamp, list[str]] = {}
    for me in ends:
        me_i = int(pd.Timestamp(me).as_unit("ns").value)
        scores: list[tuple[float, str]] = []
        for ticker, ts, tv in series:
            j = int(np.searchsorted(ts, me_i, side="right") - 1)
            if j < TURNOVER_LOOKBACK:
                continue
            val = float(tv[j])
            if math.isfinite(val) and val > 0:
                scores.append((val, ticker))
        if len(scores) <= n:
            scores.sort(reverse=True)
            members[me] = [t for _, t in scores]
        else:
            # partial top-n
            idx = np.argpartition([-s for s, _ in scores], n)[:n]
            top = sorted(((scores[i][0], scores[i][1]) for i in idx), reverse=True)
            members[me] = [t for _, t in top]
    return members


def active_universe(members: dict[pd.Timestamp, list[str]], day: pd.Timestamp) -> list[str]:
    keys = [k for k in members if k <= day]
    if not keys:
        return []
    return members[max(keys)]


def cagr(equity: pd.Series) -> float:
    if len(equity) < 2 or equity.iloc[0] <= 0:
        return 0.0
    years = (equity.index[-1] - equity.index[0]).days / 365.25
    if years <= 0:
        return 0.0
    return (float(equity.iloc[-1] / equity.iloc[0]) ** (1 / years) - 1) * 100


def sharpe(equity: pd.Series) -> float:
    rets = equity.pct_change().dropna()
    if len(rets) < 20 or rets.std() == 0:
        return 0.0
    return float(rets.mean() / rets.std() * math.sqrt(252))


def max_dd(equity: pd.Series) -> float:
    peak = equity.cummax()
    dd = equity / peak - 1.0
    return float(dd.min() * 100)


def _close_position(
    positions: dict[str, Position],
    trades: list[Trade],
    cash: float,
    cal: pd.DatetimeIndex,
    ticker: str,
    day: pd.Timestamp,
    exit_px: float,
    reason: str,
) -> float:
    pos = positions.pop(ticker, None)
    if pos is None:
        return cash
    proceeds = pos.shares * exit_px
    cash += proceeds
    trades.append(
        Trade(
            ticker=ticker,
            entry_date=str(cal[pos.entry_i].date()),
            exit_date=str(day.date()),
            entry_price=pos.entry_price,
            exit_price=exit_px,
            shares=pos.shares,
            pnl=proceeds - pos.cost,
            pnl_pct=(exit_px / pos.entry_price - 1) * 100,
            reason=reason,
        )
    )
    return cash


def simulate_bnf(
    frames: dict[str, pd.DataFrame],
    calendar: pd.DatetimeIndex,
    members: dict[pd.Timestamp, list[str]],
    *,
    start: pd.Timestamp,
    end: pd.Timestamp,
    oos_start: pd.Timestamp,
) -> RunResult:
    cash = INITIAL_CASH
    positions: dict[str, Position] = {}
    pending_exit: dict[str, str] = {}  # ticker -> reason (fill next open)
    trades: list[Trade] = []
    equity_rows: list[dict[str, Any]] = []

    cal = calendar[(calendar >= start) & (calendar <= end)]

    for i, day in enumerate(cal):
        univ = set(active_universe(members, day))

        # 1) fill pending exits at today's open
        for ticker, reason in list(pending_exit.items()):
            df = frames.get(ticker)
            if df is None or day not in df.index:
                continue
            exit_px = float(df.loc[day]["open"]) * (1 - SLIPPAGE)
            cash = _close_position(positions, trades, cash, cal, ticker, day, exit_px, reason)
            pending_exit.pop(ticker, None)

        # 2) intraday stop / max-hold exits
        for ticker, pos in list(positions.items()):
            if ticker in pending_exit:
                continue
            df = frames.get(ticker)
            if df is None or day not in df.index:
                continue
            row = df.loc[day]
            open_px = float(row["open"])
            low = float(row["low"])
            close = float(row["close"])
            ema = float(row["ema25"])
            hold = i - pos.entry_i
            if low <= pos.stop:
                exit_px = min(open_px, pos.stop) * (1 - SLIPPAGE)
                cash = _close_position(positions, trades, cash, cal, ticker, day, exit_px, "stop")
            elif hold >= MAX_HOLD:
                # max-hold: signal EOD → next open (or EOD if last bar)
                pending_exit[ticker] = "max_hold_next_open"
            elif EMA_EXIT and math.isfinite(ema) and close >= ema:
                pending_exit[ticker] = "ema_recover_next_open"

        # 3) entries from yesterday's close signal → today's open
        if i > 0:
            prev = cal[i - 1]
            candidates: list[tuple[float, str, float, float]] = []
            for ticker in univ:
                if ticker in positions or ticker in pending_exit:
                    continue
                df = frames.get(ticker)
                if df is None or prev not in df.index or day not in df.index:
                    continue
                prev_row = df.loc[prev]
                kairi = float(prev_row["kairi"])
                if not math.isfinite(kairi) or kairi > KAIRI_MAX:
                    continue
                open_px = float(df.loc[day]["open"])
                atr = float(prev_row["atr14"]) if math.isfinite(float(prev_row.get("atr14", float("nan")))) else open_px * 0.02
                if open_px <= 0 or not math.isfinite(open_px):
                    continue
                hi = float(df.loc[day]["high"])
                lo = float(df.loc[day]["low"])
                if hi > 0 and abs(hi - lo) / hi < 1e-6:
                    continue  # 1本値近似 → 未約定
                candidates.append((kairi, ticker, open_px, atr))

            candidates.sort()
            equity_now = cash + sum(
                p.shares * float(frames[t].loc[day]["close"])
                for t, p in positions.items()
                if t in frames and day in frames[t].index
            )
            for _kairi, ticker, open_px, atr in candidates:
                if len(positions) >= MAX_POS:
                    break
                budget = min(cash, equity_now * POS_PCT)
                fill = open_px * (1 + SLIPPAGE)
                shares = int(budget // (fill * LOT)) * LOT
                if shares < LOT:
                    continue
                cost = shares * fill
                if cost > cash + 1e-6:
                    continue
                cash -= cost
                positions[ticker] = Position(
                    ticker=ticker,
                    shares=shares,
                    entry_price=fill,
                    entry_i=i,
                    stop=fill - atr * ATR_SL,
                    cost=cost,
                )

        mark = cash + sum(
            p.shares * float(frames[t].loc[day]["close"])
            for t, p in positions.items()
            if t in frames and day in frames[t].index
        )
        equity_rows.append({"date": str(day.date()), "equity": mark})

    # force-close remaining / pending on last day
    if len(cal):
        day = cal[-1]
        for ticker in list(positions):
            df = frames[ticker]
            px = float(df.loc[day]["close"]) * (1 - SLIPPAGE) if day in df.index else positions[ticker].entry_price
            cash = _close_position(positions, trades, cash, cal, ticker, day, px, "forced_eod")
        pending_exit.clear()
        if equity_rows:
            equity_rows[-1]["equity"] = cash

    eq = pd.Series({pd.Timestamp(r["date"]): float(r["equity"]) for r in equity_rows}).sort_index()
    pnls = [t.pnl_pct for t in trades]
    wins = [p for p in pnls if p > 0]
    oos = eq[eq.index >= oos_start]
    return RunResult(
        strategy="bnf_ma25_kairi_reversion",
        start=str(eq.index[0].date()) if len(eq) else "",
        end=str(eq.index[-1].date()) if len(eq) else "",
        cagr_pct=cagr(eq),
        total_return_pct=(float(eq.iloc[-1] / eq.iloc[0]) - 1) * 100 if len(eq) else 0.0,
        sharpe=sharpe(eq),
        max_dd_pct=max_dd(eq),
        trades=len(trades),
        win_rate=(len(wins) / len(pnls)) if pnls else 0.0,
        expectancy_pct=(float(np.mean(pnls)) if pnls else 0.0),
        oos_sharpe=sharpe(oos) if len(oos) > 20 else 0.0,
        notes=[
            f"universe=monthly_top{max((len(v) for v in members.values()), default=0)}_turnover20",
            f"kairi<={KAIRI_MAX}% ema25",
            f"lots={LOT}",
            f"fee=0 slip={SLIPPAGE}",
            f"max_hold={MAX_HOLD} atr_sl={ATR_SL}",
            f"n_cached_tickers={len(frames)}",
        ],
        equity=[{"date": str(k.date()), "equity": float(v)} for k, v in eq.items()],
    )


def simulate_buyhold(
    df: pd.DataFrame,
    *,
    start: pd.Timestamp,
    end: pd.Timestamp,
    oos_start: pd.Timestamp,
    label: str,
) -> RunResult:
    sub = df.loc[(df.index >= start) & (df.index <= end), ["close"]].dropna()
    if sub.empty:
        return RunResult(label, "", "", 0, 0, 0, 0, 0, 0, 0, 0, ["no data"])
    # 100口単位で買えるだけ（ETFは口数）
    first = float(sub["close"].iloc[0]) * (1 + SLIPPAGE)
    shares = int(INITIAL_CASH // (first * 1)) * 1
    if shares <= 0:
        shares = 1
    cash0 = INITIAL_CASH - shares * first
    eq = cash0 + shares * sub["close"].astype(float) * (1 - 0)  # mark mid without exit slip
    eq.index = sub.index
    oos = eq[eq.index >= oos_start]
    return RunResult(
        strategy=label,
        start=str(eq.index[0].date()),
        end=str(eq.index[-1].date()),
        cagr_pct=cagr(eq),
        total_return_pct=(float(eq.iloc[-1] / eq.iloc[0]) - 1) * 100,
        sharpe=sharpe(eq),
        max_dd_pct=max_dd(eq),
        trades=1,
        win_rate=1.0 if eq.iloc[-1] > eq.iloc[0] else 0.0,
        expectancy_pct=0.0,
        oos_sharpe=sharpe(oos) if len(oos) > 20 else 0.0,
        notes=["price_only_no_dividends", f"slippage_entry={SLIPPAGE}"],
        equity=[{"date": str(k.date()), "equity": float(v)} for k, v in eq.items()],
    )


def result_to_dict(r: RunResult) -> dict[str, Any]:
    return {
        "strategy": r.strategy,
        "start": r.start,
        "end": r.end,
        "cagr_pct": round(r.cagr_pct, 2),
        "total_return_pct": round(r.total_return_pct, 2),
        "sharpe": round(r.sharpe, 3),
        "max_dd_pct": round(r.max_dd_pct, 2),
        "trades": r.trades,
        "win_rate": round(r.win_rate, 4),
        "expectancy_pct": round(r.expectancy_pct, 3),
        "oos_sharpe": round(r.oos_sharpe, 3),
        "notes": r.notes,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2008-01-04")
    ap.add_argument("--end", default="2026-11-30")
    ap.add_argument("--oos-start", default="2020-01-01")
    ap.add_argument("--universe-n", type=int, default=UNIVERSE_N)
    ap.add_argument(
        "--output",
        type=Path,
        default=Path("data/published/bnf_kairi_flat_verification.json"),
    )
    args = ap.parse_args()
    universe_n = int(args.universe_n)

    print("Loading OHLCV cache…")
    raw = load_all_ohlcv()
    print(f"  loaded {len(raw)} tickers")
    if "7203.T" not in raw:
        raise SystemExit("7203.T missing — fetch universe first")

    print("Computing features…")
    frames = {t: add_features(df) for t, df in raw.items()}

    start = pd.Timestamp(args.start)
    end = pd.Timestamp(args.end)
    oos = pd.Timestamp(args.oos_start)
    # Trading calendar from a long liquid name (ETF Yahoo adj is broken)
    cal = frames["7203.T"].index
    cal = cal[(cal >= start) & (cal <= end)]
    if len(cal) < 100:
        raise SystemExit(f"calendar too short: {len(cal)}")

    print("Building monthly PIT universe…")
    members = build_pit_members(frames, cal, n=universe_n)
    print(f"  month-ends: {len(members)} · first size {len(next(iter(members.values())))}")

    print("Simulating BNF kairi…")
    bnf = simulate_bnf(frames, cal, members, start=start, end=end, oos_start=oos)
    print("Loading Nikkei 225 benchmark…")
    nikkei = load_nikkei_close(args.start, (pd.Timestamp(args.end) + pd.Timedelta(days=5)).strftime("%Y-%m-%d"))
    bh = simulate_buyhold(nikkei, start=start, end=end, oos_start=oos, label="nikkei225_hold_price")

    doc = {
        "schema_version": 1,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "method": {
            "period": f"{args.start}〜{args.end}",
            "universe": f"月次時点・過去{TURNOVER_LOOKBACK}日売買代金平均 上位{universe_n}",
            "signal": f"前日終値の25日EMA乖離率 ≤ {KAIRI_MAX}%",
            "execution": "シグナル翌日始値約定・100株単位・最大5・1銘柄20%・資金300万円",
            "costs": f"手数料0円 + 片道スリッページ{SLIPPAGE*100:.2f}%（仮定）",
            "exits": f"EMA25回復（翌日始値）/ ATR×{ATR_SL}損切 / 最大保有{MAX_HOLD}日",
            "benchmark": (
                "^N225 終値保有（価格のみ・配当なし）。"
                "1321/1306のYahoo調整価格は分割処理が壊れているため未使用。"
                "独立FLAT報告の1321配当込み年率12.2%は別途参照。"
            ),
            "not_replicated": [
                "イザナミ優先順揺らぎ40通り",
                "流動性別段階スリッページ＋市場影響",
                "上場廃止銘柄の実株価（年1%シナリオ補正なし）",
                "2018年以前の単元1000株",
                "1321配当込みトータルリターン（Yahoo ETF adj不調）",
            ],
            "cached_tickers": len(frames),
            "external_reference": {
                "1321_hold_div_flat": {
                    "cagr_pct": 12.2,
                    "sharpe": 0.66,
                    "max_dd_pct": -31.0,
                    "source": "FLAT_REPORT 2026-12-05",
                }
            },
        },
        "results": [result_to_dict(bnf), result_to_dict(bh)],
        "disclaimer": "本検証は研究目的で、投資助言ではありません。",
    }
    # attach sparse equity for charts (monthly)
    for r, key in ((bnf, "bnf_equity_monthly"), (bh, "bh_equity_monthly")):
        if not r.equity:
            continue
        s = pd.DataFrame(r.equity)
        s["date"] = pd.to_datetime(s["date"])
        m = s.set_index("date")["equity"].resample("ME").last().dropna()
        doc[key] = [{"date": str(i.date()), "equity": float(v)} for i, v in m.items()]

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(doc["results"], ensure_ascii=False, indent=2))
    print(f"Wrote {args.output}")


if __name__ == "__main__":
    main()
