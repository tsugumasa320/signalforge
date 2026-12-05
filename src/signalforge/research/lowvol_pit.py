"""低ボラ＋中期モメンタム戦略の時点ユニバース（PIT）再検証。

旧研究（docs/lowvol_*_2026-11-22.md, ローカルのみ）で、指数1321にほぼ並び
最大DDだけ浅かった唯一の候補 ``lowvol126_top5_mom12_stock200`` を、
BNF追検証（``bnf_kairi_flat``）と同じ「正しい方法」の土台で再検証する。

事前登録（結果を見る前に固定。数値を見てから変えない）
------------------------------------------------------------
共通:
- 月末ごとに、過去20営業日の売買代金平均で上位300銘柄を再選定（as-of・未来バーなし）
- 月末終値で順位付け → 翌営業日始値で入替。100株単位・最大5銘柄・1銘柄20%・資金300万円
- 手数料0円＋片道スリッページ（基準0.05%、感応度0.10%/0.20%）
- 同業種最大2銘柄（``config/forward/universe.json`` の現行業種。業種の先読みは残る）

バリアント（3つだけ）:
- ``A_lowvol_mom``      : 126日ボラ昇順。条件=終値>200日線、12-1か月リターン>0
- ``B_lowvol_mom_buf``  : Aと同じ候補。保有中銘柄は順位10位以内かつ条件を満たせば継続（回転率低減）
- ``C_core50_B``        : 日経平均（価格）50%＋B 50%。年1回（初営業日）に50/50へ戻す

合格基準（すべて満たしたらフォワード候補。満たさなければ不採用として記録）:
1. 全期間年率が日経平均価格保有を上回る
2. OOS（2020-01-01以降）Sharpeが日経平均価格保有のOOS Sharpe以上
3. 最大DDが日経平均価格保有より浅い
4. スリッページ2倍（0.10%）でも条件1を満たす
5. 実現損益上位3銘柄を除いても年率が日経平均価格保有を上回る

注意: 個別株はYahoo調整後価格（配当込みに近い）、日経平均は価格のみ。
戦略側が有利になる方向の差なので、基準1は「最低限」の確認にすぎない。
FLAT報告の1321配当込み年率12.2%も併記する。

本検証は研究目的で、投資助言ではありません。
"""
from __future__ import annotations

import argparse
import json
import math
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from signalforge.research import bnf_kairi_flat as base

LOT = 100
INITIAL_CASH = 3_000_000.0
MAX_POS = 5
POS_PCT = 0.20
SECTOR_CAP = 2
VOL_WINDOW = 126
MOM_LONG = 252
MOM_SKIP = 21
SMA_WINDOW = 200
BUFFER_RANK = 10
BASE_SLIPPAGE = 0.0005
SLIPPAGE_GRID = (0.0005, 0.0010, 0.0020)
CORE_WEIGHT = 0.5
OOS_START = "2020-01-01"
FLAT_1321_DIV_CAGR = 12.2

VARIANTS = ("A_lowvol_mom", "B_lowvol_mom_buf")


@dataclass
class Holding:
    shares: int
    cost: float
    entry_date: str
    entry_price: float


@dataclass
class LowvolResult:
    strategy: str
    slippage: float
    cagr_pct: float
    total_return_pct: float
    sharpe: float
    max_dd_pct: float
    oos_cagr_pct: float
    oos_sharpe: float
    trades: int
    win_rate: float
    turnover_per_year: float
    avg_invested_pct: float
    ex_top3_cagr_pct: float | None
    top3_share_pct: float | None
    profit_factor: float | None = None
    yearly: dict[str, float] = field(default_factory=dict)
    equity: pd.Series | None = None
    notes: list[str] = field(default_factory=list)


