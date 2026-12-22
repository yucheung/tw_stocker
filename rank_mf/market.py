"""Market data helpers: cached PIT matrix + fresh yfinance bars."""
from __future__ import annotations

import pickle
import time
from pathlib import Path

import numpy as np
import pandas as pd

from config import CACHE, MIN_HISTORY

_YF_SUFFIX = {".TW": ".TW", ".TWO": ".TWO"}


def load_cache() -> tuple[dict, dict, dict, dict, pd.Series]:
    with (CACHE / "prices.pkl").open("rb") as fh:
        prices = pickle.load(fh)
    with (CACHE / "revenue.pkl").open("rb") as fh:
        revenue = pickle.load(fh)
    with (CACHE / "per.pkl").open("rb") as fh:
        per = pickle.load(fh)
    import json
    universe = json.loads((CACHE / "universe.json").read_text())
    bench = pd.read_csv(CACHE / "benchmark_0050.csv", index_col=0, parse_dates=True)["AdjClose"]
    return prices, revenue, per, universe, bench


def _extract(df: pd.DataFrame | None, symbol: str) -> pd.DataFrame:
    if df is None or df.empty:
        return pd.DataFrame()
    if isinstance(df.columns, pd.MultiIndex):
        for level in range(df.columns.nlevels):
            values = df.columns.get_level_values(level)
            if symbol in values:
                return df.xs(symbol, axis=1, level=level).copy()
        return pd.DataFrame()
    return df.copy()


def refresh(prices: dict[str, pd.DataFrame], universe: dict, as_of: str,
            batch: int = 100, enabled: bool = True) -> dict[str, int]:
    """Append fresh OHLC bars for live symbols; returns per-symbol added bar counts."""
    added: dict[str, int] = {}
    if not enabled:
        return added
    import yfinance as yf
    end = (pd.Timestamp(as_of) + pd.Timedelta(days=2)).strftime("%Y-%m-%d")
    start = (pd.Timestamp(as_of) - pd.Timedelta(days=20)).strftime("%Y-%m-%d")
    live = [sid for sid, df in prices.items()
            if universe.get(sid, {}).get("source") != "delisted" and len(df) >= MIN_HISTORY]
    live.sort()
    for begin in range(0, len(live), batch):
        chunk = live[begin:begin + batch]
        syms = [universe[sid].get("yf_symbol") or f"{sid}.TW" for sid in chunk]
        try:
            raw = yf.download(syms, start=start, end=end, auto_adjust=False,
                              progress=False, threads=True, timeout=45)
        except Exception:  # noqa: BLE001
            continue
        for sid, sym in zip(chunk, syms):
            frame = _extract(raw, sym)
            if frame.empty:
                continue
            frame = frame.rename(columns={"Adj Close": "AdjClose"})
            cols = [c for c in ["Open", "High", "Low", "Close", "AdjClose", "Volume"] if c in frame]
            frame = frame[cols].dropna(subset=["Close"])
            frame.index = pd.to_datetime(frame.index).tz_localize(None)
            old = prices[sid]
            combined = pd.concat([old, frame])
            combined = combined[~combined.index.duplicated(keep="last")].sort_index()
            added[sid] = len(combined) - len(old)
            prices[sid] = combined
        time.sleep(0.1)
    return added


def _latest_row(frame: pd.DataFrame | None, date: pd.Timestamp, col: str) -> float:
    if frame is None or frame.empty or col not in frame:
        return np.nan
    if "pit_date" in frame.columns:
        idx = pd.to_datetime(frame["pit_date"], errors="coerce")
    else:
        idx = pd.to_datetime(frame.index, errors="coerce")
    if isinstance(idx, pd.Series):
        idx = idx.copy()
    else:
        idx = pd.Series(idx, index=frame.index)
    valid = idx[idx <= date]
    if len(valid) == 0:
        return np.nan
    pos = valid.idxmax()
    val = frame.loc[pos, col]
    try:
        return float(val)
    except (TypeError, ValueError):  # noqa: BLE001
        return np.nan


def signal_rows(prices: dict, revenue: dict, per: dict, as_of: str,
                top_n: int = 20, liquidity_min: float = 20_000_000.0) -> list[dict]:
    """Compute rank-multifactor cross-section at as_of; same formula as the backtest."""
    date = pd.Timestamp(as_of)
    rows = []
    for sid, frame in prices.items():
        if len(frame) < MIN_HISTORY:
            continue
        hist = frame[frame.index <= date]
        if len(hist) < MIN_HISTORY:
            continue
        close = hist["AdjClose"].dropna()
        if len(close) < MIN_HISTORY:
            continue
        turn = hist["Turnover"].dropna().tail(20)
        if len(turn) < 15:
            continue
        turnover20 = float(turn.mean())
        if not np.isfinite(turnover20) or turnover20 <= 0:
            continue
        mom = float(close.iloc[-1] / close.iloc[-61] - 1) if close.iloc[-61] > 0 else np.nan
        rev = _latest_row(revenue.get(sid), date, "rev_yoy")
        pdf = per.get(sid)
        pbr = _latest_row(pdf, date, "PBR")
        per_val = _latest_row(pdf, date, "PER")
        roe = pbr / per_val if (np.isfinite(per_val) and per_val > 0 and np.isfinite(pbr)) else np.nan
        rows.append({"code": sid, "turnover20": turnover20, "mom60": mom,
                     "rev_yoy": rev, "roe_proxy": roe})
    if len(rows) < top_n:
        return []
    df = pd.DataFrame(rows)
    med = {c: float(df[c].replace([np.inf, -np.inf], np.nan).median()) for c in ["mom60", "rev_yoy", "roe_proxy"]}
    rev = df["rev_yoy"].replace([np.inf, -np.inf], np.nan).fillna(med["rev_yoy"] if np.isfinite(med["rev_yoy"]) else -0.1)
    roe = df["roe_proxy"].replace([np.inf, -np.inf], np.nan).fillna(med["roe_proxy"] if np.isfinite(med["roe_proxy"]) else 0.0)
    mom = df["mom60"].replace([np.inf, -np.inf], np.nan).fillna(med["mom60"] if np.isfinite(med["mom60"]) else 0.0)
    # Percentile ranks are computed over the full cross-section (same as the
    # backtest), then the liquidity filter is applied before taking top_n.
    df["score"] = 0.40 * rev.rank(pct=True) + 0.30 * roe.rank(pct=True) + 0.30 * mom.rank(pct=True)
    df = df[df["turnover20"] >= liquidity_min].sort_values("score", ascending=False).head(top_n).reset_index(drop=True)
    df.insert(0, "rank", df.index + 1)
    return df[["rank", "code", "score", "rev_yoy", "roe_proxy", "mom60", "turnover20"]].to_dict("records")


def next_session(prices: dict, benchmark: pd.Series, signal_date: str) -> str:
    date = pd.Timestamp(signal_date)
    dates = benchmark.index.union(
        pd.DatetimeIndex(sorted({d for f in prices.values() for d in f.index[-260:]}))
    ).sort_values()
    later = dates[dates > date]
    if len(later) == 0:
        return (date + pd.Timedelta(days=1)).strftime("%Y-%m-%d")
    return str(later[0])[:10]


def bar_at(prices: dict, sid: str, date: str) -> dict | None:
    frame = prices.get(sid)
    if frame is None or date not in frame.index:
        return None
    row = frame.loc[date]
    out = {}
    for col in ["Open", "High", "Low", "Close", "AdjClose"]:
        out[col] = float(row[col]) if col in row and np.isfinite(float(row[col])) else np.nan
    return out
