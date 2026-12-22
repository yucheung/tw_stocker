#!/usr/bin/env python3
"""P3-P6 runner: ten curves, benchmark, A/B, validation, stress, artifacts."""
from __future__ import annotations

import gc
import json
import warnings
from pathlib import Path

import numpy as np
import pandas as pd

warnings.filterwarnings("ignore")

from config import BACKTEST_END, BACKTEST_START, CACHE, OUTPUT
from data_layer import MatrixData
from engine import Costs, STRESS_COSTS, benchmark_equity, run_backtest
from metrics import compute_metrics
from strategies import DEFAULT_PARAMS, STRATEGIES
from validation import (benchmark_metrics, rebalance_dates, run_one, sensitivity,
                        split_halves, walk_forward)


def jsonable(obj):
    if isinstance(obj, dict):
        return {str(k): jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [jsonable(v) for v in obj]
    if isinstance(obj, (np.floating, float)):
        return None if not np.isfinite(obj) else float(obj)
    if isinstance(obj, (np.integer, int)):
        return int(obj)
    if isinstance(obj, (pd.Timestamp,)):
        return str(obj)[:10]
    return obj


def main() -> None:
    OUTPUT.mkdir(parents=True, exist_ok=True)
    print("loading full PIT data", flush=True)
    data = MatrixData(CACHE, include_delisted=True)
    print(f"symbols={len(data.symbols)} dates={len(data.dates)}", flush=True)
    manifest = json.loads((CACHE / "manifest.json").read_text())

    results = {}
    equity_frames = {}
    trades_rows = []
    for name in STRATEGIES:
        print(f"base {name}", flush=True)
        run = run_one(data, name, DEFAULT_PARAMS.get(name, {}), BACKTEST_START, BACKTEST_END)
        results[name] = {"metrics": run["metrics"], "n_trades": len(run["trades"])}
        equity_frames[name] = run["equity"]
        trades_rows.extend({**t, "strategy": name} for t in run["trades"])

    bm = benchmark_equity(data, BACKTEST_START, BACKTEST_END)
    equity_frames["0050_buy_hold"] = bm
    bm_metrics = compute_metrics(bm, years=(pd.Timestamp(BACKTEST_END) - pd.Timestamp(BACKTEST_START)).days / 365.25)

    pd.DataFrame(equity_frames).to_csv(OUTPUT / "equity_curves.csv", encoding="utf-8")
    pd.DataFrame(trades_rows).to_csv(OUTPUT / "trades.csv", index=False, encoding="utf-8")

    print("stress costs", flush=True)
    stress = {}
    for name in STRATEGIES:
        fn, cadence, exits = STRATEGIES[name]
        run = run_backtest(data, fn, rebalance_dates(data, cadence, BACKTEST_START, BACKTEST_END),
                           params=DEFAULT_PARAMS.get(name, {}), start=BACKTEST_START,
                           end=BACKTEST_END, costs=STRESS_COSTS, exit_rules=exits, label=name)
        years = (pd.Timestamp(BACKTEST_END) - pd.Timestamp(BACKTEST_START)).days / 365.25
        stress[name] = compute_metrics(run["equity"], run["turnover"], run["trades"], years)

    print("validation", flush=True)
    validation = {}
    for name in STRATEGIES:
        print(f"  validate {name}", flush=True)
        validation[name] = {
            "walk_forward": walk_forward(data, name),
            "split_halves": split_halves(data, name),
            "sensitivity": sensitivity(data, name),
        }

    del data
    gc.collect()
    print("loading no-delisted data for A/B", flush=True)
    nd = MatrixData(CACHE, include_delisted=False)
    ab = {}
    for name in STRATEGIES:
        run = run_one(nd, name, DEFAULT_PARAMS.get(name, {}), BACKTEST_START, BACKTEST_END)
        ab[name] = {"metrics": run["metrics"], "n_trades": len(run["trades"])}
    del nd
    gc.collect()

    payload = {
        "manifest": manifest,
        "period": [BACKTEST_START, BACKTEST_END],
        "benchmark": bm_metrics,
        "strategies": results,
        "stress": stress,
        "no_delisted": ab,
        "validation": validation,
        "proxy_notes": {
            "roe": "ROE proxy = PBR / PER from TWSE BWIBBU_ALL monthly snapshots (TWSE listed only); not reported ROE.",
            "low_debt": "Proxied by low PBR (no free point-in-time debt ratio).",
            "top7": "Unified implementation omits gap<1.5ATR and sector cap 75%; same-day close fill instead of next-open limit order.",
            "mr20": "Unified implementation uses equal-weight top-7 instead of production 0.45 position sizing; same-day close fill.",
            "revenue_pit": "FinMind create_time; empty values use month-end of announcement-month field (conservative).",
            "institutional": "Cached FinMind institutional rows (171 symbols, 2020-2026); other symbols neutral zero.",
            "execution": "Signal and fill both at same-day adjusted close; no next-open lag; costs applied symmetrically.",
            "regime_overlay": "bull: close>=MA200 and vol percentile<0.70 -> 100%; bear: close<MA200 and vol percentile>0.70 -> 20%; else 60%.",
        },
    }
    (OUTPUT / "metrics.json").write_text(json.dumps(jsonable(payload), ensure_ascii=False, indent=2), encoding="utf-8")
    print("DONE", flush=True)


if __name__ == "__main__":
    main()
