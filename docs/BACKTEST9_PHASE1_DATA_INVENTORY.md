# 九套策略同協議回測 — 階段一：資料盤點

日期：2026-12-22。範圍：唯讀盤點；**未**寫入 top7 / mr20 / mfc 的 orders、state，未觸發任何排程或下單。

## 1. 資料就緒燈號

- 🟢 **還原價含息（現存股）**：`market_prices.pkl` 2,178 檔皆有 `Adj Close`。實測比值跳動日與 FinMind 除息日完全一致：2330 跳 2025-03-18 / 06-12 / 09-16 / 12-11、2026-03-17 / 06-11 / 09-16；0050 跳 2025-01-17 / 07-21、2026-01-22 / 07-21。判定 Yahoo `Adj Close` 含息可用；FinMind 股利表可做第二來源交叉驗證。
- 🟢 **下市股（可補）**：FinMind `TaiwanStockDelisting` 2018–2026 共 182 檔（2018:24、2019:20、2020:31、2021:27、2022:28、2023:14、2024:12、2025:13、2026:13）。抽樣前 30 檔，`TaiwanStockPrice` 30/30 都有 ≥60 根歷史；下市前 60 日報酬中位數 +0.1%，27.6% ≤ -30% → 偏差來源是尾部，不是全體。
- 🟢 **0050 含息基準**：由上項 Adj Close 驗證可取得。現有 production `strategy/benchmark.py:57` 與 `independent_sim.py:454` 都用原始 `Close`，**不含息**；新回測引擎必須改用自己的含息序列，不改 production。
- 🟡 **公告日營收**：FinMind `TaiwanStockMonthRevenue` 有 `create_time`（真實公告日期，例：2308 2026-10 營收 create_time=2026-10-13）。但 (a) 現有 `market_revenue.pkl` 僅 290 檔、2020-02 起；(b) `strategy/multifactor_c.py:145` 用 `date + 9 天` 當代理，**不是**公告日，有 look-ahead/錯配風險。新引擎改用 `create_time`。
- 🔴 **財報 ROE / 低負債（策略 6 與候選 4 的 ROE）**：FinMind `TaiwanStockFinancialStatement` / `TaiwanStockIncomeStatement` 在免費層回 422，`TaiwanStockBalanceSheet` 回 400（需升級方案）。免費替代：`TaiwanStockPER` 有每日 `PER` / `PBR` / `dividend_yield`（實測 2330 2024-01-02 起逐日資料，PIT 無未來函數）；`ROE ≈ PBR / PER` 可推得，但**低負債沒有免費 PIT 欄位**。`strategy/finlab_factors.py:134` 的 PE/PB 是 yfinance `.info` 最新快照再反推歷史，属明確未來函數，不可直接沿用。
- 🔴 **回測區間**：`market_prices.pkl` 只有 2025-01-02 → 2026-12-21（478 根）；`independent_sim_data_top7/equity.csv` 77 列（2026-08-21 起）、`mr20` 75 列（2026-08-19 起）、`mfc` 50 列（2026-10-02 起）。與「至少 2018 起」相差甚遠。**上游可用**：yfinance 實測 0050.TW 2017-01-03 起 56 根正常回傳；需重抓 2016 起做 200MA/12M warm-up。
- 🟡 **成本口徑**：協議為手續費 6 折（0.3% × 0.6 = 單邊 0.18%）+ 證交稅 0.3%（賣出）+ 滑價 0.1%，壓力版 0.2%。Production top7 是買 0.1425% + 賣 0.4425% + 10bps 滑價，口徑不同；新引擎獨立實作協議成本，不改 production。

## 2. 既有三套實際定義（供同協議重跑）

