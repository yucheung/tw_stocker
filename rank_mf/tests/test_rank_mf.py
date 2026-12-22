"""Unit tests for rank_mf protocol math and state safety."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from config import BUY_RATE, SELL_RATE, INITIAL_CAPITAL
from market import signal_rows
from paper import init_state, limit_locked
from sync import headers

sys_path = None


def test_cost_rates():
    assert BUY_RATE == pytest.approx(0.0023)
    assert SELL_RATE == pytest.approx(0.0053)


def test_limit_lock():
    pc = 100.0
    assert limit_locked({"Open": 110.0, "High": 110.0, "Low": 110.0}, pc)
    assert limit_locked({"Open": 110.0, "High": 112.0, "Low": 108.0}, pc)
    assert not limit_locked({"Open": 101.0, "High": 102.0, "Low": 100.0}, pc)
    assert limit_locked({}, pc)


def test_state_init():
    s = init_state()
    assert s["strategy"] == "rank_mf"
    assert s["cash"] == INITIAL_CAPITAL == 1_000_000.0
    assert s["positions"] == {}


def _frame(n=100):
    idx = pd.date_range("2026-01-01", periods=n, freq="B")
    close = np.linspace(100, 120, n)
    return pd.DataFrame({
        "Open": close, "High": close * 1.01, "Low": close * 0.99,
        "Close": close, "AdjClose": close, "Volume": np.full(n, 1_000_000.0),
        "Turnover": np.full(n, 50_000_000.0),
    }, index=idx)


def test_signal_weights_and_liquidity():
    prices = {f"{3000 + i}": _frame(100 + i) for i in range(25)}
    revenue = {sid: pd.DataFrame({"pit_date": ["2026-06-01"], "rev_yoy": [0.1 + i / 100]})
               for i, sid in enumerate(prices)}
    per = {sid: pd.DataFrame({"PER": [15.0 + i], "PBR": [2.0 + i / 10]},
                             index=[pd.Timestamp("2026-06-01")]) for i, sid in enumerate(prices)}
    rows = signal_rows(prices, revenue, per, "2026-06-15", top_n=20, liquidity_min=20_000_000.0)
    assert len(rows) == 20
    assert [r["rank"] for r in rows] == list(range(1, 21))
    assert all(0 <= r["score"] <= 1 for r in rows)
    assert all(r["turnover20"] >= 20_000_000 for r in rows)
    # A symbol below liquidity threshold is excluded.
    prices["9999"] = _frame(100)
    prices["9999"]["Turnover"] = 1_000_000.0
    rows2 = signal_rows(prices, revenue, per, "2026-06-15", top_n=20, liquidity_min=20_000_000.0)
    assert all(r["code"] != "9999" for r in rows2)


def test_sync_headers_include_access_service_token(monkeypatch):
    for k in ["CF_ACCESS_CLIENT_ID", "CF_ACCESS_CLIENT_SECRET", "CF_ACCESS_SERVICE_TOKEN_ID",
              "CF_ACCESS_SERVICE_TOKEN_SECRET", "SYNC_PUSH_TOKEN"]:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("CF_ACCESS_CLIENT_ID", "test-access-id")
    monkeypatch.setenv("CF_ACCESS_CLIENT_SECRET", "test-access-secret")
    monkeypatch.setenv("SYNC_PUSH_TOKEN", "test-sync-token")
    h = headers()
    assert h["CF-Access-Client-Id"] == "test-access-id"
    assert h["CF-Access-Client-Secret"] == "test-access-secret"
    assert h["X-Twstocker-Sync-Token"] == "test-sync-token"
    # Legacy env names remain supported.
    monkeypatch.delenv("CF_ACCESS_CLIENT_ID", raising=False)
    monkeypatch.delenv("CF_ACCESS_CLIENT_SECRET", raising=False)
    monkeypatch.setenv("CF_ACCESS_SERVICE_TOKEN_ID", "legacy-id")
    monkeypatch.setenv("CF_ACCESS_SERVICE_TOKEN_SECRET", "legacy-secret")
    h2 = headers()
    assert h2["CF-Access-Client-Id"] == "legacy-id"
    assert h2["CF-Access-Client-Secret"] == "legacy-secret"
