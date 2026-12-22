"""Paper account state machine for rank_mf (local state only, no broker)."""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

import math

from config import (BUY_RATE, DEVIATIONS, INITIAL_CAPITAL, LIMIT_LOCK_PCT,
                    SELL_RATE, STATE_DIR, STRATEGY)
from market import bar_at, load_cache, next_session, refresh, signal_rows

STATE_FILE = STATE_DIR / "state.json"
EQUITY_FILE = STATE_DIR / "equity.csv"
PERF_FILE = STATE_DIR / "performance.md"


def compute_metrics(equity: pd.Series, years: float) -> dict:
    """Rolling CAGR / MDD / Sharpe on the paper equity curve (rf=0)."""
    eq = equity.dropna().astype(float)
    if len(eq) < 2:
        return {"cagr": np.nan, "mdd": np.nan, "sharpe": np.nan}
    rets = eq.pct_change().dropna()
    total = float(eq.iloc[-1] / eq.iloc[0])
    cagr = total ** (1 / max(years, 1e-6)) - 1 if total > 0 else np.nan
    mdd = float((eq / eq.cummax() - 1).min())
    sd = float(rets.std())
    sharpe = float(rets.mean() / sd * math.sqrt(252)) if sd > 0 else np.nan
    return {"cagr": cagr, "mdd": mdd, "sharpe": sharpe}


def init_state() -> dict:
    return {
        "strategy": STRATEGY,
        "initial_capital": INITIAL_CAPITAL,
        "cash": INITIAL_CAPITAL,
        "positions": {},
        "equity_history": [],
        "signals": {},
        "executions": {},
        "skipped": {},
        "last_signal_date": None,
        "last_exec_date": None,
        "deviations": DEVIATIONS,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }


def load_state() -> dict:
    if not STATE_FILE.exists():
        return init_state()
    with STATE_FILE.open(encoding="utf-8") as fh:
        return json.load(fh)


