"""Point-in-time data matrices for the nine-strategy backtest."""
from __future__ import annotations

import json
import pickle
from pathlib import Path

import numpy as np
import pandas as pd

from config import BENCHMARK, CACHE


def _read_pickle(path: Path):
    with path.open("rb") as fh:
        return pickle.load(fh)


def _wide_from_frames(frames: dict[str, pd.DataFrame], dates: pd.DatetimeIndex, column: str) -> pd.DataFrame:
    series = {}
    for sid, frame in frames.items():
        if column not in frame:
            continue
        s = frame[column]
        s = s[~s.index.duplicated(keep="last")]
        series[sid] = s.reindex(dates).ffill(limit=5)
    out = pd.DataFrame(series, index=dates)
    return out.astype(np.float32)


def _wilder_rsi(close: pd.DataFrame, period: int = 5) -> pd.DataFrame:
    delta = close.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / period, adjust=False, min_periods=period).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / period, adjust=False, min_periods=period).mean()
    rsi = 100 - 100 / (1 + gain / loss.replace(0, np.nan))
    return rsi.fillna(50).astype(np.float32)


class MatrixData:
    """Precomputed point-in-time cross-sectional matrices (dates x symbols)."""

    def __init__(self, cache: Path = CACHE, include_delisted: bool = True):
        self.cache = Path(cache)
        self.universe = json.loads((self.cache / "universe.json").read_text())
        prices = _read_pickle(self.cache / "prices.pkl")
        if not include_delisted:
            prices = {sid: df for sid, df in prices.items()
                      if self.universe.get(sid, {}).get("source") != "delisted"}
        bench = pd.read_csv(self.cache / "benchmark_0050.csv", index_col=0, parse_dates=True)
        self.dates = bench.index
        self.benchmark = bench["AdjClose"].astype(np.float32)

        eligible_ids = [sid for sid, df in prices.items() if len(df) >= 200]
        self.symbols = sorted(eligible_ids)
        self.close = _wide_from_frames({s: prices[s] for s in self.symbols}, self.dates, "Close")
        self.adj = _wide_from_frames({s: prices[s] for s in self.symbols}, self.dates, "AdjClose")
        self.open = _wide_from_frames({s: prices[s] for s in self.symbols}, self.dates, "Open")
        self.volume = _wide_from_frames({s: prices[s] for s in self.symbols}, self.dates, "Volume")
        self.turnover = _wide_from_frames({s: prices[s] for s in self.symbols}, self.dates, "Turnover")

        # Point-in-time eligibility: before listing (first valid bar) or after delisting -> NaN.
        for sid, meta in self.universe.items():
            if sid not in self.adj.columns:
                continue
            delist = meta.get("delist_date")
            if delist:
                cutoff = pd.Timestamp(delist)
                self.adj.loc[self.dates > cutoff, sid] = np.nan
                self.close.loc[self.dates > cutoff, sid] = np.nan
                self.turnover.loc[self.dates > cutoff, sid] = np.nan

        self.ret1 = self.adj.pct_change(fill_method=None).astype(np.float32)
        self.ma20 = self.adj.rolling(20, min_periods=20).mean().astype(np.float32)
        self.ma60 = self.adj.rolling(60, min_periods=60).mean().astype(np.float32)
        self.ma200 = self.adj.rolling(200, min_periods=200).mean().astype(np.float32)
        self.mom20 = (self.adj / self.adj.shift(20) - 1).astype(np.float32)
        self.mom60 = (self.adj / self.adj.shift(60) - 1).astype(np.float32)
        self.mom12_1 = (self.adj.shift(21) / self.adj.shift(252) - 1).astype(np.float32)
        self.vol60 = self.ret1.rolling(60, min_periods=40).std().astype(np.float32)
        self.turnover20 = self.turnover.rolling(20, min_periods=15).mean().astype(np.float32)
        self.rsi5 = _wilder_rsi(self.adj, 5)
        self.atr20 = (self.ret1.abs().rolling(20, min_periods=15).mean() * self.adj).astype(np.float32)
        self.bench_ma20 = self.benchmark.rolling(20, min_periods=20).mean()
        self.bench_ma60 = self.benchmark.rolling(60, min_periods=60).mean()
        self.bench_ma200 = self.benchmark.rolling(200, min_periods=200).mean()
        self.bench_vol60 = self.benchmark.pct_change().rolling(60, min_periods=40).std()

        self.revenue_yoy, self.revenue_3m_yoy = self._fund_revenue()
        self.per, self.pbr, self.roe_proxy = self._fund_valuation()
        self.inst_trust_ratio, self.inst_trust_net, self.inst_foreign_net = self._fund_institutional()

    def _fund_revenue(self):
        path = self.cache / "revenue.pkl"
        if not path.exists():
            empty = pd.DataFrame(index=self.dates, columns=self.symbols, dtype=np.float32)
            return empty, empty.copy()
        data = _read_pickle(path)
        yoy: dict[str, pd.Series] = {}
        yoy3: dict[str, pd.Series] = {}
        for sid, df in data.items():
            if sid not in self.symbols or df.empty or "report_key" not in df:
                continue
            df = df.copy().sort_values("report_key")
            key = df["report_key"].astype(int)
            rev = pd.to_numeric(df["revenue"], errors="coerce")
            rev.index = key.values
            rev3 = rev.rolling(3, min_periods=3).sum()
            rev3_prev = rev3.reindex(key.values + 12).values
            with np.errstate(divide="ignore", invalid="ignore"):
                df["rev_3m_yoy"] = rev3.values / rev3_prev - 1
            pit = pd.to_datetime(df["pit_date"], errors="coerce")
            valid = pit.notna()
            yoy[sid] = pd.Series(df.loc[valid, "rev_yoy"].values, index=pit[valid]).groupby(level=0).last()
            yoy3[sid] = pd.Series(df.loc[valid, "rev_3m_yoy"].values, index=pit[valid]).groupby(level=0).last()
        out1 = pd.DataFrame({s: v.reindex(self.dates).ffill() for s, v in yoy.items()}, index=self.dates).astype(np.float32)
        out3 = pd.DataFrame({s: v.reindex(self.dates).ffill() for s, v in yoy3.items()}, index=self.dates).astype(np.float32)
        return out1.reindex(columns=self.symbols), out3.reindex(columns=self.symbols)

    def _fund_valuation(self):
        path = self.cache / "per.pkl"
        if not path.exists():
            empty = pd.DataFrame(index=self.dates, columns=self.symbols, dtype=np.float32)
            return empty, empty.copy(), empty.copy()
        data = _read_pickle(path)
        per, pbr = {}, {}
        for sid, df in data.items():
            if sid not in self.symbols or df.empty:
                continue
            # Monthly TWSE snapshots need a longer carry than 10 sessions;
            # 45 sessions covers a full month without crossing into the next snapshot.
            per[sid] = df["PER"].reindex(self.dates).ffill(limit=45)
            pbr[sid] = df["PBR"].reindex(self.dates).ffill(limit=45)
        per_df = pd.DataFrame(per, index=self.dates).astype(np.float32).reindex(columns=self.symbols)
        pbr_df = pd.DataFrame(pbr, index=self.dates).astype(np.float32).reindex(columns=self.symbols)
        roe = (pbr_df / per_df.where(per_df > 0)).astype(np.float32)
        return per_df, pbr_df, roe

    def _fund_institutional(self):
        path = self.cache / "institutional.pkl"
        if not path.exists():
            # Fallback: cached FinMind institutional rows from the existing MFC
            # cache (171 symbols, 2020-2026); other symbols stay neutral/zero.
            raw_path = Path("/root/work/tw_stocker/independent_sim_data_mfc/cache/market_institutional.pkl")
            if not raw_path.exists():
                empty = pd.DataFrame(index=self.dates, columns=self.symbols, dtype=np.float32)
                return empty, empty.copy(), empty.copy()
            with raw_path.open("rb") as fh:
                raw = pickle.load(fh)
            tr, tn, fn = {}, {}, {}
            for sid, df in raw.items():
                if sid not in self.symbols or df.empty or "name" not in df:
                    continue
                df = df.copy()
                df["date"] = pd.to_datetime(df["date"])
                piv = df.pivot_table(index="date", columns="name", values="net_buy", aggfunc="sum")
                piv = piv.reindex(self.dates).ffill(limit=10)
                trust = piv.get("Investment_Trust", pd.Series(0.0, index=self.dates))
                foreign = piv.get("Foreign_Investor", pd.Series(0.0, index=self.dates))
                net_t = trust.rolling(20, min_periods=1).sum().fillna(0)
                net_f = foreign.rolling(20, min_periods=1).sum().fillna(0)
                vol20 = self.volume[sid].rolling(20, min_periods=1).sum() if sid in self.volume else pd.Series(np.nan, index=self.dates)
                tr[sid] = (net_t / vol20.replace(0, np.nan) * 100).replace([np.inf, -np.inf], np.nan).fillna(0)
                tn[sid] = net_t
                fn[sid] = net_f
            cols = self.symbols
            return (pd.DataFrame(tr, index=self.dates).astype(np.float32).reindex(columns=cols).fillna(0),
                    pd.DataFrame(tn, index=self.dates).astype(np.float32).reindex(columns=cols).fillna(0),
                    pd.DataFrame(fn, index=self.dates).astype(np.float32).reindex(columns=cols).fillna(0))
        data = _read_pickle(path)
        tr, tn, fn = {}, {}, {}
        for sid, df in data.items():
            if sid not in self.symbols or df.empty:
                continue
            tr[sid] = df["trust_ratio_20d"].reindex(self.dates).ffill(limit=10)
            tn[sid] = df["trust_net_buy_20d"].reindex(self.dates).ffill(limit=10)
            fn[sid] = df["foreign_net_buy_20d"].reindex(self.dates).ffill(limit=10)
        cols = self.symbols
        return (pd.DataFrame(tr, index=self.dates).astype(np.float32).reindex(columns=cols),
                pd.DataFrame(tn, index=self.dates).astype(np.float32).reindex(columns=cols),
                pd.DataFrame(fn, index=self.dates).astype(np.float32).reindex(columns=cols))

    def row(self, frame: pd.DataFrame, date: pd.Timestamp) -> pd.Series:
        return frame.loc[date]

    def eligible(self, date: pd.Timestamp, min_history: int = 60) -> pd.Series:
        """Bool mask of symbols with valid data on date and min_history sessions earlier."""
        loc = self.dates.get_loc(date)
        if loc < min_history:
            return pd.Series(False, index=self.symbols)
        past = self.dates[loc - min_history]
        return self.adj.loc[date].notna() & self.adj.loc[past].notna() & (self.adj.loc[date] > 0)

    def monthly_dates(self, start: str, end: str, day: int = 11) -> list[pd.Timestamp]:
        dates = self.dates[(self.dates >= start) & (self.dates <= end)]
        out = []
        for _, group in pd.DataFrame({"d": dates}).groupby([dates.year, dates.month]):
            candidates = group[group["d"].dt.day >= day]
            out.append(candidates.iloc[0]["d"] if len(candidates) else group.iloc[-1]["d"])
        return sorted(out)

    def weekly_dates(self, start: str, end: str) -> list[pd.Timestamp]:
        dates = self.dates[(self.dates >= start) & (self.dates <= end)]
        out, last_week = [], None
        for d in dates:
            week = (d.year, d.isocalendar().week)
            if week != last_week:
                out.append(d)
                last_week = week
        return out