- **top7（v8.5）**：`verify_daily_strategy.py:744` — 20 日均成交額 Top-60 為母體；`score = 3 × rank_pct(Close/Close[-20]) + 1 × rank_pct(Close/SMA60)`；進場 `score ≥ 2.0`、`Close > SMA60`、0050 Breadth Regime 四段曝險（>60MA 且 >20MA → 100%；>60MA 且 <20MA → 70%；<60MA 且 >20MA → 40%；皆低 → 10% floor）、跳空 < 1.5×ATR20、每日最多 7 檔、板塊上限 75%；出場 TP 4×ATR / SL 3×ATR / 持有 20 日。訊號日前收產生、次日開盤限價單。
- **mr20**：`strategy/mr20_strategy.py:47,349-419` — 20 日均成交額 Top-50；`MA20 > MA60` 且 `Close > MA60`；`Close < MA20`；Wilder `RSI(5) ≤ 40`（`MR20Config.rsi_max` 預設值；檔頭註解寫 35，兩者不一致，以程式 40 為準）；`Close[t] > Close[t-1]`；`score = 100 - RSI5`，取前 7；TP 4×ATR / SL 3×ATR / 最多 20 日、單筆仓位 0.45。
- **mfc（Strategy C）**：`strategy/multifactor_c.py:11,193-240` — 年度母體為前一年均成交額 Top-200；流動性門檻 20 日均成交額 ≥ 3,000 萬；月再平衡（每月 ≥11 日首個交易日）；`total = 0.4 × 營收分 + 0.3 × 法人分 + 0.3 × 動能分`，其中營收 = 0.6×YoY + 0.4×3個月YoY、法人 = 0.5×投信比率 + 0.3×投信淨買 + 0.2×外資淨買、動能 = 0.4×20日 + 0.4×60日 + 0.2×ma_bullish；Top-15 等權；0050 收 < SMA60 時股票曝險 0。現有 momentum/revenue 走 `Close` 與 `date+9d`，協議版須改含息價與 `create_time`。

## 3. 缺口、替代方案與偏差估計

- **區間缺口**：需自建 2016–2026 日線快取（現存 2018 起 + 2016/17 warm-up）。替代方案：若只用現有快取，有效樣本不足 2 年，walk-forward 與 ±20% 敏感度都不可信 —— 不接受。
- **下市股偏差**：方向 **高估報酬**（消失的是失敗者）。粗估：182 / (2,178+182) ≈ 7.7% 的名稱會被排除；抽樣 30 檔中 27.6% 在下市前 60 日跌 ≥30%。因九套策略都偏向高流動性前 20 檔，预計年化高估幅度小於全市場等權案例（量級推估 <0.5%/年），但**未實測**；階段二以「含下市股 vs 只含現存股」A/B 實測填這個數字。
- **公告日缺口**：`create_time` 可直接用；但 2018–2019 的 `create_time` 多為空字串（實測 2330 2018-01 列為空），需用「次月 10 日」保守代理並標記為偏差，或限制營收因子starting 2020。
- **ROE / 低負債缺口**：三個選項 —— (A) 提供付費/匯出的 PIT 財務比率，完全照規格；(B) 用每日 PER/PBR 推 ROE、低負債改用低 PBR 代理（偏離規格但無未來函數）；(C) 候選 6 標「資料不足，停用」。未確認前不自行替換定義。
- **策略 8 計數**：叠加層套在候選 4 與 mfc 各一版 → 九套策略共 **10 條權益曲線**（另有 0050 含息基準 1 條）。

## 4. 階段二執行設計（待確認後才開始）

1. 新目錄放新增檔案（例如 `backtest_nine/`），獨立讀取/快取，不 import 或修改 production 的 orders/state/排程；只用新增檔案，commit 明確路徑、不 push。
2. 建立 PIT 資料層：yfinance 含息 Adj Close（現存股）＋ FinMind 價格與股利重建含息（下市股）＋ `TaiwanStockDelisting` 判定存活；營收用 `create_time`；PER/PBR 或財務比率按選定方案。
3. 統一協議：2018–2026 常用區間、交易成本（0.18% 買 / 0.18%+0.3% 賣 + 0.1% 滑價；壓力 0.2%）、0050 含息買持、九套同進出場時點。
4. 九套（十曲線）回測 → CAGR / MDD / Sharpe / Sortino / 換手率 / 勝率 / 年度報酬；walk-forward 樣本外、參數 ±20% 敏感度、前後兩段分開；輸出比較表與權益曲線 CSV。
5. 判定建議：主訊號 / 輔助 / 停用，逐項附圖表與偏差證據。

## 5. 等待確認的選項

- **財務資料**：A 提供 PIT 財務比率來源（建議，忠於規格）／B 用 PER/PBR 代理（需接受偏離）／C 候選 6 停用。
- **下市股**：A 用 FinMind 重建 PIT universe（建議）／B 只用現存股並明確標註偏差。
- **區間**：A 2018-01 → 2026-12，另抓 2016–2017 warm-up（建議）／B 2020-01 起（遷就營收資料覆蓋）。
- **策略 8**：確認兩版（套候選 4 + 套 mfc）是否即為期望；若只要一版請指定。
