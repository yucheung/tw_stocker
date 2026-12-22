#!/usr/bin/env python3
"""Patch delisted prices and extra revenue when FinMind quota frees up.

Runs idempotently, merges into existing caches, and respects the free-tier
hourly quota (~300 requests). Never writes to the repo's orders/state.
"""
from __future__ import annotations

import argparse
import json
import os
import pickle
import time
from pathlib import Path

import numpy as np
import pandas as pd
import requests

from config import CACHE
from data_build import api, atomic_json, atomic_pickle, build_revenue

API = "https://api.finmindtrade.com/api/v4/data"


def load(path):
    with path.open("rb") as fh:
        return pickle.load(fh)


def quota_ok() -> bool:
    try:
        resp = requests.get(API, params={"dataset": "TaiwanStockMonthRevenue",
                                         "data_id": "2330", "start_date": "2024-01-01"}, timeout=15)
        return resp.status_code == 200
    except Exception:  # noqa: BLE001
        return False


def patch_prices(universe: dict, prices: dict) -> tuple[int, int]:
    targets = [sid for sid, meta in sorted(universe.items())
               if meta.get("source") == "delisted" and sid not in prices]
    print(f"delisted price targets={len(targets)}", flush=True)
    added, failed = 0, 0
    for idx, sid in enumerate(targets):
        if idx % 20 == 0 and not quota_ok():
            print(f"quota exhausted at {sid}; stop price patch", flush=True)
            break
        try:
            rows = api("TaiwanStockPrice", data_id=sid, start_date="2016-01-01",
                       end_date=universe[sid]["delist_date"])
        except Exception as exc:  # noqa: BLE001
            failed += 1
            if "402" in str(exc):
                break
            continue
        if not rows:
            failed += 1
            continue
        df = pd.DataFrame(rows)
        df["date"] = pd.to_datetime(df["date"])
        df = df.sort_values("date").set_index("date")
        for col in ["close", "open", "max", "min", "Trading_Volume", "Trading_money"]:
            if col in df:
                df[col] = pd.to_numeric(df[col], errors="coerce")
        df = df[df["close"] > 0]
        if len(df) < 30:
            failed += 1
            continue
        df = df.rename(columns={"close": "Close", "open": "Open", "max": "High",
                                "min": "Low", "Trading_Volume": "Volume"})
        df["AdjClose"] = df["Close"].astype(np.float32)  # price-only; dividends unavailable
        df["Turnover"] = df["Trading_money"] if "Trading_money" in df else df["Close"] * df["Volume"]
        prices[sid] = df[["Open", "High", "Low", "Close", "AdjClose", "Volume", "Turnover"]]
        added += 1
    return added, failed


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-revenue", type=int, default=100)
    ap.add_argument("--wait-quota", action="store_true")
    args = ap.parse_args()
    cache = Path(os.environ.get("BACKTEST9_CACHE", str(CACHE)))
    universe = json.loads((cache / "universe.json").read_text())

    if args.wait_quota:
        for attempt in range(24):
            if quota_ok():
                print("quota available", flush=True)
                break
            print(f"quota wait {attempt}", flush=True)
            time.sleep(300)
        else:
            raise SystemExit("FinMind quota still exhausted")

    prices = load(cache / "prices.pkl")
    added, failed = patch_prices(universe, prices)
    atomic_pickle(cache / "prices.pkl", prices)
    print(f"delisted prices added={added} failed={failed} total={len(prices)}", flush=True)

    revenue = load(cache / "revenue.pkl")
    turnover = {sid: df["Close"] * df["Volume"] for sid, df in prices.items() if "Volume" in df}
    candidates = []
    for sid, s in turnover.items():
        ma = s.rolling(20).mean()
        if ma.notna().any() and float(ma.max()) >= 10_000_000:
            candidates.append(sid)
    candidates = sorted(set(candidates) - set(revenue))
    print(f"revenue candidates remaining={len(candidates)}", flush=True)
    if candidates and quota_ok():
        rev, proxy, failures = build_revenue(candidates[:args.max_revenue], workers=4)
        revenue.update(rev)
        atomic_pickle(cache / "revenue.pkl", revenue)
        print(f"revenue total={len(revenue)} proxy={proxy} failures={len(failures)}", flush=True)

    manifest = json.loads((cache / "manifest.json").read_text())
    manifest["v3"] = True
    manifest["price_count"] = len(prices)
    manifest["delisted_price_count"] = added
    manifest["revenue_symbols"] = len(revenue)
    manifest["delisted_adjclose_method"] = "price-only (dividends unavailable under free quota)"
    atomic_json(cache / "manifest.json", manifest)


if __name__ == "__main__":
    main()
