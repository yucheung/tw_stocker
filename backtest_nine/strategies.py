"""Nine strategy definitions, all emitting target weights from PIT matrices."""
from __future__ import annotations

import numpy as np
import pandas as pd

from config import BENCHMARK, BACKTEST_END, BACKTEST_START

_YEARLY_POOL_CACHE: dict[tuple[int, int, int], set[str]] = {}


def _rank_high(s: pd.Series) -> pd.Series:
    return s.rank(pct=True)


def _rank_low(s: pd.Series) -> pd.Series:
    return s.rank(pct=True, ascending=False)


def _filled(s: pd.Series, fallback: float = 0.0) -> pd.Series:
    med = s.replace([np.inf, -np.inf], np.nan).median()
    if not np.isfinite(med):
        med = fallback
    return s.replace([np.inf, -np.inf], np.nan).fillna(med)


def _equal(weights_target: dict[str, float], symbols: list[str], exposure: float = 1.0) -> dict[str, float]:
    if not symbols:
        return {}
    w = exposure / len(symbols)
    return {sid: w for sid in symbols}


def _regime_cap(data, date: pd.Timestamp) -> float:
    px = data.benchmark.at[date]
    ma20, ma60 = data.bench_ma20.at[date], data.bench_ma60.at[date]
    if not np.isfinite(px) or not np.isfinite(ma20) or not np.isfinite(ma60):
        return 0.10
    if px > ma60 and px > ma20:
        return 1.0
    if px > ma60 and px < ma20:
        return 0.70
    if px < ma60 and px > ma20:
        return 0.40
    return 0.10


def _yearly_pool(data, date: pd.Timestamp, top_n: int) -> set[str]:
    year = date.year
    key = (id(data), year, top_n)
    if key in _YEARLY_POOL_CACHE:
        return _YEARLY_POOL_CACHE[key]
    prior = data.turnover[data.turnover.index < f"{year}-01-01"]
    if prior.empty:
        return set()
    means = prior.groupby(prior.index.year).mean().iloc[-1]
    means = means[np.isfinite(means) & (means > 0)]
    pool = set(means.nlargest(top_n).index)
    _YEARLY_POOL_CACHE[key] = pool
    return pool


# ---------------------------------------------------------------- 1-3 existing

def sig_top7(data, date, eligible, params):
    close, ma60 = data.close.loc[date], data.ma60.loc[date]
    turnover = data.turnover20.loc[date]
    top_n = int(params.get("universe_top", 60))
    k = int(params.get("max_candidates", 7))
    universe = turnover.rank(ascending=False, na_option="bottom") <= top_n
    mask = eligible & universe & (close > ma60)
    mom = data.mom20.loc[date].where(mask)
    trend = (close / ma60).where(mask)
    score = 3 * _rank_high(mom) + 1 * _rank_high(trend)
    picks = score[score >= params.get("min_score", 2.0)].nlargest(k).index.tolist()
    return _equal({}, picks, _regime_cap(data, date))


def sig_mr20(data, date, eligible, params):
    close, ma20, ma60, rsi = data.close.loc[date], data.ma20.loc[date], data.ma60.loc[date], data.rsi5.loc[date]
    turnover = data.turnover20.loc[date]
    universe = turnover.rank(ascending=False, na_option="bottom") <= params.get("liquidity_top", 50)
    mask = (eligible & universe & (ma20 > ma60) & (close > ma60) & (close < ma20)
            & (rsi <= params.get("rsi_max", 40.0)) & (data.ret1.loc[date] > 0))
    score = (100.0 - rsi).where(mask)
    picks = score.nlargest(int(params.get("max_candidates", 7))).index.tolist()
    return _equal({}, picks)


