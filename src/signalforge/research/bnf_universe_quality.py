"""BNFシグナル固定・時点ユニバース質フィルタの比較。

同じ乖離率シグナルで、月次ユニバースの作り方だけを変えて成績差を見る。
時価総額は無料キャッシュに無いため、時点で分かる代理条件を使う:
- 売買代金上位N
- 時点終値の最低株価
- 時点20日平均売買代金の下限
- 時点までの履歴バー数（データ上の存続プロキシ）
- 業種上限（現行JPX業種。完全な時点業種ではない）

本検証は研究目的で、投資助言ではありません。
"""
from __future__ import annotations

import argparse
import json
import math
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import numpy as np
import pandas as pd

from signalforge.research import bnf_kairi_flat as bnf


@dataclass(frozen=True)
class UniverseSpec:
    id: str
    label: str
    top_n: int = 300
    min_price: float = 0.0
    min_turnover_20: float = 0.0
    min_bars: int = 0
    sector_limit: int = 0  # 0 = no limit; uses current JPX sector map
    note: str = ""


SCENARIOS: list[UniverseSpec] = [
    UniverseSpec("top100", "売買代金上位100", top_n=100, note="流動性を狭める"),
    UniverseSpec("top300", "売買代金上位300（基準）", top_n=300, note="前回BNF追検証と同じ"),
    UniverseSpec("top500", "売買代金上位500", top_n=500, note="ユニバースを広げる"),
    UniverseSpec("top300_px500", "上位300 + 株価≥500円", top_n=300, min_price=500, note="低位株除外"),
    UniverseSpec("top300_px1000", "上位300 + 株価≥1000円", top_n=300, min_price=1000, note="より高い株価帯"),
    UniverseSpec("top300_tv5e8", "上位300 + 売買代金≥5億/日", top_n=300, min_turnover_20=5e8, note="実験ポートフォリオの流動性目安"),
    UniverseSpec("top300_tv1e9", "上位300 + 売買代金≥10億/日", top_n=300, min_turnover_20=1e9, note="より厚い流動性"),
    UniverseSpec("top300_bars252", "上位300 + 履歴≥252日", top_n=300, min_bars=252, note="データ上の存続プロキシ"),
    UniverseSpec(
        "top300_px500_tv5e8",
        "上位300 + 株価≥500 + 代金≥5億",
        top_n=300,
        min_price=500,
        min_turnover_20=5e8,
        note="質フィルタ複合",
    ),
    UniverseSpec(
        "top200_px500_tv5e8",
        "上位200 + 株価≥500 + 代金≥5億",
        top_n=200,
        min_price=500,
        min_turnover_20=5e8,
        note="狭く厚いユニバース",
    ),
    UniverseSpec(
        "top300_sector2",
        "上位300 + 同業種最大2",
        top_n=300,
        sector_limit=2,
        note="業種は現行JPXマップ（完全時点ではない）",
    ),
    UniverseSpec(
        "top300_px500_sector2",
        "上位300 + 株価≥500 + 同業種最大2",
        top_n=300,
        min_price=500,
        sector_limit=2,
        note="低位株除外＋業種分散",
    ),
]


def load_sector_map() -> dict[str, str]:
    path = Path("data/universe/tse_listing.json")
    if not path.exists():
        return {}
    doc = json.loads(path.read_text(encoding="utf-8"))
    out: dict[str, str] = {}
    for row in doc.get("tickers", []):
        t = row.get("ticker")
        sec = row.get("sector_tse") or row.get("segment") or ""
        if t:
            out[str(t)] = str(sec)
    return out


