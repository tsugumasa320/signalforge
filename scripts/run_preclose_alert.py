#!/usr/bin/env python3
"""Fetch pre-close intraday prices and notify Discord of provisional forward buys.

Never modifies ``data/paper/forward_tests/*.json`` and never writes an unfinished
current-day bar to ``data/forward_cache``.
"""
from __future__ import annotations

import argparse
from datetime import datetime
import json
from pathlib import Path
import sys
import time
from typing import Any

from dotenv import load_dotenv
import pandas as pd
import yfinance as yf

from signalforge.paper.forward_test import JST, SPECS
from signalforge.paper.preclose import (
    DEFAULT_CACHE_DIR,
    DEFAULT_STATE_DIR,
    DEFAULT_UNIVERSE_PATH,
    clean_history,
    load_ticker_names,
    merge_intraday_frame,
    notify_preclose,
    prefilter_tickers,
    simulate_preclose,
)

ROOT = Path(__file__).resolve().parents[1]
BATCH_SIZE = 80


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


def _load_cache(cache_dir: Path, tickers: list[str]) -> dict[str, pd.DataFrame]:
    frames: dict[str, pd.DataFrame] = {}
    if not cache_dir.exists():
        return frames
    for ticker in tickers:
        path = cache_dir / f"{ticker}.pkl"
        if not path.exists():
            continue
        try:
            df = pd.read_pickle(path)
            if df is not None and not df.empty:
                frames[ticker] = df
        except Exception:
            continue
    return frames


