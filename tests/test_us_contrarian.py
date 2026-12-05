"""Tests for the US-contrarian verifier (synthetic, no network)."""
from __future__ import annotations

import numpy as np
import pandas as pd

from signalforge.research import us_contrarian as uc


def test_prior_us_return_uses_strictly_earlier_date():
    jp = pd.DatetimeIndex(["2020-01-06", "2020-01-07"])
    spx = pd.Series([100.0, 110.0, 99.0], index=pd.DatetimeIndex(["2020-01-02", "2020-01-03", "2020-01-06"]))
    r = uc.prior_us_return(jp, spx)
    assert abs(r.iloc[0] - 0.1) < 1e-12  # JP Jan 6 sees US Jan 3 (not US Jan 6)
    assert abs(r.iloc[1] - (99 / 110 - 1)) < 1e-12


def test_variants_and_no_lookahead():
    rng = np.random.default_rng(1)
    idx = pd.bdate_range("2015-07-09", periods=700)
    c = 1000 * np.exp(np.cumsum(rng.normal(0, 0.01, len(idx))))
    o = c * (1 + rng.normal(0, 0.003, len(idx)))
    df = pd.DataFrame({"open": o, "high": np.maximum(o, c), "low": np.minimum(o, c), "close": c}, index=idx)
    spx = pd.Series(3000 * np.exp(np.cumsum(rng.normal(0, 0.01, len(idx)))), index=idx - pd.Timedelta(days=1))
    doc = uc.run(df, spx, split="2017-01-01")
    assert set(doc["gates"]) == set(uc.VARIANTS)
    us = uc.prior_us_return(df.index, spx)
    e1 = uc.exposures(df, us, "U4_abnormal").e_id
    df2 = df.copy()
    df2.iloc[500:] *= 1.5
    e2 = uc.exposures(df2, uc.prior_us_return(df2.index, spx), "U4_abnormal").e_id
    assert (e1[:500] == e2[:500]).all()
