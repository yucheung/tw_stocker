#!/usr/bin/env python3
"""Sync rank_mf perf/signals to tw_stocker-web using the existing push token.

Dry-run by default. Live POST sends both the sync token and the Cloudflare
Access service token (CF_ACCESS_CLIENT_ID / CF_ACCESS_CLIENT_SECRET) so
VPS-side cron is not redirected to the Access login page.
"""
from __future__ import annotations

import argparse
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd

from config import DEVIATIONS, INITIAL_CAPITAL, STATE_DIR, STRATEGY

BASE_URL = os.environ.get("TW_STOCKER_WEB_URL", "https://tw-stocker-web.yucheung.workers.dev").rstrip("/")
PERF_ENDPOINT = f"{BASE_URL}/api/vps/sync/strategy"
REPORT_ENDPOINT = f"{BASE_URL}/api/vps/sync/report"
PERF_API = f"{BASE_URL}/api/strategies/performance?strategy={STRATEGY}"


def load_env(path: Path) -> None:
    """Load KEY=VALUE pairs without echoing values."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def headers() -> dict[str, str]:
    h = {"Content-Type": "application/json", "Accept": "application/json"}
    # .env 使用 CF_ACCESS_CLIENT_ID/SECRET；保留舊名 CF_ACCESS_SERVICE_TOKEN_* 相容
    cid = os.environ.get("CF_ACCESS_CLIENT_ID") or os.environ.get("CF_ACCESS_SERVICE_TOKEN_ID")
    secret = os.environ.get("CF_ACCESS_CLIENT_SECRET") or os.environ.get("CF_ACCESS_SERVICE_TOKEN_SECRET")
    token = os.environ.get("SYNC_PUSH_TOKEN")
    if cid:
        h["CF-Access-Client-Id"] = cid
    if secret:
        h["CF-Access-Client-Secret"] = secret
    if token:
        h["X-Twstocker-Sync-Token"] = token
    return h


def build_payloads() -> tuple[dict[str, Any], dict[str, Any]]:
    state = json.loads((STATE_DIR / "state.json").read_text(encoding="utf-8"))
    equity_csv = ""
    eq_path = STATE_DIR / "equity.csv"
    if eq_path.exists():
        equity_csv = eq_path.read_text(encoding="utf-8")
    trades = []
    for date, fills in state.get("executions", {}).items():
        for fill in fills:
            trades.append({
                "trade_id": f"{date}-{fill['code']}-{fill['side']}",
                "ticker": fill["code"], "signal_date": state.get("last_signal_date", ""),
                "entry_date": date if fill["side"] == "BUY" else "",
                "exit_date": date if fill["side"] == "SELL" else "",
                "entry_price": fill["price"], "exit_price": "",
                "shares": fill["shares"], "atr": "", "tp_price": "", "sl_price": "",
                "days_held": "", "exit_reason": "REBALANCE" if fill["side"] == "SELL" else "",
                "buy_cost": fill["price"] * fill["shares"] * 0.0023 if fill["side"] == "BUY" else "",
                "sell_cost": fill["price"] * fill["shares"] * 0.0053 if fill["side"] == "SELL" else "",
                "slippage_cost": fill["price"] * fill["shares"] * 0.0005,
                "gross_pnl": "", "net_pnl": "", "net_return_pct": "",
            })
    trades_csv = pd.DataFrame(trades).to_csv(index=False) if trades else ""
    perf = {
        "strategy": STRATEGY,
        "performanceMd": (STATE_DIR / "performance.md").read_text(encoding="utf-8") if (STATE_DIR / "performance.md").exists() else "",
        "equityCsv": equity_csv,
        "tradesCsv": trades_csv,
        "positions": state.get("positions"),
        "cash": state.get("cash"),
        "initialCapital": state.get("initial_capital", INITIAL_CAPITAL),
        "updatedAt": datetime.now(timezone.utc).isoformat(),
    }
    signal_date = state.get("last_signal_date")
    rows = state.get("signals", {}).get(signal_date, []) if signal_date else []
    signals = {
        "signal_date": signal_date,
        "strategy": STRATEGY,
        "report_url": None,
        "items": [{"rank": int(r["rank"]), "code": r["code"], "name_zh": None} for r in rows],
    }
    return perf, signals


def post(url: str, payload: dict) -> dict:
    import requests
    try:
        resp = requests.post(url, json=payload, headers=headers(), timeout=30)
        return {"url": url, "status": resp.status_code, "body": resp.text[:400]}
    except Exception as exc:  # noqa: BLE001
        return {"url": url, "status": None, "error": f"{type(exc).__name__}: {str(exc)[:200]}"}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--live-perf", action="store_true", help="Actually POST perf (expected 400 until worker whitelist is updated)")
    ap.add_argument("--live-signals", action="store_true", help="DANGER: would overwrite today's D1 signal report; disabled by design")
    args = ap.parse_args()
    load_env(Path("/root/work/tw_stocker/.env"))
    perf, signals = build_payloads()
    print("PERF_PAYLOAD", json.dumps({
        "strategy": perf["strategy"], "equity_rows": perf["equityCsv"].count("\n") - 1,
        "positions": len(perf["positions"] or {}), "cash": round(perf["cash"], 2),
        "initialCapital": perf["initialCapital"], "bytes": len(json.dumps(perf, ensure_ascii=False)),
    }, ensure_ascii=False))
    print("SIGNALS_PAYLOAD", json.dumps({
        "signal_date": signals["signal_date"], "items": len(signals["items"]),
        "first": signals["items"][:3], "last": signals["items"][-1:] if signals["items"] else [],
    }, ensure_ascii=False))
    print("PERF_API_URL", PERF_API)
    if args.live_perf:
        print("PERF_POST", json.dumps(post(PERF_ENDPOINT, perf), ensure_ascii=False))
    else:
        print("PERF_POST", json.dumps({"dry_run": True, "url": PERF_ENDPOINT}))
    if args.live_signals:
        print("SIGNAL_POST", json.dumps(post(REPORT_ENDPOINT, signals), ensure_ascii=False))
    else:
        print("SIGNAL_POST", json.dumps({"dry_run": True, "url": REPORT_ENDPOINT}))
    print("DEVIATIONS", json.dumps(DEVIATIONS, ensure_ascii=False))


if __name__ == "__main__":
    main()
