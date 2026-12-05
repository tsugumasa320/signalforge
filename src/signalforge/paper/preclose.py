"""Post-close forward-test buy candidates and Discord notification.

Evaluates the entry rules in ``signalforge.paper.forward_test`` on the completed
session (after the 15:30 JST close) WITHOUT applying the forward test's 3M JPY
capital, 5-position, 2-per-sector, or tranche limits, so the user sees every
stock that triggers a strategy buy signal for the next open. Also reports stop/exit
signals on currently held forward-book positions as a reference, without ever
mutating ``data/paper/forward_tests/*.json``.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime
import json
import math
import os
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from signalforge.ai.discord_notify import post_webhook
from signalforge.paper.forward_test import (
    JST,
    REGIME_SWITCHES,
    SPECS,
    advance_book,
    good_bar,
    market_regime,
    strategy_candidates,
    exit_signals,
)
from signalforge.report.yahoo_jp import yahoo_jp_url

ROOT = Path(__file__).resolve().parents[3]
DEFAULT_UNIVERSE_PATH = ROOT / "config/forward/universe.json"
DEFAULT_STATE_DIR = ROOT / "data/paper/forward_tests"
DEFAULT_CACHE_DIR = ROOT / "data/forward_cache"
PAGES_FORWARD_URL = "https://tsugumasa320.github.io/signalforge/"

ETF_NAMES: dict[str, str] = {
    "1321.T": "日経225連動型上場投信",
    "1306.T": "TOPIX連動型上場投信",
}

REASON_LABELS: dict[str, str] = {
    "regime_change": "地合い切替売り",
    "max_hold": "最大保有期間到達",
    "standing_stop": "ザラ場損切り到達",
    "deferred_standing_stop": "ザラ場損切り（値幅制限等で翌寄付き）",
}

KIND_GROUP_LABELS: dict[str, str] = {
    "duke": "DUKE 第2ステージ",
    "bb": "BB下限＋RSI",
    "rsi": "200日線上のRSI回復",
    "bnf": "BNF型 深い乖離（25日線−20%以下）",
}

STRATEGY_SHORT_LABELS: dict[str, str] = {
    "duke_stage2": "DUKE単体",
    "bb_rsi_120": "BB+RSI単体",
    "rsi_recovery_120": "RSI回復",
    "duke_bull_bb_bear": "SMA200切替",
    "duke_bull_bb_bear_sma150": "SMA150切替",
    "duke_bull_bb_bear_sma250": "SMA250切替",
    "bnf_deep_kairi_20": "BNF深い乖離",
}


def load_ticker_names(universe_path: Path | None = None) -> dict[str, str]:
    """Load ticker -> Japanese company name mapping from universe.json and ETFs."""
    names = dict(ETF_NAMES)
    path = universe_path or DEFAULT_UNIVERSE_PATH
    try:
        if path.exists():
            doc = json.loads(path.read_text(encoding="utf-8"))
            for stock in doc.get("stocks", []):
                ticker = stock.get("ticker")
                name = stock.get("name")
                if ticker and name:
                    names[str(ticker)] = str(name)
    except (json.JSONDecodeError, OSError):
        pass
    return names


def clean_history(df: pd.DataFrame | None) -> pd.DataFrame | None:
    """Normalize yfinance OHLCV output to the forward-test column schema."""
    if df is None or df.empty:
        return None
    d = df.rename(
        columns={
            "Open": "open",
            "High": "high",
            "Low": "low",
            "Close": "close",
            "Volume": "volume",
            "Dividends": "dividend",
            "Stock Splits": "split",
        }
    ).copy()
    d.index = pd.to_datetime(d.index).tz_localize(None).normalize()
    d = d[~d.index.duplicated(keep="last")].sort_index()
    for col in ("dividend", "split"):
        if col not in d:
            d[col] = 0.0
    required = ["open", "high", "low", "close", "volume", "dividend", "split"]
    if any(col not in d for col in required):
        return None
    return d[required].dropna(subset=["close"])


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


def prefilter_tickers(
    frames: dict[str, pd.DataFrame],
    universe: dict[str, dict[str, Any]],
    prev_session: str,
) -> set[str]:
    """Return an exact superset of universe tickers that can trigger any forward
    strategy on the session immediately following ``prev_session``.

    Only conditions determined strictly by bars through ``prev_session`` are
    checked. Tickers missing from ``frames`` or stale are included conservatively.
    """
    keep: set[str] = set()
    for ticker in universe:
        f = frames.get(ticker)
        if f is None or f.empty:
            keep.add(ticker)
            continue
        f = f.loc[:prev_session]
        if f.empty or str(f.index[-1].date()) != prev_session:
            keep.add(ticker)
            continue
        if len(f) < 20:
            continue
        c, h, v = f["close"], f["high"], f["volume"]
        delta = c.diff()
        gain = delta.clip(lower=0).rolling(14).mean()
        loss = (-delta.clip(upper=0)).rolling(14).mean()
        rsi = 100 - 100 / (1 + gain / loss.replace(0, np.nan))
        r1 = rsi.iloc[-1]
        if np.isfinite(r1) and r1 <= 30.0 + 1e-9:
            keep.add(ticker)
            continue
        if len(f) >= 200 and len(rsi) >= 2:
            r2 = rsi.iloc[-2]
            if np.isfinite(r1) and np.isfinite(r2) and r2 < 35.0 + 1e-9 and r1 >= 35.0 - 1e-9:
                keep.add(ticker)
                continue
        if len(f) >= 252:
            hi = h.rolling(252).max().iloc[-1]
            h20 = h.rolling(20).max().iloc[-1]
            v_ma20 = v.rolling(20).mean().iloc[-1]
            v_ratio = v.iloc[-1] / v_ma20 if np.isfinite(v_ma20) and v_ma20 > 0 else np.nan
            if (
                np.isfinite(hi)
                and np.isfinite(h20)
                and np.isfinite(v_ratio)
                and h20 < hi
                and v_ratio >= 1.5 - 1e-9
            ):
                keep.add(ticker)
    return keep


def merge_intraday_frame(
    cached: pd.DataFrame | None,
    fresh: pd.DataFrame | None,
) -> tuple[pd.DataFrame | None, bool]:
    """Merge a recent multi-day frame onto a cached 2y history frame.

    Returns ``(merged_frame, needs_full_refresh)``. When a new stock split or
    retroactive price adjustment is detected on overlapping dates, returns
    ``(None, True)`` so the caller can re-download the full 2y series.
    """
    if fresh is None or fresh.empty:
        return cached, False
    if cached is None or cached.empty:
        return fresh, True
    last_cached = cached.index.max()
    post = fresh.loc[fresh.index > last_cached]
    if not post.empty:
        splits = post["split"].fillna(0.0).to_numpy(dtype=float)
        if any(np.isfinite(s) and s not in (0.0, 1.0) for s in splits):
            return None, True
    overlap = cached.index.intersection(fresh.index)
    if not overlap.empty:
        c_old = cached.loc[overlap, "close"].to_numpy(dtype=float)
        c_new = fresh.loc[overlap, "close"].to_numpy(dtype=float)
        for old_v, new_v in zip(c_old, c_new):
            if np.isfinite(old_v) and np.isfinite(new_v) and old_v > 0:
                if abs(new_v / old_v - 1.0) > 0.01:
                    return None, True
    base = cached.loc[cached.index < fresh.index.min()]
    merged = pd.concat([base, fresh])
    merged = merged[~merged.index.duplicated(keep="last")].sort_index()
    return merged, False


def _estimate_stop_from_candidate(kind: str, price: float, cand: dict[str, Any]) -> float | None:
    if kind == "bnf":
        return None  # no stop; exits on SMA25 recovery or after 10 sessions
    if kind == "duke":
        box = cand.get("box")
        return max(price * 0.9, float(box)) if box is not None else price * 0.9
    atr = cand.get("atr")
    return price - 2.0 * float(atr) if atr is not None else None


def _candidate_kind(strategy: str, cand: dict[str, Any]) -> str:
    k = cand.get("kind")
    if k:
        return str(k)
    if strategy == "duke_stage2":
        return "duke"
    if strategy == "rsi_recovery_120":
        return "rsi"
    return "bb"


def _enrich_candidate(
    strategy: str,
    cand: dict[str, Any],
    names: dict[str, str],
) -> dict[str, Any]:
    ticker = str(cand["ticker"])
    price = float(cand["close"])
    kind = _candidate_kind(strategy, cand)
    return {
        "ticker": ticker,
        "name": names.get(ticker, ""),
        "url": yahoo_jp_url(ticker),
        "price": price,
        "unit_amount": price * 100.0,
        "turnover": float(cand["turnover"]),
        "stop_est": _estimate_stop_from_candidate(kind, price, cand),
        "sector": cand.get("sector") or "",
        "kind": kind,
    }


def _simulate_book_sells(
    key: str,
    original: dict[str, Any],
    frames: dict[str, pd.DataFrame],
    calendar: pd.DatetimeIndex,
    target_day: str,
    names: dict[str, str],
    coverage: float,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Check held positions in a forward book for intraday stops or exit orders.

    Never mutates ``original``.
    """
    book = deepcopy(original)
    already_recorded = bool(book.get("last_session") and book["last_session"] >= target_day)
    if already_recorded:
        sells = []
        for o in book.get("pending", []):
            if o.get("signal_date") == target_day and o.get("side") == "sell":
                bar = raw_bar(frames.get(o["ticker"]), target_day)
                sells.append(
                    {
                        "ticker": o["ticker"],
                        "name": names.get(o["ticker"], ""),
                        "url": yahoo_jp_url(o["ticker"]),
                        "price": float(bar["close"]) if bar else None,
                        "reason": o.get("reason"),
                    }
                )
        stops = [
            {
                "ticker": f["ticker"],
                "name": names.get(f["ticker"], ""),
                "url": yahoo_jp_url(f["ticker"]),
                "price": float(f["price"]),
                "reason": f["reason"],
            }
            for f in book.get("fills", [])
            if f.get("date") == target_day and f.get("reason") == "standing_stop"
        ]
        return sells, stops

    sim_now = pd.Timestamp(f"{target_day} 16:00", tz=JST)
    fills_before_target = len(book["fills"])
    for date in calendar:
        day = str(date.date())
        if day <= book["start_date"] or (book["last_session"] and day <= book["last_session"]):
            continue
        relevant = set(book["positions"]) | {o["ticker"] for o in book["pending"]} | {"1306.T", "1321.T"}
        bars = {t: raw_bar(frames.get(t), day) for t in relevant}
        cov = coverage if SPECS[key]["ticker"] is None else float(good_bar(bars.get(SPECS[key]["ticker"])))
        day_regime = market_regime(frames, day, REGIME_SWITCHES[key]) if key in REGIME_SWITCHES and day == target_day else None
        if day == target_day:
            fills_before_target = len(book["fills"])
        book = advance_book(
            book,
            day,
            bars,
            [],
            sim_now,
            coverage=cov,
            plan=(day == target_day),
            regime=day_regime,
            exit_flags=exit_signals(key, frames, book["positions"], day) if day == target_day else None,
        )
        if book["issues"]:
            break

    decision = next((d for d in reversed(book.get("decisions", [])) if d.get("date") == target_day), None)
    orders = list(decision["orders"]) if decision else []
    sells = []
    for o in orders:
        if o.get("side") != "sell":
            continue
        bar = raw_bar(frames.get(o["ticker"]), target_day)
        sells.append(
            {
                "ticker": o["ticker"],
                "name": names.get(o["ticker"], ""),
                "url": yahoo_jp_url(o["ticker"]),
                "price": float(bar["close"]) if bar else None,
                "reason": o.get("reason"),
            }
        )
    stops: list[dict[str, Any]] = [
        {
            "ticker": f["ticker"],
            "name": names.get(f["ticker"], ""),
            "url": yahoo_jp_url(f["ticker"]),
            "price": float(f["price"]),
            "reason": f["reason"],
        }
        for f in book.get("fills", [])[fills_before_target:]
        if f.get("date") == target_day and f.get("reason") == "standing_stop"
    ]
    for o in book.get("pending", []):
        if o.get("signal_date") == target_day and o.get("reason") == "deferred_standing_stop":
            bar = raw_bar(frames.get(o["ticker"]), target_day)
            stops.append(
                {
                    "ticker": o["ticker"],
                    "name": names.get(o["ticker"], ""),
                    "url": yahoo_jp_url(o["ticker"]),
                    "price": float(bar["close"]) if bar else None,
                    "reason": "deferred_standing_stop",
                }
            )
    return sells, stops


