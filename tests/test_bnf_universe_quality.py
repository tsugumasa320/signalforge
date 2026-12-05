"""Smoke test for BNF universe-quality comparison."""
from __future__ import annotations

import numpy as np
import pandas as pd

from signalforge.research import bnf_kairi_flat as bnf
from signalforge.research.bnf_universe_quality import UniverseSpec, build_pit_members_filtered, simulate_bnf_with_sector


def _synth(n: int = 600, seed: int = 0) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2016-01-04", periods=n)
    close = 800 + np.cumsum(rng.normal(0, 5, size=n))
    close = np.maximum(close, 200)
    return pd.DataFrame(
        {
            "open": close + rng.normal(0, 2, size=n),
            "high": close + rng.uniform(1, 8, size=n),
            "low": close - rng.uniform(1, 8, size=n),
            "close": close,
            "volume": rng.integers(200_000, 3_000_000, size=n),
        },
        index=idx,
    )


def test_filtered_universe_and_sector_cap():
    frames = {f"{2000 + i}.T": bnf.add_features(_synth(seed=i)) for i in range(30)}
    frames["7203.T"] = bnf.add_features(_synth(seed=99))
    cal = frames["7203.T"].index
    spec = UniverseSpec("t", "test", top_n=10, min_price=300)
    members = build_pit_members_filtered(frames, cal, spec)
    assert members
    assert all(len(v) <= 10 for v in members.values())
    sector_map = {t: ("A" if i % 2 == 0 else "B") for i, t in enumerate(frames)}
    res = simulate_bnf_with_sector(
        frames,
        cal,
        members,
        start=cal[80],
        end=cal[-1],
        oos_start=cal[len(cal) // 2],
        sector_map=sector_map,
        sector_limit=2,
        scenario_id="t",
    )
    assert res.start
