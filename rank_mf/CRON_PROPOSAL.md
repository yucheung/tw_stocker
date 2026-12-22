#  Proposed cron: rank_mf paper update + sync

**尚未建立、尚未啟用。** 等待使用者確認後才呼叫 cronjob create。既有 35 支 job 一個都不動。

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

注意：目前第二步會回 HTTP 400（worker 白名單只收 top7/mr20）；確認同步前，cron 可先只跑第一步，或等 worker 改完再一同啟用。
sync 的 signals live POST 刻意不放入 cron：D1 schema 無 strategy 欄位，會覆寫既有日報。
