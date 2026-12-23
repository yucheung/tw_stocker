"""rank_mf — paper-trading module for the rank multifactor strategy.

Standalone: does not touch top7/mr20/mfc code, orders, state or schedules.
All writes go to rank_mf/state/. No live orders are placed.
"""
from __future__ import annotations

from pathlib import Path

CACHE = Path("/root/work/tw_stocker/cache/backtest9_cache")
STATE_DIR = Path(__file__).resolve().parent / "state"
INITIAL_CAPITAL = 1_000_000.0

STRATEGY = "rank_mf"
WEIGHTS = {"rev": 0.40, "roe": 0.30, "mom": 0.30}
LIQUIDITY_MIN = 20_000_000.0
TOP_N = 20
MIN_HISTORY = 61

FEE = 0.0018
SLIPPAGE = 0.0005
TAX_SELL = 0.0030
BUY_RATE = FEE + SLIPPAGE               # 0.23%
SELL_RATE = FEE + TAX_SELL + SLIPPAGE   # 0.53%

LIMIT_LOCK_PCT = 0.095  # TWSE daily price limit approximation (±10%)
BENCHMARK = "0050"

DEVIATIONS = [
    "ROE is a PBR/PER proxy, not reported ROE.",
    "Revenue coverage is limited to cached FinMind rows (352 symbols, mostly 2020+).",
    "TPEx historical PER/PBR unavailable; valuation factors cover TWSE listed only.",
    "Signals are computed on cached PIT matrix; execution/mark use fresh yfinance bars.",
]
