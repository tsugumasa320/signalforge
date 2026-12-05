"""Smoke test for DUKE universe-quality comparison."""
from __future__ import annotations

import numpy as np
import pandas as pd

from signalforge.research.bnf_universe_quality import UniverseSpec, build_pit_members_filtered
from signalforge.research.duke_universe_quality import add_duke_features, compute_duke_signal, simulate_duke


def _synth(n: int = 700, seed: int = 0, drift: float = 0.3) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2015-01-05", periods=n)
    close = 1000 + np.cumsum(rng.normal(drift, 8, size=n))
    close = np.maximum(close, 300)
    return pd.DataFrame(
        {
            "open": close + rng.normal(0, 3, size=n),
            "high": close + rng.uniform(2, 15, size=n),
            "low": close - rng.uniform(2, 15, size=n),
            "close": close,
            "volume": rng.integers(1_000_000, 8_000_000, size=n),
        },
        index=idx,
    )


def test_duke_quality_smoke():
    market = _synth(seed=1, drift=0.5)
    market = market.rename(columns=lambda x: x)
    frames = {}
    for i in range(25):
        df = _synth(seed=10 + i, drift=0.4)
        feat = add_duke_features(df, market["close"])
        feat["duke_signal"] = compute_duke_signal(feat)
        frames[f"{3000 + i}.T"] = feat
    cal = market.index
    members = build_pit_members_filtered(frames, cal, UniverseSpec("t", "t", top_n=10, min_price=200))
    bull = pd.Series(True, index=cal)
    res = simulate_duke(
        frames,
        cal,
        members,
        bull,
        start=cal[260],
        end=cal[-1],
        oos_start=cal[len(cal) // 2],
        sector_map={t: "X" for t in frames},
        sector_limit=0,
        scenario_id="t",
    )
    assert res.start
