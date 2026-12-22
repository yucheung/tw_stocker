"""Unit tests for protocol math and signal weights (no network, no state writes)."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from engine import Costs, STRESS_COSTS
from metrics import compute_metrics
from strategies import _rank_high, _rank_low, _regime_cap, sig_low_volatility


def test_cost_rates():
    c = Costs()
    assert c.buy_rate == pytest.approx(0.0028)
    assert c.sell_rate == pytest.approx(0.0058)
    assert STRESS_COSTS.sell_rate == pytest.approx(0.0068)


def test_metrics_basic():
    idx = pd.date_range("2020-01-01", periods=253, freq="B")
    eq = pd.Series(np.linspace(100, 110, len(idx)), index=idx)
    m = compute_metrics(eq, years=1.0)
    assert m["total_return"] == pytest.approx(0.1)
    assert m["mdd"] <= 0
    assert np.isfinite(m["sharpe"])


def test_rank_helpers():
    s = pd.Series([3.0, 1.0, 2.0])
    assert _rank_high(s).idxmax() == 0
    assert _rank_low(s).idxmax() == 1


class StubData:
    def __init__(self):
        idx = pd.date_range("2018-01-01", periods=120, freq="B")
        cols = ["A", "B", "C"]
        self.dates = idx
        self.symbols = cols
        rng = np.arange(len(idx), dtype=float)
        self.adj = pd.DataFrame({c: 100 + rng * (i + 1) for i, c in enumerate(cols)}, index=idx).astype(np.float32)
        self.turnover20 = pd.DataFrame(50_000_000, index=idx, columns=cols).astype(np.float32)
        self.vol60 = pd.DataFrame({c: np.full(len(idx), 0.02 * (i + 1)) for i, c in enumerate(cols)}, index=idx).astype(np.float32)
        self.benchmark = pd.Series(100.0, index=idx)
        self.bench_ma20 = pd.Series(99.0, index=idx)
        self.bench_ma60 = pd.Series(98.0, index=idx)
        self.bench_ma200 = pd.Series(97.0, index=idx)
        self.bench_vol60 = pd.Series(0.01, index=idx)

    def eligible(self, date):
        return pd.Series(True, index=self.symbols)


def test_low_vol_weights():
    d = StubData()
    w = sig_low_volatility(d, d.dates[-1], d.eligible(d.dates[-1]), {"top_n": 2})
    assert set(w) == {"A", "B"}
    assert sum(w.values()) == pytest.approx(1.0)


def test_regime_cap():
    d = StubData()
    assert _regime_cap(d, d.dates[-1]) == 1.0
