#!/usr/bin/env python3
"""P6 comparison report from metrics.json (evidence-backed, no invented numbers)."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from config import OUTPUT


def fmt(x, digits=3):
    if x is None or (isinstance(x, float) and not np.isfinite(x)):
        return "N/A"
    return f"{x:.{digits}f}"


def pct(x, digits=2):
    if x is None or (isinstance(x, float) and not np.isfinite(x)):
        return "N/A"
    return f"{x * 100:.{digits}f}%"


def verdict(name: str, m: dict, bm: dict, wf: list, sens: dict) -> tuple[str, str]:
    reasons = []
    cagr_edge = (m.get("cagr") or -9) - (bm.get("cagr") or 0)
    sharpe_edge = (m.get("sharpe") or -9) - (bm.get("sharpe") or 0)
    oos = [f["metrics"].get("cagr") for f in wf if f.get("metrics")]
    oos_ok = sum(1 for x in oos if x is not None and np.isfinite(x) and x > 0)
    if cagr_edge > 0 and sharpe_edge > 0.2 and oos_ok >= 2:
        v = "主訊號"
    elif cagr_edge > -0.02 and (oos_ok >= 1):
        v = "輔助"
    else:
        v = "停用"
    reasons.append(f"CAGR差 {pct(cagr_edge)}")
    reasons.append(f"Sharpe差 {fmt(sharpe_edge)}")
    reasons.append(f"WF正CAGR {oos_ok}/{len(oos)}")
    if sens.get("sharpe_range"):
        reasons.append(f"Sharpe敏感區間 {fmt(sens['sharpe_range']['min'])}~{fmt(sens['sharpe_range']['max'])}")
    return v, "；".join(reasons)


def main() -> None:
    data = json.loads((OUTPUT / "metrics.json").read_text())
    bm = data["benchmark"]
    lines = []
    lines.append("# 九套策略同協議回測 — 比較報告")
    lines.append("")
    lines.append(f"區間：{data['period'][0]} ～ {data['period'][1]}；資料盤點見 `docs/BACKTEST9_PHASE1_DATA_INVENTORY.md`。")
    lines.append("")
    lines.append("## 資料與代理聲明（先讀）")
    lines.append("")
    for k, v in data.get("proxy_notes", {}).items():
        lines.append(f"- **{k}**：{v}")
    man = data.get("manifest", {})
    lines.append(f"- 現存股價檔數：{man.get('price_count', 'N/A')}；yfinance 失敗：{man.get('yfinance_failed_count', 'N/A')}")
    lines.append(f"- 估值資料來源：{man.get('per_source', 'N/A')}（{man.get('per_symbols', 'N/A')} 檔）")
    lines.append(f"- 營收資料來源：{man.get('revenue_source', 'N/A')}（{man.get('revenue_symbols', 'N/A')} 檔）")
    lines.append(f"- 限制：{'; '.join(man.get('limitations', [])) or '無'}")
    if not man.get("delisted_price_count"):
        lines.append("- ⚠️ 下市股價格尚未補入（FinMind 免費額度 402）；本輪 A/B 兩邊相同，偏差數字不可解讀。")
    else:
        lines.append("- ⚠️ 下市股 AdjClose 為原始 Close（含息調整未補），A/B 偏差偏保守。")
    lines.append("")
    lines.append("## 主比較（含息、成本 0.18%/邊 + 稅 0.3% 賣方 + 滑價 0.1%）")
    lines.append("")
    lines.append("| 策略 | CAGR | MDD | Sharpe | Sortino | 年換手 | 勝率 | 判定 | 證據 |")
    lines.append("|---|---:|---:|---:|---:|---:|---:|---|---|")
    lines.append(f"| 0050 含息買持 | {pct(bm.get('cagr'))} | {pct(bm.get('mdd'))} | {fmt(bm.get('sharpe'))} | "
                 f"{fmt(bm.get('sortino'))} | — | — | 基準 | — |")
    for name, rec in data["strategies"].items():
        m = rec["metrics"]
        wf = data["validation"][name]["walk_forward"]
        v, why = verdict(name, m, bm, wf, data["validation"][name]["sensitivity"])
        lines.append(f"| {name} | {pct(m.get('cagr'))} | {pct(m.get('mdd'))} | {fmt(m.get('sharpe'))} | "
                     f"{fmt(m.get('sortino'))} | {fmt(m.get('turnover'), 2)} | {pct(m.get('win_rate'), 1)} | {v} | {why} |")
    lines.append("")
    lines.append("## 壓力版（滑價 0.2%）")
    lines.append("")
    lines.append("| 策略 | CAGR | MDD | Sharpe |")
    lines.append("|---|---:|---:|---:|")
    for name, m in data["stress"].items():
        lines.append(f"| {name} | {pct(m.get('cagr'))} | {pct(m.get('mdd'))} | {fmt(m.get('sharpe'))} |")
    lines.append("")
    lines.append("## 下市股 A/B（偏差實測）")
    lines.append("")
    lines.append("| 策略 | 含下市股 CAGR | 不含 CAGR | 偏差（含－不含） |")
    lines.append("|---|---:|---:|---:|")
    for name, rec in data["strategies"].items():
        a = rec["metrics"].get("cagr")
        b = data["no_delisted"][name]["metrics"].get("cagr")
        diff = (a - b) if (a is not None and b is not None and np.isfinite(a) and np.isfinite(b)) else None
        lines.append(f"| {name} | {pct(a)} | {pct(b)} | {pct(diff)} |")
    lines.append("")
    lines.append("## Walk-forward 樣本外 / 前後兩段")
    lines.append("")
    for name, rec in data["validation"].items():
        lines.append(f"### {name}")
        for f in rec["walk_forward"]:
            m = f["metrics"]
            lines.append(f"- train {f['train'][0]}~{f['train'][1]} → test {f['test'][0]}~{f['test'][1]}："
                         f"CAGR {pct(m.get('cagr'))}、MDD {pct(m.get('mdd'))}、Sharpe {fmt(m.get('sharpe'))}")
        for h in rec["split_halves"]:
            m = h["metrics"]
            lines.append(f"- 段落 {h['period'][0]}~{h['period'][1]}：CAGR {pct(m.get('cagr'))}、Sharpe {fmt(m.get('sharpe'))}")
        lines.append("")
    lines.append("## ±20% 參數敏感度")
    lines.append("")
    lines.append("| 策略 | CAGR 區間 | Sharpe 區間 | MDD 區間 |")
    lines.append("|---|---|---|---|")
    for name, rec in data["validation"].items():
        s = rec["sensitivity"]
        def rng(key):
            r = s.get(key)
            return f"{pct(r['min'])}~{pct(r['max'])}" if r else "N/A"
        def srng():
            r = s.get("sharpe_range")
            return f"{fmt(r['min'])}~{fmt(r['max'])}" if r else "N/A"
        lines.append(f"| {name} | {rng('cagr_range')} | {srng()} | {rng('mdd_range')} |")
    lines.append("")
    lines.append("## 年度報酬")
    lines.append("")
    for label, rec in [("0050", {"metrics": bm})] + list(data["strategies"].items()):
        annual = rec["metrics"].get("annual_returns", {})
        lines.append(f"- **{label}**：" + "、".join(f"{y} {pct(v)}" for y, v in sorted(annual.items())))
    lines.append("")
    lines.append("產物：`equity_curves.csv`（10 曲線＋基準）、`trades.csv`、`metrics.json`。")
    (OUTPUT / "REPORT.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"wrote {OUTPUT / 'REPORT.md'}")


if __name__ == "__main__":
    main()
