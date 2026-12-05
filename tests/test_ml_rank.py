"""Tests for the LightGBM walk-forward ranking (synthetic, no network)."""
from __future__ import annotations

import numpy as np
import pandas as pd

from signalforge.research import bnf_kairi_flat as base
from signalforge.research import ml_rank as mr
from signalforge.research import xsec_batch as xb


def _frames(n_t=30, n=1500, seed=0):
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2009-01-05", periods=n)
    out = {}
    for k in range(n_t):
        c = 500 * np.exp(np.cumsum(rng.normal(0.0002, 0.02, n)))
        o = c * (1 + rng.normal(0, 0.005, n))
        df = pd.DataFrame({"open": o, "high": np.maximum(o, c) * 1.01, "low": np.minimum(o, c) * 0.99, "close": c,
                           "volume": rng.integers(200_000, 2_000_000, n).astype(float)}, index=idx)
        out[f"{1000 + k}.T"] = base.add_features(df)
    out["7203.T"] = out.pop("1000.T")
    return out


def test_features_are_close_known_and_training_is_purged():
    fr = _frames()
    cal = fr["7203.T"].index
    members = base.build_pit_members(fr, cal, n=20)
    p = xb.Panel(fr, cal, members)
    feats = mr.feature_cube(p)
    cut = 900
    fr2 = {t: d.copy() for t, d in fr.items()}
    for d in fr2.values():
        d.iloc[cut + 1:, :5] = d.iloc[cut + 1:, :5].to_numpy() * 2.0
    p2 = xb.Panel(fr2, cal, members)
    feats2 = mr.feature_cube(p2)
    for k in mr.FEATURES:
        a, b = feats[k][: cut + 1], feats2[k][: cut + 1]
        assert np.allclose(np.nan_to_num(a, nan=-9), np.nan_to_num(b, nan=-9)), k
    y = mr.target(p, 5)
    pred, ics = mr.walk_forward(p, feats, y, 5, [2012, 2013])
    assert np.isfinite(pred).sum() > 0 and set(ics) <= {"2012", "2013"}
