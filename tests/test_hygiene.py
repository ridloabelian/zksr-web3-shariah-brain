"""Tests for public repository copyright and secret hygiene checker."""

from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from zksr_brain.hygiene import run_hygiene_check

REPO_ROOT = Path(__file__).resolve().parents[1]


class TestHygiene(unittest.TestCase):
    def test_current_repo_passes_hygiene(self) -> None:
        findings = run_hygiene_check(REPO_ROOT)
        self.assertEqual(findings, [], msg=f"Unexpected hygiene findings: {findings}")

    def test_detects_forbidden_files_secrets_and_oversized_excerpts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)

            # Without .gitignore, raw jsonl & sqlite must be caught
            (root / "data" / "raw").mkdir(parents=True)
            (root / "data" / "raw" / "tweets.jsonl").write_text("{}\n", encoding="utf-8")
            (root / "brain.sqlite").write_text("", encoding="utf-8")

            # Construct synthetic secret pattern dynamically so this test file stays clean
            fake_token = "ghp_" + ("A" * 24)
            (root / "README.md").write_text(f"token={fake_token}\n", encoding="utf-8")

            (root / "playbook").mkdir(parents=True)
            (root / "playbook" / "cards.json").write_text(
                json.dumps(
                    {
                        "cards": [
                            {
                                "card_id": "PLAY-001",
                                "short_excerpt": "a" * 165,
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )

            findings = run_hygiene_check(root)
            rules = {f.rule for f in findings}
            self.assertIn("FORBIDDEN_PATH", rules)
            self.assertIn("SECRET_LEAK", rules)
            self.assertIn("EXCERPT_CAP_EXCEEDED", rules)


if __name__ == "__main__":
    unittest.main()