def add_lowvol_features(df: pd.DataFrame) -> pd.DataFrame:
    """Add base turnover features plus vol / momentum / SMA (all close-known)."""
    out = base.add_features(df)
    close = out["close"].astype(float)
    rets = close.pct_change()
    out["vol126"] = rets.rolling(VOL_WINDOW).std()
    out["mom12_1"] = close.shift(MOM_SKIP) / close.shift(MOM_LONG) - 1.0
    out["sma200"] = close.rolling(SMA_WINDOW).mean()
    # Drop the BNF-only columns to keep ~3,700 frames within a few GB of RAM.
    return out.drop(columns=["ema25", "kairi", "atr14", "turnover"], errors="ignore")


def load_sectors(path: Path = Path("config/forward/universe.json")) -> dict[str, str]:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return {
        str(s["ticker"]): str(s.get("sector_tse") or "")
        for s in doc.get("stocks", [])
        if s.get("ticker")
    }


def _row_asof(df: pd.DataFrame, day: pd.Timestamp) -> pd.Series | None:
    """Row on ``day`` exactly (signals must use that session's close)."""
    if day not in df.index:
        return None
    return df.loc[day]


def rank_candidates(
    frames: dict[str, pd.DataFrame],
    universe: list[str],
    day: pd.Timestamp,
) -> list[tuple[float, str]]:
    """Eligible names sorted by 126d vol ascending (lowest first)."""
    out: list[tuple[float, str]] = []
    for ticker in universe:
        df = frames.get(ticker)
        if df is None:
            continue
        row = _row_asof(df, day)
        if row is None:
            continue
        vol = float(row["vol126"])
        mom = float(row["mom12_1"])
        sma = float(row["sma200"])
        close = float(row["close"])
        if not all(math.isfinite(x) for x in (vol, mom, sma, close)) or vol <= 0:
            continue
        if close <= sma or mom <= 0:
            continue
        out.append((vol, ticker))
    out.sort()
    return out


def select_targets(
    ranked: list[tuple[float, str]],
    held: list[str],
    sectors: dict[str, str],
    *,
    buffer: bool,
) -> list[str]:
    """Top-5 with sector cap; optionally keep holdings ranked within BUFFER_RANK."""
    order = [t for _, t in ranked]
    rank_of = {t: i for i, t in enumerate(order)}
    chosen: list[str] = []
    sector_count: dict[str, int] = {}

    def _try(t: str) -> None:
        if t in chosen or len(chosen) >= MAX_POS:
            return
        sec = sectors.get(t, "")
        if sec and sector_count.get(sec, 0) >= SECTOR_CAP:
            return
        chosen.append(t)
        if sec:
            sector_count[sec] = sector_count.get(sec, 0) + 1

    if buffer:
        for t in sorted((h for h in held if rank_of.get(h, 10**9) < BUFFER_RANK), key=rank_of.__getitem__):
            _try(t)
    for t in order:
        _try(t)
    return chosen


def _mark(frames: dict[str, pd.DataFrame], ticker: str, day: pd.Timestamp, last: dict[str, float]) -> float:
    df = frames.get(ticker)
    if df is not None and day in df.index:
        px = float(df.loc[day]["close"])
        if math.isfinite(px) and px > 0:
            last[ticker] = px
            return px
    return last.get(ticker, 0.0)


