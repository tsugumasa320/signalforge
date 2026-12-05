import pandas as pd
import pytest

from signalforge.research import izanami_report as iz


def _eq():
    idx = pd.bdate_range("2020-01-01", periods=6)
    return pd.Series([100.0, 110.0, 99.0, 88.0, 105.0, 121.0], index=idx), idx


def test_drawdown_dates_and_lengths():
    eq, idx = _eq()
    d = iz.drawdowns(eq)
    assert d["max_dd_pct"] == pytest.approx(-0.2)
    assert d["max_dd_start"] == idx[1].strftime("%Y-%m-%d")
    assert d["max_dd_day"] == idx[3].strftime("%Y-%m-%d")
    assert d["max_dd_end"] == idx[5].strftime("%Y-%m-%d")
    assert d["max_dd_days"] == 2 and d["max_dd_recovery_days"] == 2
    assert d["longest_dd_days"] == 4


def test_summary_trade_items_and_yearly():
    eq, idx = _eq()
    trades = [
        {"entry_i": 0, "exit_i": 1, "pnl": 10.0, "cost": 100.0, "ticker": "A"},
        {"entry_i": 1, "exit_i": 3, "pnl": -22.0, "cost": 110.0, "ticker": "B"},
        {"entry_i": 3, "exit_i": 5, "pnl": 33.0, "cost": 88.0, "ticker": "A"},
    ]
    r = iz.report(eq, trades, initial=100.0, cal=idx, include_trades=True)
    s = r["summary"]
    assert s["trades"] == 3 and s["wins"] == 2 and s["win_rate"] == pytest.approx(2 / 3, abs=1e-4)
    assert s["profit_factor"] == pytest.approx(43 / 22, abs=1e-3)
    assert s["sharpe"] is not None and s["profit_factor_daily"] is not None
    assert s["max_consec_wins"] == 1 and s["max_consec_losses"] == 1
    assert s["avg_hold_days"] == pytest.approx(5 / 3, abs=0.01)
    y = r["yearly"][0]
    assert y["year"] == 2020 and y["trades"] == 3 and y["return"] == pytest.approx(0.21)
    assert len(r["trades"]) == 3 and r["by_ticker"][0]["ticker"] == "A"
    assert sum(b["count"] for b in r["return_distribution"]) == 3


def test_no_trades_keeps_daily_items():
    eq, _ = _eq()
    s = iz.report(eq, None, initial=100.0)["summary"]
    assert s["trades"] is None and s["sharpe"] is not None and s["max_dd_yen"] == -22.0
