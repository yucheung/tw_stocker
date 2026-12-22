# backtest_nine — 九套策略同協議回測

新增檔案，獨立於 production 的 top7/mr20/mfc 排程；不寫 orders/state，不下單。

## 資料來源

- 現存股價：yfinance `Adj Close`（含息，已用 FinMind 除息日交叉驗證跳動日）。
- 下市股：FinMind `TaiwanStockDelisting` + `TaiwanStockPrice`；免費額度下 `AdjClose` 為原始 Close（未含息），偏差方向為低估下市股報酬。
- 估值：TWSE `BWIBBU_ALL` 每月第一個交易日快照（PBR/PER/殖利率，僅上市）；`ROE proxy = PBR/PER`。
- 法人：既有 MFC cache（171 檔、2020–2026）；其餘為中性 0。
- 營收：既有 FinMind cache（276 檔、2020–2026），PIT 日子用 `create_time`。
- 基準：0050.TW yfinance `Adj Close` 買進持有（含期初買方成本）。

快取實際位置由 `BACKTEST9_CACHE` 指定，預設 `/root/.hermes/cache/scratch/backtest9_cache`，不進 git。

## 執行

```bash
export BACKTEST9_CACHE=/root/.hermes/cache/scratch/backtest9_cache
.venv/bin/python backtest_nine/data_build_v2.py --reuse-prices
.venv/bin/python backtest_nine/data_patch.py --wait-quota --max-revenue 80
.venv/bin/python backtest_nine/run_all.py
.venv/bin/python backtest_nine/report.py
.venv/bin/python -m pytest backtest_nine/tests -q
```

## 成本與執行假設

- 買：0.18% 手續費 + 0.1% 滑價；賣：0.18% 手續費 + 0.3% 證交稅 + 0.1% 滑價。
- 壓力版滑價 0.2%。
- 訊號與成交皆用同日調整價收盤；無次-open lag；部位偏離目標 30%（或 NAV 0.5%）以內不交易，抑制日再平衡換手。

## 輸出

`backtest_nine/output/`：
- `REPORT.md` — 比較、壓力版、A/B、WF、敏感度、判定
- `metrics.json`、`equity_curves.csv`、`trades.csv`

## 已知偏差（判斷時必讀）

1. ROE 為 PBR/PER 代理，低負債以低 PBR 代替；非財報原始欄位。
2. TPEx 無歷史 PER/PBR；估值因子僅覆蓋上市股。
3. 法人因子僅 171 檔有值，其餘中性。
4. 營收僅 276 檔、2020–2026；2018–2019 營收因子不可視為完整。
5. 下市股價格含/不含 A/B 在配額補齊前不可解讀。
