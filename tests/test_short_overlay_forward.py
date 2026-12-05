from datetime import datetime

import numpy as np
import pandas as pd
import pytest

from signalforge.paper import short_overlay_forward as sof
from signalforge.paper.forward_test import JST


def _frame(closes, highs=None):
    cal = pd.bdate_range("2026-10-01", periods=len(closes))
    c = np.array(closes, dtype=float)
    h = np.array(highs, dtype=float) if highs is not None else c * 1.01
    return pd.DataFrame({"open": c, "high": h, "low": c * 0.98, "close": c, "volume": 1e6, "dividend": 0.0, "split": 0.0}, index=cal)


def test_candidates_pick_stop_high_close_only():
    n = 60
    base = [100.0] * (n - 1)
    frames = {"1321.T": _frame([100.0] * n), "A.T": _frame(base + [115.0], highs=[101.0] * (n - 1) + [115.0]),
              "B.T": _frame(base + [115.0], highs=[101.0] * (n - 1) + [118.0]), "C.T": _frame([100.0] * n)}
    day = str(frames["1321.T"].index[-1].date())
    got = sof.candidates(frames, {"A.T": {}, "B.T": {}, "C.T": {}}, day, 1000)
    assert [c["ticker"] for c in got] == ["A.T"]


def test_advance_shorts_open_and_covers_close_with_base_return():
    now = datetime(2026, 12, 1, 18, 0, tzinfo=JST)
    b = sof.create_book("topix_short_stophigh_u1000", now)
    b["start_date"] = "2026-12-01"
    b["pending"] = [{"ticker": "A.T", "side": "short_next_open", "signal_date": "2026-12-01", "recorded_at": now.isoformat()}]
    b["last_base_close"] = 3000.0
    bars = {"1306.T": {"open": 3000, "high": 3040, "low": 2990, "close": 3030, "volume": 1, "split": 0},
            "A.T": {"open": 1000, "high": 1010, "low": 900, "close": 900, "volume": 1, "split": 0}}
    later = datetime(2026, 12, 2, 18, 0, tzinfo=JST)
    out = sof.advance(b, "2026-12-02", bars, [], later)
    ent, ex = 1000 * (1 - sof.SLIP), 900 * (1 + sof.SLIP)
    sh = int(sof.INITIAL * 0.10 // ent)
    expect = sof.INITIAL * 3030 / 3000 + sh * (ent - ex) - sh * ent * sof.BORROW / 245
    assert out["equity"][-1]["equity"] == pytest.approx(expect)
    assert len(out["fills"]) == 1 and out["pending"] == []
