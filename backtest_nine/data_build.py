#!/usr/bin/env python3
"""P1 data build for the nine-strategy backtest.

Writes only to BACKTEST9_CACHE (never to the strategy repo state/orders).
Current names: yfinance OHLCV + Adj Close (dividend-adjusted, verified).
Delisted names: FinMind price + cash dividend -> total-return Adj Close.
Fundamentals: FinMind month revenue (create_time PIT) and daily PER/PBR.
"""
from __future__ import annotations

import argparse
import json
import os
import pickle
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import numpy as np
import pandas as pd
import requests
import yfinance as yf

from config import BACKTEST_END as END

API = "https://api.finmindtrade.com/api/v4/data"
START = "2016-01-01"
YF_END = (pd.Timestamp(END) + pd.Timedelta(days=1)).strftime("%Y-%m-%d")
DEFAULT_CACHE = Path("/root/work/tw_stocker/cache/backtest9_cache")


def api(dataset: str, **params) -> list[dict]:
    payload = {"dataset": dataset, **params}
    last = None
    for attempt in range(4):
        try:
            resp = requests.get(API, params=payload, timeout=40)
            if resp.status_code == 200:
                data = resp.json().get("data", [])
                if isinstance(data, list):
                    return data
                return []
            last = f"http {resp.status_code}: {resp.text[:120]}"
        except Exception as exc:  # noqa: BLE001
            last = f"{type(exc).__name__}: {str(exc)[:120]}"
        time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"FinMind {dataset} {params} failed: {last}")


def fetch_many(dataset: str, ids: list[str], workers: int = 6, **fixed):
    out: dict[str, list[dict]] = {}
    failures: dict[str, str] = {}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(api, dataset, data_id=sid, **fixed): sid for sid in ids}
        for idx, fut in enumerate(as_completed(futures), 1):
            sid = futures[fut]
            try:
                rows = fut.result()
                out[sid] = rows
            except Exception as exc:  # noqa: BLE001
                failures[sid] = str(exc)[:200]
            if idx % 200 == 0:
                print(f"  {dataset}: {idx}/{len(ids)}", flush=True)
    return out, failures


def atomic_pickle(path: Path, obj) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("wb") as fh:
        pickle.dump(obj, fh, protocol=pickle.HIGHEST_PROTOCOL)
    os.replace(tmp, path)


def atomic_json(path: Path, obj) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def build_universe(limit: int | None) -> tuple[dict, list[str]]:
    info = api("TaiwanStockInfo", start_date="2024-01-01")
    current: dict[str, dict] = {}
    for row in info:
        sid = str(row.get("stock_id", "")).strip()
        market = str(row.get("type", "")).strip().lower()
        if len(sid) != 4 or not sid.isdigit() or sid.startswith("00"):
            continue
        if market not in {"twse", "tpex"}:
            continue
        current.setdefault(sid, {"stock_id": sid, "suffix": ".TW" if market == "twse" else ".TWO",
                                 "yf_symbol": f"{sid}{'.TW' if market == 'twse' else '.TWO'}",
                                 "source": "current", "delist_date": None})
    delist_rows = api("TaiwanStockDelisting", start_date=START, end_date=END)
    delisted: dict[str, dict] = {}
    for row in delist_rows:
        sid = str(row.get("stock_id", "")).strip()
        if len(sid) != 4 or not sid.isdigit() or sid.startswith("00"):
            continue
        delisted[sid] = {"stock_id": sid, "suffix": "", "yf_symbol": None,
                         "source": "delisted", "delist_date": str(row["date"])[:10]}
    # A name can appear in both tables (info snapshot keeps some delisted ids).
    for sid, meta in delisted.items():
        if sid in current:
            current[sid]["delist_date"] = meta["delist_date"]
            current[sid]["source"] = "delisted"
        else:
            current[sid] = meta
    ids = sorted(current)
    if limit:
        ids = ids[:limit]
    return {sid: current[sid] for sid in ids}, ids