def simulate_preclose(
    books: dict[str, dict[str, Any]] | None,
    frames: dict[str, pd.DataFrame],
    universe: dict[str, dict[str, Any]],
    target_day: str,
    *,
    now: datetime | None = None,
    coverage: float = 1.0,
    ticker_names: dict[str, str] | None = None,
    strategies: list[str] | None = None,
) -> dict[str, Any]:
    """Scan pre-close buy candidates across strategies without portfolio caps.

    Buy candidates ignore the forward test's 3M JPY cash, 5-position, 2-per-sector,
    and tranche limits. Held positions in ``books`` (when provided) are still checked
    in-memory for intraday stop / exit alerts as a reference, without mutating ``books``.
    """
    run_now = (now or datetime.now(JST)).astimezone(JST)
    names = ticker_names if ticker_names is not None else load_ticker_names()
    bench_df = frames.get("1321.T")
    bench_bar = raw_bar(bench_df, target_day)
    if bench_df is None or not good_bar(bench_bar):
        return {
            "ok": False,
            "market_open": False,
            "as_of": target_day,
            "fetched_at": run_now.isoformat(),
            "reason": "no_intraday_bar",
            "signal_groups": [],
            "sell_alerts": [],
            "strategies": [],
        }

    calendar = bench_df.index[bench_df.index <= pd.Timestamp(target_day)]
    prev_session = str(calendar[-2].date()) if len(calendar) >= 2 else None
    regimes = {sma: market_regime(frames, target_day, sma) for sma in (150, 200, 250)}

    equity_specs = [k for k, spec in SPECS.items() if spec["ticker"] is None]
    selected = (
        [k for k in strategies if k in SPECS and SPECS[k]["ticker"] is None]
        if strategies is not None
        else equity_specs
    )
    book_map = books or {}

    grouped_cands: dict[str, dict[str, dict[str, Any]]] = {"duke": {}, "bb": {}, "rsi": {}, "bnf": {}}
    grouped_strats: dict[str, list[str]] = {"duke": [], "bb": [], "rsi": [], "bnf": []}
    sell_dedup: dict[tuple[str, str], dict[str, Any]] = {}
    strategy_results: list[dict[str, Any]] = []

    for key in selected:
        regime = market_regime(frames, target_day, REGIME_SWITCHES[key]) if key in REGIME_SWITCHES else None
        raw_cands = strategy_candidates(key, frames, universe, target_day)
        enriched = [
            _enrich_candidate(key, c, names)
            for c in sorted(raw_cands, key=lambda x: (-x["turnover"], x["ticker"]))
        ]
        short_label = STRATEGY_SHORT_LABELS.get(key, SPECS[key]["label"])
        for c in enriched:
            k = c["kind"]
            if short_label not in grouped_strats[k]:
                grouped_strats[k].append(short_label)
            if c["ticker"] not in grouped_cands[k]:
                grouped_cands[k][c["ticker"]] = c

        sell_orders: list[dict[str, Any]] = []
        intraday_stops: list[dict[str, Any]] = []
        if key in book_map:
            sell_orders, intraday_stops = _simulate_book_sells(
                key, book_map[key], frames, calendar, target_day, names, coverage
            )
            for item in [*intraday_stops, *sell_orders]:
                dedup_key = (str(item["ticker"]), str(item.get("reason") or "sell"))
                entry = sell_dedup.get(dedup_key)
                if entry is None:
                    sell_dedup[dedup_key] = {**item, "strategies": [short_label]}
                elif short_label not in entry["strategies"]:
                    entry["strategies"].append(short_label)

        strategy_results.append(
            {
                "strategy": key,
                "label": SPECS[key]["label"],
                "regime": regime,
                "buy_candidates": enriched,
                "sell_orders": sell_orders,
                "intraday_stops": intraday_stops,
            }
        )

    signal_groups: list[dict[str, Any]] = []
    for kind in ("duke", "bb", "rsi", "bnf"):
        items = sorted(
            grouped_cands[kind].values(),
            key=lambda x: (-x["turnover"], x["ticker"]),
        )
        if items:
            signal_groups.append(
                {
                    "kind": kind,
                    "label": KIND_GROUP_LABELS[kind],
                    "strategies": grouped_strats[kind],
                    "candidates": items,
                }
            )

    sell_alerts = sorted(
        sell_dedup.values(),
        key=lambda x: (0 if "stop" in str(x.get("reason") or "") else 1, x["ticker"]),
    )
    total_buys = sum(len(g["candidates"]) for g in signal_groups)
    total_sells = len(sell_alerts)
    return {
        "ok": True,
        "market_open": True,
        "as_of": target_day,
        "prev_session": prev_session,
        "fetched_at": run_now.isoformat(),
        "bench_close": float(bench_bar["close"]),
        "regimes": regimes,
        "coverage": float(coverage),
        "total_buys": total_buys,
        "total_sells": total_sells,
        "has_signals": (total_buys + total_sells) > 0,
        "signal_groups": signal_groups,
        "sell_alerts": sell_alerts,
        "strategies": strategy_results,
    }


