"""Protocol constants for the nine-strategy backtest (new files only)."""
from __future__ import annotations

import os
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

CACHE = Path(os.environ.get("BACKTEST9_CACHE", "/root/work/tw_stocker/cache/backtest9_cache"))
OUTPUT = Path(__file__).resolve().parent / "output"


def resolve_end() -> str:
    """PIT-safe end date: Asia/Taipei today, overridable for historical backtests."""
    today = datetime.now(ZoneInfo("Asia/Taipei")).date()
    override = os.environ.get("BACKTEST9_END") or os.environ.get("BACKTEST_END")
    if override:
        end = date.fromisoformat(override)
        if end > today:
            raise ValueError(f"END {end} is in the future (PIT violation; today={today})")
        return end.isoformat()
    return today.isoformat()


BACKTEST_START = "2018-01-01"
BACKTEST_END = resolve_end()
BENCHMARK = "0050"

FEE_BUY = 0.0018          # 0.3% x 0.6
FEE_SELL = 0.0018
TAX_SELL = 0.0030
SLIPPAGE = 0.0010
SLIPPAGE_STRESS = 0.0020

INITIAL_EQUITY = 1_000_000.0
TRADING_DAYS = 252

STRATEGY_NAMES = [
    "top7", "mr20", "mfc",
    "rank_multifactor", "momentum_12_1", "quality_value", "low_volatility",
    "regime_rank_multifactor", "regime_mfc", "mean_reversion_20",
]
