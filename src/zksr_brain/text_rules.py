"""Shared boundary-aware keyword matching and clause-aware negation helpers."""

from __future__ import annotations

import re

_NEG_TRIGGER_WORDS = (
    "tanpa",
    "no",
    "zero",
    "non",
    "bukan",
    "bebas",
    "anti",
    "hindari",
    "menghindari",
    "avoid",
    "avoiding",
    "exclude",
    "excluding",
    "jangan",
    "tidak",
    "tak",
    "dilarang",
    "forbid",
    "without",
)

_NEG_AUX_WORDS = (
    "ada",
    "adanya",
    "pakai",
    "memakai",
    "gunakan",
    "menggunakan",
    "unsur",
    "praktik",
    "sistem",
    "use",
    "using",
    "any",
)

_TRIGGER_ALT = "|".join(_NEG_TRIGGER_WORDS)
_AUX_ALT = "|".join(_NEG_AUX_WORDS)

_CLAUSE_BOUNDARY_RE = re.compile(
    r"(?:\.(?=\s|$)|[;!?\n]|\b(?:tapi|tetapi|namun|melainkan|kecuali|however|but|instead|except)\b)",
    re.IGNORECASE,
)

_DIRECT_NEG_RE = re.compile(
    rf"(?<![a-z0-9])(?:{_TRIGGER_ALT})(?:[-\s]+(?:{_AUX_ALT}))?[-\s]+$",
    re.IGNORECASE,
)

_NEG_TRIGGER_TOKEN_RE = re.compile(
    rf"(?<![a-z0-9])(?:{_TRIGGER_ALT})(?![a-z0-9])",
    re.IGNORECASE,
)

_LEADING_AUX_RE = re.compile(
    rf"^(?:{_AUX_ALT})(?:[-\s]+|$)",
    re.IGNORECASE,
)

_COMMA_POSITIVE_PIVOT_RE = re.compile(
    r"(?:,|;|\bdan\b|\batau\b|\band\b|\bor\b|\blalu\b|\bkemudian\b|\bplus\b|\bsambil\b)\s*"
    r"(?:pakai|memakai|gunakan|menggunakan|fokus|focus|lanjut|ambil|deposit|pinjam|buka|pasang|"
    r"masuk|beli|jual|taruh|stake|farm|use|open|borrow|enter|buy|take|deploy|with|dengan)\b",
    re.IGNORECASE,
)

_TAIL_POSITIVE_PIVOT_RE = re.compile(
    r"\b(?:deposit|buka|pasang|masuk|beli|jual|taruh|ambil|deploy|open|enter|buy|take|"
    r"lalu|kemudian|dengan|with|fokus|focus|pakai|memakai|gunakan|menggunakan|use|using)\b",
    re.IGNORECASE,
)

_EXAMPLE_MARKER_RE = re.compile(
    r"\b(?:seperti|such\s+as|misal(?:nya)?|contoh(?:nya)?|for\s+example|e\.g\.)\b",
    re.IGNORECASE,
)

_COMMA_BORROW_RE = re.compile(r",\s*(?:pinjam|borrow)\b", re.IGNORECASE)


def compile_keyword_pattern(keyword: str) -> re.Pattern[str]:
    """Compile a case-insensitive boundary-aware pattern for exact keyword matching."""
    escaped = re.escape(keyword.strip())
    return re.compile(rf"(?<![a-z0-9]){escaped}(?![a-z0-9])", re.IGNORECASE)


def _extract_current_clause(text: str, match_start: int, lookback: int = 120) -> str:
    """Return the active clause fragment immediately preceding `match_start`."""
    prefix = text[max(0, match_start - lookback) : match_start]
    last_end = 0
    for boundary in _CLAUSE_BOUNDARY_RE.finditer(prefix):
        last_end = boundary.end()
    return prefix[last_end:]


def is_match_negated(
    text: str,
    match_start: int,
    *,
    allow_example_clause: bool = False,
) -> bool:
    """Determine whether a keyword occurrence at `match_start` is governed by a negation trigger."""
    clause = _extract_current_clause(text, match_start)
    if not clause:
        return False

    if _DIRECT_NEG_RE.search(clause):
        return True

    triggers = list(_NEG_TRIGGER_TOKEN_RE.finditer(clause))
    if not triggers:
        return False

    last_trigger = triggers[-1]
    between = clause[last_trigger.end() :]
    if not between or not re.match(r"^[-\s]", between):
        return False

    between_clean = between.lstrip("- \t")
    if len(between_clean) > 80:
        return False

    if _COMMA_POSITIVE_PIVOT_RE.search(between_clean):
        return False

    tail = _LEADING_AUX_RE.sub("", between_clean, count=1).strip()
    if _TAIL_POSITIVE_PIVOT_RE.search(tail):
        return False

    if not allow_example_clause:
        if _EXAMPLE_MARKER_RE.search(tail):
            return False
        if _COMMA_BORROW_RE.search(tail):
            return False
        if tail.endswith(",") and re.match(r"^(?:pinjam|borrow)\b", text[match_start:], re.IGNORECASE):
            return False

    return True


def find_unnegated_matches(
    text: str,
    patterns: list[str],
    *,
    allow_example_clause: bool = False,
) -> list[str]:
    """Return deduplicated regex matches that are NOT negated in their local clause."""
    hits: list[str] = []
    seen_lower: set[str] = set()
    for pat in patterns:
        for match in re.finditer(pat, text, flags=re.IGNORECASE):
            if is_match_negated(text, match.start(), allow_example_clause=allow_example_clause):
                continue
            token = match.group(0).strip()
            low = token.lower()
            if low not in seen_lower:
                seen_lower.add(low)
                hits.append(token)
    return hits
