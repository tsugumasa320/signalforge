"""Tests for calendar / leverage ideas (synthetic)."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from signalforge.research import calendar_leverage as cl
from signalforge.research import index_anomalies as ia


def _df(n=900):
    rng = np.random.default_rng(3)
    idx = pd.bdate_range("2015-07-09", periods=n)
    c = 1000 * np.exp(np.cumsum(rng.normal(0.0004, 0.01, n)))
    o = c * (1 + rng.normal(0, 0.002, n))
    return pd.DataFrame({"open": o, "high": np.maximum(o, c), "low": np.minimum(o, c), "close": c}, index=idx)


def test_halloween_holds_nov_to_apr_only():
    df = _df()
    e = cl.exposures(df, "C1_halloween").e_id
    s = pd.Series(e, index=df.index)
    assert s[s.index.month.isin([6, 7, 8, 9])].max() == 0
    assert s[s.index.month.isin([12, 1, 2, 3])].iloc[200:].min() == 1


@pytest.mark.parametrize("v", cl.VARIANTS)
def test_no_lookahead(v):
    df = _df()
    cut = 600
    e1 = cl.exposures(df, v).e_id
    d2 = df.copy()
    d2.iloc[cut + 1:] *= 0.5
    e2 = cl.exposures(d2, v).e_id
    assert (e1[: cut + 1] == e2[: cut + 1]).all()
    eq = ia.simulate(df, cl.exposures(df, v), slippage=0.0002)
    assert eq.iloc[-1] > 0