def sig_mfc(data, date, eligible, params):
    pool = _yearly_pool(data, date, int(params.get("pool_top", 200)))
    liquidity = data.turnover20.loc[date] >= params.get("liquidity_min", 30_000_000)
    mask = eligible & liquidity & data.adj.columns.isin(pool)
    rev = 0.6 * _rank_high(_filled(data.revenue_yoy.loc[date], -0.1)) + \
          0.4 * _rank_high(_filled(data.revenue_3m_yoy.loc[date], -0.1))
    inst = (0.5 * _rank_high(_filled(data.inst_trust_ratio.loc[date]))
            + 0.3 * _rank_high(_filled(data.inst_trust_net.loc[date]))
            + 0.2 * _rank_high(_filled(data.inst_foreign_net.loc[date])))
    mom = (0.4 * _rank_high(_filled(data.mom20.loc[date]))
           + 0.4 * _rank_high(_filled(data.mom60.loc[date]))
           + 0.2 * (data.close.loc[date] > data.ma20.loc[date]).astype(float))
    total = (0.4 * rev + 0.3 * inst + 0.3 * mom).where(mask)
    above = (data.close.loc[date] > data.ma20.loc[date]).where(mask)
    if int(above.sum()) >= int(params.get("top_n", 15)):
        total = total.where(above)
    picks = total.nlargest(int(params.get("top_n", 15))).index.tolist()
    px, ma60 = data.benchmark.at[date], data.bench_ma60.at[date]
    exposure = 1.0 if np.isfinite(px) and np.isfinite(ma60) and px >= ma60 else 0.0
    return _equal({}, picks, exposure)


# ---------------------------------------------------------------- 4-9 candidates

def sig_rank_multifactor(data, date, eligible, params):
    mask = eligible & (data.turnover20.loc[date] > params.get("liquidity_min", 10_000_000))
    rev = _rank_high(_filled(data.revenue_yoy.loc[date], -0.1))
    roe = _rank_high(_filled(data.roe_proxy.loc[date]))
    mom = _rank_high(_filled(data.mom60.loc[date]))
    w_rev, w_roe, w_mom = params.get("w_rev", 0.4), params.get("w_roe", 0.3), params.get("w_mom", 0.3)
    score = (w_rev * rev + w_roe * roe + w_mom * mom).where(mask)
    picks = score.nlargest(int(params.get("top_n", 20))).index.tolist()
    return _equal({}, picks)


def sig_momentum_12_1(data, date, eligible, params):
    mask = eligible & (data.turnover20.loc[date] > 10_000_000)
    months = int(params.get("mom_lookback", 12))
    if months == 12:
        raw = data.mom12_1.loc[date]
    else:
        offset = data.dates.get_loc(date)
        skip = 21
        lookback = months * 21
        if offset < max(skip, lookback):
            return {}
        raw = data.adj.iloc[offset - skip] / data.adj.iloc[offset - lookback] - 1
    score = _rank_high(_filled(raw)).where(mask)
    picks = score.nlargest(int(params.get("top_n", 20))).index.tolist()
    return _equal({}, picks)


def sig_quality_value(data, date, eligible, params):
    mask = eligible & (data.turnover20.loc[date] > 10_000_000)
    score = (_rank_high(_filled(data.roe_proxy.loc[date]))
             + _rank_low(_filled(data.pbr.loc[date]))
             + _rank_low(_filled(data.per.loc[date]))).where(mask)
    picks = score.nlargest(int(params.get("top_n", 20))).index.tolist()
    return _equal({}, picks)


def sig_low_volatility(data, date, eligible, params):
    mask = eligible & (data.turnover20.loc[date] > 10_000_000)
    score = _rank_low(_filled(data.vol60.loc[date])).where(mask)
    picks = score.nlargest(int(params.get("top_n", 20))).index.tolist()
    return _equal({}, picks)


def _overlay_exposure(data, date, params) -> float:
    px, ma = data.benchmark.at[date], data.bench_ma200.at[date]
    vol = data.bench_vol60.loc[:date].dropna()
    if vol.empty or not np.isfinite(px) or not np.isfinite(ma):
        return 0.60
    pct = float((vol <= vol.iloc[-1]).mean())
    if px >= ma and pct < params.get("vol_ceiling", 0.70):
        return 1.00
    if px < ma and pct > params.get("vol_floor", 0.70):
        return 0.20
    return 0.60


