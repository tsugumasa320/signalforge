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

    bench = _make_series(dates, list(np.linspace(500.0, 650.0, len(dates))))

    duke_c = list(np.linspace(1000.0, 1500.0, len(dates) - 25))
    duke_c += [1600.0]
    duke_c += [1520.0] * 23
    duke_c += [1700.0]
    duke_h = [x * 1.005 for x in duke_c]
    duke_h[-25] = 1650.0
    duke_v = [500_000.0] * len(dates)
    duke_v[-2] = 1_500_000.0
    duke_v[-1] = 1_000_000.0
    duke_df = _make_series(dates, duke_c, volumes=duke_v, highs=duke_h, opens=[x * 0.99 for x in duke_c])

    bb_c = [1000.0] * (len(dates) - 16) + [1000.0 - 15.0 * i for i in range(1, 16)] + [700.0]
    bb_df = _make_series(dates, bb_c, volumes=[2_000_000.0] * len(dates))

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
    assert "1004.T" in kept
    assert "1003.T" not in kept

    restricted_frames = {"1321.T": bench, **{t: frames[t] for t in kept if t in frames}}
    for strat in ("duke_stage2", "bb_rsi_120", "duke_bull_bb_bear", "rsi_recovery_120"):
        full_cands = strategy_candidates(strat, frames, universe, today)
        fast_cands = strategy_candidates(strat, restricted_frames, universe, today)
        assert fast_cands == full_cands


def test_merge_intraday_frame_normal_and_split():
    d_old = pd.bdate_range("2026-11-20", periods=5)
    cached = _make_series(d_old, [1000.0, 1010.0, 1020.0, 1030.0, 1040.0])

    d_new = pd.bdate_range(d_old[-2], periods=3)
    fresh = _make_series(d_new, [1030.0, 1040.0, 1055.0])
    merged, needs_full = merge_intraday_frame(cached, fresh)
    assert not needs_full
    assert merged is not None
    assert len(merged) == 6
    assert float(merged.iloc[-1]["close"]) == 1055.0

    fresh_split = _make_series(d_new, [515.0, 520.0, 525.0])
    fresh_split.iloc[-1, fresh_split.columns.get_loc("split")] = 2.0
    merged_s, needs_full_s = merge_intraday_frame(cached, fresh_split)
    assert needs_full_s and merged_s is None

    fresh_adj = _make_series(d_new, [515.0, 520.0, 525.0])
    merged_a, needs_full_a = merge_intraday_frame(cached, fresh_adj)
    assert needs_full_a and merged_a is None


