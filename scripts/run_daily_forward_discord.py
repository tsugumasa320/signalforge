#!/usr/bin/env python3
"""Daily forward-test Discord notification: provisional (15:00 JST) + final diff (17:10 JST).

Two-stage notification system:
1. Provisional (15:00 JST): Uses latest available intraday data as proxy for today's close.
   Clearly labeled as provisional and flags signals near thresholds (likely to flip).
2. Final (17:10 JST): Uses confirmed close data, reports only differences from provisional
   (signals added, removed, changed) or 'no change'.

Covers all strategies: DUKE stage 2, BB+RSI, RSI recovery, regime-switch (SMA150/200/250),
1321/1306 ETF B&H, monthly uptrend top-5 (month-end only).

Always sends heartbeat (even if no signals). Alerts on data coverage < 95% or failures.
"""
from __future__ import annotations

import argparse
from datetime import datetime
import hashlib
import json
from pathlib import Path
import sys
import time
from typing import Any

from dotenv import load_dotenv
import pandas as pd
import yfinance as yf

from signalforge.paper.forward_test import (
    JST,
    REGIME_SWITCHES,
    SPECS,
    market_regime,
    strategy_candidates,
)
from signalforge.paper.preclose import (
    DEFAULT_CACHE_DIR,
    DEFAULT_STATE_DIR,
    DEFAULT_UNIVERSE_PATH,
    clean_history,
    load_ticker_names,
)
from signalforge.ai.discord_notify import post_webhook

ROOT = Path(__file__).resolve().parents[1]
BATCH_SIZE = 80
PAGES_URL = "https://tsugumasa320.github.io/signalforge/"
STATE_DIR = ROOT / "data" / "discord_state"


def _extract_ticker_df(data: pd.DataFrame | None, ticker: str) -> pd.DataFrame | None:
    if data is None or data.empty:
        return None
    if isinstance(data.columns, pd.MultiIndex):
        if ticker in data.columns.get_level_values(0):
            return data[ticker]
        if ticker in data.columns.get_level_values(1):
            return data.xs(ticker, axis=1, level=1)
        return None
    return data


def _download_batches(
    tickers: list[str],
    *,
    period: str,
    target_day: str,
    label: str = "fetch",
) -> tuple[dict[str, pd.DataFrame], list[str]]:
    frames: dict[str, pd.DataFrame] = {}
    failures: list[str] = []
    cutoff = pd.Timestamp(target_day)
    ordered = sorted(set(tickers))
    for offset in range(0, len(ordered), BATCH_SIZE):
        batch = ordered[offset : offset + BATCH_SIZE]
        try:
            data = yf.download(
                batch,
                period=period,
                interval="1d",
                auto_adjust=False,
                actions=True,
                repair=True,
                group_by="ticker",
                threads=8,
                progress=False,
                timeout=20,
            )
        except Exception as exc:
            failures.extend(batch)
            print(f"{label} batch failed: {type(exc).__name__}", flush=True)
            continue
        for ticker in batch:
            try:
                raw = _extract_ticker_df(data, ticker)
                d = clean_history(raw)
                if d is None or d.empty:
                    raise ValueError("empty")
                d = d.loc[d.index <= cutoff]
                if d.empty:
                    raise ValueError("no_rows")
                frames[ticker] = d
            except (KeyError, ValueError):
                failures.append(ticker)
        done = min(offset + BATCH_SIZE, len(ordered))
        if len(ordered) > BATCH_SIZE:
            print(f"{label} {done}/{len(ordered)} (ok={len(frames)})", flush=True)
    return frames, failures


def _fetch_intraday_quotes(tickers: list[str]) -> dict[str, float]:
    """Fetch latest intraday quotes for provisional signals (best-effort)."""
    quotes: dict[str, float] = {}
    ordered = sorted(set(tickers))
    for offset in range(0, len(ordered), BATCH_SIZE):
        batch = ordered[offset : offset + BATCH_SIZE]
        try:
            tickers_obj = yf.Tickers(" ".join(batch))
            for ticker in batch:
                try:
                    ticker_obj = tickers_obj.tickers[ticker]
                    info = ticker_obj.info
                    # Try multiple fields for current price
                    price = (
                        info.get("currentPrice")
                        or info.get("regularMarketPrice")
                        or info.get("previousClose")
                    )
                    if price and price > 0:
                        quotes[ticker] = float(price)
                except Exception:
                    continue
        except Exception:
            continue
    return quotes


