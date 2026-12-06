"""Tests for Agent-Reach collector, window generation, checkpoints, and hard-stop exit codes."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from zksr_brain.collector import (
    collect_urls_fxtwitter,
    collect_with_agent_reach,
    generate_date_windows,
    sync_profile_fxtwitter,
)

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"


class TestCollector(unittest.TestCase):
    def test_generate_date_windows(self) -> None:
        windows = generate_date_windows("2026-01-01", "2026-03-05", window_days=30)
        self.assertEqual(
            windows,
            [
                ("2026-01-01", "2026-01-31"),
                ("2026-01-31", "2026-03-02"),
                ("2026-03-02", "2026-03-05"),
            ],
        )

    def test_dry_run_plans_bounded_commands_without_running(self) -> None:
        called = []

        def fake_runner(bin_name: str, args: list[str], timeout: int) -> dict:
            called.append(args)
            return {"ok": True, "items": []}

        res = collect_with_agent_reach(
            handle="@zksrzkshmr",
            since="2026-01-01",
            until="2026-03-01",
            window_days=30,
            dry_run=True,
            runner=fake_runner,
        )
        self.assertTrue(res["ok"])
        self.assertTrue(res["dry_run"])
        self.assertEqual(called, [])
        self.assertEqual(len(res["planned_commands"]), 3)
        self.assertIn("twitter tweets zksrzkshmr", res["planned_commands"][0])

    def test_checkpoint_resume_and_hard_stops_42_and_43(self) -> None:
        tweets_doc = json.loads((FIXTURES_DIR / "agent_reach_tweets.json").read_text(encoding="utf-8"))
        thread_doc = json.loads((FIXTURES_DIR / "agent_reach_thread.json").read_text(encoding="utf-8"))

        with tempfile.TemporaryDirectory() as tmp:
            raw_dir = Path(tmp) / "raw"
            ckpt = Path(tmp) / "checkpoints" / "collect_state.json"
            calls: list[list[str]] = []

            def runner_rate_limit(_bin: str, args: list[str], _timeout: int) -> dict:
                calls.append(args)
                if args[:2] == ["twitter", "tweets"]:
                    return tweets_doc
                return {
                    "schema_version": 1,
                    "ok": False,
                    "error": {"code": "RATE_LIMITED", "message": "HTTP 429", "retry_after_seconds": 60},
                }

            res1 = collect_with_agent_reach(
                handle="sample_web3_builder",
                since="2026-10-01",
                until="2026-12-01",
                window_days=30,
                delay_seconds=0.0,
                raw_dir=raw_dir,
                checkpoint_path=ckpt,
                runner=runner_rate_limit,
                sleeper=lambda _: None,
            )
            self.assertFalse(res1["ok"])
            self.assertEqual(res1["exit_code"], 42)
            # Stopped immediately after first rate limit (no retry loop!)
            self.assertEqual(len(calls), 2)
            saved_state = json.loads(ckpt.read_text(encoding="utf-8"))
            self.assertTrue(saved_state["completed_timeline"])
            self.assertEqual(saved_state["last_error"]["code"], "RATE_LIMITED")

            # Resume: timeline should be skipped, windows succeed, thread fetch runs
            calls2: list[list[str]] = []

            def runner_resume(_bin: str, args: list[str], _timeout: int) -> dict:
                calls2.append(args)
                if args[:2] == ["twitter", "search"]:
                    return tweets_doc
                if args[:2] == ["twitter", "thread"]:
                    return thread_doc
                raise AssertionError(f"Unexpected call after resume: {args}")

            res2 = collect_with_agent_reach(
                handle="sample_web3_builder",
                since="2026-10-01",
                until="2026-12-01",
                window_days=30,
                delay_seconds=0.0,
                fetch_threads=True,
                max_threads=1,
                raw_dir=raw_dir,
                checkpoint_path=ckpt,
                runner=runner_resume,
                sleeper=lambda _: None,
            )
            self.assertTrue(res2["ok"])
            self.assertEqual(res2["exit_code"], 0)
            self.assertEqual(res2["windows_completed"], 3)
            self.assertEqual(res2["threads_fetched"], 1)

            # Platform blocked / NEED_LOGIN returns exit code 43 immediately without retries
            calls3: list[list[str]] = []

            def runner_blocked(_bin: str, args: list[str], _timeout: int) -> dict:
                calls3.append(args)
                return {
                    "schema_version": 1,
                    "ok": False,
                    "error": {"code": "PLATFORM_BLOCKED", "message": "Captcha required"},
                }

            res3 = collect_with_agent_reach(
                handle="sample_web3_builder",
                delay_seconds=0.0,
                raw_dir=raw_dir,
                checkpoint_path=Path(tmp) / "ckpt2.json",
                runner=runner_blocked,
                sleeper=lambda _: None,
            )
            self.assertEqual(res3["exit_code"], 43)
            self.assertEqual(len(calls3), 1)

    def test_collect_urls_fxtwitter_resumable(self) -> None:
        fx_doc = json.loads((FIXTURES_DIR / "fxtwitter_article.json").read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as tmp:
            urls_file = Path(tmp) / "urls.txt"
            urls_file.write_text(
                "# Comment\nhttps://x.com/sample_web3_builder/status/1000000000000000050?s=46\n",
                encoding="utf-8",
            )
            out_jsonl = Path(tmp) / "fx.jsonl"
            fetched_urls: list[str] = []

            def fake_fetch(url: str) -> dict:
                fetched_urls.append(url)
                return fx_doc

            r1 = collect_urls_fxtwitter(
                urls_file=urls_file,
                out_jsonl=out_jsonl,
                delay_seconds=0.0,
                fetcher=fake_fetch,
                sleeper=lambda _: None,
            )
            self.assertTrue(r1["ok"])
            self.assertEqual(r1["fetched"], 1)
            self.assertEqual(
                fetched_urls,
                ["https://api.fxtwitter.com/sample_web3_builder/status/1000000000000000050"],
            )

            # Second run skips already fetched ID
            r2 = collect_urls_fxtwitter(
                urls_file=urls_file,
                out_jsonl=out_jsonl,
                delay_seconds=0.0,
                fetcher=fake_fetch,
                sleeper=lambda _: None,
            )
            self.assertTrue(r2["ok"])
            self.assertEqual(r2["fetched"], 0)
            self.assertEqual(r2["skipped_existing"], 1)

    def test_collect_urls_follow_parents_error_rejection_and_sync_profile(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out_jsonl = root / "fx.jsonl"

            responses = {
                "https://api.fxtwitter.com/sample_web3_builder/status/300003": {
                    "code": 200,
                    "message": "OK",
                    "tweet": {
                        "id": "300003",
                        "url": "https://x.com/sample_web3_builder/status/300003",
                        "text": "3/ Hitung slippage",
                        "replying_to": "sample_web3_builder",
                        "replying_to_status": "300002",
                        "author": {"screen_name": "sample_web3_builder"},
                    },
                },
                "https://api.fxtwitter.com/sample_web3_builder/status/300002": {
                    "code": 200,
                    "message": "OK",
                    "tweet": {
                        "id": "300002",
                        "url": "https://x.com/sample_web3_builder/status/300002",
                        "text": "2/ Cek gas",
                        "replying_to": "sample_web3_builder",
                        "replying_to_status": "300001",
                        "author": {"screen_name": "sample_web3_builder"},
                    },
                },
                "https://api.fxtwitter.com/sample_web3_builder/status/300001": {
                    "code": 200,
                    "message": "OK",
                    "tweet": {
                        "id": "300001",
                        "url": "https://x.com/sample_web3_builder/status/300001",
                        "text": "1/ Spot arbitrase root",
                        "author": {"screen_name": "sample_web3_builder"},
                    },
                },
                "https://api.fxtwitter.com/sample_web3_builder/status/404040": {
                    "code": 404,
                    "message": "NOT_FOUND",
                },
            }

            res = collect_urls_fxtwitter(
                urls=[
                    "https://x.com/sample_web3_builder/status/300003",
                    "https://x.com/sample_web3_builder/status/300003?s=20",
                    "https://x.com/sample_web3_builder/status/404040",
                ],
                out_jsonl=out_jsonl,
                delay_seconds=0.0,
                follow_parents=True,
                fetcher=lambda url: responses[url],
                sleeper=lambda _: None,
            )
            self.assertFalse(res["ok"])
            self.assertEqual(res["total_urls"], 2)
            self.assertEqual(res["fetched"], 1)
            self.assertEqual(res["parents_fetched"], 2)
            self.assertEqual(len(res["errors"]), 1)
            lines = out_jsonl.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 3)

            # sync_profile_fxtwitter dry_run & write
            cfg_copy = root / "persona.json"
            cfg_copy.write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "persona": {"handle": "sample_web3_builder", "snapshot_tweet_count": 10},
                        "domains": {},
                    }
                ),
                encoding="utf-8",
            )
            dry = sync_profile_fxtwitter(handle="sample_web3_builder", config_path=cfg_copy, dry_run=True)
            self.assertTrue(dry["ok"])
            self.assertTrue(dry["dry_run"])

            synced = sync_profile_fxtwitter(
                handle="@sample_web3_builder",
                config_path=cfg_copy,
                fetcher=lambda _url: {
                    "code": 200,
                    "message": "OK",
                    "user": {
                        "id": "999",
                        "screen_name": "sample_web3_builder",
                        "url": "https://x.com/sample_web3_builder",
                        "location": "Bandung",
                        "description": "Web3 Shariah Builder",
                        "tweets": 7000,
                        "followers": 50000,
                    },
                },
            )
            self.assertTrue(synced["ok"])
            updated = json.loads(cfg_copy.read_text(encoding="utf-8"))
            self.assertEqual(updated["persona"]["snapshot_tweet_count"], 7000)
            self.assertEqual(updated["persona"]["snapshot_followers"], 50000)
            self.assertEqual(updated["persona"]["location"], "Bandung")
            self.assertEqual(updated["persona"]["bio"], "Web3 Shariah Builder")


if __name__ == "__main__":
    unittest.main()
