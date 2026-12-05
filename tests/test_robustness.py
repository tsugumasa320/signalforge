import math

import numpy as np
import pytest

from signalforge.research import robustness as rb
from signalforge.research import signal_test as st


def test_breakeven_cost_linear():
    assert rb.breakeven_cost(0.010, 0.009, 0.0005, 0.0010) == pytest.approx(0.0055)
    assert math.isinf(rb.breakeven_cost(0.01, 0.011, 0.0005, 0.001))


def test_pbo_pure_noise_near_half_and_real_edge_low():
    rng = np.random.default_rng(0)
    noise = rng.normal(0, 1, (1600, 20))
    assert 0.25 < rb.pbo_cscv(noise)["pbo"] < 0.75
    edge = noise.copy()
    edge[:, 0] += 0.3  # 1列だけ本当に強い
    assert rb.pbo_cscv(edge)["pbo"] < 0.1


def test_dsr_penalises_many_trials():
    rng = np.random.default_rng(1)
    x = rng.normal(0.05, 1, 2500)
    few = rb.deflated_sharpe(x, 2, [0.0, 0.02, -0.02])["dsr"]
    many = rb.deflated_sharpe(x, 1000, list(rng.normal(0, 0.03, 300)))["dsr"]
    assert few > many


def test_evaluate_three_checks():
    ev = rb.evaluate({"pbo": 0.1}, {"dsr": 0.99}, 0.005)
    assert ev["robust"]
    assert not rb.evaluate({"pbo": 0.6}, {"dsr": 0.99}, 0.005)["robust"]


def test_grids_contain_base():
    assert st.BNF_BASE in st.BNF_GRID and st.DUKE_BASE in st.DUKE_GRID and st.CO_BASE in st.CO_GRID


def test_capm_alpha_detects_constant_excess_and_beta():
    import numpy as np

    from signalforge.research import robustness as rb
    rng = np.random.default_rng(1)
    b = rng.normal(0, 0.01, 2000)
    r = 0.001 + 0.5 * b + rng.normal(0, 0.005, 2000)
    a = rb.capm_alpha(r, b)
    assert abs(a["beta"] - 0.5) < 0.05 and a["t"] > 5 and abs(a["alpha_annual"] - 0.245) < 0.06
    z = rb.capm_alpha(0.5 * b + rng.normal(0, 0.005, 2000), b)
    assert abs(z["t"]) < 3
