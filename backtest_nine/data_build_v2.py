#!/usr/bin/env python3
"""P1 v2 data build: yfinance prices + TWSE valuation + cached revenue.

FinMind free quota was exhausted (402), so delisted prices and full-history
revenue are retried by data_patch.py when the hourly quota resets. This script
never writes to the strategy repo's orders/state.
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
import yfinance as yf

from data_build import api, atomic_json, atomic_pickle, delisted_prices, yfinance_prices
from config import CACHE

TWSE_PER = "https://www.twse.com.tw/rwd/zh/afterTrading/BWIBBU_ALL"


def build_twse_per(dates: pd.DatetimeIndex, symbols: list[str]) -> tuple[dict, int]:
    monthly = []
    for d in dates:
        if len(monthly) and (d.year, d.month) == (monthly[-1].year, monthly[-1].month):
            continue
        monthly.append(d)
    print(f"TWSE PER snapshots: {len(monthly)}", flush=True)
    per: dict[str, list[tuple[pd.Timestamp, float, float, float]]] = {}
    errors = 0
    for d in monthly:
        try:
            resp = requests.get(TWSE_PER, params={"response": "json", "date": d.strftime("%Y%m%d")}, timeout=30)
            payload = resp.json()
            rows = payload.get("data", [])
        except Exception:  # noqa: BLE001
            errors += 1
            continue
        for row in rows:
            if len(row) < 5:
                continue
            sid = str(row[0]).strip()
            if sid not in symbols:
                continue
            def num(x):
                try:
                    v = float(str(x).replace(",", ""))
                    return v if np.isfinite(v) and v > 0 else np.nan
                except Exception:  # noqa: BLE001
                    return np.nan
            per.setdefault(sid, []).append((d, num(row[2]), num(row[4]), num(row[3])))
        time.sleep(0.05)
    out = {}
    for sid, rows in per.items():
        df = pd.DataFrame(rows, columns=["date", "PER", "PBR", "dividend_yield"])
        df = df.drop_duplicates("date").set_index("date").sort_index()
        out[sid] = df
    return out, errors


def cached_revenue(symbols: list[str], mfc_cache: Path) -> tuple[dict, int]:
    path = mfc_cache / "market_revenue.pkl"
    if not path.exists():
        return {}, 0
    with path.open("rb") as fh:
        raw = pickle.load(fh)
    out, proxy = {}, 0
    for sid_raw, df in raw.items():
        sid = str(sid_raw).split(".")[0]
        if sid not in symbols or df.empty:
            continue
        df = df.copy()
        df["date"] = pd.to_datetime(df["date"])
        df["create_time"] = df["create_time"].astype(str).str.strip()
        blank = df["create_time"].isin(["", "nan", "None"])
        proxy += int(blank.sum())
        df["pit_date"] = np.where(blank,
                                  (df["date"] + pd.offsets.MonthEnd(0)).dt.strftime("%Y-%m-%d"),
                                  df["create_time"].str[:10])
        df["revenue"] = pd.to_numeric(df["revenue"], errors="coerce")
        df["report_key"] = df["revenue_year"].astype(int) * 12 + df["revenue_month"].astype(int)
        lookup = df.set_index("report_key")["revenue"].to_dict()
        def yoy(k):
            prev, cur = lookup.get(k - 12), lookup.get(k)
            if prev is None or cur is None or not np.isfinite(prev) or not np.isfinite(cur) or prev <= 0:
                return np.nan
            return float(cur / prev - 1)
        df["rev_yoy"] = df["report_key"].map(yoy)
        out[sid] = df[["date", "pit_date", "revenue", "report_key", "rev_yoy", "create_time"]]
    return out, proxy


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--reuse-prices", action="store_true")
    args = ap.parse_args()
    cache = Path(os.environ.get("BACKTEST9_CACHE", str(CACHE)))
    universe = json.loads((cache / "universe.json").read_text())
    ids = sorted(universe)
    print(f"universe={len(ids)}", flush=True)

    price_path = cache / "prices.pkl"
    if args.reuse_prices and price_path.exists():
        with price_path.open("rb") as fh:
            prices = pickle.load(fh)
        yf_failed = {}
        div_missing = 0
    else:
        prices, yf_failed = yfinance_prices(universe, ids)
        # FinMind quota was exhausted; delisted prices are patched later by data_patch.py.
        dl, div_missing = {}, 0
        prices.update(dl)
        atomic_pickle(price_path, prices)
    print(f"prices={len(prices)} yf_failed={len(yf_failed)} div_missing={div_missing}", flush=True)

    bench = pd.read_csv(cache / "benchmark_0050.csv", index_col=0, parse_dates=True)
    per, per_errors = build_twse_per(bench.index, ids)
    atomic_pickle(cache / "per.pkl", per)
    print(f"TWSE per symbols={len(per)} errors={per_errors}", flush=True)

    rev, proxy = cached_revenue(ids, Path("/root/work/tw_stocker/independent_sim_data_mfc/cache"))
    atomic_pickle(cache / "revenue.pkl", rev)
    print(f"revenue symbols={len(rev)} proxy_rows={proxy}", flush=True)

    manifest = json.loads((cache / "manifest.json").read_text()) if (cache / "manifest.json").exists() else {}
    manifest.update({
        "v2": True,
        "price_count": len(prices),
        "yfinance_failed_count": len(yf_failed),
        "yfinance_failed": yf_failed,
        "dividend_missing_ex_dates": div_missing,
        "per_source": "TWSE BWIBBU_ALL monthly snapshots (TWSE listed only)",
        "per_symbols": len(per), "per_errors": per_errors,
        "revenue_source": "cached FinMind revenue (290 symbols, 2020-2026)",
        "revenue_symbols": len(rev), "revenue_proxy_rows": proxy,
        "limitations": ["TPEx historical PER/PBR unavailable", "revenue coverage limited",
                        "delisted price coverage depends on FinMind quota"],
    })
    atomic_json(cache / "manifest.json", manifest)
    print("MANIFEST", json.dumps({k: manifest[k] for k in
          ["price_count", "yfinance_failed_count", "per_symbols", "revenue_symbols"]}), flush=True)


if __name__ == "__main__":
    main()
