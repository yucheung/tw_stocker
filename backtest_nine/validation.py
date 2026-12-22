"""Walk-forward, split-half and ±20% parameter sensitivity."""
from __future__ import annotations

import numpy as np
import pandas as pd

from engine import Costs, benchmark_equity, run_backtest
from metrics import compute_metrics
from strategies import DEFAULT_PARAMS, PARAM_VARIANTS, STRATEGIES

FOLDS = [
    ("2018-01-01", "2019-12-31", "2020-01-01", "2021-12-31"),
    ("2019-01-01", "2021-12-31", "2022-01-01", "2023-12-31"),
    ("2020-01-01", "2023-12-31", "2024-01-01", "2026-12-21"),
]
HALVES = [("2018-01-01", "2022-06-30"), ("2022-07-01", "2026-12-21")]


def rebalance_dates(data, cadence: str, start: str, end: str) -> list[pd.Timestamp]:
    if cadence == "daily":
        return list(data.dates[(data.dates >= start) & (data.dates <= end)])
    if cadence == "monthly":
        return data.monthly_dates(start, end)
    if cadence == "weekly":
        return data.weekly_dates(start, end)
    raise ValueError(cadence)


def run_one(data, name: str, params: dict | None, start: str, end: str,
            costs: Costs = Costs()) -> dict:
    fn, cadence, exits = STRATEGIES[name]
    result = run_backtest(data, fn, rebalance_dates(data, cadence, start, end),
                          params=params or DEFAULT_PARAMS.get(name, {}),
                          start=start, end=end, costs=costs,
                          exit_rules=exits, label=name)
    years = (pd.Timestamp(end) - pd.Timestamp(start)).days / 365.25
    metrics = compute_metrics(result["equity"], result["turnover"], result["trades"], years)
    return {"metrics": metrics, **result}


def benchmark_metrics(data, start: str, end: str, costs: Costs = Costs()) -> dict:
    eq = benchmark_equity(data, start, end, costs)
    years = (pd.Timestamp(end) - pd.Timestamp(start)).days / 365.25
    return compute_metrics(eq, None, None, years)


def walk_forward(data, name: str) -> list[dict]:
    out = []
    params = DEFAULT_PARAMS.get(name, {})
    for train_start, train_end, test_start, test_end in FOLDS:
        run = run_one(data, name, params, test_start, test_end)
        out.append({"train": [train_start, train_end], "test": [test_start, test_end],
                    "metrics": run["metrics"]})
    return out


def split_halves(data, name: str) -> list[dict]:
    out = []
    params = DEFAULT_PARAMS.get(name, {})
    for start, end in HALVES:
        run = run_one(data, name, params, start, end)
        out.append({"period": [start, end], "metrics": run["metrics"]})
    return out


def sensitivity(data, name: str, costs: Costs = Costs()) -> dict:
    rows = []
    for params in PARAM_VARIANTS.get(name, [{}]):
        run = run_one(data, name, params, "2018-01-01", "2026-12-21", costs)
        m = run["metrics"]
        rows.append({"params": params, "cagr": m["cagr"], "sharpe": m["sharpe"],
                     "mdd": m["mdd"], "sortino": m["sortino"]})
    def rng(key):
        vals = [r[key] for r in rows if np.isfinite(r[key])]
        return {"min": float(min(vals)), "max": float(max(vals)),
                "spread": float(max(vals) - min(vals))} if vals else None
    return {"variants": rows, "cagr_range": rng("cagr"), "sharpe_range": rng("sharpe"),
            "mdd_range": rng("mdd")}
