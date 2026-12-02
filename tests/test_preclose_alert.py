"""Tests for pre-close forward-test preview and Discord buy alert."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime
import importlib.util
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd
import pytest

from signalforge.paper.forward_test import (
    JST,
    create_book,
    fingerprint,
    strategy_candidates,
)
from signalforge.paper.preclose import (
    build_preclose_messages,
    forward_webhook_url_from_env,
    merge_intraday_frame,
    notify_preclose,
    prefilter_tickers,
    simulate_preclose,
)


def _load_runner():
    path = Path(__file__).parents[1] / "scripts/run_preclose_alert.py"
    spec = importlib.util.spec_from_file_location("run_preclose_alert", path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _make_series(
    dates: pd.DatetimeIndex,
    closes: list[float],
    *,
    volumes: list[float] | None = None,
    highs: list[float] | None = None,
    lows: list[float] | None = None,
    opens: list[float] | None = None,
) -> pd.DataFrame:
    n = len(dates)
    c = np.asarray(closes, dtype=float)
    o = np.asarray(opens, dtype=float) if opens is not None else c * 0.995
    h = np.asarray(highs, dtype=float) if highs is not None else np.maximum(o, c) * 1.01
    l = np.asarray(lows, dtype=float) if lows is not None else np.minimum(o, c) * 0.99
    v = np.asarray(volumes, dtype=float) if volumes is not None else np.full(n, 1_000_000.0)
    return pd.DataFrame(
        {
            "open": o,
            "high": h,
            "low": l,
            "close": c,
            "volume": v,
            "dividend": np.zeros(n),
            "split": np.zeros(n),
        },
        index=dates,
    )


def test_prefilter_exact_superset_for_all_strategies():
    dates = pd.bdate_range("2025-09-01", periods=260)
    prev_day = str(dates[-2].date())
    today = str(dates[-1].date())

    # Benchmark in uptrend (bull)
    bench = _make_series(dates, list(np.linspace(500.0, 650.0, len(dates))))

    # 1) DUKE breakout ticker: uptrend, 252d high set >20d ago, volume spike yesterday, breakout today
    duke_c = list(np.linspace(1000.0, 1500.0, len(dates) - 25))
    duke_c += [1600.0]  # 252d high 25 bars before end (outside last 20 prior bars)
    duke_c += [1520.0] * 23  # consolidation box
    duke_c += [1700.0]  # today breakout
    duke_h = [x * 1.005 for x in duke_c]
    duke_h[-25] = 1650.0
    duke_v = [500_000.0] * len(dates)
    duke_v[-2] = 1_500_000.0  # yesterday volume >= 1.5x 20d avg
    duke_v[-1] = 1_000_000.0  # today turnover > 5e8
    duke_df = _make_series(dates, duke_c, volumes=duke_v, highs=duke_h, opens=[x * 0.99 for x in duke_c])

    # 2) BB+RSI ticker: steady then sharp drop to push RSI14 <= 30 yesterday, below lower BB today
    bb_c = [1000.0] * (len(dates) - 16) + [1000.0 - 15.0 * i for i in range(1, 16)] + [700.0]
    bb_df = _make_series(dates, bb_c, volumes=[2_000_000.0] * len(dates))

    # 3) Non-candidate: flat price, normal volume (RSI NaN / ~50, no volume spike)
    flat_c = [1000.0 + (i % 2) * 5.0 for i in range(len(dates))]
    flat_df = _make_series(dates, flat_c, volumes=[500_000.0] * len(dates))

    frames = {
        "1321.T": bench,
        "1001.T": duke_df,
        "1002.T": bb_df,
        "1003.T": flat_df,
    }
    universe = {
        "1001.T": {"ticker": "1001.T", "name": "デューク株", "sector_tse": "電気機器"},
        "1002.T": {"ticker": "1002.T", "name": "リバウンド株", "sector_tse": "銀行業"},
        "1003.T": {"ticker": "1003.T", "name": "フラット株", "sector_tse": "小売業"},
        "1004.T": {"ticker": "1004.T", "name": "欠損株", "sector_tse": "サービス業"},
    }

    prior_frames = {t: f.loc[:prev_day] for t, f in frames.items()}
    kept = prefilter_tickers(prior_frames, universe, prev_day)

    assert "1001.T" in kept
    assert "1002.T" in kept
    assert "1004.T" in kept  # missing tickers are kept conservatively
    assert "1003.T" not in kept  # flat non-candidate filtered out

    restricted_frames = {"1321.T": bench, **{t: frames[t] for t in kept if t in frames}}
    for strat in ("duke_stage2", "bb_rsi_120", "duke_bull_bb_bear", "rsi_recovery_120"):
        full_cands = strategy_candidates(strat, frames, universe, today)
        fast_cands = strategy_candidates(strat, restricted_frames, universe, today)
        assert fast_cands == full_cands


def test_merge_intraday_frame_normal_and_split():
    d_old = pd.bdate_range("2026-11-20", periods=5)
    cached = _make_series(d_old, [1000.0, 1010.0, 1020.0, 1030.0, 1040.0])

    # Normal intraday update: overlaps last 2 days + adds next day
    d_new = pd.bdate_range(d_old[-2], periods=3)
    fresh = _make_series(d_new, [1030.0, 1040.0, 1055.0])
    merged, needs_full = merge_intraday_frame(cached, fresh)
    assert not needs_full
    assert merged is not None
    assert len(merged) == 6
    assert float(merged.iloc[-1]["close"]) == 1055.0

    # Split event after cache -> triggers full 2y refresh
    fresh_split = _make_series(d_new, [515.0, 520.0, 525.0])
    fresh_split.iloc[-1, fresh_split.columns.get_loc("split")] = 2.0
    merged_s, needs_full_s = merge_intraday_frame(cached, fresh_split)
    assert needs_full_s and merged_s is None

    # Retroactive close mismatch on overlap (>1%) -> triggers full 2y refresh
    fresh_adj = _make_series(d_new, [515.0, 520.0, 525.0])
    merged_a, needs_full_a = merge_intraday_frame(cached, fresh_adj)
    assert needs_full_a and merged_a is None


def test_simulate_preclose_does_not_mutate_books_and_generates_buys_and_stops():
    dates = pd.bdate_range("2025-10-01", periods=260)
    prev_day = str(dates[-2].date())
    today = str(dates[-1].date())
    start_day = str(dates[-5].date())

    bench = _make_series(dates, list(np.linspace(500.0, 650.0, len(dates))))

    # BB+RSI buy candidate on today
    bb_c = [1000.0] * (len(dates) - 16) + [1000.0 - 15.0 * i for i in range(1, 16)] + [700.0]
    bb_df = _make_series(dates, bb_c, volumes=[2_000_000.0] * len(dates))

    # Held stock that hits standing stop intraday today
    held_df = _make_series(dates, [1000.0] * len(dates), volumes=[1_000_000.0] * len(dates))
    held_df.iloc[-1, held_df.columns.get_loc("low")] = 850.0
    held_df.iloc[-1, held_df.columns.get_loc("close")] = 880.0

    frames = {"1321.T": bench, "1306.T": bench, "7203.T": bb_df, "6758.T": held_df}
    universe = {
        "7203.T": {"ticker": "7203.T", "name": "トヨタ自動車", "sector_tse": "輸送用機器"},
        "6758.T": {"ticker": "6758.T", "name": "ソニーグループ", "sector_tse": "電気機器"},
    }
    u_hash = fingerprint(universe)
    reg_time = datetime.fromisoformat(f"{start_day}T17:00:00+09:00")
    book = create_book("bb_rsi_120", reg_time, u_hash)
    book["last_session"] = prev_day
    book["cash"] = 2_000_000.0
    book["positions"]["6758.T"] = {
        "kind": "bb",
        "shares": 100.0,
        "entry": 1000.0,
        "spent": 100_105.0,
        "sector": "電気機器",
        "budget": 600_000.0,
        "stop": 900.0,
        "armed": False,
        "tranches": 1,
        "age": 3,
        "mark": 1000.0,
    }
    books = {"bb_rsi_120": book}
    snapshot = deepcopy(books)

    summary = simulate_preclose(
        books,
        frames,
        universe,
        today,
        now=datetime.fromisoformat(f"{today}T15:02:00+09:00"),
        coverage=0.99,
        ticker_names={"7203.T": "トヨタ自動車", "6758.T": "ソニーグループ", "1321.T": "日経225連動型上場投信"},
        strategies=["bb_rsi_120"],
    )

    assert books == snapshot  # Never mutated!
    assert summary["ok"] and summary["market_open"]
    assert summary["total_buys"] == 1
    assert summary["total_sells"] == 1
    s = summary["strategies"][0]
    buy = s["buy_orders"][0]
    assert buy["ticker"] == "7203.T"
    assert buy["name"] == "トヨタ自動車"
    assert buy["url"] == "https://finance.yahoo.co.jp/quote/7203.T"
    assert buy["shares"] > 0 and buy["shares"] % 100 == 0
    assert buy["stop_est"] is not None and buy["stop_est"] < buy["price"]
    assert not buy["is_add"]
    assert len(s["intraday_stops"]) == 1
    assert s["intraday_stops"][0]["ticker"] == "6758.T"


def test_simulate_preclose_market_closed_skips_notify():
    dates = pd.bdate_range("2026-11-20", periods=5)
    bench = _make_series(dates, [600.0] * 5)
    summary = simulate_preclose(
        {},
        {"1321.T": bench},
        {},
        "2026-12-03",
        now=datetime(2026, 12, 3, 15, 0, tzinfo=JST),
    )
    assert not summary["market_open"]
    res = notify_preclose(summary, webhook_url="https://discord.com/api/webhooks/test")
    assert res["skipped"] and res["reason"] == "no_intraday_bar"


def test_build_preclose_messages_formatting_and_chunking():
    buys = [
        {
            "ticker": f"{1000 + i}.T",
            "name": f"テスト銘柄{i}",
            "url": f"https://finance.yahoo.co.jp/quote/{1000 + i}.T",
            "side": "buy",
            "shares": 100,
            "price": 2500.0,
            "est_amount": 250_000.0,
            "stop_est": 2250.0,
            "kind": "duke",
            "is_add": i == 0,
            "reason": None,
            "sector": "電気機器",
        }
        for i in range(25)
    ]
    summary = {
        "ok": True,
        "market_open": True,
        "as_of": "2026-12-03",
        "fetched_at": "2026-12-03T15:01:00+09:00",
        "bench_close": 632.1,
        "regimes": {150: "bull", 200: "bull", 250: "bear"},
        "coverage": 0.995,
        "total_buys": len(buys),
        "total_sells": 0,
        "has_signals": True,
        "strategies": [
            {
                "strategy": "duke_bull_bb_bear_sma250",
                "label": "地合い切替 SMA250：上昇DUKE／下落BB＋RSI",
                "already_recorded": False,
                "stale_book": False,
                "regime": "bear",
                "buy_orders": buys,
                "sell_orders": [],
                "intraday_stops": [],
                "skipped_candidates": [],
            }
        ],
    }
    msgs = build_preclose_messages(summary, max_chars=900)
    assert len(msgs) >= 2
    assert all(len(m) <= 900 for m in msgs)
    joined = "\n".join(msgs)
    assert "[1000.T テスト銘柄0](<https://finance.yahoo.co.jp/quote/1000.T>)" in joined
    assert "買い増し" in joined
    assert "新規買い" in joined
    assert "損切目安" in joined
    assert "SMA150:上 / SMA200:上 / SMA250:下" in joined


def test_notify_preclose_env_precedence_and_post(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", "https://discord.com/api/webhooks/default")
    monkeypatch.delenv("DISCORD_FORWARD_WEBHOOK_URL", raising=False)
    assert forward_webhook_url_from_env() == "https://discord.com/api/webhooks/default"

    monkeypatch.setenv("DISCORD_FORWARD_WEBHOOK_URL", "https://discord.com/api/webhooks/forward")
    assert forward_webhook_url_from_env() == "https://discord.com/api/webhooks/forward"

    summary_empty = {
        "ok": True,
        "market_open": True,
        "as_of": "2026-12-03",
        "fetched_at": "2026-12-03T15:00:00+09:00",
        "bench_close": 632.0,
        "regimes": {150: "bull", 200: "bull", 250: "bull"},
        "coverage": 1.0,
        "total_buys": 0,
        "total_sells": 0,
        "has_signals": False,
        "strategies": [],
    }
    skipped = notify_preclose(summary_empty, only_if_signals=True)
    assert skipped["skipped"] and skipped["reason"] == "no_signals"

    with patch("signalforge.paper.preclose.post_webhook") as mock_post:
        mock_post.return_value = {"ok": True, "status": 204, "body": ""}
        res = notify_preclose(summary_empty)
        assert res["ok"] and not res["skipped"]
        assert mock_post.call_count == 1
        assert mock_post.call_args[0][0] == "https://discord.com/api/webhooks/forward"
        assert "本日の新規買いシグナルはありません" in mock_post.call_args[0][1]


def test_runner_cutoff_and_completed_cache_strips_today(tmp_path: Path):
    runner = _load_runner()
    assert not runner._past_cutoff(datetime(2026, 12, 3, 15, 25, tzinfo=JST), "15:28")
    assert runner._past_cutoff(datetime(2026, 12, 3, 15, 29, tzinfo=JST), "15:28")

    dates = pd.to_datetime(["2026-12-01", "2026-12-02", "2026-12-03"])
    df = _make_series(dates, [1000.0, 1010.0, 1020.0])
    runner._save_completed_cache(tmp_path, {"7203.T": df}, target_day="2026-12-03")
    saved = pd.read_pickle(tmp_path / "7203.T.pkl")
    assert str(saved.index.max().date()) == "2026-12-02"
    assert pd.Timestamp("2026-12-03") not in saved.index
