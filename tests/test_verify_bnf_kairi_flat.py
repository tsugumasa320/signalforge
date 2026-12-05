"""Smoke test for BNF kairi flat-approximation verifier (synthetic data)."""
from __future__ import annotations

import numpy as np
import pandas as pd

from signalforge.research import bnf_kairi_flat as v


def _synth(n: int = 800, seed: int = 0) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2015-01-05", periods=n)
    close = 1000 + np.cumsum(rng.normal(0, 8, size=n))
    close = np.maximum(close, 200)
    high = close + rng.uniform(1, 10, size=n)
    low = close - rng.uniform(1, 10, size=n)
    open_ = close + rng.normal(0, 3, size=n)
    vol = rng.integers(100_000, 2_000_000, size=n)
    return pd.DataFrame(
        {"open": open_, "high": high, "low": low, "close": close, "volume": vol},
        index=idx,
    )


def test_bnf_flat_runs_on_synthetic_universe():
    frames = {f"{1000 + i}.T": v.add_features(_synth(seed=i)) for i in range(40)}
    frames["1321.T"] = v.add_features(_synth(seed=99))
    cal = frames["1321.T"].index
    members = v.build_pit_members(frames, cal, n=20)
    assert members
    start, end = cal[60], cal[-1]
    res = v.simulate_bnf(frames, cal, members, start=start, end=end, oos_start=cal[len(cal) // 2])
    assert res.start
    bh = v.simulate_buyhold(
        frames["1321.T"],
        start=start,
        end=end,
        oos_start=cal[len(cal) // 2],
        label="1321",
    )
    assert len(bh.equity) > 10