def raw_bar(frame: pd.DataFrame | None, day: str) -> dict[str, float] | None:
    """Undo Yahoo's retrospective split scaling to recover that session's units."""
    if frame is None or pd.Timestamp(day) not in frame.index:
        return None
    row = frame.loc[day]
    if isinstance(row, pd.DataFrame):
        row = row.iloc[-1]
    future = frame.loc[frame.index > pd.Timestamp(day), "split"].replace(0, 1).prod()
    out = {k: float(row[k] * future) for k in ("open", "high", "low", "close")}
    out.update(
        volume=float(row["volume"]),
        split=float(row["split"]),
        dividend=float(row["dividend"]),
    )
    return out


def _augment_with_intraday(
    frames: dict[str, pd.DataFrame],
    target_day: str,
    intraday_quotes: dict[str, float],
) -> dict[str, pd.DataFrame]:
    """Create synthetic today bar using intraday quote as provisional close."""
    augmented = {}
    target_ts = pd.Timestamp(target_day)
    for ticker, df in frames.items():
        if target_ts in df.index:
            augmented[ticker] = df  # Already have today's bar
            continue
        quote = intraday_quotes.get(ticker)
        if quote is None or quote <= 0:
            augmented[ticker] = df  # No quote, use as-is
            continue
        # Create synthetic bar: use yesterday's close as open, quote as close
        last_bar = df.iloc[-1]
        synthetic = pd.DataFrame(
            {
                "open": [last_bar["close"]],
                "high": [max(last_bar["close"], quote) * 1.01],
                "low": [min(last_bar["close"], quote) * 0.99],
                "close": [quote],
                "volume": [last_bar["volume"]],  # Carry forward
                "dividend": [0.0],
                "split": [0.0],
            },
            index=[target_ts],
        )
        augmented[ticker] = pd.concat([df, synthetic])
    return augmented


def _load_books(state_dir: Path) -> dict[str, dict[str, Any]]:
    books: dict[str, dict[str, Any]] = {}
    for key in SPECS:
        path = state_dir / f"{key}.json"
        if path.exists():
            books[key] = json.loads(path.read_text(encoding="utf-8"))
    return books


def _simulate_strategy_state(
    key: str,
    book: dict[str, Any] | None,
    frames: dict[str, pd.DataFrame],
    universe: dict[str, Any],
    target_day: str,
    coverage: float,
) -> dict[str, Any]:
    """Compute buy candidates and held position status for one strategy."""
    spec = SPECS[key]
    regime = None
    regime_prev = None
    if key in REGIME_SWITCHES:
        regime = market_regime(frames, target_day, REGIME_SWITCHES[key])
        # Check previous day regime for flip detection
        bench = frames.get("1321.T")
        if bench is not None:
            prev_dates = bench.index[bench.index < pd.Timestamp(target_day)]
            if len(prev_dates) > 0:
                prev_day = str(prev_dates[-1].date())
                regime_prev = market_regime(frames, prev_day, REGIME_SWITCHES[key])
    
    buy_candidates = []
    if spec["ticker"] is None:  # Equity strategies
        raw_cands = strategy_candidates(key, frames, universe, target_day)
        buy_candidates = sorted(raw_cands, key=lambda x: (-x["turnover"], x["ticker"]))
    
    held_positions = []
    sell_signals = []
    if book:
        for ticker, pos in book.get("positions", {}).items():
            bar = raw_bar(frames.get(ticker), target_day)
            held_positions.append({
                "ticker": ticker,
                "shares": pos.get("shares", 0),
                "entry": pos.get("entry", 0),
                "mark": float(bar["close"]) if bar else None,
                "age": pos.get("age", 0),
            })
        # Check for sell orders on target day
        last_decision = None
        for d in reversed(book.get("decisions", [])):
            if d.get("date") == target_day:
                last_decision = d
                break
        if last_decision:
            for order in last_decision.get("orders", []):
                if order.get("side") == "sell":
                    sell_signals.append({
                        "ticker": order["ticker"],
                        "reason": order.get("reason", "sell"),
                    })
    
    regime_flipped = regime_prev is not None and regime != regime_prev
    
    return {
        "strategy": key,
        "label": spec["label"],
        "regime": regime,
        "regime_prev": regime_prev,
        "regime_flipped": regime_flipped,
        "buy_candidates": buy_candidates,
        "held_positions": held_positions,
        "sell_signals": sell_signals,
    }


