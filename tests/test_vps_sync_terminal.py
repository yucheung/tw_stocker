"""VPS push 鏈修復測試：
- X-Twstocker-Sync-Token 自訂標頭由環境變數帶入所有 push
- 指數退避有次數上限、4xx 不重試
- heartbeat 不再補推 done/cancelled/failed 終態任務
"""
from __future__ import annotations

import asyncio
import os
import unittest
from unittest.mock import AsyncMock, patch

import httpx
import requests

import sync_to_web
from vps_api import backtest, config, sync


def _patched_client(handler, token: str = "push-token") -> sync.SyncClient:
    """建立一個走 MockTransport 的 SyncClient（憑證全為假值）。"""
    with patch.multiple(config,
                        WORKER_URL="https://worker.example",
                        SYNC_CLIENT_ID="cid",
                        SYNC_CLIENT_SECRET="csec",
                        SYNC_PUSH_TOKEN=token):
        client = sync.SyncClient()
    client._http = httpx.AsyncClient(
        transport=httpx.MockTransport(handler),  # type: ignore[arg-type]
        headers={
            "CF-Access-Client-Id": client.client_id,
            "CF-Access-Client-Secret": client.client_secret,
            "X-Twstocker-Sync-Token": client.push_token,
            "Content-Type": "application/json",
        },
    )
    return client


class TestSyncPushHeader(unittest.TestCase):
    def test_header_loaded_from_env(self):
        with patch.multiple(config,
                            WORKER_URL="https://worker.example",
                            SYNC_CLIENT_ID="cid",
                            SYNC_CLIENT_SECRET="csec",
                            SYNC_PUSH_TOKEN="push-token"):
            client = sync.SyncClient()
            asyncio.run(client.init())
            try:
                assert client._http is not None
                headers = client._http.headers
                self.assertEqual(headers.get("X-Twstocker-Sync-Token"), "push-token")
                self.assertEqual(headers.get("CF-Access-Client-Id"), "cid")
                self.assertEqual(headers.get("CF-Access-Client-Secret"), "csec")
            finally:
                asyncio.run(client.close())

    def test_every_push_request_carries_custom_header(self):
        seen: list[tuple[str, str | None]] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append((request.url.path, request.headers.get("X-Twstocker-Sync-Token")))
            return httpx.Response(200, json={"ok": True})

        client = _patched_client(handler)
        try:
            asyncio.run(client.push_backtest_status({"job_id": "j", "status": "queued"}))
            asyncio.run(client.push_paper_snapshot({"snapshot_date": "2026-12-22"}))
            asyncio.run(client.push_report_summary({"signal_date": "2026-12-22"}))
        finally:
            asyncio.run(client.close())
        self.assertEqual(seen, [
            ("/api/vps/sync/backtest", "push-token"),
            ("/api/vps/sync/paper", "push-token"),
            ("/api/vps/sync/report", "push-token"),
        ])


class TestSyncBackoff(unittest.TestCase):
    def test_5xx_retries_bounded(self):
        calls: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(request)
            return httpx.Response(503, json={"error": "down"})

        client = _patched_client(handler)

        async def run() -> bool:
            with patch("vps_api.sync.asyncio.sleep", new_callable=AsyncMock) as sleeper:
                result = await client._push("/api/vps/sync/backtest", {}, "backtest", max_attempts=3)
                self.assertEqual(sleeper.await_count, 2)  # 第 3 次後不再睡
            return result

        try:
            self.assertFalse(asyncio.run(run()))
        finally:
            asyncio.run(client.close())
        self.assertEqual(len(calls), 3)
        self.assertFalse(sync.last_sync()["backtest"]["ok"])

    def test_4xx_no_retry(self):
        calls: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(request)
            return httpx.Response(401, json={"error": "unauthorized: bad service token"})

        client = _patched_client(handler)

        async def run() -> bool:
            with patch("vps_api.sync.asyncio.sleep", new_callable=AsyncMock) as sleeper:
                result = await client._push("/api/vps/sync/backtest", {}, "backtest")
                self.assertEqual(sleeper.await_count, 0)
            return result

        try:
            self.assertFalse(asyncio.run(run()))
        finally:
            asyncio.run(client.close())
        self.assertEqual(len(calls), 1)