def yfinance_prices(universe: dict[str, dict], ids: list[str], batch: int = 100):
    frames: dict[str, pd.DataFrame] = {}
    failures: dict[str, str] = {}
    live_ids = [sid for sid in ids if universe[sid]["source"] != "delisted"]
    for begin in range(0, len(live_ids), batch):
        chunk = live_ids[begin:begin + batch]
        syms = [universe[sid]["yf_symbol"] for sid in chunk]
        try:
            raw = yf.download(syms, start=START, end=YF_END, auto_adjust=False,
                              progress=False, threads=True, timeout=60)
        except Exception as exc:  # noqa: BLE001
            for sid in chunk:
                failures[sid] = f"batch: {type(exc).__name__}"
            continue
        if raw is None or raw.empty:
            for sid in chunk:
                failures[sid] = "empty batch"
            continue
        for sid, sym in zip(chunk, syms):
            try:
                if isinstance(raw.columns, pd.MultiIndex):
                    if sym not in raw.columns.get_level_values(-1):
                        failures[sid] = "missing in batch"
                        continue
                    frame = raw.xs(sym, axis=1, level=-1)
                else:
                    frame = raw.copy()
                frame = frame.rename(columns={"Adj Close": "AdjClose"})
                keep = [c for c in ["Open", "High", "Low", "Close", "AdjClose", "Volume"] if c in frame]
                frame = frame[keep].dropna(subset=["Close"])
                frame = frame[frame["Close"] > 0]
                if len(frame) < 30:
                    failures[sid] = f"too few bars {len(frame)}"
                    continue
                frame["Turnover"] = frame["Close"] * frame["Volume"]
                frame.index = pd.to_datetime(frame.index).tz_localize(None)
                frames[sid] = frame
            except Exception as exc:  # noqa: BLE001
                failures[sid] = f"{type(exc).__name__}: {str(exc)[:100]}"
        print(f"  yfinance {begin + len(chunk)}/{len(live_ids)} ok={len(frames)}", flush=True)
    return frames, failures


def delisted_prices(universe: dict[str, dict], ids: list[str], workers: int = 6):
    targets = [sid for sid in ids if universe[sid]["source"] == "delisted"]
    prices, _ = fetch_many("TaiwanStockPrice", targets, workers=workers, start_date=START,
                           end_date=END)
    dividends, _ = fetch_many("TaiwanStockDividend", targets, workers=workers,
                              start_date=START, end_date=END)
    frames: dict[str, pd.DataFrame] = {}
    div_missing = 0
    for sid, rows in prices.items():
        if not rows:
            continue
        df = pd.DataFrame(rows)
        df["date"] = pd.to_datetime(df["date"])
        df = df.sort_values("date").set_index("date")
        for col in ["close", "open", "max", "min", "Trading_Volume", "Trading_money"]:
            if col in df:
                df[col] = pd.to_numeric(df[col], errors="coerce")
        df = df[df["close"] > 0]
        if len(df) < 30:
            continue
        df = df.rename(columns={"close": "Close", "open": "Open", "max": "High",
                                "min": "Low", "Trading_Volume": "Volume"})
        df["Turnover"] = df["Trading_money"] if "Trading_money" in df else df["Close"] * df["Volume"]
        cash: dict[str, float] = {}
        for drow in dividends.get(sid, []):
            ex = str(drow.get("CashExDividendTradingDate") or "")[:10]
            if not ex or ex == "":
                div_missing += 1
                continue
            amount = float(drow.get("CashEarningsDistribution") or 0) + float(drow.get("CashStatutorySurplus") or 0)
            if amount > 0:
                cash[ex] = cash.get(ex, 0.0) + amount
        closes = df["Close"].astype(float)
        rets = closes.pct_change().fillna(0.0)
        for ex, amount in cash.items():
            ts = pd.Timestamp(ex)
            if ts in df.index:
                loc = df.index.get_loc(ts)
                if loc > 0 and closes.iloc[loc - 1] > 0:
                    rets.iloc[loc] = (closes.iloc[loc] + amount) / closes.iloc[loc - 1] - 1
        df["AdjClose"] = (1 + rets).cumprod() * closes.iloc[0]
        frames[sid] = df[["Open", "High", "Low", "Close", "AdjClose", "Volume", "Turnover"]]
    return frames, div_missing


def build_revenue(ids: list[str], workers: int = 6):
    raw, failures = fetch_many("TaiwanStockMonthRevenue", ids, workers=workers,
                               start_date=START, end_date=END)
    out: dict[str, pd.DataFrame] = {}
    proxy_count = 0
    for sid, rows in raw.items():
        if not rows:
            continue
        df = pd.DataFrame(rows)
        if df.empty:
            continue
        df["date"] = pd.to_datetime(df["date"])
        df["create_time"] = df["create_time"].astype(str).str.strip()
        proxy = df["create_time"].isin(["", "nan", "None"])
        proxy_count += int(proxy.sum())
        # Conservative PIT date: month-end of the announcement-month field.
        df["pit_date"] = np.where(proxy,
                                  (df["date"] + pd.offsets.MonthEnd(0)).dt.strftime("%Y-%m-%d"),
                                  df["create_time"].str[:10])
        df["revenue"] = pd.to_numeric(df["revenue"], errors="coerce")
        df["report_key"] = df["revenue_year"].astype(int) * 12 + df["revenue_month"].astype(int)
        lookup = df.set_index("report_key")["revenue"].to_dict()
        df["rev_yoy"] = df["report_key"].map(lambda k: _yoy(lookup, k))
        out[sid] = df[["date", "pit_date", "revenue", "report_key", "rev_yoy", "create_time"]]
    return out, proxy_count, failures