def _fmt_price(value: float | None) -> str:
    if value is None or not math.isfinite(value):
        return "—"
    if value >= 1000 and abs(value - round(value)) < 0.05:
        return f"{value:,.0f}円"
    return f"{value:,.1f}円"


def _fmt_amount(value: float | None) -> str:
    if value is None or not math.isfinite(value):
        return "—"
    if value >= 100_000:
        return f"{value / 10_000:.1f}万円"
    return f"{value:,.0f}円"


def _fmt_turnover(value: float | None) -> str:
    if value is None or not math.isfinite(value):
        return "—"
    return f"{value / 1e8:.1f}億円"


def _fmt_regime_ja(value: str | None) -> str:
    if value == "bull":
        return "上"
    if value == "bear":
        return "下"
    if value == "neutral":
        return "同値"
    return "不明"


def _ticker_link(ticker: str, name: str, url: str) -> str:
    label = f"{ticker} {name}".strip()
    return f"[{label}](<{url}>)"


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


def build_preclose_messages(
    summary: dict[str, Any],
    *,
    max_chars: int = 1900,
    max_per_group: int = 20,
) -> list[str]:
    """Format a post-close signal summary into 1+ Discord-safe messages."""
    fetched_at = summary.get("fetched_at", "")
    fetched_hm = fetched_at[11:16] + " JST" if len(fetched_at) >= 16 else fetched_at
    regimes = summary.get("regimes") or {}
    regime_str = " / ".join(
        f"SMA{sma}:{_fmt_regime_ja(regimes.get(sma) or regimes.get(str(sma)))}"
        for sma in (150, 200, 250)
    )
    cov = summary.get("coverage")
    cov_str = f"{cov * 100:.1f}%" if isinstance(cov, (int, float)) else "—"

    lines: list[str] = [
        "**SignalForge 引け後 翌寄り付き買い候補（確定終値）**",
        f"対象日: `{summary.get('as_of', '—')}`（取得 {fetched_hm} / Yahoo遅延あり）",
        f"日経225 ETF (`1321.T`): {_fmt_price(summary.get('bench_close'))} | {regime_str} | 取得率: {cov_str}",
    ]

    if isinstance(cov, (int, float)) and cov < 0.95:
        lines.append("⚠ 取得率が95%未満です（一部銘柄の当日足が未反映の可能性があります）。")

    # 1. Unrestricted buy candidates grouped by signal type (sorted by turnover desc)
    lines.append("")
    lines.append("**買い候補（資金・枠上限なし／売買代金順）**")
    signal_groups = summary.get("signal_groups") or []
    if not signal_groups:
        lines.append("- 本日の買いシグナル点灯銘柄はありません。")
    else:
        for group in signal_groups:
            strat_tag = " / ".join(group.get("strategies") or [])
            header = f"__[{group['label']}]__" + (f"（{strat_tag}）" if strat_tag else "")
            lines.append(header)
            cands = group.get("candidates") or []
            for c in cands[:max_per_group]:
                stop_part = f" / 損切目安 {_fmt_price(c.get('stop_est'))}" if c.get("stop_est") is not None else ""
                sector_part = f" / {c['sector']}" if c.get("sector") else ""
                lines.append(
                    f"- {_ticker_link(c['ticker'], c.get('name', ''), c['url'])} "
                    f"— 終値 `{_fmt_price(c.get('price'))}`（100株 約{_fmt_amount(c.get('unit_amount'))}"
                    f"{stop_part} / 売買代金 {_fmt_turnover(c.get('turnover'))}{sector_part}）"
                )
            if len(cands) > max_per_group:
                lines.append(f"- …ほか {len(cands) - max_per_group} 件（売買代金上位 {max_per_group} 件を表示）")

    # 2. Optional reference sell/stop alerts for held forward-book positions
    sell_alerts = summary.get("sell_alerts") or []
    if sell_alerts:
        lines.append("")
        lines.append("**参考：仮想口座保有の売り・損切りシグナル**")
        for item in sell_alerts:
            reason_ja = REASON_LABELS.get(item.get("reason", ""), item.get("reason") or "売り")
            strat_tag = " / ".join(item.get("strategies") or [])
            strat_part = f" / {strat_tag}" if strat_tag else ""
            lines.append(
                f"- {_ticker_link(item['ticker'], item.get('name', ''), item['url'])} "
                f"— {reason_ja}（現在・目安 {_fmt_price(item.get('price'))}{strat_part}）"
            )

    lines.append("")
    lines.append("※フォワードテストの300万円・最大5銘柄等の制約を除いた全シグナル候補です（確定終値で判定。翌営業日の寄り付きで買う前提）。")
    lines.append(f"詳細: <{PAGES_FORWARD_URL}>")

    return _chunk_lines(lines, max_chars=max_chars)


