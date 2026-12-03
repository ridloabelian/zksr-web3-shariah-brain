"""Public repository hygiene verifier for copyright, raw data, and secret safety."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

from zksr_brain.models import HygieneFinding

_FORBIDDEN_PATH_RE = re.compile(
    r"(?:^|/)(?:data/raw|data/checkpoints|data/index)(?:/|$)|"
    r"\.(?:jsonl|sqlite|sqlite3|db)$|"
    r"(?:^|/)\.env(?:\..+)?$|"
    r"(?:^|/)[^/]*(?:cookie|session)[^/]*$",
    re.IGNORECASE,
)

_SECRET_PATTERNS = [
    ("BEARER_TOKEN", re.compile(r"Bearer\s+[A-Za-z0-9._\-]{20,}")),
    ("X_AUTH_TOKEN", re.compile(r"(?:auth_token|ct0)\s*[=:]\s*['\"]?[A-Za-z0-9_\-]{12,}", re.IGNORECASE)),
    ("APIFY_TOKEN", re.compile(r"apify_api_[A-Za-z0-9]{16,}")),
    ("GITHUB_TOKEN", re.compile(r"(?:ghp|gho|ghu|ghs)_[A-Za-z0-9]{20,}")),
    ("GOOGLE_API_KEY", re.compile(r"AIza[0-9A-Za-z_\-]{20,}")),
    ("PRIVATE_KEY_PEM", re.compile(r"-----BEGIN\s+(?:[A-Z]+\s+)?PRIVATE KEY-----")),
]


def _list_candidate_files(repo_path: Path) -> list[Path]:
    """List all tracked and non-ignored untracked files under `repo_path`."""
    git_dir = repo_path / ".git"
    if git_dir.exists():
        proc = subprocess.run(
            ["git", "-C", str(repo_path), "ls-files", "--cached", "--others", "--exclude-standard"],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode == 0:
            files: list[Path] = []
            for line in proc.stdout.splitlines():
                rel = line.strip()
                if not rel:
                    continue
                candidate = repo_path / rel
                if candidate.is_file():
                    files.append(candidate)
            return sorted(files)

    fallback: list[Path] = []
    for p in repo_path.rglob("*"):
        if not p.is_file():
            continue
        parts = set(p.relative_to(repo_path).parts)
        if parts & {".git", "__pycache__", ".venv"}:
            continue
        fallback.append(p)
    return sorted(fallback)


def run_hygiene_check(repo_path: Path) -> list[HygieneFinding]:
    """Audit repository files for leaked raw archives, secrets, or oversized verbatim dumps."""
    root = repo_path.resolve()
    findings: list[HygieneFinding] = []
    files = _list_candidate_files(root)

    for file_path in files:
        rel = file_path.relative_to(root).as_posix()

        # 1. Forbidden file path / extension check
        if _FORBIDDEN_PATH_RE.search(rel):
            findings.append(
                HygieneFinding(
                    rule="FORBIDDEN_PATH",
                    path=rel,
                    detail="Raw dumps, SQLite/JSONL artifacts, cookies, sessions, or .env files must not be tracked/unignored.",
                )
            )
            continue

        # 2. Text scan for secrets and raw-dump structures
        try:
            content = file_path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue

        for rule_name, pattern in _SECRET_PATTERNS:
            if pattern.search(content):
                findings.append(
                    HygieneFinding(
                        rule="SECRET_LEAK",
                        path=rel,
                        detail=f"Matched secret pattern {rule_name}.",
                    )
                )

        if rel.startswith("playbook/") or rel.startswith("docs/"):
            if '"schema_version": 1' in content and '"items": [' in content and '"raw": {' in content:
                findings.append(
                    HygieneFinding(
                        rule="RAW_DUMP_IN_PUBLIC_DOCS",
                        path=rel,
                        detail="Public playbook/docs file appears to contain an Agent-Reach raw envelope.",
                    )
                )

    # 3. Validate copyright excerpt length cap inside playbook/cards.json
    cards_json = root / "playbook" / "cards.json"
    if cards_json.exists() and cards_json in files:
        try:
            doc = json.loads(cards_json.read_text(encoding="utf-8"))
            for card in doc.get("cards") or []:
                excerpt = str(card.get("short_excerpt") or "")
                if len(excerpt) > 160:
                    findings.append(
                        HygieneFinding(
                            rule="EXCERPT_CAP_EXCEEDED",
                            path="playbook/cards.json",
                            detail=f"Card {card.get('card_id')} excerpt length {len(excerpt)} > 160 chars.",
                        )
                    )
        except (json.JSONDecodeError, OSError, AttributeError) as exc:
            findings.append(
                HygieneFinding(
                    rule="INVALID_CARDS_JSON",
                    path="playbook/cards.json",
                    detail=f"Failed to parse cards.json: {exc}",
                )
            )

    return findings