class TestTerminalNoRepush(unittest.TestCase):
    @staticmethod
    def _job(status: str, dirty: bool = True) -> backtest.Job:
        return backtest.Job(
            job_id="j", strategy_key="top7", name="n", priority=1,
            params={}, advanced_json=None, status=status, push_dirty=dirty,
        )

    def test_needs_push_only_for_non_terminal(self):
        self.assertFalse(backtest._needs_push(self._job(backtest.STATUS_DONE)))
        self.assertFalse(backtest._needs_push(self._job(backtest.STATUS_FAILED)))
        self.assertFalse(backtest._needs_push(self._job(backtest.STATUS_CANCELLED)))
        self.assertTrue(backtest._needs_push(self._job(backtest.STATUS_QUEUED)))
        self.assertTrue(backtest._needs_push(self._job(backtest.STATUS_RUNNING)))
        self.assertFalse(backtest._needs_push(self._job(backtest.STATUS_RUNNING, dirty=False)))

    def test_terminal_push_failure_clears_dirty(self):
        queue = backtest.BacktestQueue()
        job = self._job(backtest.STATUS_CANCELLED)

        async def run() -> None:
            with patch.object(sync, "push_backtest_status", new_callable=AsyncMock, return_value=False):
                await queue._push_status(job)

        asyncio.run(run())
        self.assertFalse(job.push_dirty)

    def test_non_terminal_push_failure_keeps_dirty(self):
        queue = backtest.BacktestQueue()
        job = self._job(backtest.STATUS_RUNNING)

        async def run() -> None:
            with patch.object(sync, "push_backtest_status", new_callable=AsyncMock, return_value=False):
                await queue._push_status(job)

        asyncio.run(run())
        self.assertTrue(job.push_dirty)


class TestSyncToWebHeader(unittest.TestCase):
    """sync_to_web.py 的 report/paper 推送也要帶同一個自訂標頭。"""

    def test_post_with_retry_sends_custom_header(self):
        env = {
            "CF_ACCESS_SERVICE_TOKEN_ID": "cid",
            "CF_ACCESS_SERVICE_TOKEN_SECRET": "csec",
            "SYNC_PUSH_TOKEN": "push-token",
        }
        with patch.dict(os.environ, env):
            with patch.object(requests, "post") as post:
                post.return_value.status_code = 200
                post.return_value.content = b'{"ok":true}'
                post.return_value.json.return_value = {"ok": True}
                result = sync_to_web.post_with_retry("https://worker.example/api/vps/sync/report",
                                                     {"signal_date": "2026-12-22"})
        headers = post.call_args.kwargs["headers"]
        self.assertEqual(headers.get("X-Twstocker-Sync-Token"), "push-token")
        self.assertEqual(headers.get("CF-Access-Client-Id"), "cid")
        self.assertEqual(result, {"ok": True})

    def test_no_sync_token_omits_custom_header(self):
        env = {
            "CF_ACCESS_SERVICE_TOKEN_ID": "cid",
            "CF_ACCESS_SERVICE_TOKEN_SECRET": "csec",
            "SYNC_PUSH_TOKEN": "",
        }
        with patch.dict(os.environ, env):
            with patch.object(requests, "post") as post:
                post.return_value.status_code = 200
                post.return_value.content = b'{}'
                post.return_value.json.return_value = {}
                sync_to_web.post_with_retry("https://worker.example/api/vps/sync/report", {})
        self.assertNotIn("X-Twstocker-Sync-Token", post.call_args.kwargs["headers"])


if __name__ == "__main__":
    unittest.main()
