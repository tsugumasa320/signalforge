"""Tests for the low-vol + momentum PIT verifier (synthetic data, no network)."""
from __future__ import annotations

import numpy as np
import pandas as pd

from signalforge.research import lowvol_pit as lv


def _synth(n: int = 900, seed: int = 0, drift: float = 0.0004, vol: float = 0.015) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2014-01-06", periods=n)
    rets = rng.normal(drift, vol, size=n)
    close = 1000 * np.exp(np.cumsum(rets))
    open_ = close * (1 + rng.normal(0, 0.002, size=n))
    high = np.maximum(open_, close) * 1.005
    low = np.minimum(open_, close) * 0.995
    volume = rng.integers(500_000, 3_000_000, size=n)
    return pd.DataFrame({"open": open_, "high": high, "low": low, "close": close, "volume": volume}, index=idx)


def _universe(n: int = 30) -> dict[str, pd.DataFrame]:
    frames = {}
    for i in range(n):
        frames[f"{1000 + i}.T"] = lv.add_lowvol_features(_synth(seed=i, vol=0.008 + 0.001 * i))
    return frames


def test_rank_prefers_low_vol_and_requires_trend():
    frames = _universe()
    day = frames["1000.T"].index[600]
    ranked = lv.rank_candidates(frames, list(frames), day)
    vols = [v for v, _ in ranked]
    assert vols == sorted(vols)
    for _, t in ranked:
        row = frames[t].loc[day]
        assert row["close"] > row["sma200"] and row["mom12_1"] > 0


def test_select_targets_sector_cap_and_buffer():
    ranked = [(0.01 * i, f"T{i}") for i in range(12)]
    sectors = {f"T{i}": ("A" if i < 4 else f"S{i}") for i in range(12)}
    picked = lv.select_targets(ranked, [], sectors, buffer=False)
    assert len(picked) == lv.MAX_POS
    assert sum(1 for t in picked if sectors[t] == "A") == lv.SECTOR_CAP
    # Holding ranked 8th stays with buffer, is dropped without.
    with_buf = lv.select_targets(ranked, ["T8"], sectors, buffer=True)
    without = lv.select_targets(ranked, ["T8"], sectors, buffer=False)
    assert "T8" in with_buf and "T8" not in without


def test_no_lookahead_future_shock_does_not_change_past_equity():
    frames = _universe()
    cal = frames["1000.T"].index
    members = lv.base.build_pit_members(frames, cal, n=20)
    start, cut, end = cal[300], cal[700], cal[-1]
    eq1, _, _ = lv.simulate_lowvol(frames, cal, members, {}, start=start, end=end, buffer=False)

    shocked = {t: df.copy() for t, df in frames.items()}
    for t, df in shocked.items():
        raw = df[["open", "high", "low", "close", "volume"]].copy()
        raw.loc[raw.index > cut, ["open", "high", "low", "close"]] *= 3.0
        shocked[t] = lv.add_lowvol_features(raw)
    members2 = lv.base.build_pit_members(shocked, cal, n=20)
    eq2, _, _ = lv.simulate_lowvol(shocked, cal, members2, {}, start=start, end=end, buffer=False)
    pd.testing.assert_series_equal(eq1.loc[:cut], eq2.loc[:cut])


def test_run_produces_gates_and_core_satellite():
    frames = _universe(25)
    cal = frames["1000.T"].index
    nikkei = _synth(seed=999, drift=0.0003, vol=0.012)
    doc = lv.run(
        frames, cal, nikkei,
        start=cal[300], end=cal[-1], oos_start=cal[600], universe_n=20,
    )
    names = {r["strategy"] for r in doc["results"]}
    assert {"A_lowvol_mom", "B_lowvol_mom_buf", "C_core50_B"} <= names
    for key in ("A_lowvol_mom", "B_lowvol_mom_buf", "C_core50_B"):
        assert set(doc["gates"][key]["gates"]) == {
            "1_cagr_beats_nikkei",
            "2_oos_sharpe_ge_nikkei",
            "3_shallower_max_dd",
            "4_cagr_beats_nikkei_at_2x_slip",
            "5_ex_top3_beats_nikkei",
        }
    # Higher slippage never helps.
    a = sorted((r for r in doc["results"] if r["strategy"] == "A_lowvol_mom"), key=lambda r: r["slippage_one_way_pct"])
    assert a[0]["total_return_pct"] >= a[-1]["total_return_pct"]


def test_core_satellite_half_weights():
    idx = pd.bdate_range("2020-01-01", periods=300)
    flat = pd.Series(1.0, index=idx) * 3_000_000
    up = pd.Series(np.linspace(3_000_000, 6_000_000, len(idx)), index=idx)
    blended = lv.core_satellite(up, flat, slippage=0.0)
    # Half in an asset that doubles, half flat → roughly +50% (annual rebalance adds a little).
    assert 1.45 < blended.iloc[-1] / blended.iloc[0] < 1.6


def test_build_pit_members_is_as_of_with_second_resolution_index():
    import numpy as np
    import pandas as pd

    from signalforge.research import bnf_kairi_flat as base

    idx = pd.DatetimeIndex(pd.bdate_range("2020-01-01", "2020-04-30")).as_unit("s")
    early = pd.DataFrame({"turnover_20": np.where(idx < pd.Timestamp("2020-03-01"), 10.0, 1.0)}, index=idx)
    late = pd.DataFrame({"turnover_20": np.where(idx < pd.Timestamp("2020-03-01"), 1.0, 10.0)}, index=idx)
    mem = base.build_pit_members({"A.T": early, "B.T": late}, idx, n=1)
    assert mem[pd.Timestamp("2020-01-31")] == ["A.T"]
    assert mem[pd.Timestamp("2020-04-30")] == ["B.T"]
