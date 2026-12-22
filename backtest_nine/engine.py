"""Unified cost-aware backtest engine (no live orders, no state writes)."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from config import (FEE_BUY, FEE_SELL, INITIAL_EQUITY, SLIPPAGE,
                    TAX_SELL)


@dataclass(frozen=True)
class Costs:
    fee_buy: float = FEE_BUY
    fee_sell: float = FEE_SELL
    tax_sell: float = TAX_SELL
    slippage: float = SLIPPAGE

    @property
    def buy_rate(self) -> float:
        return self.fee_buy + self.slippage

    @property
    def sell_rate(self) -> float:
        return self.fee_sell + self.tax_sell + self.slippage


DEFAULT_COSTS = Costs()
STRESS_COSTS = Costs(slippage=0.0020)


def run_backtest(data, signal_fn, rebalance_dates, *, params=None, start: str, end: str,
                 costs: Costs = DEFAULT_COSTS, exit_rules: dict | None = None,
                 label: str = "") -> dict:
    """Run a long-only portfolio backtest on adjusted (dividend-inclusive) prices."""
    dates = data.dates[(data.dates >= start) & (data.dates <= end)]
    rebals = set(pd.Timestamp(d) for d in rebalance_dates)
    cash = float(INITIAL_EQUITY)
    positions: dict[str, dict] = {}
    equity_rows, turnover_rows, trades = [], [], []
    exit_rules = exit_rules or {}

    for date in dates:
        traded = 0.0
        prices = data.adj.loc[date]
        # 1) mandatory exits (stop / take-profit / time)
        for sid in list(positions):
            pos = positions[sid]
            px = prices.get(sid, np.nan)
            if not np.isfinite(px) or px <= 0:
                continue
            age = int((date - pos["entry_date"]).days)
            sessions = int(data.dates.get_loc(date) - data.dates.get_loc(pos["entry_date"]))
            atr = float(data.atr20.at[date, sid]) if sid in data.atr20.columns else np.nan
            hit = False
            if np.isfinite(atr) and atr > 0:
                if pos["avg_entry"] - px >= exit_rules.get("sl_atr", np.inf) * atr:
                    hit = True
                if px - pos["avg_entry"] >= exit_rules.get("tp_atr", np.inf) * atr:
                    hit = True
            if sessions >= exit_rules.get("max_hold", np.inf):
                hit = True
            if hit:
                value = pos["shares"] * px
                net = value * (1 - costs.sell_rate)
                cash += net
                trades.append({"date": str(date)[:10], "symbol": sid, "side": "SELL",
                               "value": value, "pnl": net - pos["cost_basis"]})
                del positions[sid]

        # 2) scheduled target weights
        if date in rebals:
            eligible = data.eligible(date)
            target = signal_fn(data, date, eligible, params or {})
            target = {sid: float(w) for sid, w in target.items()
                      if np.isfinite(w) and w > 0 and sid in data.adj.columns and np.isfinite(prices.get(sid, np.nan))}
            total_w = sum(target.values())
            if total_w > 1.0:
                target = {sid: w / total_w for sid, w in target.items()}
            market_value = sum(p["shares"] * float(prices.get(s, np.nan))
                               for s, p in positions.items()
                               if np.isfinite(prices.get(s, np.nan)))
            equity_now = cash + market_value
            desired = {sid: equity_now * w for sid, w in target.items()}
            traded = 0.0
            for sid in set(list(positions) + list(desired)):
                px = prices.get(sid, np.nan)
                if not np.isfinite(px) or px <= 0:
                    continue
                cur_val = positions[sid]["shares"] * px if sid in positions else 0.0
                want = desired.get(sid, 0.0)
                delta = want - cur_val
                # Avoid churn from daily weight drift: only trade when the
                # position is materially away from target (30% band / 0.5% NAV).
                tol = max(equity_now * 0.005, abs(want) * 0.30)
                if abs(delta) < tol:
                    continue
                if delta > 0:
                    spend = delta * (1 + costs.buy_rate)
                    if spend > cash:
                        spend = cash
                        delta = spend / (1 + costs.buy_rate)
                    if delta <= 0:
                        continue
                    shares = delta / px
                    entry_cost = delta * costs.buy_rate
                    if sid not in positions:
                        positions[sid] = {"shares": 0.0, "avg_entry": px, "cost_basis": 0.0,
                                          "entry_date": date}
                    pos = positions[sid]
                    old_basis = pos["cost_basis"]
                    pos["cost_basis"] = old_basis + spend
                    pos["avg_entry"] = px if pos["shares"] <= 0 else (
                        pos["avg_entry"] * pos["shares"] + px * shares) / (pos["shares"] + shares)
                    pos["shares"] += shares
                    cash -= spend
                    trades.append({"date": str(date)[:10], "symbol": sid, "side": "BUY",
                                   "value": delta, "pnl": None})
                else:
                    sell_val = -delta
                    pos = positions[sid]
                    shares = min(pos["shares"], sell_val / px)
                    proceeds = shares * px * (1 - costs.sell_rate)
                    fraction = shares / pos["shares"] if pos["shares"] > 0 else 1.0
                    pnl = proceeds - pos["cost_basis"] * fraction
                    pos["cost_basis"] -= pos["cost_basis"] * fraction
                    pos["shares"] -= shares
                    cash += proceeds
                    trades.append({"date": str(date)[:10], "symbol": sid, "side": "SELL",
                                   "value": shares * px, "pnl": pnl})
                    if pos["shares"] <= 1e-9:
                        del positions[sid]
                traded += abs(delta)

        mv = sum(p["shares"] * float(prices.get(s, 0.0))
                 for s, p in positions.items() if np.isfinite(prices.get(s, np.nan)))
        eq = cash + mv
        equity_rows.append((date, eq))
        turnover_rows.append((date, traded / max(eq, 1.0)))

    equity = pd.Series(dict(equity_rows), name=label or "equity")
    turnover = pd.Series(dict(turnover_rows), name="turnover")
    return {"equity": equity, "turnover": turnover, "trades": trades,
            "positions": positions, "cash": cash, "label": label}


def benchmark_equity(data, start: str, end: str, costs: Costs = DEFAULT_COSTS) -> pd.Series:
    """0050 buy-and-hold on adjusted close, with initial buy cost."""
    dates = data.dates[(data.dates >= start) & (data.dates <= end)]
    px = data.benchmark.reindex(dates).dropna()
    if px.empty:
        return pd.Series(dtype=float)
    eq = px / px.iloc[0] * INITIAL_EQUITY * (1 - costs.buy_rate)
    eq.name = "0050_total_return"
    return eq
