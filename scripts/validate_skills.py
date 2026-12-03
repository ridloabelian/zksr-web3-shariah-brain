#!/usr/bin/env python3
"""Validate Agent Skills YAML frontmatter and verify cited CLI subcommands exist."""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from zksr_brain.cli import SUBCOMMANDS  # noqa: E402

_FRONTMATTER_RE = re.compile(r"\A---\s*\n(.*?)\n---\s*\n", re.DOTALL)
_CMD_REF_RE = re.compile(r"\bzksr-brain\s+([a-z0-9-]+)\b")


def _parse_frontmatter(raw: str) -> dict[str, str]:
    fields: dict[str, str] = {}
    current_key = ""
    for line in raw.splitlines():
        if not line.strip() or line.strip().startswith("#"):
            continue
        if ":" in line and not line.startswith(" "):
            key, val = line.split(":", 1)
            current_key = key.strip()
            fields[current_key] = val.strip()
        elif current_key:
            fields[current_key] = f"{fields[current_key]} {line.strip()}".strip()
    return fields


def validate() -> int:
    skills_dir = ROOT / "skills"
    skill_files = sorted(skills_dir.glob("*/SKILL.md"))
    if not skill_files:
        print("FAIL: no skills/*/SKILL.md found")
        return 1

    errors: list[str] = []
    for skill_file in skill_files:
        text = skill_file.read_text(encoding="utf-8")
        match = _FRONTMATTER_RE.match(text)
        if not match:
            errors.append(f"{skill_file}: missing YAML frontmatter")
            continue
        meta = _parse_frontmatter(match.group(1))
        for required_key in ("name", "description"):
            val = meta.get(required_key, "").strip(" >-\"'")
            if not val:
                errors.append(f"{skill_file}: empty frontmatter key `{required_key}`")

        for subcmd in sorted(set(_CMD_REF_RE.findall(text))):
            if subcmd not in SUBCOMMANDS:
                errors.append(f"{skill_file}: references unknown subcommand `zksr-brain {subcmd}`")

    if errors:
        for err in errors:
            print(f"FAIL: {err}")
        return 1

    print(f"OK: validated {len(skill_files)} skill(s) against SUBCOMMANDS={SUBCOMMANDS}")
    return 0


if __name__ == "__main__":
    sys.exit(validate())
