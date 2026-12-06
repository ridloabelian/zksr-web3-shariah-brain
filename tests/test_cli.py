"""CLI tests for status, sync-profile, and audit-opportunity flags."""

from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from zksr_brain.cli import main

REPO_ROOT = Path(__file__).resolve().parents[1]


class TestCLI(unittest.TestCase):
    def test_status_json_and_sync_profile_dry_run(self) -> None:
        buf_status = io.StringIO()
        with contextlib.redirect_stdout(buf_status):
            rc = main(
                [
                    "status",
                    "--config",
                    str(REPO_ROOT / "config" / "persona.json"),
                    "--cards-json",
                    str(REPO_ROOT / "playbook" / "cards.json"),
                    "--repo",
                    str(REPO_ROOT),
                    "--json",
                ]
            )
        self.assertEqual(rc, 0)
        payload = json.loads(buf_status.getvalue())
        self.assertEqual(payload["version"], "0.2.0")
        self.assertIn("persona", payload)
        self.assertTrue(payload["hygiene_ok"])

        buf_sync = io.StringIO()
        with contextlib.redirect_stdout(buf_sync):
            rc_sync = main(["sync-profile", "--handle", "zksrzkshmr", "--dry-run"])
        self.assertEqual(rc_sync, 0)
        sync_payload = json.loads(buf_sync.getvalue())
        self.assertTrue(sync_payload["ok"])
        self.assertTrue(sync_payload["dry_run"])
        self.assertEqual(sync_payload["api_url"], "https://api.fxtwitter.com/zksrzkshmr")

    def test_audit_opportunity_markdown_and_proposal_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            prop_path = Path(tmp) / "proposal.txt"
            prop_path.write_text(
                "Spot DEX LP fee ujrah 15% APR USDC/PAXG audited multisig, hitung gas & slippage, "
                "wallet terpisah, alokasi 5% modal dingin",
                encoding="utf-8",
            )
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = main(
                    [
                        "audit-opportunity",
                        "--proposal-file",
                        str(prop_path),
                        "--cards-json",
                        str(REPO_ROOT / "playbook" / "cards.json"),
                        "--db",
                        str(Path(tmp) / "missing.sqlite"),
                        "--format",
                        "markdown",
                    ]
                )
            self.assertEqual(rc, 0)
            out = buf.getvalue()
            self.assertIn("# 12-Rule Web3 Shariah & Risk Audit Report", out)
            self.assertIn("| `SH-01` |", out)
            self.assertIn("- **Verdict:** `CAUTION`", out)


if __name__ == "__main__":
    unittest.main()
