"""Tests for multi-source X parsers, thread reconstruction, noise filtering, and Shariah signal scoring."""

from __future__ import annotations

import json
import math
import tempfile
import unittest
from pathlib import Path

from zksr_brain.classifier import classify_all_threads, classify_thread, reconstruct_threads
from zksr_brain.models import ThreadBundle, TweetRecord, load_persona_config
from zksr_brain.parsers import (
    canonicalize_x_url,
    deduplicate_records,
    load_raw_directory,
    parse_agent_reach_envelope,
    parse_fxtwitter_payload,
    parse_generic_records,
)

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"


class TestParsersAndClassifier(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = load_persona_config()
        self.core_handle = "sample_web3_builder"

    def test_canonicalize_url_strips_query_and_normalizes_twitter(self) -> None:
        self.assertEqual(
            canonicalize_x_url("https://twitter.com/sample_web3_builder/status/12345?s=46&t=xyz"),
            "https://x.com/sample_web3_builder/status/12345",
        )
        self.assertEqual(
            canonicalize_x_url("https://x.com/i/status/99999999?s=20", handle="zksrzkshmr"),
            "https://x.com/zksrzkshmr/status/99999999",
        )

    def test_parse_agent_reach_and_fxtwitter_article(self) -> None:
        tweets_doc = json.loads((FIXTURES_DIR / "agent_reach_tweets.json").read_text(encoding="utf-8"))
        thread_doc = json.loads((FIXTURES_DIR / "agent_reach_thread.json").read_text(encoding="utf-8"))
        fx_doc = json.loads((FIXTURES_DIR / "fxtwitter_article.json").read_text(encoding="utf-8"))

        recs_a = parse_agent_reach_envelope(tweets_doc, self.core_handle)
        recs_b = parse_agent_reach_envelope(thread_doc, self.core_handle)
        rec_fx = parse_fxtwitter_payload(fx_doc, self.core_handle)

        self.assertEqual(len(recs_a), 4)
        self.assertEqual(len(recs_b), 3)
        self.assertIsNotNone(rec_fx)
        assert rec_fx is not None
        self.assertTrue(rec_fx.has_article)
        self.assertIn("Playbook Testnet & Airdrop Halal", rec_fx.text)
        self.assertIn("Wallet Compartmentalization", rec_fx.text)

    def test_parse_x_api_v2_and_apify_and_deduplication(self) -> None:
        x_api_v2 = {
            "data": [
                {
                    "id": "555555555555",
                    "conversation_id": "555555555555",
                    "author_id": "u1",
                    "created_at": "2026-11-12T00:00:00Z",
                    "text": "Short preview",
                    "public_metrics": {"like_count": 2, "retweet_count": 0, "reply_count": 0, "impression_count": 50},
                }
            ],
            "includes": {"users": [{"id": "u1", "username": "sample_web3_builder"}]},
        }
        apify_export = [
            {
                "id": "555555555555",
                "conversationId": "555555555555",
                "url": "https://x.com/sample_web3_builder/status/555555555555",
                "author": {"userName": "sample_web3_builder"},
                "createdAt": "2026-11-12T00:00:00Z",
                "fullText": "Full rich spot arbitrage explanation with gas and slippage math",
                "likeCount": 42,
                "retweetCount": 5,
                "replyCount": 2,
                "viewCount": 1200,
            }
        ]
        recs = parse_generic_records(x_api_v2, self.core_handle) + parse_generic_records(
            apify_export, self.core_handle
        )
        deduped = deduplicate_records(recs)
        self.assertEqual(len(deduped), 1)
        self.assertEqual(deduped[0].likes, 42)
        self.assertIn("spot arbitrage", deduped[0].text)

    def test_non_finite_and_overflow_metrics_safe(self) -> None:
        records = parse_generic_records(
            [
                {
                    "id": "777777777777",
                    "url": "https://x.com/sample_web3_builder/status/777777777777",
                    "author": "sample_web3_builder",
                    "text": "Spot DEX ujrah guide",
                    "likes": "inf",
                    "retweets": "-inf",
                    "replies": "nan",
                    "views": "9" * 400,
                }
            ],
            self.core_handle,
        )
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0].likes, 0)
        self.assertEqual(records[0].retweets, 0)
        self.assertEqual(records[0].replies, 0)
        self.assertEqual(records[0].views, 0)

    def test_load_raw_directory_reconstruct_and_classify_threads(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            raw_dir = Path(tmp) / "raw"
            raw_dir.mkdir(parents=True)
            for fname in ("agent_reach_tweets.json", "agent_reach_thread.json", "fxtwitter_article.json"):
                (raw_dir / fname).write_text((FIXTURES_DIR / fname).read_text(encoding="utf-8"), encoding="utf-8")

            records = load_raw_directory(raw_dir, self.core_handle)
            self.assertEqual(len(records), 8)

            bundles = classify_all_threads(reconstruct_threads(records, self.core_handle), self.cfg)
            by_conv = {b.conversation_id: b for b in bundles}
            self.assertEqual(len(by_conv), 5)

            # Conv ...001 must reconstruct 3 author tweets + 1 isolated external community reply
            thread_001 = by_conv["1000000000000000001"]
            self.assertEqual(len(thread_001.author_tweets), 3)
            self.assertEqual(len(thread_001.external_replies), 1)
            self.assertEqual(thread_001.external_replies[0].author_handle, "random_community_user")
            self.assertTrue(thread_001.is_signal)
            self.assertIn("defi-halal-yield", thread_001.domains)
            self.assertIn("shariah-screening", thread_001.domains)

            # Conv ...020 is football noise -> filtered
            noise_020 = by_conv["1000000000000000020"]
            self.assertFalse(noise_020.is_signal)
            self.assertIn("SPORTS_OR_OFFTOPIC_NOISE", noise_020.noise_flags)

            # Conv ...030 triggers Shariah review flags
            flagged_030 = by_conv["1000000000000000030"]
            self.assertIn("REVIEW_SHARIAH_LEVERAGE_DERIVATIVES", flagged_030.shariah_flags)
            self.assertIn("REVIEW_SHARIAH_RIBA_LENDING", flagged_030.shariah_flags)

            # Conv ...001 is educational anti-riba -> negation-aware classifier must not false-flag it
            self.assertEqual(thread_001.shariah_flags, [])

            for bundle in bundles:
                self.assertTrue(math.isfinite(bundle.signal_score))
                self.assertGreaterEqual(bundle.signal_score, 0.0)
                self.assertLessEqual(bundle.signal_score, 100.0)

    def test_quote_tweet_parsing_x_archive_and_negation_aware_shariah_flags(self) -> None:
        fx_with_quote = {
            "code": 200,
            "message": "OK",
            "tweet": {
                "id": "888888888888",
                "url": "https://x.com/sample_web3_builder/status/888888888888",
                "text": "Spot DEX ujrah tanpa riba dan bebas leverage, fokus modal dingin.",
                "created_at": "Wed Nov 11 10:00:00 +0000 2026",
                "author": {"screen_name": "sample_web3_builder"},
                "quote": {
                    "id": "888888888800",
                    "url": "https://x.com/other_user/status/888888888800?s=20",
                    "text": "Spot fee vs lending yield breakdown",
                    "author": {"screen_name": "other_user"},
                },
            },
        }
        fx_rec = parse_fxtwitter_payload(fx_with_quote, self.core_handle)
        self.assertIsNotNone(fx_rec)
        assert fx_rec is not None
        self.assertEqual(fx_rec.quoted_text, "Spot fee vs lending yield breakdown")
        self.assertEqual(fx_rec.quoted_url, "https://x.com/other_user/status/888888888800")

        generic_with_quote = parse_generic_records(
            {
                "id": "888888888889",
                "url": "https://x.com/sample_web3_builder/status/888888888889",
                "author": "sample_web3_builder",
                "text": "Hindari riba lending seperti borrow bunga tetap di Aave/Compound; fokus ke zero-riba, bebas leverage.",
                "quoted_status": {
                    "id_str": "888888888801",
                    "screen_name": "someone",
                    "full_text": "Quoted context here",
                },
            },
            self.core_handle,
        )
        self.assertEqual(len(generic_with_quote), 1)
        self.assertEqual(generic_with_quote[0].quoted_text, "Quoted context here")
        self.assertEqual(generic_with_quote[0].quoted_url, "https://x.com/someone/status/888888888801")

        # X Archive style payload ({"tweet": {...}} without author key)
        archive_recs = parse_generic_records(
            [
                {
                    "tweet": {
                        "id_str": "888888888890",
                        "full_text": "Spot arbitrage USDC dengan hitung gas dan slippage.",
                        "created_at": "Thu Nov 12 12:00:00 +0000 2026",
                        "favorite_count": "15",
                    }
                }
            ],
            self.core_handle,
        )
        self.assertEqual(len(archive_recs), 1)
        self.assertTrue(archive_recs[0].is_core_author)
        self.assertEqual(archive_recs[0].source_backend, "x-archive")
        self.assertEqual(archive_recs[0].likes, 15)

        bundle = classify_thread(
            ThreadBundle(
                conversation_id="888888888889",
                root_tweet_id="888888888889",
                root_url=generic_with_quote[0].url,
                published_at="",
                author_tweets=generic_with_quote,
            ),
            self.cfg,
        )
        self.assertEqual(bundle.shariah_flags, [])


if __name__ == "__main__":
    unittest.main()