def test_simulate_preclose_ignores_capital_and_slot_caps_and_never_mutates_books():
    """Even when a forward book has 0 cash and 5 held stocks, all buy signals are reported."""
    dates = pd.bdate_range("2025-10-01", periods=260)
    prev_day = str(dates[-2].date())
    today = str(dates[-1].date())
    start_day = str(dates[-5].date())

    bench = _make_series(dates, list(np.linspace(500.0, 650.0, len(dates))))

    # Expensive BB+RSI stock (100 shares = 7,000,000 JPY > 3M account cap!) + 2 more in same sector
    bb_expensive = [100_000.0] * (len(dates) - 16) + [100_000.0 - 1500.0 * i for i in range(1, 16)] + [70_000.0]
    bb_df1 = _make_series(dates, bb_expensive, volumes=[200_000.0] * len(dates))
    bb_c2 = [1000.0] * (len(dates) - 16) + [1000.0 - 15.0 * i for i in range(1, 16)] + [700.0]
    bb_df2 = _make_series(dates, bb_c2, volumes=[2_000_000.0] * len(dates))
    bb_df3 = _make_series(dates, bb_c2, volumes=[1_500_000.0] * len(dates))

    # Held stock that hits standing stop intraday today
    held_df = _make_series(dates, [1000.0] * len(dates), volumes=[1_000_000.0] * len(dates))
    held_df.iloc[-1, held_df.columns.get_loc("low")] = 850.0
    held_df.iloc[-1, held_df.columns.get_loc("close")] = 880.0

    # 4 other held stocks to saturate the 5-position cap
    other_df = _make_series(dates, [1000.0] * len(dates), volumes=[1_000_000.0] * len(dates))

    frames = {
        "1321.T": bench,
        "1306.T": bench,
        "9983.T": bb_df1,
        "7203.T": bb_df2,
        "7267.T": bb_df3,
        "6758.T": held_df,
        "2001.T": other_df,
        "2002.T": other_df,
        "2003.T": other_df,
        "2004.T": other_df,
    }
    universe = {
        "9983.T": {"ticker": "9983.T", "name": "ファーストリテイリング", "sector_tse": "小売業"},
        "7203.T": {"ticker": "7203.T", "name": "トヨタ自動車", "sector_tse": "小売業"},
        "7267.T": {"ticker": "7267.T", "name": "本田技研工業", "sector_tse": "小売業"},
        "6758.T": {"ticker": "6758.T", "name": "ソニーグループ", "sector_tse": "電気機器"},
    }
    u_hash = fingerprint(universe)
    reg_time = datetime.fromisoformat(f"{start_day}T17:00:00+09:00")
    book = create_book("bb_rsi_120", reg_time, u_hash)
    book["last_session"] = prev_day
    book["cash"] = 0.0  # Zero cash in forward book!
    for idx, t in enumerate(["6758.T", "2001.T", "2002.T", "2003.T", "2004.T"]):
        book["positions"][t] = {
            "kind": "bb",
            "shares": 100.0,
            "entry": 1000.0,
            "spent": 100_105.0,
            "sector": f"S{idx}",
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
        ticker_names={
            "9983.T": "ファーストリテイリング",
            "7203.T": "トヨタ自動車",
            "7267.T": "本田技研工業",
            "6758.T": "ソニーグループ",
            "1321.T": "日経225連動型上場投信",
        },
        strategies=["bb_rsi_120"],
    )

    assert books == snapshot  # Never mutated!
    assert summary["ok"] and summary["market_open"]
    # All 3 same-sector + expensive (>3M JPY) buy candidates are reported!
    assert summary["total_buys"] == 3
    group = summary["signal_groups"][0]
    assert group["kind"] == "bb"
    tickers = [c["ticker"] for c in group["candidates"]]
    assert tickers == ["9983.T", "7203.T", "7267.T"]  # Sorted by turnover desc
    assert group["candidates"][0]["unit_amount"] == pytest.approx(7_000_000.0)
    assert group["candidates"][0]["url"] == "https://finance.yahoo.co.jp/quote/9983.T"
    assert group["candidates"][0]["stop_est"] < group["candidates"][0]["price"]

    # Reference sell alert still detects the intraday stop on held 6758.T
    assert summary["total_sells"] == 1
    assert summary["sell_alerts"][0]["ticker"] == "6758.T"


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


def test_build_preclose_messages_formatting_cap_and_chunking():
    cands = [
        {
            "ticker": f"{1000 + i}.T",
            "name": f"テスト銘柄{i}",
            "url": f"https://finance.yahoo.co.jp/quote/{1000 + i}.T",
            "price": 2500.0,
            "unit_amount": 250_000.0,
            "turnover": (30 - i) * 1e8,
            "stop_est": 2250.0,
            "sector": "電気機器",
            "kind": "duke",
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
        "total_buys": len(cands),
        "total_sells": 0,
        "has_signals": True,
        "signal_groups": [
            {
                "kind": "duke",
                "label": "DUKE 第2ステージ",
                "strategies": ["DUKE単体", "SMA200切替"],
                "candidates": cands,
            }
        ],
        "sell_alerts": [],
        "strategies": [],
    }
    msgs = build_preclose_messages(summary, max_chars=900, max_per_group=20)
    assert len(msgs) >= 2
    assert all(len(m) <= 900 for m in msgs)
    joined = "\n".join(msgs)
    assert "[1000.T テスト銘柄0](<https://finance.yahoo.co.jp/quote/1000.T>)" in joined
    assert "100株 約25.0万円" in joined
    assert "損切目安 2,250円" in joined
    assert "売買代金 30.0億円" in joined
    assert "ほか 5 件" in joined
    assert "資金・枠上限なし" in joined
    assert "引け後 翌寄り付き買い候補" in joined
    assert "終値 `2,500円`" in joined
    assert "引け前" not in joined


def test_postclose_workflow_runs_after_close_only():
    workflows = Path(__file__).parents[1] / ".github/workflows"
    assert not (workflows / "preclose-discord-alert.yml").exists()
    text = (workflows / "postclose-discord-alert.yml").read_text(encoding="utf-8")
    assert '"10 8 * * 1-5"' in text
    assert "--cutoff-jst" not in text
    assert "14:47" not in text and "15:12" not in text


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
        "signal_groups": [],
        "sell_alerts": [],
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
        assert "本日の買いシグナル点灯銘柄はありません" in mock_post.call_args[0][1]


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