def _save_completed_cache(cache_dir: Path, frames: dict[str, pd.DataFrame], target_day: str) -> None:
    """Persist strictly completed bars (< target_day) so run_forward_tests never sees an unfinished day."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    cutoff = pd.Timestamp(target_day)
    for ticker, df in frames.items():
        completed = df.loc[df.index < cutoff]
        if not completed.empty:
            completed.to_pickle(cache_dir / f"{ticker}.pkl")


def _past_cutoff(now_jst: datetime, cutoff_hm: str) -> bool:
    hour_s, min_s = cutoff_hm.strip().split(":", 1)
    cutoff_minutes = int(hour_s) * 60 + int(min_s)
    now_minutes = now_jst.hour * 60 + now_jst.minute
    return now_minutes > cutoff_minutes


def fetch_preclose_frames(
    universe: dict[str, dict[str, Any]],
    books: dict[str, dict[str, Any]],
    target_day: str,
    *,
    cache_dir: Path = DEFAULT_CACHE_DIR,
    save_completed_cache: bool = False,
) -> tuple[dict[str, pd.DataFrame], float, str]:
    """Fetch frames through ``target_day`` using the fastest safe path.

    Returns ``(frames, coverage, mode)`` where ``mode`` is one of
    ``'market_closed'``, ``'fast_prefilter'``, ``'warm_merge'``, or ``'cold_full'``.
    """
    all_tickers = sorted(set(universe) | {"1306.T", "1321.T"})
    bench_fresh, _ = _download_batches(["1321.T", "1306.T"], period="10d", target_day=target_day, label="bench")
    bench_df = bench_fresh.get("1321.T")
    if bench_df is None or pd.Timestamp(target_day) not in bench_df.index:
        return {}, 0.0, "market_closed"

    prior_dates = bench_df.index[bench_df.index < pd.Timestamp(target_day)]
    prev_session = str(prior_dates[-1].date()) if len(prior_dates) else None

    cached = _load_cache(cache_dir, all_tickers)
    fresh_cached_count = (
        sum(
            1
            for t in universe
            if t in cached and str(cached[t].index.max().date()) >= prev_session
        )
        if prev_session
        else 0
    )
    fresh_ratio = fresh_cached_count / len(universe) if universe else 0.0

    # Fast path: cache is fresh through prev_session -> fetch only exact prefilter + held/pending/ETFs.
    if prev_session and fresh_ratio >= 0.95 and "1321.T" in cached and "1306.T" in cached:
        held_or_pending: set[str] = {"1321.T", "1306.T"}
        for b in books.values():
            held_or_pending |= set(b.get("positions", {}).keys())
            held_or_pending |= {o["ticker"] for o in b.get("pending", [])}
        prefiltered = prefilter_tickers(cached, universe, prev_session)
        targets = sorted(prefiltered | held_or_pending)
        print(
            f"fast path: cache_fresh={fresh_ratio:.1%}, fetching {len(targets)}/{len(all_tickers)} targets",
            flush=True,
        )
        recent, _ = _download_batches(targets, period="5d", target_day=target_day, label="intraday")
        frames = dict(cached)
        need_full: list[str] = []
        for t in targets:
            merged, refresh = merge_intraday_frame(cached.get(t), recent.get(t))
            if refresh:
                need_full.append(t)
            elif merged is not None:
                frames[t] = merged
        if need_full:
            print(f"re-downloading 2y for {len(need_full)} split/uncached tickers", flush=True)
            full_dl, _ = _download_batches(need_full, period="2y", target_day=target_day, label="full-fix")
            frames.update(full_dl)
        target_universe = [t for t in targets if t in universe]
        ok_count = sum(
            1 for t in target_universe if t in frames and str(frames[t].index[-1].date()) == target_day
        )
        coverage = (ok_count / len(target_universe)) if target_universe else 1.0
        return frames, coverage, "fast_prefilter"

    # Warm-stale path: cache exists for >=90% of universe and is within 15 calendar days.
    max_cached_dates = [cached[t].index.max() for t in cached if t in universe]
    cache_age_days = (
        (pd.Timestamp(target_day) - pd.Series(max_cached_dates).median()).days
        if max_cached_dates
        else 999
    )
    if len(cached) >= 0.90 * len(universe) and cache_age_days <= 15:
        print(
            f"warm path: cache_size={len(cached)}/{len(all_tickers)}, median_age={cache_age_days}d -> fetching 1mo",
            flush=True,
        )
        recent, _ = _download_batches(all_tickers, period="1mo", target_day=target_day, label="warm-1mo")
        frames = dict(cached)
        need_full = []
        for t in all_tickers:
            merged, refresh = merge_intraday_frame(cached.get(t), recent.get(t))
            if refresh:
                need_full.append(t)
            elif merged is not None:
                frames[t] = merged
        if need_full:
            print(f"re-downloading 2y for {len(need_full)} split/uncached tickers", flush=True)
            full_dl, _ = _download_batches(need_full, period="2y", target_day=target_day, label="full-fix")
            frames.update(full_dl)
        if save_completed_cache:
            _save_completed_cache(cache_dir, frames, target_day)
        coverage = sum(
            1 for t in universe if t in frames and str(frames[t].index[-1].date()) == target_day
        ) / len(universe)
        return frames, coverage, "warm_merge"

    # Cold path: download full 2y history for universe.
    print(f"cold path: downloading 2y for {len(all_tickers)} tickers", flush=True)
    frames, _ = _download_batches(all_tickers, period="2y", target_day=target_day, label="cold-2y")
    if save_completed_cache:
        _save_completed_cache(cache_dir, frames, target_day)
    coverage = sum(
        1 for t in universe if t in frames and str(frames[t].index[-1].date()) == target_day
    ) / len(universe)
    return frames, coverage, "cold_full"


def run_preclose_alert(
    *,
    dry_run: bool = False,
    only_if_signals: bool = False,
    cutoff_jst: str | None = None,
    as_of: str | None = None,
    cached: bool = False,
    save_completed_cache: bool = False,
    strategies: list[str] | None = None,
    state_dir: Path = DEFAULT_STATE_DIR,
    cache_dir: Path = DEFAULT_CACHE_DIR,
    universe_path: Path = DEFAULT_UNIVERSE_PATH,
    now: datetime | None = None,
) -> dict[str, Any]:
    t0 = time.monotonic()
    run_now = (now or datetime.now(JST)).astimezone(JST)

    if cutoff_jst and not as_of and _past_cutoff(run_now, cutoff_jst):
        print(
            f"Skipped: current time {run_now.strftime('%H:%M JST')} is past cutoff {cutoff_jst} JST.",
            flush=True,
        )
        return {"ok": True, "skipped": True, "reason": "past_cutoff"}

    universe_doc = json.loads(universe_path.read_text(encoding="utf-8"))
    universe = {r["ticker"]: r for r in universe_doc["stocks"]}
    ticker_names = load_ticker_names(universe_path)

    books: dict[str, dict[str, Any]] = {}
    for key in SPECS:
        path = state_dir / f"{key}.json"
        if path.exists():
            books[key] = json.loads(path.read_text(encoding="utf-8"))
    if not books:
        raise RuntimeError(f"No forward books found under {state_dir}")

    all_tickers = sorted(set(universe) | {"1306.T", "1321.T"})
    if cached:
        frames = _load_cache(cache_dir, all_tickers)
        bench = frames.get("1321.T")
        if bench is None or bench.empty:
            raise RuntimeError(f"Cached 1321.T not found under {cache_dir}")
        target_day = as_of or str(bench.index.max().date())
        coverage = sum(
            1 for t in universe if t in frames and pd.Timestamp(target_day) in frames[t].index
        ) / len(universe)
        mode = "cached"
    else:
        target_day = as_of or run_now.date().isoformat()
        frames, coverage, mode = fetch_preclose_frames(
            universe,
            books,
            target_day,
            cache_dir=cache_dir,
            save_completed_cache=save_completed_cache,
        )
        if mode == "market_closed":
            print(
                f"No intraday bar for 1321.T on {target_day} (market closed / holiday); skipping Discord.",
                flush=True,
            )
            return {"ok": True, "skipped": True, "reason": "market_closed", "as_of": target_day}

    summary = simulate_preclose(
        books,
        frames,
        universe,
        target_day,
        now=run_now,
        coverage=coverage,
        ticker_names=ticker_names,
        strategies=strategies,
    )
    summary["fetch_mode"] = mode
    summary["elapsed_sec"] = round(time.monotonic() - t0, 2)

    notify_result = notify_preclose(
        summary,
        dry_run=dry_run,
        only_if_signals=only_if_signals,
    )
    return {"summary": summary, "discord": notify_result}


def main(argv: list[str] | None = None) -> int:
    load_dotenv(ROOT / ".env")
    parser = argparse.ArgumentParser(description="Pre-close forward-test buy alert for Discord")
    parser.add_argument("--dry-run", action="store_true", help="Print Discord message without sending")
    parser.add_argument("--only-if-signals", action="store_true", help="Send only when buy/sell signals exist")
    parser.add_argument(
        "--cutoff-jst",
        default=None,
        help="Skip sending if current JST time is past HH:MM (e.g. 15:28 for delayed CI crons)",
    )
    parser.add_argument("--as-of", default=None, help="Override target date YYYY-MM-DD (for testing)")
    parser.add_argument("--cached", action="store_true", help="Use local data/forward_cache only")
    parser.add_argument(
        "--save-completed-cache",
        action="store_true",
        help="Save completed bars (< target_day) to data/forward_cache after a full/warm fetch",
    )
    parser.add_argument(
        "--strategies",
        default=None,
        help="Comma-separated strategy keys to evaluate (default: all)",
    )
    parser.add_argument("--json", dest="as_json", action="store_true", help="Print summary JSON")
    args = parser.parse_args(argv)

    strat_list = [s.strip() for s in args.strategies.split(",") if s.strip()] if args.strategies else None
    result = run_preclose_alert(
        dry_run=args.dry_run,
        only_if_signals=args.only_if_signals,
        cutoff_jst=args.cutoff_jst,
        as_of=args.as_of,
        cached=args.cached,
        save_completed_cache=args.save_completed_cache,
        strategies=strat_list,
    )

    if args.as_json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    discord = result.get("discord")
    if not discord:
        return 0

    if args.dry_run or discord.get("skipped"):
        reason = discord.get("reason", "")
        print(f"discord: skipped ({reason})", flush=True)
        for i, msg in enumerate(discord.get("messages") or [], 1):
            print(f"--- message {i} ({len(msg)} chars) ---")
            print(msg)
    elif discord.get("ok"):
        print(f"discord: sent {discord.get('sent_count', 1)} message(s)", flush=True)
    else:
        print(f"discord: failed ({discord})", file=sys.stderr, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
