#!/usr/bin/env python3
"""Smoke test: build matrices and run one strategy over a short window."""
from config import CACHE
from data_layer import MatrixData
from validation import run_one

d = MatrixData(CACHE, include_delisted=False)
print("symbols", len(d.symbols), "dates", len(d.dates))
r = run_one(d, "momentum_12_1", {}, "2023-01-01", "2023-12-31")
print("equity points", len(r["equity"]), "trades", len(r["trades"]))
print({k: v for k, v in r["metrics"].items() if k != "annual_returns"})