def build_pit_members_filtered(
    frames: dict[str, pd.DataFrame],
    calendar: pd.DatetimeIndex,
    spec: UniverseSpec,
) -> dict[pd.Timestamp, list[str]]:
    ends = bnf.month_ends(calendar)
    series: list[tuple[str, np.ndarray, np.ndarray, np.ndarray]] = []
    # ticker, timestamps, turnover_20, close
    for ticker, df in frames.items():
        if ticker in ("1321.T", "1306.T"):
            continue
        if len(df) < bnf.TURNOVER_LOOKBACK + 5:
            continue
        ts = df.index.asi8
        tv = df["turnover_20"].to_numpy(dtype=float)
        close = df["close"].to_numpy(dtype=float)
        series.append((ticker, ts, tv, close))

    members: dict[pd.Timestamp, list[str]] = {}
    n = spec.top_n
    for me in ends:
        me_i = int(pd.Timestamp(me).value)
        scores: list[tuple[float, str]] = []
        for ticker, ts, tv, close in series:
            j = int(np.searchsorted(ts, me_i, side="right") - 1)
            if j < bnf.TURNOVER_LOOKBACK:
                continue
            if spec.min_bars and (j + 1) < spec.min_bars:
                continue
            val = float(tv[j])
            px = float(close[j])
            if not math.isfinite(val) or val <= 0:
                continue
            if spec.min_turnover_20 and val < spec.min_turnover_20:
                continue
            if spec.min_price and (not math.isfinite(px) or px < spec.min_price):
                continue
            scores.append((val, ticker))
        if not scores:
            members[me] = []
            continue
        if len(scores) <= n:
            scores.sort(reverse=True)
            members[me] = [t for _, t in scores]
        else:
            idx = np.argpartition([-s for s, _ in scores], n)[:n]
            top = sorted(((scores[i][0], scores[i][1]) for i in idx), reverse=True)
            members[me] = [t for _, t in top]
    return members


