"""Pre-close intraday forward-test preview and Discord notification.

Computes provisional buy/sell signals before TSE close (15:30 JST) using the
exact portfolio and entry rules in ``signalforge.paper.forward_test`` without
mutating the official append-only forward test books.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime
import json
import math
from pathlib import Path
from typing import Any
import os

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

KIND_LABELS: dict[str, str] = {
    "duke": "DUKE",
    "bb": "BB+RSI",
    "rsi": "RSI回復",
    "etf": "ETF",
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


def _estimate_stop(strategy: str, kind: str, price: float, order: dict[str, Any]) -> float | None:
    if SPECS[strategy]["ticker"] is not None:
        return None
    if kind == "duke":
        box = order.get("box")
        return max(price * 0.9, float(box)) if box is not None else price * 0.9
    atr = order.get("atr")
    return price - 2.0 * float(atr) if atr is not None else None


def _strategy_kind(strategy: str, order_or_cand: dict[str, Any]) -> str:
    if SPECS[strategy]["ticker"] is not None:
        return "etf"
    k = order_or_cand.get("kind")
    if k:
        return str(k)
    if strategy == "duke_stage2":
        return "duke"
    if strategy == "rsi_recovery_120":
        return "rsi"
    return "bb"


def _enrich_order(
    strategy: str,
    order: dict[str, Any],
    frames: dict[str, pd.DataFrame],
    target_day: str,
    names: dict[str, str],
    *,
    is_add: bool = False,
) -> dict[str, Any]:
    ticker = str(order["ticker"])
    bar = raw_bar(frames.get(ticker), target_day)
    price = float(bar["close"]) if bar and math.isfinite(bar["close"]) else None
    shares = int(round(float(order.get("shares", 0))))
    kind = _strategy_kind(strategy, order)
    stop_est = _estimate_stop(strategy, kind, price, order) if price is not None and order.get("side") == "buy" else None
    return {
        "ticker": ticker,
        "name": names.get(ticker, ""),
        "url": yahoo_jp_url(ticker),
        "side": order.get("side"),
        "shares": shares,
        "price": price,
        "est_amount": (shares * price) if price is not None else None,
        "stop_est": stop_est,
        "kind": kind,
        "is_add": is_add,
        "reason": order.get("reason"),
        "sector": order.get("sector"),
    }


def simulate_preclose(
    books: dict[str, dict[str, Any]],
    frames: dict[str, pd.DataFrame],
    universe: dict[str, dict[str, Any]],
    target_day: str,
    *,
    now: datetime | None = None,
    coverage: float = 1.0,
    ticker_names: dict[str, str] | None = None,
    strategies: list[str] | None = None,
) -> dict[str, Any]:
    """Run an in-memory pre-close simulation for ``target_day`` across strategies.

    Never mutates ``books``. Returns a JSON-serializable summary dict.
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
            "strategies": [],
        }

    calendar = bench_df.index[bench_df.index <= pd.Timestamp(target_day)]
    prev_session = str(calendar[-2].date()) if len(calendar) >= 2 else None
    regimes = {
        sma: market_regime(frames, target_day, sma)
        for sma in (150, 200, 250)
    }

    selected = strategies if strategies is not None else [k for k in SPECS if k in books]
    sim_now = pd.Timestamp(f"{target_day} 16:00", tz=JST)
    strategy_results: list[dict[str, Any]] = []

    for key in selected:
        if key not in books or key not in SPECS:
            continue
        original = books[key]
        book = deepcopy(original)
        already_recorded = bool(book.get("last_session") and book["last_session"] >= target_day)
        stale_book = bool(
            not already_recorded
            and prev_session
            and (not book.get("last_session") or book["last_session"] < prev_session)
        )
        regime = market_regime(frames, target_day, REGIME_SWITCHES[key]) if key in REGIME_SWITCHES else None

        if already_recorded:
            today_orders = [o for o in book.get("pending", []) if o.get("signal_date") == target_day]
            buy_orders = [
                _enrich_order(key, o, frames, target_day, names, is_add=o["ticker"] in book.get("positions", {}))
                for o in today_orders
                if o.get("side") == "buy"
            ]
            sell_orders = [
                _enrich_order(key, o, frames, target_day, names)
                for o in today_orders
                if o.get("side") == "sell"
            ]
            intraday_stops = [
                {
                    "ticker": f["ticker"],
                    "name": names.get(f["ticker"], ""),
                    "url": yahoo_jp_url(f["ticker"]),
                    "shares": int(round(float(f["shares"]))),
                    "price": float(f["price"]),
                    "reason": f["reason"],
                }
                for f in book.get("fills", [])
                if f.get("date") == target_day and f.get("reason") == "standing_stop"
            ]
            strategy_results.append(
                {
                    "strategy": key,
                    "label": SPECS[key]["label"],
                    "already_recorded": True,
                    "stale_book": False,
                    "last_session": original.get("last_session"),
                    "regime": regime,
                    "buy_orders": buy_orders,
                    "sell_orders": sell_orders,
                    "intraday_stops": intraday_stops,
                    "skipped_candidates": [],
                    "positions_count": len(book.get("positions", {})),
                    "cash": float(book.get("cash", 0.0)),
                    "issues": list(book.get("issues", [])),
                }
            )
            continue

        candidates = strategy_candidates(key, frames, universe, target_day)
        fills_before_target = len(book["fills"])
        for date in calendar:
            day = str(date.date())
            if day <= book["start_date"] or (book["last_session"] and day <= book["last_session"]):
                continue
            relevant = set(book["positions"]) | {o["ticker"] for o in book["pending"]}
            if day == target_day:
                relevant |= {c["ticker"] for c in candidates}
            relevant |= {"1306.T", "1321.T"}
            bars = {t: raw_bar(frames.get(t), day) for t in relevant}
            cov = coverage if SPECS[key]["ticker"] is None else float(good_bar(bars.get(SPECS[key]["ticker"])))
            day_regime = market_regime(frames, day, REGIME_SWITCHES[key]) if key in REGIME_SWITCHES and day == target_day else None
            if day == target_day:
                fills_before_target = len(book["fills"])
            book = advance_book(
                book,
                day,
                bars,
                candidates if day == target_day else [],
                sim_now,
                coverage=cov,
                plan=(day == target_day),
                regime=day_regime,
            )
            if book["issues"]:
                break

        decision = next((d for d in reversed(book.get("decisions", [])) if d.get("date") == target_day), None)
        orders = list(decision["orders"]) if decision else []
        held_at_decision = set(book.get("positions", {}).keys())

        buy_orders = [
            _enrich_order(key, o, frames, target_day, names, is_add=o["ticker"] in held_at_decision)
            for o in orders
            if o.get("side") == "buy"
        ]
        sell_orders = [
            _enrich_order(key, o, frames, target_day, names)
            for o in orders
            if o.get("side") == "sell"
        ]
        intraday_stops: list[dict[str, Any]] = [
            {
                "ticker": f["ticker"],
                "name": names.get(f["ticker"], ""),
                "url": yahoo_jp_url(f["ticker"]),
                "shares": int(round(float(f["shares"]))),
                "price": float(f["price"]),
                "reason": f["reason"],
            }
            for f in book.get("fills", [])[fills_before_target:]
            if f.get("date") == target_day and f.get("reason") == "standing_stop"
        ]
        for o in book.get("pending", []):
            if o.get("signal_date") == target_day and o.get("reason") == "deferred_standing_stop":
                bar = raw_bar(frames.get(o["ticker"]), target_day)
                intraday_stops.append(
                    {
                        "ticker": o["ticker"],
                        "name": names.get(o["ticker"], ""),
                        "url": yahoo_jp_url(o["ticker"]),
                        "shares": int(round(float(o["shares"]))),
                        "price": float(bar["close"]) if bar else None,
                        "reason": "deferred_standing_stop",
                    }
                )

        ordered_buy_tickers = {o["ticker"] for o in buy_orders}
        skipped_candidates = []
        for c in sorted(candidates, key=lambda x: (-x["turnover"], x["ticker"])):
            t = str(c["ticker"])
            if t in ordered_buy_tickers:
                continue
            skipped_candidates.append(
                {
                    "ticker": t,
                    "name": names.get(t, ""),
                    "url": yahoo_jp_url(t),
                    "close": float(c["close"]),
                    "turnover": float(c["turnover"]),
                    "kind": _strategy_kind(key, c),
                }
            )

        strategy_results.append(
            {
                "strategy": key,
                "label": SPECS[key]["label"],
                "already_recorded": False,
                "stale_book": stale_book,
                "last_session": original.get("last_session"),
                "regime": regime,
                "buy_orders": buy_orders,
                "sell_orders": sell_orders,
                "intraday_stops": intraday_stops,
                "skipped_candidates": skipped_candidates,
                "positions_count": len(book.get("positions", {})),
                "cash": float(book.get("cash", 0.0)),
                "issues": list(book.get("issues", [])),
            }
        )

    total_buys = sum(len(s["buy_orders"]) for s in strategy_results)
    total_sells = sum(len(s["sell_orders"]) + len(s["intraday_stops"]) for s in strategy_results)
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
) -> list[str]:
    """Format a pre-close simulation summary into 1+ Discord-safe messages."""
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
        "**SignalForge フォワード引け前速報（仮判定）**",
        f"対象日: `{summary.get('as_of', '—')}`（取得 {fetched_hm} / Yahoo遅延あり）",
        f"日経225 ETF (`1321.T`): {_fmt_price(summary.get('bench_close'))} | {regime_str} | 取得率: {cov_str}",
    ]

    if isinstance(cov, (int, float)) and cov < 0.95:
        lines.append("⚠ 取得率が95%未満のため、新規買い注文は自動停止されています。")

    strategies = summary.get("strategies") or []
    if any(s.get("stale_book") for s in strategies):
        lines.append("※ 前日分の確定更新が未反映の口座があるため、直近確定状態からの暫定計算です。")

    # 1. Buy orders (primary focus)
    lines.append("")
    lines.append("**買い候補（購入すべき銘柄）**")
    any_buys = False
    for s in strategies:
        buys = s.get("buy_orders") or []
        if not buys:
            continue
        any_buys = True
        lines.append(f"__[{s['label']}]__")
        for o in buys:
            action = "買い増し" if o.get("is_add") else "新規買い"
            unit = "口" if o.get("kind") == "etf" else "株"
            kind = KIND_LABELS.get(o.get("kind", ""), "")
            kind_part = f" / {kind}" if kind and s["strategy"] in REGIME_SWITCHES else ""
            stop_part = f" / 損切目安 {_fmt_price(o.get('stop_est'))}" if o.get("stop_est") is not None else ""
            lines.append(
                f"- {_ticker_link(o['ticker'], o.get('name', ''), o['url'])} "
                f"— {action} `{o['shares']:,}{unit}`（現在 {_fmt_price(o.get('price'))} / "
                f"概算 {_fmt_amount(o.get('est_amount'))}{stop_part}{kind_part}）"
            )
    if not any_buys:
        lines.append("- 本日の新規買いシグナルはありません。")

    # 2. Sells / intraday stops (only when present)
    sell_lines: list[str] = []
    for s in strategies:
        stops = s.get("intraday_stops") or []
        sells = s.get("sell_orders") or []
        if not stops and not sells:
            continue
        sell_lines.append(f"__[{s['label']}]__")
        for st in stops:
            reason_ja = REASON_LABELS.get(st.get("reason", ""), st.get("reason") or "損切り")
            sell_lines.append(
                f"- {_ticker_link(st['ticker'], st.get('name', ''), st['url'])} "
                f"— {reason_ja} `{st['shares']:,}株`（目安 {_fmt_price(st.get('price'))}）"
            )
        for o in sells:
            unit = "口" if o.get("kind") == "etf" else "株"
            reason_ja = REASON_LABELS.get(o.get("reason", ""), o.get("reason") or "売り")
            sell_lines.append(
                f"- {_ticker_link(o['ticker'], o.get('name', ''), o['url'])} "
                f"— {reason_ja} `{o['shares']:,}{unit}`（現在 {_fmt_price(o.get('price'))}）"
            )
    if sell_lines:
        lines.append("")
        lines.append("**売り・損切りシグナル**")
        lines.extend(sell_lines)

    # 3. Skipped raw candidates (compact reference when capped by 5 positions / sector / cash)
    skip_lines: list[str] = []
    for s in strategies:
        skipped = s.get("skipped_candidates") or []
        if not skipped:
            continue
        shown = ", ".join(
            f"{_ticker_link(c['ticker'], c.get('name', ''), c['url'])}({_fmt_price(c.get('close'))})"
            for c in skipped[:5]
        )
        more = f" ほか{len(skipped) - 5}件" if len(skipped) > 5 else ""
        skip_lines.append(f"- {s['label']}: {shown}{more}")
    if skip_lines:
        lines.append("")
        lines.append("**参考：シグナル点灯（枠上限・業種上限等で発注見送り）**")
        lines.extend(skip_lines)

    lines.append("")
    lines.append("※引け前データによる仮判定です（正式なフォワード記録は引け後の日次更新で確定）。")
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
