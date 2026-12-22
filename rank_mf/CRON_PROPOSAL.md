#  Proposed cron: rank_mf paper update + sync

**已建立並啟用**（2026-12-22，job id `d3e6ac8bb494`，下次執行 2026-12-22 18:20 +08）。既有 35 支 job 一個都沒動。

- 名稱：`tw_stocker rank_mf 紙上更新（收盤後）`
- schedule：`20 18 * * 1-5`（台北時間；相鄰既有 job：18:00 perf、18:05 close、18:10 daily/MFC、18:30 obsidian，18:20 為空檔）
- timezone：`Asia/Taipei`
- 類型：`no_agent = true`，deliver `local`（不刷 Telegram；失敗才通知）
- script：`rank_mf_daily.sh`（新增於 `~/.hermes/scripts/`，只做下面三件事）

```bash
cd /root/work/tw_stocker
set -a; . /root/work/tw_stocker/.env; set +a
D=$(TZ=Asia/Taipei date +%F)
env -u PYTHONPATH PYTHONPATH=rank_mf .venv/bin/python rank_mf/paper.py --as-of "$D"
env -u PYTHONPATH PYTHONPATH=rank_mf .venv/bin/python rank_mf/sync.py --live-perf
```

第二步 POST perf 部署後已實測 200；cron 只推 perf，不推 signals（signals 由每日手動／另行授權推送，避免覆寫）。
