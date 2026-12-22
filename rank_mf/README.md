# rank_mf — 排名多因子紙上帳

獨立模組，不修改 top7/mr20/mfc 程式、orders/state 或既有排程。所有狀態寫入 `rank_mf/state/`。

## 訊號（與九套回測一致）

- 分數 = 0.40 × 營收年成長百分位 + 0.30 × ROE代理百分位 + 0.30 × 60日動能百分位
- ROE代理 = PBR / PER（每日 TWSE BWIBBU_ALL 快照）
- 流動性：20 日均成交值 ≥ 2,000 萬台幣
- 月再平衡、前 20 檔等權；訊號日收盤計算、次日開盤成交
- 漲跌停鎖死（開=高=低 或 |開/前收-1| ≥ 9.5%）不成交
- 成本：買 0.18%+0.05%；賣 0.18%+0.3% 稅+0.05%

## 偏差（照舊標明）

- ROE 為 PBR/PER 代理，非財報 ROE。
- 營收僅快取覆蓋（352 檔、多為 2020+）；缺值以當日母體中位數代入。
- TPEx 無歷史 PER/PBR，估值因子只覆蓋上市股。
- 訊號用快取 PIT 矩陣；成交與估值用當日 yfinance 更新價。

## 使用

```bash
cd /root/work/tw_stocker
export PYTHONPATH=rank_mf
.venv/bin/python rank_mf/paper.py --as-of 2026-12-22 --signal-date 2026-12-21
.venv/bin/python rank_mf/sync.py            # dry-run，不發 HTTP
.venv/bin/python rank_mf/sync.py --live-perf  # 目前預期 400（worker 白名單未開）
.venv/bin/python -m pytest rank_mf/tests -q
```

每日 18:20 cron 設定見 `rank_mf/CRON_PROPOSAL.md`，**尚未啟用**。

## 同步現況（附證據）

- 本機 payload：strategy=rank_mf、equity 1 列、持倉 20 檔、現金 0、初始資金 1,000,000、5,625 bytes。
- signals payload：signal_date 2026-12-21、20 項、首項 rank1=1232、末項 rank20=9933。
- Live POST `/api/vps/sync/strategy` → HTTP 400 `invalid strategy: must be top7 or mr20`；**未寫入 KV/D1**。
- `GET /api/strategies/performance?strategy=rank_mf` 需 Cloudflare Access 登入；service token 对该端點回 401，瀏覽器被導到 login；因此 KV/API 一致性尚無法完成驗證。
- signals 不 live POST：`db.ts:307` 的 D1 schema 沒有 strategy 欄位，推送會覆寫當日既有日報訊號。
