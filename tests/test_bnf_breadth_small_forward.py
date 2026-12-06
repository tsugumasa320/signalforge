from datetime import datetime

import numpy as np
import pandas as pd
import pytest

from signalforge.paper import bnf_breadth_small_forward as bsf
from signalforge.paper.forward_test import JST


def _bar(o, c=None, h=None, low=None, v=1000.0):
    c = o if c is None else c
    return {"open": o, "high": h or max(o, c) * 1.01, "low": low or min(o, c) * 0.99, "close": c, "volume": v, "split": 0.0, "dividend": 0.0}


def _now(day):
    return datetime.fromisoformat(day + "T17:00:00").replace(tzinfo=JST)


def test_first_session_puts_everything_in_1321():
    b = bsf.create_book(_now("2026-12-04"))
    b2 = bsf.advance(b, "2026-12-07", {"1321.T": _bar(100.0, 101.0)}, None, _now("2026-12-07"))
    assert b2["idle_units"] == pytest.approx(3_000_000 / (100.0 * 1.0002))
    assert b2["equity_value"] == pytest.approx(b2["idle_units"] * 101.0)
    assert b2["positions"] == {}


def test_buy_on_breadth_day_then_sell_next_open_after_recovery():
    b = bsf.create_book(_now("2026-12-04"))
    b = bsf.advance(b, "2026-12-07", {"1321.T": _bar(100.0)}, None, _now("2026-12-07"))
    plan = {"exits": [], "members": 100, "breadth": 0.05,
            "signals": [{"ticker": "1111.T", "close": 500.0, "kairi": -0.25, "turnover": 1e9}]}
    b = bsf.advance(b, "2026-12-08", {"1321.T": _bar(100.0)}, plan, _now("2026-12-08"))
    assert [o["ticker"] for o in b["pending"]] == ["1111.T"]
    b = bsf.advance(b, "2026-12-09", {"1321.T": _bar(100.0), "1111.T": _bar(500.0, 520.0)}, None, _now("2026-12-09"))
    p = b["positions"]["1111.T"]
    assert p["shares"] == int(b["equity"][-2]["equity"] * 0.10 // (500.0 * 1.002))
    eq_before = b["equity_value"]
    b = bsf.advance(b, "2026-12-10", {"1321.T": _bar(100.0), "1111.T": _bar(520.0, 540.0)},
                    {"exits": ["1111.T"], "members": 100, "breadth": 0.0, "signals": []}, _now("2026-12-10"))
    assert b["pending"][0]["side"] == "sell"
    b = bsf.advance(b, "2026-12-11", {"1321.T": _bar(100.0), "1111.T": _bar(550.0, 560.0)}, None, _now("2026-12-11"))
    assert "1111.T" not in b["positions"]
    sell = b["fills"][-1]
    assert sell["side"] == "sell" and sell["reason"] == "sma25_recovered" and sell["pnl"] > 0
    assert b["equity_value"] > eq_before


def test_weak_breadth_day_places_no_buy_and_max_hold_sells_at_close():
    b = bsf.create_book(_now("2026-12-04"))
    b = bsf.advance(b, "2026-12-07", {"1321.T": _bar(100.0)}, None, _now("2026-12-07"))
    weak = {"exits": [], "members": 100, "breadth": 0.02, "signals": [{"ticker": "1111.T", "close": 500.0, "kairi": -0.3, "turnover": 1e9}]}
    b2 = bsf.advance(b, "2026-12-08", {"1321.T": _bar(100.0)}, weak, _now("2026-12-08"))
    assert b2["pending"] == []
    strong = {**weak, "breadth": 0.10}
    b = bsf.advance(b, "2026-12-08", {"1321.T": _bar(100.0)}, strong, _now("2026-12-08"))
    days = pd.bdate_range("2026-12-09", periods=12)
    for d in days:
        day = str(d.date())
        b = bsf.advance(b, day, {"1321.T": _bar(100.0), "1111.T": _bar(450.0)}, None, _now(day))
        if "1111.T" not in b["positions"]:
            break
    sell = b["fills"][-1]
    assert sell["reason"] == "max_hold_close" and sell["date"] == str(days[10].date())


def test_plan_day_breadth_and_universe_rank():
    cal = pd.bdate_range("2026-09-01", "2026-11-30")
    frames = {"1321.T": pd.DataFrame({"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0, "volume": 1e6}, index=cal)}
    universe = {}
    for k in range(1100):
        t = f"{3000 + k}.T"
        universe[t] = {}
        close = np.full(len(cal), 1000.0)
        if k >= 1050:  # 小型株の最後の50銘柄は最終日に−50%（異常値）
            close[-1] = 500.0
        vol = np.full(len(cal), 1e8 / (k + 1))  # k が大きいほど売買代金が小さい
        frames[t] = pd.DataFrame({"open": close, "high": close * 1.01, "low": close * 0.99, "close": close, "volume": vol}, index=cal)
    day = str(cal[-1].date())
    plan = bsf.plan_day(frames, universe, day, {"1099.T"})
    assert plan["members"] == 100  # 1001〜1100位（全員1千万円以上）
    assert len(plan["signals"]) == 0  # −50%の段差は異常値として除外
    for t in list(frames)[1051:]:
        frames[t].loc[cal[-1], ["open", "high", "low", "close"]] = [760.0, 767.6, 752.4, 760.0]  # 段差−24%：異常値ではなく、乖離は−20%以下
    plan = bsf.plan_day(frames, universe, day, set())
    assert len(plan["signals"]) == 50 and plan["breadth"] == pytest.approx(0.5)