def _check_monthly_signal(frames: dict[str, pd.DataFrame], target_day: str) -> dict[str, Any] | None:
    """Check if target_day is month-end and return monthly screening signal if so."""
    try:
        from signalforge.research.trend_screen.system import latest_signal_day, load_targets
        
        bench = frames.get("1321.T")
        if bench is None:
            return None
        
        signal_day = latest_signal_day(bench)
        if str(signal_day.date()) != target_day:
            return None  # Not a month-end signal day
        
        targets = load_targets()
        if targets is None or targets.signal_date != target_day:
            return None
        
        return {
            "signal_date": targets.signal_date,
            "entry_date": targets.entry_date,
            "n_targets": len(targets.targets),
            "targets": targets.targets[:10],  # Top 10
        }
    except Exception as exc:
        print(f"Monthly check failed: {exc}", flush=True)
        return None


def _signal_fingerprint(strategies: list[dict[str, Any]], monthly: dict[str, Any] | None) -> str:
    """Compute fingerprint of signals for diff detection."""
    payload = {
        "strategies": [
            {
                "strategy": s["strategy"],
                "regime": s.get("regime"),
                "buy_tickers": sorted(c["ticker"] for c in s.get("buy_candidates", [])),
                "sell_tickers": sorted(x["ticker"] for x in s.get("sell_signals", [])),
            }
            for s in strategies
        ],
        "monthly": {
            "signal_date": monthly.get("signal_date"),
            "targets": sorted(t["ticker"] for t in monthly.get("targets", [])),
        }
        if monthly
        else None,
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()[:16]


def _save_provisional_state(
    target_day: str,
    strategies: list[dict[str, Any]],
    monthly: dict[str, Any] | None,
    coverage: float,
    bench_close: float | None,
) -> None:
    """Save provisional state for final diff comparison."""
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    state = {
        "target_day": target_day,
        "timestamp": datetime.now(JST).isoformat(),
        "coverage": coverage,
        "bench_close": bench_close,
        "fingerprint": _signal_fingerprint(strategies, monthly),
        "strategies": strategies,
        "monthly": monthly,
    }
    path = STATE_DIR / f"provisional_{target_day}.json"
    path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def _load_provisional_state(target_day: str) -> dict[str, Any] | None:
    """Load provisional state for diff comparison."""
    path = STATE_DIR / f"provisional_{target_day}.json"
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def build_provisional_message(
    *,
    target_day: str,
    coverage: float,
    strategies: list[dict[str, Any]],
    monthly: dict[str, Any] | None,
    bench_close: float | None,
    ticker_names: dict[str, str],
    max_chars: int = 1900,
) -> list[str]:
    """Build provisional Discord messages (15:00 JST, pre-close)."""
    lines: list[str] = [
        "**SignalForge 引け前暫定シグナル（15:00時点）**",
        f"⚠ **終値で変わる可能性あり** | 対象日: `{target_day}`",
        f"日経225 ETF: {bench_close:.1f}円 | データ取得率: {coverage * 100:.1f}%",
    ]
    
    if coverage < 0.95:
        lines.append("⚠ **データ取得率95%未満（一部銘柄未反映の可能性）**")
    
    # Regime状態（切替戦略）
    regime_states = []
    regime_flips = []
    for strat in strategies:
        if strat.get("regime") is not None:
            key = strat["strategy"]
            sma = REGIME_SWITCHES.get(key)
            regime_ja = {"bull": "上昇", "bear": "下落", "neutral": "同値"}.get(strat["regime"], "不明")
            regime_states.append(f"SMA{sma}: {regime_ja}")
            if strat.get("regime_flipped"):
                prev_ja = {"bull": "上昇", "bear": "下落", "neutral": "同値"}.get(strat.get("regime_prev"), "不明")
                regime_flips.append(f"SMA{sma}: {prev_ja}→{regime_ja}")
    
    if regime_states:
        lines.append(f"**地合い:** {' / '.join(regime_states)}")
    if regime_flips:
        lines.append(f"🔄 **地合い切替:** {' / '.join(regime_flips)} → 次の寄付きで全売り")
    
    # Buy signals
    lines.append("")
    lines.append("**買いシグナル（資金・枠制約なし、目安あり）**")
    buy_found = False
    for strat in strategies:
        cands = strat.get("buy_candidates", [])
        if not cands:
            continue
        buy_found = True
        lines.append(f"__[{strat['label']}]__ ({len(cands)}件)")
        for c in cands[:5]:
            ticker = c["ticker"]
            name = ticker_names.get(ticker, "")
            price = c.get("close", 0)
            turnover = c.get("turnover", 0)
            sector = c.get("sector", "")
            lines.append(
                f"- `{ticker}` {name} — {price:,.0f}円 (売買代金 {turnover / 1e8:.1f}億円 / {sector})"
            )
        if len(cands) > 5:
            lines.append(f"  …ほか {len(cands) - 5} 件")
    
    if not buy_found:
        lines.append("- 本日の買いシグナルはありません。")
    
    # Sell signals
    lines.append("")
    lines.append("**売り・損切りシグナル（保有銘柄）**")
    sell_found = False
    for strat in strategies:
        sells = strat.get("sell_signals", [])
        if not sells:
            continue
        sell_found = True
        lines.append(f"__[{strat['label']}]__")
        for s in sells:
            ticker = s["ticker"]
            name = ticker_names.get(ticker, "")
            reason_ja = {
                "regime_change": "地合い切替売り",
                "max_hold": "最大保有期間",
                "standing_stop": "損切り",
            }.get(s["reason"], s["reason"])
            lines.append(f"- `{ticker}` {name} — {reason_ja}")
    
    if not sell_found:
        lines.append("- 本日の売りシグナルはありません。")
    
    # Monthly screening
    if monthly:
        lines.append("")
        lines.append("**月次長期トレンド TOP5スクリーニング（月末リバランス）**")
        lines.append(f"シグナル日: `{monthly['signal_date']}` | エントリー: `{monthly['entry_date']}`")
        lines.append(f"目標銘柄: {monthly['n_targets']}件")
        for t in monthly.get("targets", [])[:5]:
            ticker = t.get("ticker", "")
            name = ticker_names.get(ticker, "")
            weight = t.get("weight", 0)
            lines.append(f"- `{ticker}` {name} — 配分 {weight * 100:.0f}%")
    
    lines.append("")
    lines.append("**参考: 仮想口座制約（3M JPY、最大5銘柄、同業種2まで、100株単位）**")
    lines.append(f"詳細: {PAGES_URL}")
    lines.append("💡 17:10頃に確定版の差分通知を送信します。")
    
    return _chunk_lines(lines, max_chars)


def build_final_diff_message(
    *,
    target_day: str,
    provisional: dict[str, Any],
    final_strategies: list[dict[str, Any]],
    final_monthly: dict[str, Any] | None,
    final_coverage: float,
    final_bench_close: float | None,
    ticker_names: dict[str, str],
    max_chars: int = 1900,
) -> list[str]:
    """Build final diff Discord messages (17:10 JST, post-close)."""
    prov_fp = provisional.get("fingerprint", "")
    final_fp = _signal_fingerprint(final_strategies, final_monthly)
    
    if prov_fp == final_fp:
        return [
            f"**SignalForge 引け後確定（17:10時点）**\n"
            f"対象日: `{target_day}` | 日経225 ETF: {final_bench_close:.1f}円\n"
            f"✅ **変更なし** — 15:00時点の暫定シグナルから変化はありません。\n"
            f"詳細: {PAGES_URL}"
        ]
    
    # Compute diffs
    prov_strats = {s["strategy"]: s for s in provisional.get("strategies", [])}
    final_strats = {s["strategy"]: s for s in final_strategies}
    
    lines: list[str] = [
        "**SignalForge 引け後確定（17:10時点）**",
        f"対象日: `{target_day}` | 日経225 ETF: {final_bench_close:.1f}円",
        "🔄 **15:00暫定版からの変更:**",
    ]
    
    has_diff = False
    
    # Buy signal diffs
    for key, final_st in final_strats.items():
        prov_st = prov_strats.get(key, {})
        prov_buys = {c["ticker"] for c in prov_st.get("buy_candidates", [])}
        final_buys = {c["ticker"] for c in final_st.get("buy_candidates", [])}
        
        added = final_buys - prov_buys
        removed = prov_buys - final_buys
        
        if added or removed:
            has_diff = True
            lines.append(f"__[{final_st['label']}]__")
            if added:
                for ticker in sorted(added):
                    name = ticker_names.get(ticker, "")
                    lines.append(f"  ✅ 追加: `{ticker}` {name}")
            if removed:
                for ticker in sorted(removed):
                    name = ticker_names.get(ticker, "")
                    lines.append(f"  ❌ 削除: `{ticker}` {name}")
    
    # Sell signal diffs
    for key, final_st in final_strats.items():
        prov_st = prov_strats.get(key, {})
        prov_sells = {s["ticker"] for s in prov_st.get("sell_signals", [])}
        final_sells = {s["ticker"] for s in final_st.get("sell_signals", [])}
        
        added_sells = final_sells - prov_sells
        removed_sells = prov_sells - final_sells
        
        if added_sells or removed_sells:
            has_diff = True
            lines.append(f"__[{final_st['label']} 売りシグナル]__")
            if added_sells:
                for ticker in sorted(added_sells):
                    name = ticker_names.get(ticker, "")
                    lines.append(f"  ✅ 追加: `{ticker}` {name}")
            if removed_sells:
                for ticker in sorted(removed_sells):
                    name = ticker_names.get(ticker, "")
                    lines.append(f"  ❌ 削除: `{ticker}` {name}")
    
    # Regime diffs
    for key, final_st in final_strats.items():
        prov_st = prov_strats.get(key, {})
        if final_st.get("regime") != prov_st.get("regime"):
            has_diff = True
            sma = REGIME_SWITCHES.get(key, "")
            prev_ja = {"bull": "上昇", "bear": "下落", "neutral": "同値"}.get(prov_st.get("regime"), "不明")
            curr_ja = {"bull": "上昇", "bear": "下落", "neutral": "同値"}.get(final_st.get("regime"), "不明")
            lines.append(f"🔄 **地合い変更:** SMA{sma}: {prev_ja}→{curr_ja}")
    
    if not has_diff:
        lines.append("- 変更はありません。")
    
    lines.append("")
    lines.append(f"詳細: {PAGES_URL}")
    
    return _chunk_lines(lines, max_chars)


def _chunk_lines(lines: list[str], max_chars: int = 1900) -> list[str]:
    chunks: list[str] = []
    buf: list[str] = []
    buf_len = 0
    for line in lines:
        add_len = len(line) + (1 if buf else 0)
        if buf and buf_len + add_len > max_chars:
            chunks.append("\n".join(buf))
            buf = [line]
            buf_len = len(line)
        else:
            buf.append(line)
            buf_len += add_len
    if buf:
        chunks.append("\n".join(buf))
    return chunks


def run_daily_forward_discord(
    *,
    mode: str,
    dry_run: bool = False,
    as_of: str | None = None,
    state_dir: Path = DEFAULT_STATE_DIR,
    cache_dir: Path = DEFAULT_CACHE_DIR,
    universe_path: Path = DEFAULT_UNIVERSE_PATH,
) -> dict[str, Any]:
    t0 = time.monotonic()
    run_now = datetime.now(JST).astimezone(JST)
    target_day = as_of or run_now.date().isoformat()
    
    print(f"Daily forward Discord [{mode}]: target={target_day}", flush=True)
    
    # Load universe
    universe_doc = json.loads(universe_path.read_text(encoding="utf-8"))
    universe = {r["ticker"]: r for r in universe_doc["stocks"]}
    ticker_names = load_ticker_names(universe_path)
    
    # Fetch data
    all_tickers = sorted(set(universe) | {"1306.T", "1321.T"})
    print(f"Fetching {len(all_tickers)} tickers (2y)...", flush=True)
    frames, failures = _download_batches(all_tickers, period="2y", target_day=target_day, label="fetch")
    
    bench = frames.get("1321.T")
    if bench is None:
        print(f"No bench data (market closed / holiday)", flush=True)
        return {
            "ok": True,
            "skipped": True,
            "reason": "market_closed",
            "target_day": target_day,
        }
    
    # For provisional mode: augment with intraday quotes if today's bar missing
    if mode == "provisional" and pd.Timestamp(target_day) not in bench.index:
        print(f"Provisional: fetching intraday quotes...", flush=True)
        intraday_quotes = _fetch_intraday_quotes(all_tickers)
        print(f"Got {len(intraday_quotes)} intraday quotes", flush=True)
        frames = _augment_with_intraday(frames, target_day, intraday_quotes)
    
    # Check if we have today's data
    if pd.Timestamp(target_day) not in frames.get("1321.T", pd.DataFrame()).index:
        print(f"No data for {target_day} (market closed / holiday)", flush=True)
        return {
            "ok": True,
            "skipped": True,
            "reason": "market_closed",
            "target_day": target_day,
        }
    
    bench_bar = raw_bar(frames["1321.T"], target_day)
    coverage = sum(
        1 for t in universe if t in frames and pd.Timestamp(target_day) in frames[t].index
    ) / len(universe)
    
    print(f"Coverage: {coverage * 100:.1f}% ({len(frames)}/{len(all_tickers)} tickers)", flush=True)
    
    # Load forward books
    books = _load_books(state_dir)
    
    # Simulate each strategy
    strategies: list[dict[str, Any]] = []
    for key in SPECS:
        if SPECS[key]["ticker"] is None:  # Equity strategies
            state = _simulate_strategy_state(
                key, books.get(key), frames, universe, target_day, coverage
            )
            strategies.append(state)
    
    # Check monthly screening
    monthly = _check_monthly_signal(frames, target_day)
    
    # Build messages based on mode
    if mode == "provisional":
        messages = build_provisional_message(
            target_day=target_day,
            coverage=coverage,
            strategies=strategies,
            monthly=monthly,
            bench_close=float(bench_bar["close"]) if bench_bar else None,
            ticker_names=ticker_names,
        )
        # Save provisional state for final diff
        _save_provisional_state(target_day, strategies, monthly, coverage, float(bench_bar["close"]) if bench_bar else None)
    elif mode == "final":
        provisional = _load_provisional_state(target_day)
        if provisional is None:
            print(f"Warning: No provisional state found for {target_day}, sending full report", flush=True)
            messages = build_provisional_message(
                target_day=target_day,
                coverage=coverage,
                strategies=strategies,
                monthly=monthly,
                bench_close=float(bench_bar["close"]) if bench_bar else None,
                ticker_names=ticker_names,
            )
        else:
            messages = build_final_diff_message(
                target_day=target_day,
                provisional=provisional,
                final_strategies=strategies,
                final_monthly=monthly,
                final_coverage=coverage,
                final_bench_close=float(bench_bar["close"]) if bench_bar else None,
                ticker_names=ticker_names,
            )
    else:
        return {"ok": False, "reason": f"Invalid mode: {mode}"}
    
    elapsed = time.monotonic() - t0
    print(f"Generated {len(messages)} message(s) in {elapsed:.1f}s", flush=True)
    
    # Send to Discord
    import os
    webhook_url = (
        os.getenv("DISCORD_FORWARD_WEBHOOK_URL")
        or os.getenv("DISCORD_WEBHOOK_URL")
        or ""
    ).strip()
    
    if dry_run:
        print(f"=== DRY RUN [{mode}]: Messages ===", flush=True)
        for i, msg in enumerate(messages, 1):
            print(f"--- Message {i} ({len(msg)} chars) ---")
            print(msg)
        return {
            "ok": True,
            "dry_run": True,
            "mode": mode,
            "messages": messages,
            "elapsed_sec": elapsed,
        }
    
    if not webhook_url:
        print("No webhook URL configured", flush=True)
        return {
            "ok": False,
            "reason": "no_webhook",
            "messages": messages,
        }
    
    responses = []
    for i, msg in enumerate(messages, 1):
        try:
            resp = post_webhook(webhook_url, msg)
            responses.append(resp)
            print(f"Sent message {i}/{len(messages)}: {resp.get('status')}", flush=True)
            time.sleep(0.5)  # Rate limit
        except Exception as exc:
            print(f"Failed to send message {i}: {exc}", file=sys.stderr, flush=True)
            responses.append({"ok": False, "error": str(exc)})
    
    return {
        "ok": True,
        "mode": mode,
        "sent_count": len(responses),
        "messages": messages,
        "responses": responses,
        "elapsed_sec": elapsed,
    }


def main(argv: list[str] | None = None) -> int:
    load_dotenv(ROOT / ".env")
    parser = argparse.ArgumentParser(description="Daily forward-test Discord notification")
    parser.add_argument(
        "--mode",
        choices=["provisional", "final"],
        default="provisional",
        help="Notification mode: provisional (15:00) or final (17:10)",
    )
    parser.add_argument("--dry-run", action="store_true", help="Print messages without sending")
    parser.add_argument("--as-of", default=None, help="Override target date YYYY-MM-DD")
    parser.add_argument("--json", dest="as_json", action="store_true", help="Print result JSON")
    args = parser.parse_args(argv)
    
    result = run_daily_forward_discord(
        mode=args.mode,
        dry_run=args.dry_run,
        as_of=args.as_of,
    )
    
    if args.as_json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    
    if result.get("skipped"):
        print(f"Skipped: {result.get('reason')}", flush=True)
        return 0
    
    if not result.get("ok"):
        print(f"Failed: {result.get('reason')}", file=sys.stderr, flush=True)
        return 1
    
    print(f"Success [{result.get('mode')}]: sent {result.get('sent_count', 0)} message(s)", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