def simulate_lowvol(
    frames: dict[str, pd.DataFrame],
    calendar: pd.DatetimeIndex,
    members: dict[pd.Timestamp, list[str]],
    sectors: dict[str, str],
    *,
    start: pd.Timestamp,
    end: pd.Timestamp,
    buffer: bool,
    slippage: float = BASE_SLIPPAGE,
    exclude: frozenset[str] = frozenset(),
    name: str = "A_lowvol_mom",
) -> tuple[pd.Series, list[dict[str, Any]], dict[str, float]]:
    """Monthly rebalance. Returns (equity, closed trades, invested-ratio series)."""
    cal = calendar[(calendar >= start) & (calendar <= end)]
    ends = set(base.month_ends(cal))
    cash = INITIAL_CASH
    holdings: dict[str, Holding] = {}
    last_px: dict[str, float] = {}
    pending_targets: list[str] | None = None
    trades: list[dict[str, Any]] = []
    equity: dict[pd.Timestamp, float] = {}
    invested: dict[pd.Timestamp, float] = {}
    traded_value = 0.0

    for day in cal:
        # 1) Execute last month-end decision at today's open.
        if pending_targets is not None:
            targets = pending_targets
            pending_targets = None
            # sells first
            for t in [h for h in holdings if h not in targets]:
                df = frames.get(t)
                h = holdings[t]
                if df is not None and day in df.index:
                    px = float(df.loc[day]["open"]) * (1 - slippage)
                else:
                    px = last_px.get(t, h.entry_price) * (1 - slippage)  # data ended: last close
                proceeds = h.shares * px
                cash += proceeds
                traded_value += proceeds
                trades.append(
                    {
                        "ticker": t,
                        "entry_date": h.entry_date,
                        "exit_date": str(day.date()),
                        "pnl": proceeds - h.cost,
                        "pnl_pct": (px / h.entry_price - 1) * 100,
                    }
                )
                del holdings[t]
            eq_open = cash + sum(
                h.shares * _mark(frames, t, day, last_px) for t, h in holdings.items()
            )
            for t in targets:
                if t in holdings:
                    continue
                df = frames.get(t)
                if df is None or day not in df.index:
                    continue
                row = df.loc[day]
                hi, lo = float(row["high"]), float(row["low"])
                if hi > 0 and abs(hi - lo) / hi < 1e-6:
                    continue  # 1本値近似 → 未約定
                fill = float(row["open"]) * (1 + slippage)
                if not math.isfinite(fill) or fill <= 0:
                    continue
                budget = min(cash, eq_open * POS_PCT)
                shares = int(budget // (fill * LOT)) * LOT
                if shares < LOT:
                    continue
                cost = shares * fill
                cash -= cost
                traded_value += cost
                holdings[t] = Holding(shares, cost, str(day.date()), fill)

        # 2) Mark to close.
        stock_val = sum(h.shares * _mark(frames, t, day, last_px) for t, h in holdings.items())
        eq = cash + stock_val
        equity[day] = eq
        invested[day] = stock_val / eq if eq > 0 else 0.0

        # 3) Month-end decision on today's close.
        if day in ends:
            univ = [t for t in base.active_universe(members, day) if t not in exclude]
            ranked = rank_candidates(frames, univ, day)
            pending_targets = select_targets(ranked, list(holdings), sectors, buffer=buffer)

    eq_s = pd.Series(equity).sort_index()
    years = max((eq_s.index[-1] - eq_s.index[0]).days / 365.25, 1e-9) if len(eq_s) > 1 else 1.0
    stats = {
        "turnover_per_year": traded_value / max(float(eq_s.mean()), 1.0) / years if len(eq_s) else 0.0,
        "avg_invested_pct": float(np.mean(list(invested.values())) * 100) if invested else 0.0,
    }
    return eq_s, trades, stats


def core_satellite(
    satellite: pd.Series,
    core: pd.Series,
    *,
    weight: float = CORE_WEIGHT,
    slippage: float = BASE_SLIPPAGE,
) -> pd.Series:
    """Blend daily returns; rebalance to ``weight`` core on the first session of each year."""
    df = pd.concat({"s": satellite, "c": core}, axis=1).dropna()
    if df.empty:
        return pd.Series(dtype=float)
    rets = df.pct_change().fillna(0.0)
    c_val = INITIAL_CASH * weight
    s_val = INITIAL_CASH * (1 - weight)
    out: dict[pd.Timestamp, float] = {}
    prev_year = df.index[0].year
    for day, r in rets.iterrows():
        if day.year != prev_year:
            total = c_val + s_val
            moved = abs(c_val - total * weight)
            total -= moved * slippage * 2
            c_val, s_val = total * weight, total * (1 - weight)
            prev_year = day.year
        c_val *= 1 + float(r["c"])
        s_val *= 1 + float(r["s"])
        out[day] = c_val + s_val
    return pd.Series(out)


def _yearly(eq: pd.Series) -> dict[str, float]:
    if eq.empty:
        return {}
    y = eq.resample("YE").last()
    first = eq.iloc[0]
    prev = first
    out: dict[str, float] = {}
    for idx, v in y.items():
        out[str(idx.year)] = round((float(v) / float(prev) - 1) * 100, 2)
        prev = v
    return out


def summarize(
    name: str,
    eq: pd.Series,
    trades: list[dict[str, Any]],
    stats: dict[str, float],
    *,
    slippage: float,
    oos_start: pd.Timestamp,
    ex_top3: pd.Series | None = None,
) -> LowvolResult:
    oos = eq[eq.index >= oos_start]
    pnls = [t["pnl_pct"] for t in trades]
    by_ticker: dict[str, float] = {}
    for t in trades:
        by_ticker[t["ticker"]] = by_ticker.get(t["ticker"], 0.0) + float(t["pnl"])
    gains = sorted((v for v in by_ticker.values() if v > 0), reverse=True)
    top3_share = (sum(gains[:3]) / sum(gains) * 100) if gains and sum(gains) > 0 else None
    return LowvolResult(
        strategy=name,
        slippage=slippage,
        cagr_pct=base.cagr(eq),
        total_return_pct=(float(eq.iloc[-1] / eq.iloc[0]) - 1) * 100 if len(eq) else 0.0,
        sharpe=base.sharpe(eq),
        max_dd_pct=base.max_dd(eq),
        oos_cagr_pct=base.cagr(oos) if len(oos) > 20 else 0.0,
        oos_sharpe=base.sharpe(oos) if len(oos) > 20 else 0.0,
        trades=len(trades),
        win_rate=(sum(1 for p in pnls if p > 0) / len(pnls)) if pnls else 0.0,
        turnover_per_year=float(stats.get("turnover_per_year", 0.0)),
        avg_invested_pct=float(stats.get("avg_invested_pct", 0.0)),
        ex_top3_cagr_pct=base.cagr(ex_top3) if ex_top3 is not None and len(ex_top3) > 1 else None,
        top3_share_pct=top3_share,
        profit_factor=ia_trade_pf(trades),
        yearly=_yearly(eq),
        equity=eq,
    )


def ia_trade_pf(trades: list[dict[str, Any]]) -> float | None:
    from signalforge.research.index_anomalies import trade_stats

    return trade_stats([float(t["pnl"]) for t in trades])["profit_factor"] if trades else None


def top_contributors(trades: list[dict[str, Any]], n: int = 3) -> list[str]:
    by_ticker: dict[str, float] = {}
    for t in trades:
        by_ticker[t["ticker"]] = by_ticker.get(t["ticker"], 0.0) + float(t["pnl"])
    return [t for t, _ in sorted(by_ticker.items(), key=lambda kv: kv[1], reverse=True)[:n]]


def evaluate_gates(
    cand: LowvolResult,
    cand_2x: LowvolResult,
    bench: dict[str, float],
) -> dict[str, Any]:
    gates = {
        "1_cagr_beats_nikkei": cand.cagr_pct > bench["cagr_pct"],
        "2_oos_sharpe_ge_nikkei": cand.oos_sharpe >= bench["oos_sharpe"],
        "3_shallower_max_dd": cand.max_dd_pct > bench["max_dd_pct"],
        "4_cagr_beats_nikkei_at_2x_slip": cand_2x.cagr_pct > bench["cagr_pct"],
        "5_ex_top3_beats_nikkei": (
            cand.ex_top3_cagr_pct is not None and cand.ex_top3_cagr_pct > bench["cagr_pct"]
        ),
    }
    return {"gates": gates, "passed": all(gates.values())}


def result_to_dict(r: LowvolResult) -> dict[str, Any]:
    def _r(x: float | None, d: int = 2) -> float | None:
        return None if x is None else round(float(x), d)

    return {
        "strategy": r.strategy,
        "slippage_one_way_pct": round(r.slippage * 100, 3),
        "cagr_pct": _r(r.cagr_pct),
        "total_return_pct": _r(r.total_return_pct),
        "sharpe": _r(r.sharpe, 3),
        "max_dd_pct": _r(r.max_dd_pct),
        "oos_cagr_pct": _r(r.oos_cagr_pct),
        "oos_sharpe": _r(r.oos_sharpe, 3),
        "trades": r.trades,
        "win_rate": _r(r.win_rate, 4),
        "turnover_per_year_x": _r(r.turnover_per_year, 2),
        "avg_invested_pct": _r(r.avg_invested_pct, 1),
        "ex_top3_cagr_pct": _r(r.ex_top3_cagr_pct),
        "top3_profit_share_pct": _r(r.top3_share_pct, 1),
        "profit_factor": _r(r.profit_factor, 3),
        "yearly_return_pct": r.yearly,
        "notes": r.notes,
    }


def _monthly(eq: pd.Series | None) -> list[dict[str, Any]]:
    if eq is None or eq.empty:
        return []
    m = eq.resample("ME").last().dropna()
    return [{"date": str(i.date()), "equity": round(float(v), 0)} for i, v in m.items()]


def run(
    frames: dict[str, pd.DataFrame],
    calendar: pd.DatetimeIndex,
    nikkei: pd.DataFrame,
    *,
    start: pd.Timestamp,
    end: pd.Timestamp,
    oos_start: pd.Timestamp,
    universe_n: int = base.UNIVERSE_N,
    sectors: dict[str, str] | None = None,
) -> dict[str, Any]:
    sectors = sectors or {}
    members = base.build_pit_members(frames, calendar, n=universe_n)

    bh = base.simulate_buyhold(nikkei, start=start, end=end, oos_start=oos_start, label="nikkei225_hold_price")
    bh_eq = pd.Series({pd.Timestamp(r["date"]): float(r["equity"]) for r in bh.equity}).sort_index()
    bench = {
        "cagr_pct": bh.cagr_pct,
        "oos_sharpe": bh.oos_sharpe,
        "max_dd_pct": bh.max_dd_pct,
        "sharpe": bh.sharpe,
    }

    results: list[LowvolResult] = []
    gate_report: dict[str, Any] = {}
    curves: dict[str, list[dict[str, Any]]] = {"nikkei225_hold_price": _monthly(bh_eq)}

    for variant in VARIANTS:
        buffer = variant.endswith("_buf")
        per_slip: dict[float, LowvolResult] = {}
        for slip in SLIPPAGE_GRID:
            eq, trades, stats = simulate_lowvol(
                frames, calendar, members, sectors,
                start=start, end=end, buffer=buffer, slippage=slip, name=variant,
            )
            ex = None
            if slip == BASE_SLIPPAGE:
                top3 = frozenset(top_contributors(trades))
                ex, _, _ = simulate_lowvol(
                    frames, calendar, members, sectors,
                    start=start, end=end, buffer=buffer, slippage=slip,
                    exclude=top3, name=variant + "_ex_top3",
                )
            res = summarize(variant, eq, trades, stats, slippage=slip, oos_start=oos_start, ex_top3=ex)
            if slip == BASE_SLIPPAGE and ex is not None:
                res.notes.append("ex_top3_excluded=" + ",".join(sorted(top_contributors(trades))))
            per_slip[slip] = res
            results.append(res)
        gate_report[variant] = evaluate_gates(per_slip[SLIPPAGE_GRID[0]], per_slip[SLIPPAGE_GRID[1]], bench)
        curves[variant] = _monthly(per_slip[BASE_SLIPPAGE].equity)

        if buffer:
            core_runs: dict[float, LowvolResult] = {}
            for slip in SLIPPAGE_GRID[:2]:
                sat = per_slip[slip].equity
                assert sat is not None
                cs = core_satellite(sat, bh_eq, slippage=slip)
                core_runs[slip] = summarize(
                    "C_core50_B", cs, [], {"avg_invested_pct": 100.0}, slippage=slip, oos_start=oos_start
                )
                results.append(core_runs[slip])
            curves["C_core50_B"] = _monthly(core_runs[SLIPPAGE_GRID[0]].equity)
            gr = evaluate_gates(core_runs[SLIPPAGE_GRID[0]], core_runs[SLIPPAGE_GRID[1]], bench)
            # Gate 5 for C: the satellite (B) without its top-3 names must still beat the index.
            ex_sat = per_slip[SLIPPAGE_GRID[0]].ex_top3_cagr_pct
            gr["gates"]["5_ex_top3_beats_nikkei"] = ex_sat is not None and ex_sat > bench["cagr_pct"]
            gr["passed"] = all(gr["gates"].values())
            gate_report["C_core50_B"] = gr

    return {
        "schema_version": 1,
        "generated_at": datetime.now(UTC).isoformat(),
        "method": {
            "period": f"{start.date()}〜{end.date()}",
            "oos_start": str(oos_start.date()),
            "universe": f"月次時点・過去{base.TURNOVER_LOOKBACK}日売買代金平均 上位{universe_n}",
            "ranking": f"{VOL_WINDOW}日ボラ昇順・終値>{SMA_WINDOW}日線・12-1か月リターン>0",
            "execution": "月末終値で判定→翌営業日始値で入替・100株・最大5・1銘柄20%・同業種最大2・資金300万円",
            "costs": f"手数料0円＋片道スリッページ {', '.join(f'{s*100:.2f}%' for s in SLIPPAGE_GRID)}",
            "variants": {
                "A_lowvol_mom": "基本",
                "B_lowvol_mom_buf": f"保有継続バッファ（順位{BUFFER_RANK}位以内なら継続）",
                "C_core50_B": f"日経平均価格{int(CORE_WEIGHT*100)}%＋B {int((1-CORE_WEIGHT)*100)}%・年1回リバランス",
            },
            "pre_registered_gates": [
                "1 全期間年率 > 日経平均価格保有",
                "2 OOS Sharpe ≥ 日経平均価格保有",
                "3 最大DD が日経平均価格保有より浅い",
                "4 スリッページ2倍でも 1 を満たす",
                "5 実現益上位3銘柄を除いても 1 を満たす",
            ],
            "benchmark_note": (
                "個別株はYahoo調整後（配当込みに近い）、^N225は価格のみ。戦略に有利な差。"
                f"FLAT報告の1321配当込み年率{FLAT_1321_DIV_CAGR}%も参照。"
            ),
            "not_replicated": [
                "上場廃止銘柄の実株価（キャッシュに残る銘柄のみ＝生存者バイアス）",
                "過去時点の業種分類（現行業種を適用）",
                "2018年以前の単元1000株",
                "流動性別段階スリッページ・市場影響",
            ],
            "cached_tickers": len(frames),
        },
        "benchmark": base.result_to_dict(bh),
        "results": [result_to_dict(r) for r in results],
        "gates": gate_report,
        "equity_monthly": curves,
        "disclaimer": "本検証は研究目的で、投資助言ではありません。",
    }


def load_cached_benchmark(ticker: str, start: pd.Timestamp) -> pd.DataFrame:
    """Benchmark from the local OHLCV cache; refuses series with broken bars after ``start``."""
    df = base.ParquetCache().load(ticker, "1d")
    if df is None or df.empty:
        raise SystemExit(f"{ticker} not in cache")
    df = df.copy()
    df.index = base._tz_naive(pd.DatetimeIndex(df.index))
    bad = df[(df["close"] <= 0) | (df["open"] <= 0)]
    if len(bad) and bad.index.max() >= start:
        raise SystemExit(
            f"{ticker} cache has non-positive bars until {bad.index.max().date()}; use --start after that"
        )
    out = base._sanitize_ohlcv(df[["open", "high", "low", "close", "volume"]])
    jumps = out["close"].pct_change().abs()
    if (jumps[out.index >= start] > 0.25).any():
        raise SystemExit(f"{ticker} cache has >25% daily jumps after start (split not adjusted?)")
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--start", default="2010-02-04")
    ap.add_argument("--end", default="2026-11-30")
    ap.add_argument("--oos-start", default=OOS_START)
    ap.add_argument("--universe-n", type=int, default=base.UNIVERSE_N)
    ap.add_argument("--output", type=Path, default=Path("data/published/lowvol_pit_verification.json"))
    ap.add_argument(
        "--benchmark",
        default="nikkei",
        help="nikkei (^N225 price via yfinance) or cache:<ticker> (e.g. cache:1321.T, dividend-adjusted cache)",
    )
    args = ap.parse_args()

    print("Loading OHLCV cache…")
    raw = base.load_all_ohlcv()
    print(f"  loaded {len(raw)} tickers")
    if "7203.T" not in raw:
        raise SystemExit("7203.T missing — run `signalforge fetch --universe tse_domestic` first")
    print("Computing features…")
    frames: dict[str, pd.DataFrame] = {}
    for t in list(raw):
        frames[t] = add_lowvol_features(raw.pop(t))
    start, end, oos = pd.Timestamp(args.start), pd.Timestamp(args.end), pd.Timestamp(args.oos_start)
    cal = frames["7203.T"].index
    cal = cal[(cal >= start) & (cal <= end)]
    if args.benchmark.startswith("cache:"):
        bt = args.benchmark.split(":", 1)[1]
        print(f"Loading benchmark {bt} from local cache…")
        nikkei = load_cached_benchmark(bt, start)
    else:
        print("Loading Nikkei 225 benchmark…")
        nikkei = base.load_nikkei_close(args.start, (end + pd.Timedelta(days=5)).strftime("%Y-%m-%d"))
    print("Simulating (A, B × 3 slippage, ex-top3, C core-satellite)…")
    doc = run(
        frames, cal, nikkei,
        start=start, end=end, oos_start=oos,
        universe_n=args.universe_n, sectors=load_sectors(),
    )
    if args.benchmark.startswith("cache:"):
        bt = args.benchmark.split(":", 1)[1]
        doc["benchmark"]["strategy"] = f"{bt}_hold_cache_adj"
        doc["benchmark"]["notes"] = ["local_cache_adjusted_close (dividend-adjusted)", f"slippage_entry={base.SLIPPAGE}"]
        doc["method"]["benchmark_note"] = (
            f"{bt} のローカル調整後終値（分配金調整込み）を保有。個別株も調整後なので配当の扱いは揃う。"
            f"FLAT報告の1321配当込み年率{FLAT_1321_DIV_CAGR}%も参照。"
        )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"benchmark": doc["benchmark"], "gates": doc["gates"]}, ensure_ascii=False, indent=2))
    for r in doc["results"]:
        print(
            f"{r['strategy']:<18} slip {r['slippage_one_way_pct']:.2f}%  CAGR {r['cagr_pct']:+.2f}%  "
            f"Sharpe {r['sharpe']:.2f}  PF {r.get('profit_factor')}  DD {r['max_dd_pct']:.1f}%  OOS Sharpe {r['oos_sharpe']:.2f}"
        )
    print(f"Wrote {args.output}")


if __name__ == "__main__":
    main()