def forward_webhook_url_from_env() -> str | None:
    """Return DISCORD_FORWARD_WEBHOOK_URL if set, else DISCORD_WEBHOOK_URL."""
    for key in ("DISCORD_FORWARD_WEBHOOK_URL", "DISCORD_WEBHOOK_URL"):
        raw = (os.getenv(key) or "").strip()
        if raw:
            return raw
    return None


def notify_preclose(
    summary: dict[str, Any],
    *,
    webhook_url: str | None = None,
    dry_run: bool = False,
    only_if_signals: bool = False,
) -> dict[str, Any]:
    """Build and optionally post pre-close alert messages to Discord."""
    if not summary.get("ok") or not summary.get("market_open"):
        return {
            "ok": True,
            "skipped": True,
            "reason": summary.get("reason", "market_closed"),
            "messages": [],
        }
    if only_if_signals and not summary.get("has_signals"):
        return {
            "ok": True,
            "skipped": True,
            "reason": "no_signals",
            "messages": [],
        }
    messages = build_preclose_messages(summary)
    if dry_run:
        return {"ok": True, "skipped": True, "reason": "dry_run", "messages": messages}
    url = (webhook_url or forward_webhook_url_from_env() or "").strip()
    if not url:
        return {
            "ok": False,
            "skipped": True,
            "reason": "DISCORD_WEBHOOK_URL unset",
            "messages": messages,
        }
    responses = [post_webhook(url, msg) for msg in messages]
    return {
        "ok": True,
        "skipped": False,
        "sent_count": len(responses),
        "messages": messages,
        "responses": responses,
    }