def save_state(state: dict) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    state["updated_at"] = datetime.now(timezone.utc).isoformat()
    tmp = STATE_FILE.with_name(STATE_FILE.name + ".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, STATE_FILE)


def limit_locked(bar: dict, prev_close: float) -> bool:
    if not bar or not np.isfinite(bar.get("Open", np.nan)):
        return True
    o, h, l = bar.get("Open"), bar.get("High"), bar.get("Low")
    if all(np.isfinite(v) for v in (o, h, l)) and h == o == l:
        return True
    if np.isfinite(prev_close) and prev_close > 0 and abs(o / prev_close - 1) >= LIMIT_LOCK_PCT:
        return True
    return False


def prev_close(prices: dict, sid: str, date: str) -> float:
    frame = prices.get(sid)
    if frame is None:
        return np.nan
    hist = frame[frame.index < pd.Timestamp(date)]
    if hist.empty:
        return np.nan
    return float(hist["Close"].dropna().iloc[-1])


def refresh_benchmark(bench: pd.Series, as_of: str) -> pd.Series:
    try:
        import yfinance as yf
        start = (pd.Timestamp(bench.index[0]) - pd.Timedelta(days=2)).strftime("%Y-%m-%d")
        end = (pd.Timestamp(as_of) + pd.Timedelta(days=2)).strftime("%Y-%m-%d")
        raw = yf.download("0050.TW", start=start, end=end, auto_adjust=False, progress=False, timeout=45)
        if isinstance(raw.columns, pd.MultiIndex):
            raw = raw.xs("0050.TW", axis=1, level=-1)
        if "Adj Close" in raw:
            fresh = pd.to_numeric(raw["Adj Close"], errors="coerce").dropna()
            fresh.index = pd.to_datetime(fresh.index).tz_localize(None)
            return pd.concat([bench, fresh]).groupby(level=0).last().sort_index()
    except Exception:  # noqa: BLE001
        pass
    return bench


def run(as_of: str, do_refresh: bool = True, do_execute: bool = True,
        signal_date_override: str | None = None) -> dict:
    state = load_state()
    prices, revenue, per, universe, bench = load_cache()
    added = refresh(prices, universe, as_of, enabled=do_refresh)
    bench = refresh_benchmark(bench, as_of)

    anchor = prices.get("2330")
    if anchor is None:
        raise RuntimeError("missing anchor prices")
    valid_dates = anchor.index[anchor.index <= pd.Timestamp(as_of)]
    if len(valid_dates) == 0:
        raise RuntimeError(f"no prices on or before {as_of}")
    signal_date = signal_date_override or str(valid_dates[-1])[:10]

    rows = signal_rows(prices, revenue, per, signal_date)
    state["signals"][signal_date] = rows
    state["last_signal_date"] = signal_date

    exec_date = next_session(prices, bench, signal_date)
    filled, skipped = [], []
    if do_execute and exec_date <= as_of and rows and state.get("last_exec_date") != exec_date:
        # Liquidate existing positions at execution open.
        for sid in list(state["positions"]):
            bar = bar_at(prices, sid, exec_date)
            if bar and np.isfinite(bar["Open"]):
                pos = state["positions"][sid]
                proceeds = pos["shares"] * bar["Open"] * (1 - SELL_RATE)
                state["cash"] += proceeds
                filled.append({"code": sid, "side": "SELL", "date": exec_date,
                               "price": bar["Open"], "shares": pos["shares"]})
            del state["positions"][sid]
        mtm = state["cash"] + sum(
            p["shares"] * float(bar_at(prices, sid, exec_date)["Open"])
            for sid, p in state["positions"].items()
            if bar_at(prices, sid, exec_date)
        )
        targets = [r["code"] for r in rows]
        for sid in targets:
            bar = bar_at(prices, sid, exec_date)
            pc = prev_close(prices, sid, exec_date)
            if not bar or limit_locked(bar, pc):
                skipped.append({"code": sid, "reason": "limit_locked_or_no_bar", "date": exec_date})
                continue
            budget = mtm / len(targets)
            shares = budget / (bar["Open"] * (1 + BUY_RATE))
            cost = shares * bar["Open"] * BUY_RATE
            state["cash"] -= shares * bar["Open"] + cost
            state["positions"][sid] = {"shares": shares, "entry": bar["Open"],
                                       "entry_date": exec_date, "cost": cost}
            filled.append({"code": sid, "side": "BUY", "date": exec_date,
                           "price": bar["Open"], "shares": shares})
        state["executions"][exec_date] = filled
        state["skipped"][exec_date] = skipped
        state["last_exec_date"] = exec_date

    # Mark to market at the latest close on/before as_of.
    mark_date = pd.Timestamp(as_of)
    mv = 0.0
    for sid, pos in state["positions"].items():
        frame = prices.get(sid)
        if frame is None:
            continue
        hist = frame[frame.index <= mark_date]
        if hist.empty:
            continue
        mv += pos["shares"] * float(hist["Close"].dropna().iloc[-1])
    equity = state["cash"] + mv
    bench_valid = bench[bench.index <= mark_date]
    start_key = state["equity_history"][0]["date"] if state["equity_history"] else signal_date
    b0_series = bench[bench.index <= pd.Timestamp(start_key)]
    b0 = float(b0_series.iloc[-1]) if len(b0_series) else (float(bench.iloc[0]) if len(bench) else np.nan)
    bench_eq = float(bench_valid.iloc[-1] / b0 * INITIAL_CAPITAL) if len(bench_valid) and b0 > 0 else np.nan
    md_str = str(mark_date)[:10]
    state["equity_history"] = [h for h in state["equity_history"] if h["date"] != md_str]
    state["equity_history"].append({"date": md_str, "equity": equity,
                                    "benchmark_equity": bench_eq,
                                    "benchmark_close": float(bench_valid.iloc[-1]) if len(bench_valid) else np.nan})
    save_state(state)

    hist = pd.DataFrame(state["equity_history"])
    hist["date"] = pd.to_datetime(hist["date"])
    hist = hist.set_index("date")
    hist["cash"] = state["cash"]
    hist["market_value"] = hist["equity"] - state["cash"]
    hist["daily_return"] = hist["equity"].pct_change().fillna(0.0)
    hist["cumulative_return"] = hist["equity"] / INITIAL_CAPITAL - 1
    hist["benchmark_return"] = hist["benchmark_equity"] / INITIAL_CAPITAL - 1
    hist["excess_return"] = hist["cumulative_return"] - hist["benchmark_return"]
    hist["drawdown"] = hist["equity"] / hist["equity"].cummax() - 1
    hist["stale_marks"] = 0.0
    hist["stale_ratio"] = 0.0
    cols = ["cash", "market_value", "equity", "daily_return", "cumulative_return",
            "benchmark_close", "benchmark_equity", "benchmark_return", "excess_return",
            "drawdown", "stale_marks", "stale_ratio"]
    hist[cols].to_csv(EQUITY_FILE, encoding="utf-8")
    years = max((hist.index[-1] - hist.index[0]).days / 365.25, 1 / 365.25)
    m_strategy = compute_metrics(hist["equity"], years=years)
    m_bench = compute_metrics(hist["benchmark_equity"], years=years)
    lines = [
        f"# rank_mf paper performance (as of {str(mark_date)[:10]})",
        "",
        f"- 策略 CAGR {m_strategy['cagr']:.2%}、MDD {m_strategy['mdd']:.2%}、Sharpe {m_strategy['sharpe']:.3f}",
        f"- 0050 含息 CAGR {m_bench['cagr']:.2%}、MDD {m_bench['mdd']:.2%}、Sharpe {m_bench['sharpe']:.3f}",
        f"- 權益 {equity:,.2f}、基準 {bench_eq:,.2f}、現金 {state['cash']:,.2f}、持倉 {len(state['positions'])} 檔",
        f"- 訊號日 {signal_date}、預定成交日 {exec_date}、成交 {len(filled)} 筆、鎖死略過 {len(skipped)} 檔",
        "",
        "## 偏差聲明",
    ]
    lines.extend(f"- {d}" for d in DEVIATIONS)
    PERF_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"state": state, "signal_rows": rows, "signal_date": signal_date,
            "exec_date": exec_date, "filled": filled, "skipped": skipped,
            "equity": equity, "benchmark_equity": bench_eq,
            "metrics": m_strategy, "benchmark_metrics": m_bench,
            "refreshed_symbols": len(added)}


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--as-of", required=True)
    ap.add_argument("--signal-date", default=None)
    ap.add_argument("--no-refresh", action="store_true")
    ap.add_argument("--no-execute", action="store_true")
    args = ap.parse_args()
    result = run(args.as_of, do_refresh=not args.no_refresh, do_execute=not args.no_execute,
                 signal_date_override=args.signal_date)
    print(json.dumps({
        "signal_date": result["signal_date"], "exec_date": result["exec_date"],
        "n_signals": len(result["signal_rows"]), "n_filled": len(result["filled"]),
        "n_skipped": len(result["skipped"]), "equity": round(result["equity"], 2),
        "benchmark": round(result["benchmark_equity"], 2),
        "refreshed_symbols": result["refreshed_symbols"],
    }, ensure_ascii=False))
