"""Tests for the cross-sectional batch verifier (synthetic, no network)."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from signalforge.research import bnf_kairi_flat as base
from signalforge.research import xsec_batch as xb


def _frames(n_t: int = 25, n: int = 900, seed: int = 0) -> dict[str, pd.DataFrame]:
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2013-01-07", periods=n)
    out = {}
    for k in range(n_t):
        c = 500 * np.exp(np.cumsum(rng.normal(0.0002, 0.02, n)))
        o = c * (1 + rng.normal(0, 0.005, n))
        df = pd.DataFrame(
            {"open": o, "high": np.maximum(o, c) * 1.01, "low": np.minimum(o, c) * 0.99, "close": c,
             "volume": rng.integers(200_000, 2_000_000, n).astype(float)}, index=idx)
        out[f"{1000 + k}.T"] = base.add_features(df)
    out["7203.T"] = out.pop("1000.T")
    return out


@pytest.fixture(scope="module")
def setup():
    fr = _frames()
    cal = fr["7203.T"].index
    members = base.build_pit_members(fr, cal, n=20)
    return fr, cal, members


@pytest.mark.parametrize("variant", xb.VARIANTS)
def test_variant_runs_and_respects_limits(setup, variant):
    fr, cal, members = setup
    p = xb.Panel(fr, cal, members)
    sc, rule = xb.scores(p, variant)
    eq, _trades = xb.simulate(p, sc, rule, start_i=400, slippage=0.0005)
    assert len(eq) > 100 and eq.iloc[0] > 0


@pytest.mark.parametrize("variant", ["X1_intraday_reversal", "X3_cis_momentum", "X4_bnf_deep_kairi", "X6_residual_momentum"])
def test_no_lookahead(setup, variant):
    fr, cal, members = setup
    cut = 650
    p1 = xb.Panel(fr, cal, members)
    s1, r1 = xb.scores(p1, variant)
    eq1, _ = xb.simulate(p1, s1, r1, start_i=400, slippage=0.0005)
    fr2 = {}
    for t, df in fr.items():
        d = df.copy()
        d.iloc[cut + 1:, :5] = d.iloc[cut + 1:, :5].to_numpy() * np.linspace(1, 3, len(d) - cut - 1)[:, None]
        fr2[t] = d
    p2 = xb.Panel(fr2, cal, members)
    s2, r2 = xb.scores(p2, variant)
    eq2, _ = xb.simulate(p2, s2, r2, start_i=400, slippage=0.0005)
    pd.testing.assert_series_equal(eq1.iloc[: cut - 400], eq2.iloc[: cut - 400])