def _yoy(lookup: dict, key: int) -> float:
    prev = lookup.get(key - 12)
    if prev is None or not np.isfinite(prev) or prev <= 0:
        return np.nan
    cur = lookup.get(key)
    if cur is None or not np.isfinite(cur):
        return np.nan
    return float(cur / prev - 1)


def build_per(ids: list[str], workers: int = 6):
    raw, failures = fetch_many("TaiwanStockPER", ids, workers=workers,
                               start_date=START, end_date=END)
    out: dict[str, pd.DataFrame] = {}
    for sid, rows in raw.items():
        if not rows:
            continue
        df = pd.DataFrame(rows)
        if df.empty:
            continue
        df["date"] = pd.to_datetime(df["date"])
        for col in ["PER", "PBR", "dividend_yield"]:
            df[col] = pd.to_numeric(df[col], errors="coerce")
        out[sid] = df.set_index("date")[["PER", "PBR", "dividend_yield"]]
    return out, failures


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--skip-fundamentals", action="store_true")
    args = ap.parse_args()
    cache = Path(os.environ.get("BACKTEST9_CACHE", str(DEFAULT_CACHE)))
    cache.mkdir(parents=True, exist_ok=True)
    print(f"cache={cache} limit={args.limit}", flush=True)

    universe, ids = build_universe(args.limit)
    atomic_json(cache / "universe.json", universe)
    print(f"universe={len(ids)} delisted={sum(m['source'] == 'delisted' for m in universe.values())}", flush=True)

    prices, yf_failed = yfinance_prices(universe, ids)
    dl_frames, div_missing = delisted_prices(universe, ids, workers=args.workers)
    prices.update(dl_frames)
    atomic_pickle(cache / "prices.pkl", prices)
    print(f"prices={len(prices)} yf_failed={len(yf_failed)} div_missing={div_missing}", flush=True)

    rev = per = {}
    rev_proxy = 0
    fund_failures: dict[str, str] = {}
    if not args.skip_fundamentals:
        rev, rev_proxy, rev_fail = build_revenue(ids, workers=args.workers)
        per, per_fail = build_per(ids, workers=args.workers)
        fund_failures = {"revenue": rev_fail, "per": per_fail}
        atomic_pickle(cache / "revenue.pkl", rev)
        atomic_pickle(cache / "per.pkl", per)
        print(f"revenue={len(rev)} proxy_rows={rev_proxy} per={len(per)}", flush=True)

    bench = yf.download("0050.TW", start=START, end=YF_END, auto_adjust=False, progress=False, timeout=60)
    if isinstance(bench.columns, pd.MultiIndex):
        bench = bench.xs("0050.TW", axis=1, level=-1)
    bench = bench.rename(columns={"Adj Close": "AdjClose"}).dropna(subset=["AdjClose"])
    bench.index = pd.to_datetime(bench.index).tz_localize(None)
    bench.to_csv(cache / "benchmark_0050.csv")

    dates = sorted({str(df.index.min())[:10] for df in prices.values() if len(df)})
    manifest = {
        "start": START, "end": END,
        "universe_count": len(ids),
        "delisted_count": sum(m["source"] == "delisted" for m in universe.values()),
        "price_count": len(prices),
        "price_start_min": dates[0] if dates else None,
        "price_end_max": max(str(df.index.max())[:10] for df in prices.values()) if prices else None,
        "yfinance_failed": yf_failed,
        "dividend_missing_ex_dates": div_missing,
        "revenue_count": len(rev),
        "revenue_proxy_rows": rev_proxy,
        "per_count": len(per),
        "fundamental_failures": {k: len(v) for k, v in fund_failures.items()},
        "benchmark_rows": len(bench),
        "benchmark_range": [str(bench.index.min())[:10], str(bench.index.max())[:10]],
    }
    atomic_json(cache / "manifest.json", manifest)
    print("MANIFEST", json.dumps(manifest, ensure_ascii=False)[:1200], flush=True)


if __name__ == "__main__":
    main()