def simulate_bnf_with_sector(
    frames: dict[str, pd.DataFrame],
    calendar: pd.DatetimeIndex,
    members: dict[pd.Timestamp, list[str]],
    *,
    start: pd.Timestamp,
    end: pd.Timestamp,
    oos_start: pd.Timestamp,
    sector_map: dict[str, str],
    sector_limit: int,
    scenario_id: str,
) -> bnf.RunResult:
    """Same as bnf.simulate_bnf but optional same-sector cap at entry."""
    cash = bnf.INITIAL_CASH
    positions: dict[str, bnf.Position] = {}
    pending_exit: dict[str, str] = {}
    trades: list[bnf.Trade] = []
    equity_rows: list[dict[str, Any]] = []
    cal = calendar[(calendar >= start) & (calendar <= end)]

    # precompute month-end lookup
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

        for ticker, reason in list(pending_exit.items()):
            df = frames.get(ticker)
            if df is None or day not in df.index:
                continue
            exit_px = float(df.loc[day]["open"]) * (1 - bnf.SLIPPAGE)
            cash = bnf._close_position(positions, trades, cash, cal, ticker, day, exit_px, reason)
            pending_exit.pop(ticker, None)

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
                exit_px = min(open_px, pos.stop) * (1 - bnf.SLIPPAGE)
                cash = bnf._close_position(positions, trades, cash, cal, ticker, day, exit_px, "stop")
            elif hold >= bnf.MAX_HOLD:
                pending_exit[ticker] = "max_hold_next_open"
            elif bnf.EMA_EXIT and math.isfinite(ema) and close >= ema:
                pending_exit[ticker] = "ema_recover_next_open"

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
                if not math.isfinite(kairi) or kairi > bnf.KAIRI_MAX:
                    continue
                open_px = float(df.loc[day]["open"])
                atr_v = float(prev_row["atr14"]) if math.isfinite(float(prev_row.get("atr14", float("nan")))) else open_px * 0.02
                if open_px <= 0 or not math.isfinite(open_px):
                    continue
                hi = float(df.loc[day]["high"])
                lo = float(df.loc[day]["low"])
                if hi > 0 and abs(hi - lo) / hi < 1e-6:
                    continue
                candidates.append((kairi, ticker, open_px, atr_v))
            candidates.sort()
            equity_now = cash + sum(
                p.shares * float(frames[t].loc[day]["close"])
                for t, p in positions.items()
                if t in frames and day in frames[t].index
            )
            sec_counts = sector_count()
            for _k, ticker, open_px, atr_v in candidates:
                if len(positions) >= bnf.MAX_POS:
                    break
                if sector_limit > 0:
                    sec = sector_map.get(ticker, "")
                    if sec_counts.get(sec, 0) >= sector_limit:
                        continue
                budget = min(cash, equity_now * bnf.POS_PCT)
                fill = open_px * (1 + bnf.SLIPPAGE)
                shares = int(budget // (fill * bnf.LOT)) * bnf.LOT
                if shares < bnf.LOT:
                    continue
                cost = shares * fill
                if cost > cash + 1e-6:
                    continue
                cash -= cost
                positions[ticker] = bnf.Position(
                    ticker=ticker,
                    shares=shares,
                    entry_price=fill,
                    entry_i=i,
                    stop=fill - atr_v * bnf.ATR_SL,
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
            px = float(df.loc[day]["close"]) * (1 - bnf.SLIPPAGE) if day in df.index else positions[ticker].entry_price
            cash = bnf._close_position(positions, trades, cash, cal, ticker, day, px, "forced_eod")
        if equity_rows:
            equity_rows[-1]["equity"] = cash

    eq = pd.Series({pd.Timestamp(r["date"]): float(r["equity"]) for r in equity_rows}).sort_index()
    pnls = [t.pnl_pct for t in trades]
    wins = [p for p in pnls if p > 0]
    oos = eq[eq.index >= oos_start]
    avg_univ = float(np.mean([len(v) for v in members.values()])) if members else 0.0
    return bnf.RunResult(
        strategy=scenario_id,
        start=str(eq.index[0].date()) if len(eq) else "",
        end=str(eq.index[-1].date()) if len(eq) else "",
        cagr_pct=bnf.cagr(eq),
        total_return_pct=(float(eq.iloc[-1] / eq.iloc[0]) - 1) * 100 if len(eq) else 0.0,
        sharpe=bnf.sharpe(eq),
        max_dd_pct=bnf.max_dd(eq),
        trades=len(trades),
        win_rate=(len(wins) / len(pnls)) if pnls else 0.0,
        expectancy_pct=(float(np.mean(pnls)) if pnls else 0.0),
        oos_sharpe=bnf.sharpe(oos) if len(oos) > 20 else 0.0,
        notes=[f"avg_universe_size={avg_univ:.1f}", f"sector_limit={sector_limit}"],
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
    raw = bnf.load_all_ohlcv()
    if "7203.T" not in raw:
        raise SystemExit("7203.T missing — fetch universe first")
    log(f"  {len(raw)} tickers")
    log("Features…")
    frames = {t: bnf.add_features(df) for t, df in raw.items()}
    start_ts, end_ts, oos_ts = pd.Timestamp(start), pd.Timestamp(end), pd.Timestamp(oos_start)
    cal = frames["7203.T"].index
    cal = cal[(cal >= start_ts) & (cal <= end_ts)]
    sector_map = load_sector_map()
    log(f"  sector map {len(sector_map)}")

    log("Benchmark Nikkei…")
    nikkei = bnf.load_nikkei_close(start, (end_ts + pd.Timedelta(days=5)).strftime("%Y-%m-%d"))
    bh = bnf.simulate_buyhold(nikkei, start=start_ts, end=end_ts, oos_start=oos_ts, label="nikkei225_hold_price")

    rows: list[dict[str, Any]] = []
    for spec in scenarios or SCENARIOS:
        log(f"Scenario {spec.id}…")
        members = build_pit_members_filtered(frames, cal, spec)
        res = simulate_bnf_with_sector(
            frames,
            cal,
            members,
            start=start_ts,
            end=end_ts,
            oos_start=oos_ts,
            sector_map=sector_map,
            sector_limit=spec.sector_limit,
            scenario_id=spec.id,
        )
        row = bnf.result_to_dict(res)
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
        "purpose": "BNFシグナル固定・時点ユニバース質フィルタ比較（ルックアヘッド無し）",
        "period": f"{start}〜{end}",
        "signal": "不変: 25日EMA乖離率 ≤ -3%、翌日始値、100株、手数料0、slip 0.05%",
        "benchmark": bnf.result_to_dict(bh),
        "external_reference_1321_div_cagr": 12.2,
        "scenarios": rows_sorted,
        "best_by_sharpe": rows_sorted[0]["strategy"] if rows_sorted else None,
        "best_by_cagr": max(rows, key=lambda r: r["cagr_pct"])["strategy"] if rows else None,
        "disclaimer": "本検証は研究目的で、投資助言ではありません。業種は現行JPXマップの近似です。",
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2008-01-04")
    ap.add_argument("--end", default="2026-11-30")
    ap.add_argument("--oos-start", default="2020-01-01")
    ap.add_argument(
        "--output",
        type=Path,
        default=Path("data/published/bnf_universe_quality_comparison.json"),
    )
    ap.add_argument("--quick", action="store_true", help="代表シナリオのみ")
    args = ap.parse_args()
    scenarios = SCENARIOS
    if args.quick:
        scenarios = [s for s in SCENARIOS if s.id in {
            "top100", "top300", "top500", "top300_px500", "top300_tv5e8", "top300_px500_tv5e8", "top300_sector2"
        }]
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
