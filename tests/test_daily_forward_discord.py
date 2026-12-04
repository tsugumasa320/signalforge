"""Tests for daily forward Discord notification."""
from __future__ import annotations

from datetime import datetime
import importlib.util
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd
import pytest

from signalforge.paper.forward_test import JST


def _load_runner():
    path = Path(__file__).parents[1] / "scripts/run_daily_forward_discord.py"
    spec = importlib.util.spec_from_file_location("run_daily_forward_discord", path)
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


def test_build_daily_message_all_strategies():
    runner = _load_runner()
    
    strategies = [
        {
            "strategy": "duke_stage2",
            "label": "DUKE 第2ステージ",
            "regime": None,
            "buy_candidates": [
                {
                    "ticker": "7203.T",
                    "close": 2500.0,
                    "turnover": 30e8,
                    "sector": "輸送用機器",
                }
            ],
            "held_positions": [],
            "sell_signals": [],
        },
        {
            "strategy": "duke_bull_bb_bear",
            "label": "地合い切替 SMA200",
            "regime": "bull",
            "buy_candidates": [],
            "held_positions": [
                {"ticker": "6758.T", "shares": 100, "entry": 1000, "mark": 1050, "age": 5}
            ],
            "sell_signals": [
                {"ticker": "9983.T", "reason": "regime_change"}
            ],
        },
    ]
    
    messages = runner.build_daily_message(
        target_day="2026-12-04",
        coverage=0.98,
        strategies=strategies,
        monthly=None,
        bench_close=632.5,
        ticker_names={"7203.T": "トヨタ自動車", "6758.T": "ソニーG", "9983.T": "ファストリ"},
    )
    
    assert len(messages) >= 1
    joined = "\n".join(messages)
    assert "SignalForge 日次フォワード通知" in joined
    assert "2026-12-04" in joined
    assert "データ取得率: 98.0%" in joined
    assert "SMA200: 上昇" in joined
    assert "7203.T" in joined
    assert "トヨタ自動車" in joined
    assert "9983.T" in joined
    assert "地合い切替売り" in joined


def test_build_daily_message_no_signals_heartbeat():
    runner = _load_runner()
    
    strategies = [
        {
            "strategy": "duke_stage2",
            "label": "DUKE 第2ステージ",
            "regime": None,
            "buy_candidates": [],
            "held_positions": [],
            "sell_signals": [],
        }
    ]
    
    messages = runner.build_daily_message(
        target_day="2026-12-04",
        coverage=0.99,
        strategies=strategies,
        monthly=None,
        bench_close=632.5,
        ticker_names={},
    )
    
    joined = "\n".join(messages)
    assert "本日の買いシグナルはありません" in joined
    assert "本日の売りシグナルはありません" in joined


def test_build_daily_message_low_coverage_warning():
    runner = _load_runner()
    
    messages = runner.build_daily_message(
        target_day="2026-12-04",
        coverage=0.92,
        strategies=[],
        monthly=None,
        bench_close=632.5,
        ticker_names={},
    )
    
    joined = "\n".join(messages)
    assert "⚠" in joined
    assert "95%未満" in joined


def test_build_daily_message_monthly_signal():
    runner = _load_runner()
    
    monthly = {
        "signal_date": "2026-11-29",
        "entry_date": "2026-12-02",
        "n_targets": 5,
        "targets": [
            {"ticker": "7203.T", "weight": 0.2},
            {"ticker": "6758.T", "weight": 0.2},
        ],
    }
    
    messages = runner.build_daily_message(
        target_day="2026-11-29",
        coverage=0.99,
        strategies=[],
        monthly=monthly,
        bench_close=632.5,
        ticker_names={"7203.T": "トヨタ自動車", "6758.T": "ソニーG"},
    )
    
    joined = "\n".join(messages)
    assert "月次長期トレンド TOP5スクリーニング" in joined
    assert "2026-11-29" in joined
    assert "2026-12-02" in joined
    assert "7203.T" in joined
    assert "配分 20%" in joined


def test_build_daily_message_chunking():
    runner = _load_runner()
    
    # Create many candidates to force chunking
    buy_cands = [
        {
            "ticker": f"{1000 + i}.T",
            "close": 2500.0,
            "turnover": 30e8,
            "sector": "電気機器",
        }
        for i in range(30)
    ]
    
    strategies = [
        {
            "strategy": "duke_stage2",
            "label": "DUKE 第2ステージ",
            "regime": None,
            "buy_candidates": buy_cands,
            "held_positions": [],
            "sell_signals": [],
        }
    ]
    
    messages = runner.build_daily_message(
        target_day="2026-12-04",
        coverage=0.99,
        strategies=strategies,
        monthly=None,
        bench_close=632.5,
        ticker_names={},
        max_chars=800,
    )
    
    # Should produce multiple messages
    assert len(messages) >= 2
    # Each should be under limit
    assert all(len(m) <= 800 for m in messages)


def test_run_daily_forward_discord_market_closed(monkeypatch: pytest.MonkeyPatch):
    runner = _load_runner()
    
    # Mock download to return empty bench
    def mock_download(*args, **kwargs):
        return {}, []
    
    monkeypatch.setattr(runner, "_download_batches", mock_download)
    
    result = runner.run_daily_forward_discord(as_of="2026-12-07")  # Assume weekend
    
    assert result["skipped"]
    assert result["reason"] == "market_closed"


def test_run_daily_forward_discord_dry_run(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    runner = _load_runner()
    
    dates = pd.bdate_range("2025-10-01", periods=260)
    target_day = str(dates[-1].date())
    
    bench = _make_series(dates, list(np.linspace(500.0, 650.0, len(dates))))
    
    # Mock download
    def mock_download(*args, **kwargs):
        return {"1321.T": bench, "1306.T": bench}, []
    
    monkeypatch.setattr(runner, "_download_batches", mock_download)
    
    # Mock universe
    universe_path = tmp_path / "universe.json"
    universe_path.write_text('{"stocks": []}', encoding="utf-8")
    
    result = runner.run_daily_forward_discord(
        dry_run=True,
        as_of=target_day,
        universe_path=universe_path,
    )
    
    assert result["ok"]
    assert result["dry_run"]
    assert len(result["messages"]) >= 1


def test_raw_bar_split_normalization():
    runner = _load_runner()
    
    dates = pd.to_datetime(["2026-12-01", "2026-12-02", "2026-12-03"])
    df = _make_series(dates, [1000.0, 1010.0, 505.0])
    df.iloc[2, df.columns.get_loc("split")] = 2.0
    
    bar = runner.raw_bar(df, "2026-12-02")
    assert bar is not None
    # Pre-split nominal price should be doubled
    assert bar["close"] == pytest.approx(1010.0 * 2.0)
