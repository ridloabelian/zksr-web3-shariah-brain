"""Tests for distiller, SQLite FTS5 indexing, Okapi BM25 fallback, HTML portal, and 12-rule auditor."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from zksr_brain.auditor import audit_opportunity, format_audit_markdown
from zksr_brain.classifier import classify_all_threads, reconstruct_threads
from zksr_brain.distiller import distill_bundles, write_playbook_artifacts
from zksr_brain.models import PlaybookCard, load_persona_config
from zksr_brain.parsers import load_raw_directory
from zksr_brain.storage import build_sqlite_index, safe_finite_float, sanitize_fts5_query, search_brain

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
            self.assertIn("audit-proposal", html_txt)
            self.assertIn("12-Rule", html_txt)
            self.assertNotIn("<script src=", html_txt.lower())
            self.assertNotIn('<link rel="stylesheet" href=', html_txt.lower())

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

    def test_hyphenated_negation_non_finite_and_post_filter_gt25_cards(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # 1. Hyphenated negation guard ("zero-riba", "tanpa leverage", "no-leverage")
            rep_neg = audit_opportunity(
                "Spot DEX LP fee ujrah zero-riba dan no-leverage pada pasangan USDC/PAXG audited multisig, hitung gas & slippage, wallet terpisah, 5% modal dingin",
                db_path=root / "missing.sqlite",
                cards_json=root / "missing.json",
            )
            neg_rules = {r.rule_id: r for r in rep_neg.rules}
            self.assertEqual(neg_rules["SH-01"].status, "PASS")
            self.assertEqual(neg_rules["SH-02"].status, "PASS")
            self.assertNotEqual(rep_neg.verdict, "FAIL_SHARIAH")

            # 2. RK-03 matched_terms reports actual oversized % and catches non-finite %
            rep_pct = audit_opportunity(
                "Spot DEX ujrah USDC/PAXG alokasi 25% modal dingin",
                db_path=root / "missing.sqlite",
                cards_json=root / "missing.json",
            )
            rk03_pct = {r.rule_id: r for r in rep_pct.rules}["RK-03"]
            self.assertEqual(rk03_pct.status, "FAIL")
            self.assertEqual(rk03_pct.matched_terms, ["25%"])

            rep_inf_pct = audit_opportunity(
                f"Spot DEX ujrah USDC/PAXG alokasi {'9' * 400}% modal dingin",
                db_path=root / "missing.sqlite",
                cards_json=root / "missing.json",
            )
            rk03_inf = {r.rule_id: r for r in rep_inf_pct.rules}["RK-03"]
            self.assertEqual(rk03_inf.status, "FAIL")
            self.assertIn("non-finite%", rk03_inf.matched_terms)

            # 3. safe_finite_float validates None vs explicit NaN/Inf
            self.assertEqual(safe_finite_float(None), 0.0)
            with self.assertRaises(ValueError):
                safe_finite_float("nan")
            with self.assertRaises(ValueError):
                safe_finite_float(float("inf"))

            # 4. >25-card FTS5 post-filtering + no silent fallback across active DB
            cards: list[PlaybookCard] = []
            for i in range(1, 31):
                is_clean_target = i >= 28
                cards.append(
                    PlaybookCard(
                        card_id=f"PLAY-{i:03d}",
                        title=f"Arbitrage liquidity routing note {i}",
                        conversation_id=str(i),
                        published_at="2026-11-15",
                        domains=["arbitrage-execution"] if is_clean_target else ["shariah-screening"],
                        summary="Spot arbitrage routing gas slippage ujrah",
                        key_takeaways=["Spot execution check"],
                        short_excerpt="Spot arbitrage routing gas slippage",
                        shariah_flags=[] if is_clean_target else ["REVIEW_SHARIAH_LEVERAGE_DERIVATIVES"],
                        shariah_guidance="OK" if is_clean_target else "Review",
                        external_qa_prompts=[],
                        source_urls=[f"https://x.com/sample_web3_builder/status/{i}"],
                        signal_score=90.0 - i,
                    )
                )
            db_path = root / "brain.sqlite"
            cards_json = root / "cards.json"
            cards_json.write_text(
                json.dumps(
                    {
                        "cards": [
                            {
                                **cards[-1].to_dict(),
                                "title": "ONLY_IN_JSON_SENTINEL",
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )
            build_sqlite_index(db_path, [], cards)

            # Must find cards 28..30 even though cards 1..27 rank ahead in raw FTS!
            filtered = search_brain(
                "arbitrage routing",
                db_path=db_path,
                cards_json=cards_json,
                domain="arbitrage-execution",
                exclude_shariah_flags=True,
                limit=5,
            )
            self.assertEqual([h["card_id"] for h in filtered], ["PLAY-028", "PLAY-029", "PLAY-030"])

            # When active FTS5 DB exists and returns 0 hits, must NOT fall back to stale cards.json
            no_silent_fb = search_brain(
                "ONLY_IN_JSON_SENTINEL",
                db_path=db_path,
                cards_json=cards_json,
                limit=5,
            )
            self.assertEqual(no_silent_fb, [])

    def test_v020_compound_negation_apr_vs_allocation_depeg_markdown_and_article_bullets(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            missing_db = root / "missing.sqlite"
            missing_json = root / "missing.json"

            # 1. Compound negation across lists + RK-02 negation + RK-03 APR vs allocation %
            rep_halal = audit_opportunity(
                "Spot DEX LP fee ujrah 15% APR pada pasangan USDC/PAXG, zero riba dan leverage, "
                "tanpa bunga, leverage, atau judi, jangan pakai leverage 5x, "
                "hindari blind sign dan unlimited approval, pakai wallet terpisah, "
                "audited multisig, hitung gas dan slippage, alokasi 5% modal dingin, bukan uang panas",
                db_path=missing_db,
                cards_json=missing_json,
            )
            r_halal = {r.rule_id: r for r in rep_halal.rules}
            self.assertEqual(r_halal["SH-01"].status, "PASS")
            self.assertEqual(r_halal["SH-02"].status, "PASS")
            self.assertEqual(r_halal["SH-03"].status, "PASS")
            self.assertEqual(r_halal["RK-02"].status, "PASS")
            self.assertEqual(r_halal["RK-03"].status, "PASS")
            self.assertNotIn("15%", r_halal["RK-03"].matched_terms)
            self.assertIn("5%", r_halal["RK-03"].matched_terms)

            # 2. Anti-over-negation: "Tanpa hitung gas, pakai leverage 5x" MUST FAIL RK-01 and SH-02
            rep_over = audit_opportunity(
                "Tanpa hitung gas, pakai leverage 5x pada USDC",
                db_path=missing_db,
                cards_json=missing_json,
            )
            r_over = {r.rule_id: r for r in rep_over.rules}
            self.assertEqual(r_over["SH-02"].status, "FAIL")
            self.assertEqual(r_over["RK-01"].status, "FAIL")
            self.assertEqual(rep_over.verdict, "FAIL_SHARIAH")

            # 3. Contrast conjunction ends prior negation
            rep_contrast = audit_opportunity(
                "Tanpa bunga, tapi pakai leverage 5x di spot",
                db_path=missing_db,
                cards_json=missing_json,
            )
            r_contrast = {r.rule_id: r for r in rep_contrast.rules}
            self.assertEqual(r_contrast["SH-01"].status, "PASS")
            self.assertEqual(r_contrast["SH-02"].status, "FAIL")

            # 4. Tokenomics unlock % vs allocation %
            rep_unlock = audit_opportunity(
                "Proyek audited dengan unlock 30% tiap kuartal, spot DEX ujrah ETH, hitung gas, wallet terpisah, alokasi 8% modal dingin",
                db_path=missing_db,
                cards_json=missing_json,
            )
            r_unlock = {r.rule_id: r for r in rep_unlock.rules}
            self.assertEqual(r_unlock["RK-03"].status, "PASS")

            # 5. RK-04 raw "risiko depeg" -> CAUTION vs "USDC dengan mitigasi depeg" -> PASS
            rep_depeg_warn = audit_opportunity(
                "Staking token dengan risiko depeg besar",
                db_path=missing_db,
                cards_json=missing_json,
            )
            self.assertEqual({r.rule_id: r for r in rep_depeg_warn.rules}["RK-04"].status, "CAUTION")

            rep_depeg_ok = audit_opportunity(
                "Spot DEX LP USDC dengan mitigasi depeg dan audited multisig",
                db_path=missing_db,
                cards_json=missing_json,
            )
            self.assertEqual({r.rule_id: r for r in rep_depeg_ok.rules}["RK-04"].status, "PASS")

            # 6. Markdown formatting includes verdict, table, and rule references
            md = format_audit_markdown(rep_halal)
            self.assertIn("- **Verdict:**", md)
            self.assertIn("| `SH-01` |", md)
            self.assertIn("AAOIFI SS No. 21", md)

            # 7. X Article multi-section takeaway extraction
            raw_dir = root / "raw"
            raw_dir.mkdir(parents=True)
            (raw_dir / "fxtwitter_article.json").write_text(
                (FIXTURES_DIR / "fxtwitter_article.json").read_text(encoding="utf-8"),
                encoding="utf-8",
            )
            recs = load_raw_directory(raw_dir, self.core_handle)
            bundles = classify_all_threads(reconstruct_threads(recs, self.core_handle), self.cfg)
            cards = distill_bundles(bundles, self.core_handle, self.cfg)
            self.assertEqual(len(cards), 1)
            self.assertLessEqual(len(cards[0].short_excerpt), 160)
            author_bullets = [b for b in cards[0].key_takeaways if b.startswith("Author thesis:")]
            self.assertGreaterEqual(len(author_bullets), 2)
            self.assertTrue(any("Wallet Compartmentalization" in b for b in author_bullets))
            self.assertTrue(any("revoke token approval" in b for b in author_bullets))


if __name__ == "__main__":
    unittest.main()
