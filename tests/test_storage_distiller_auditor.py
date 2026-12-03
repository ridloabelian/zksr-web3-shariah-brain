"""Tests for distiller, SQLite FTS5 indexing, Okapi BM25 fallback, HTML portal, and 12-rule auditor."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from zksr_brain.auditor import audit_opportunity
from zksr_brain.classifier import classify_all_threads, reconstruct_threads
from zksr_brain.distiller import distill_bundles, write_playbook_artifacts
from zksr_brain.models import PlaybookCard, load_persona_config
from zksr_brain.parsers import load_raw_directory
from zksr_brain.storage import build_sqlite_index, sanitize_fts5_query, search_brain

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"


class TestStorageDistillerAuditor(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = load_persona_config()
        self.core_handle = "sample_web3_builder"

    def test_sanitize_fts5_query_handles_punctuation(self) -> None:
        q = sanitize_fts5_query("zero-riba / AAOIFI-57: 'ujrah' (*)")
        self.assertEqual(q, '"zero" AND "riba" AND "aaoifi" AND "57" AND "ujrah"')
        self.assertEqual(sanitize_fts5_query("!!! ???"), "")

    def test_distiller_excerpt_cap_and_html_script_escaping(self) -> None:
        with self.assertRaises(ValueError):
            PlaybookCard(
                card_id="PLAY-999",
                title="Too long",
                conversation_id="1",
                published_at="2026-11-01",
                domains=["shariah-screening"],
                summary="Summary",
                key_takeaways=["Takeaway"],
                short_excerpt="x" * 161,
                shariah_flags=[],
                shariah_guidance="OK",
                external_qa_prompts=[],
                source_urls=["https://x.com/sample_web3_builder/status/1"],
                signal_score=50.0,
            )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            card = PlaybookCard(
                card_id="PLAY-001",
                title="Test </script><script>alert(1)</script>",
                conversation_id="1",
                published_at="2026-11-01",
                domains=["defi-halal-yield"],
                summary="Summary",
                key_takeaways=["Takeaway"],
                short_excerpt="Spot DEX LP fee ujrah USDC/PAXG",
                shariah_flags=[],
                shariah_guidance="OK",
                external_qa_prompts=[],
                source_urls=["https://x.com/sample_web3_builder/status/1"],
                signal_score=80.0,
            )
            portal = root / "docs" / "index.html"
            write_playbook_artifacts(
                cards=[card],
                bundles=[],
                persona_cfg=self.cfg,
                total_raw_tweets=1,
                out_dir=root / "playbook",
                portal_path=portal,
            )
            html_txt = portal.read_text(encoding="utf-8")
            self.assertNotIn("<script>alert(1)</script>", html_txt)
            self.assertIn("<\\/script>", html_txt)

    def test_end_to_end_pipeline_fts5_bm25_and_auditor(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw_dir = root / "raw"
            raw_dir.mkdir(parents=True)
            for fname in ("agent_reach_tweets.json", "agent_reach_thread.json", "fxtwitter_article.json"):
                (raw_dir / fname).write_text((FIXTURES_DIR / fname).read_text(encoding="utf-8"), encoding="utf-8")

            records = load_raw_directory(raw_dir, self.core_handle)
            bundles = classify_all_threads(reconstruct_threads(records, self.core_handle), self.cfg)
            cards = distill_bundles(bundles, self.core_handle, self.cfg)
            for c in cards:
                self.assertLessEqual(len(c.short_excerpt), 160)

            out_dir = root / "playbook"
            portal = root / "docs" / "index.html"
            db_path = root / "index" / "brain.sqlite"
            write_playbook_artifacts(
                cards=cards,
                bundles=bundles,
                persona_cfg=self.cfg,
                total_raw_tweets=len(records),
                out_dir=out_dir,
                portal_path=portal,
            )
            build_sqlite_index(db_path, bundles, cards)

            # 1. FTS5 search with punctuation
            hits_fts = search_brain(
                "spot arbitrage: gas & slippage!",
                db_path=db_path,
                cards_json=out_dir / "cards.json",
                exclude_shariah_flags=True,
                limit=5,
            )
            self.assertGreaterEqual(len(hits_fts), 1)
            self.assertEqual(hits_fts[0]["backend"], "sqlite-fts5")

            # 2. Okapi BM25 fallback when SQLite DB is absent
            hits_bm25 = search_brain(
                "spot arbitrage gas slippage",
                db_path=root / "missing.sqlite",
                cards_json=out_dir / "cards.json",
                exclude_shariah_flags=True,
                limit=5,
            )
            self.assertGreaterEqual(len(hits_bm25), 1)
            self.assertEqual(hits_bm25[0]["backend"], "okapi-bm25-fallback")

            # 3. Audit tests across all 12 rules
            rep_riba = audit_opportunity(
                "Deposit USDC ke pool lending Aave lalu pinjam ETH dengan leverage 5x",
                db_path=db_path,
                cards_json=out_dir / "cards.json",
            )
            self.assertEqual(rep_riba.verdict, "FAIL_SHARIAH")
            by_id = {r.rule_id: r for r in rep_riba.rules}
            self.assertEqual(by_id["SH-01"].status, "FAIL")
            self.assertEqual(by_id["SH-02"].status, "FAIL")
            self.assertEqual(len(rep_riba.rules), 12)

            rep_bet = audit_opportunity(
                "Pasang bet di Polymarket election prediction market",
                db_path=db_path,
                cards_json=out_dir / "cards.json",
            )
            self.assertEqual(rep_bet.verdict, "FAIL_SHARIAH")
            self.assertEqual({r.rule_id: r for r in rep_bet.rules}["SH-03"].status, "FAIL")

            rep_meme = audit_opportunity(
                "Snipe memecoin baru di pump.fun 1000x gem",
                db_path=db_path,
                cards_json=out_dir / "cards.json",
            )
            self.assertEqual(rep_meme.verdict, "FAIL_SHARIAH")
            self.assertEqual({r.rule_id: r for r in rep_meme.rules}["SH-05"].status, "FAIL")

            rep_risk = audit_opportunity(
                "Spot swap USDC di unaudited contract dengan blind sign pakai 50% uang panas tanpa hitung gas",
                db_path=db_path,
                cards_json=out_dir / "cards.json",
            )
            self.assertEqual(rep_risk.verdict, "FAIL_RISK")
            r_map = {r.rule_id: r for r in rep_risk.rules}
            self.assertEqual(r_map["RK-01"].status, "FAIL")
            self.assertEqual(r_map["RK-02"].status, "FAIL")
            self.assertEqual(r_map["RK-03"].status, "FAIL")
            self.assertEqual(r_map["RK-06"].status, "FAIL")

            rep_pass = audit_opportunity(
                "Spot DEX LP fee ujrah pada pasangan USDC/PAXG di pool audited dengan multisig, setelah hitung gas dan slippage dengan wallet terpisah, alokasi 5% modal dingin",
                db_path=db_path,
                cards_json=out_dir / "cards.json",
            )
            self.assertEqual(rep_pass.verdict, "PASS_PRECHECK")
            self.assertEqual(rep_pass.evidence_status, "grounded_in_playbook")

            # 4. Honest empty state audit
            empty_cards = root / "empty_cards.json"
            empty_cards.write_text(json.dumps({"cards": []}), encoding="utf-8")
            rep_empty = audit_opportunity(
                "Spot DEX LP fee ujrah pada pasangan USDC/PAXG setelah hitung gas dan slippage dengan wallet terpisah, alokasi 5% modal dingin",
                db_path=root / "nonexistent.sqlite",
                cards_json=empty_cards,
            )
            self.assertEqual(rep_empty.evidence_status, "no_ingested_cards_yet")
            self.assertNotEqual(rep_empty.verdict, "FAIL_SHARIAH")


if __name__ == "__main__":
    unittest.main()
