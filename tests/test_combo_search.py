import pandas as pd
import pytest

from signalforge.research import combo_search as cs


def test_blend_rebalances_monthly_with_cost():
    idx = pd.bdate_range("2020-01-28", "2020-02-05")
    a = pd.Series([100, 110, 110, 110, 110, 110, 110], index=idx[:7], dtype=float)
    b = pd.Series([100, 100, 100, 100, 100, 100, 100], index=idx[:7], dtype=float)
    eq = cs.blend([a, b], [0.5, 0.5], cost=0.0, initial=100.0)
    assert eq.iloc[1] == pytest.approx(105.0)
    eq_c = cs.blend([a, b], [0.5, 0.5], cost=0.01, initial=100.0)
    assert eq_c.iloc[-1] < eq.iloc[-1]


def test_grid_sizes_and_base_in_grid():
    assert len(cs.BNF_GRID) == 96 and len(cs.LOW_GRID) == 8
    assert cs.BASE_BNF in cs.BNF_GRID


def test_gates_need_everything():
    bm = {"cagr_pct": 10, "first_half_cagr_pct": 8, "second_half_cagr_pct": 12, "max_dd_pct": -30}
    m = {"cagr_pct": 12, "first_half_cagr_pct": 9, "second_half_cagr_pct": 13, "max_dd_pct": -34}
    assert cs.gates(m, {"cagr_pct": 11}, bm, 11)["passed"]
    assert not cs.gates(m, {"cagr_pct": 11}, bm, 9)["passed"]
    assert not cs.gates({**m, "max_dd_pct": -36}, {"cagr_pct": 11}, bm, None)["passed"]