def sig_regime_rank_multifactor(data, date, eligible, params):
    base = sig_rank_multifactor(data, date, eligible, params)
    exp = _overlay_exposure(data, date, params)
    return {sid: w * exp for sid, w in base.items()}


def sig_regime_mfc(data, date, eligible, params):
    base = sig_mfc(data, date, eligible, params)
    exp = _overlay_exposure(data, date, params)
    return {sid: w * exp for sid, w in base.items()}


def sig_mean_reversion(data, date, eligible, params):
    mask = eligible & (data.turnover20.loc[date] > 10_000_000)
    deviation = (data.close.loc[date] / data.ma20.loc[date] - 1).where(mask)
    score = _rank_low(_filled(deviation))
    picks = score.nlargest(int(params.get("top_n", 20))).index.tolist()
    return _equal({}, picks)


STRATEGIES = {
    "top7": (sig_top7, "daily", {"max_hold": 20, "sl_atr": 3.0, "tp_atr": 4.0}),
    "mr20": (sig_mr20, "daily", {"max_hold": 20, "sl_atr": 3.0, "tp_atr": 4.0}),
    "mfc": (sig_mfc, "monthly", None),
    "rank_multifactor": (sig_rank_multifactor, "monthly", None),
    "momentum_12_1": (sig_momentum_12_1, "monthly", None),
    "quality_value": (sig_quality_value, "monthly", None),
    "low_volatility": (sig_low_volatility, "monthly", None),
    "regime_rank_multifactor": (sig_regime_rank_multifactor, "monthly", None),
    "regime_mfc": (sig_regime_mfc, "monthly", None),
    "mean_reversion_20": (sig_mean_reversion, "weekly", None),
}

DEFAULT_PARAMS = {
    "top7": {}, "mr20": {}, "mfc": {},
    "rank_multifactor": {"w_rev": 0.4, "w_roe": 0.3, "w_mom": 0.3},
    "momentum_12_1": {}, "quality_value": {}, "low_volatility": {},
    "regime_rank_multifactor": {"w_rev": 0.4, "w_roe": 0.3, "w_mom": 0.3},
    "regime_mfc": {}, "mean_reversion_20": {},
}

# ±20% parameter perturbations for sensitivity.
PARAM_VARIANTS = {
    "top7": [{}, {"universe_top": 48}, {"universe_top": 72}, {"max_candidates": 6}, {"max_candidates": 8}],
    "mr20": [{}, {"liquidity_top": 40}, {"liquidity_top": 60}, {"rsi_max": 32.0}, {"rsi_max": 48.0}],
    "mfc": [{}, {"pool_top": 160}, {"pool_top": 240}, {"top_n": 12}, {"top_n": 18}],
    "rank_multifactor": [{}, {"w_rev": 0.48, "w_roe": 0.24, "w_mom": 0.24},
                         {"w_rev": 0.32, "w_roe": 0.36, "w_mom": 0.36},
                         {"top_n": 16}, {"top_n": 24}],
    "momentum_12_1": [{}, {"top_n": 16}, {"top_n": 24}, {"mom_lookback": 10}, {"mom_lookback": 14}],
    "quality_value": [{}, {"top_n": 16}, {"top_n": 24}],
    "low_volatility": [{}, {"top_n": 16}, {"top_n": 24}],
    "regime_rank_multifactor": [{}, {"vol_ceiling": 0.56}, {"vol_ceiling": 0.84}, {"top_n": 16}],
    "regime_mfc": [{}, {"vol_ceiling": 0.56}, {"vol_ceiling": 0.84}, {"top_n": 12}],
    "mean_reversion_20": [{}, {"top_n": 16}, {"top_n": 24}],
}
