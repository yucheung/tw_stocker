# 九套策略同協議回測 — 階段二實作計畫

已確認決策：ROE/PBR 代理（候選 4、6 標明偏離）；PIT universe 含下市股並做含/不含 A/B；2018-01～2026-12 + 2016–2017 warm-up；策略 8 兩版（套候選 4、套 mfc）。

所有新檔案放 `backtest_nine/`；大型快取放 `backtest_nine/cache/`（不進 git）。不修改 production 的 orders/state/排程。commit 只 stage 新增檔，不 push。

- **P1 資料層 `data_build.py`**：FinMind 股票資訊＋下市表建立 PIT universe（含 listing/delist 日）；yfinance 抓現存股 2016–2026 含息 OHLCV；FinMind 抓下市股價格＋股利重建含息；FinMind 抓月營收 `create_time`、每日 PER/PBR；0050 Adj Close 基準。驗收：manifest 有新存股/下市股檔數、各資料Date range、失敗清單。
- **P2 策略模組 `strategies.py`**：9 套定義（top7、mr20、mfc、排名多因子、12-1 動能、品質價值、低波動、體制疊加×2、20日均值回歸）。每套輸出 rebalance 日與目標權重；top7/mr20 另帶 TP/SL/持有天數出場。驗收：每套在固定交易日能產出非空且加權和≈1（或 regime 水位）的目標權重。
- **P3 回測引擎 `engine.py`**：統一期初資金、交易日推進、目標權重→交易、手續費 0.18%／賣方證交稅 0.3%／滑價 0.1%（壓力 0.2%）、部位出場、現金與權益曲線；含/不含下市股 A/B。驗收：10 條曲線＋基準均有每日權益，成本扣合約定。
- **P4 指標 `metrics.py`**：CAGR、MDD、Sharpe、Sortino、換手率、勝率、年度報酬。驗收：0050 含息基準 CAGR 與 Adj Close 端到端一致。
- **P5 驗證 `validation.py`**：walk-forward 樣本外、參數 ±20% 敏感度、前後兩段分開。驗收：每套至少有 WF OOS 與敏感度摘要，缺失需明說。
- **P6 報告 `report.py`**：比較表（markdown）、權益曲線 CSV、代理定義與偏差章節、主訊號/輔助/停用判定與證據。驗收：10 條曲線、A/B、WF、敏感度全在報告中；無數據欄位寫「不足」。
- **P7 測試 `tests/`**：成本、PIT 遮罩、下市股重建、代理人員公式、指標公式的單元測試。驗收：全部通過。
- **P8 提交**：只 `git add -- backtest_nine/...` 明確新檔，`git diff --cached --name-only` 核對，commit，不 push。

## 介面約定

- 快取根：`$BACKTEST9_CACHE`（預設 `/root/.hermes/cache/scratch/backtest9_cache`），repo 內只放程式與報告。
- `load_panel(cache)` 回傳 `dict[symbol] -> DataFrame(date index; Close, AdjClose, Volume, Turnover, list_date, delist_date)`。
- `load_fundamentals(cache)` 回傳 `(revenue dict, per_pbr dict)`；營收 PIT 用 `create_time`，空值用「資料月份月底」保守代理並計數。
- 策略函式簽章 `signal(panel, fundamentals, as_of, params) -> dict[symbol, weight]`。
- 報告輸出：`backtest_nine/output/`（新檔）。
