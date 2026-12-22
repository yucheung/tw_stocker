"""Performance metrics for the nine-strategy backtest."""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from config import TRADING_DAYS


def drawdown(equity: pd.Series) -> pd.Series:
    return equity / equity.cummax() - 1


def compute_metrics(equity: pd.Series, turnover: pd.Series | None = None,
                    trades: list[dict] | None = None, years: float | None = None) -> dict:
    eq = equity.dropna().astype(float)
    if len(eq) < 2:
        return {"cagr": np.nan, "mdd": np.nan, "sharpe": np.nan, "sortino": np.nan,
                "turnover": np.nan, "win_rate": np.nan, "annual_returns": {}}
    rets = eq.pct_change().dropna()
    if years is None:
        years = (eq.index[-1] - eq.index[0]).days / 365.25
    total = float(eq.iloc[-1] / eq.iloc[0])
    cagr = total ** (1 / years) - 1 if years > 0 and total > 0 else np.nan
    mdd = float(drawdown(eq).min())
    sd = float(rets.std())
    sharpe = float(rets.mean() / sd * math.sqrt(TRADING_DAYS)) if sd > 0 else np.nan
    downside = rets[rets < 0]
    dsd = float(downside.std()) if len(downside) > 1 else np.nan
    sortino = float(rets.mean() / dsd * math.sqrt(TRADING_DAYS)) if dsd and dsd > 0 else np.nan
    annual = {}
    for year, group in eq.groupby(eq.index.year):
        annual[int(year)] = float(group.iloc[-1] / group.iloc[0] - 1)
    turn = float(turnover.sum() / years) if turnover is not None else np.nan
    wins = None
    if trades:
        closed = [t for t in trades if t.get("pnl") is not None]
        if closed:
            wins = sum(1 for t in closed if t["pnl"] > 0) / len(closed)
    return {"cagr": cagr, "mdd": mdd, "sharpe": sharpe, "sortino": sortino,
            "turnover": turn, "win_rate": wins, "annual_returns": annual,
            "total_return": total - 1, "years": years}
