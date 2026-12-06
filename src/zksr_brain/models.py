"""Typed data models and config loaders for zksr-web3-shariah-brain."""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Optional


def ensure_finite(value: float, name: str = "score") -> float:
    """Validate that a numeric score is finite and not NaN or Inf."""
    num = float(value)
    if not math.isfinite(num):
        raise ValueError(f"{name} must be finite, got {value!r}")
    return num


def load_persona_config(config_path: Optional[Path] = None) -> dict[str, Any]:
    """Load persona taxonomy, noise filters, and collection defaults from JSON."""
    if config_path is None:
        default_path = Path(__file__).resolve().parents[2] / "config" / "persona.json"
        config_path = default_path
    with Path(config_path).open("r", encoding="utf-8") as fh:
        return json.load(fh)


@dataclass
class TweetRecord:
    """Normalized X post or reply record parsed from any supported source."""

    tweet_id: str
    url: str
    author_handle: str
    published_at: str
    text: str
    conversation_id: str = ""
    in_reply_to_id: Optional[str] = None
    in_reply_to_user: Optional[str] = None
    is_core_author: bool = False
    is_retweet: bool = False
    has_article: bool = False
    likes: int = 0
    retweets: int = 0
    replies: int = 0
    views: int = 0
    source_backend: str = "unknown"
    quoted_text: str = ""
    quoted_url: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        """Serialize record to a plain JSON-compatible dictionary."""
        return asdict(self)


@dataclass
class ThreadBundle:
    """Reconstructed X conversation separating core author tweets from external replies."""

    conversation_id: str
    root_tweet_id: str
    root_url: str
    published_at: str
    author_tweets: list[TweetRecord] = field(default_factory=list)
    external_replies: list[TweetRecord] = field(default_factory=list)
    domains: list[str] = field(default_factory=list)
    shariah_flags: list[str] = field(default_factory=list)
    noise_flags: list[str] = field(default_factory=list)
    signal_score: float = 0.0
    is_signal: bool = False

    def __post_init__(self) -> None:
        self.signal_score = ensure_finite(self.signal_score, "signal_score")

    def to_dict(self) -> dict[str, Any]:
        """Serialize thread bundle to a plain JSON-compatible dictionary."""
        return {
            "conversation_id": self.conversation_id,
            "root_tweet_id": self.root_tweet_id,
            "root_url": self.root_url,
            "published_at": self.published_at,
            "author_tweets": [t.to_dict() for t in self.author_tweets],
            "external_replies": [t.to_dict() for t in self.external_replies],
            "domains": list(self.domains),
            "shariah_flags": list(self.shariah_flags),
            "noise_flags": list(self.noise_flags),
            "signal_score": ensure_finite(self.signal_score, "signal_score"),
            "is_signal": bool(self.is_signal),
        }


@dataclass
class PlaybookCard:
    """Copyright-safe distilled knowledge card derived from one signal thread."""

    card_id: str
    title: str
    conversation_id: str
    published_at: str
    domains: list[str]
    summary: str
    key_takeaways: list[str]
    short_excerpt: str
    shariah_flags: list[str]
    shariah_guidance: str
    external_qa_prompts: list[str]
    source_urls: list[str]
    signal_score: float

    def __post_init__(self) -> None:
        self.signal_score = ensure_finite(self.signal_score, "signal_score")
        if len(self.short_excerpt) > 160:
            raise ValueError(
                f"short_excerpt exceeds 160-char copyright hygiene cap ({len(self.short_excerpt)})"
            )

    def to_dict(self) -> dict[str, Any]:
        """Serialize card to a plain JSON-compatible dictionary."""
        return asdict(self)


@dataclass
class AuditRuleResult:
    """Outcome of a single deterministic Web3 Shariah or risk guardrail check."""

    rule_id: str
    category: str
    name: str
    status: str  # PASS | CAUTION | FAIL
    severity: str  # SHARIAH | RISK | EVIDENCE
    reason: str
    matched_terms: list[str] = field(default_factory=list)
    reference: str = ""

    def to_dict(self) -> dict[str, Any]:
        """Serialize rule result to a plain dictionary."""
        return asdict(self)


@dataclass
class AuditReport:
    """Full deterministic 12-rule Web3 Shariah and risk pre-execution audit report."""

    proposal: str
    verdict: str  # FAIL_SHARIAH | FAIL_RISK | CAUTION | PASS_PRECHECK
    evidence_status: str
    rules: list[AuditRuleResult] = field(default_factory=list)
    matched_cards: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """Serialize audit report to a plain JSON-compatible dictionary."""
        return {
            "proposal": self.proposal,
            "verdict": self.verdict,
            "evidence_status": self.evidence_status,
            "rules": [r.to_dict() for r in self.rules],
            "matched_cards": list(self.matched_cards),
        }


@dataclass
class HygieneFinding:
    """Public repository hygiene violation found in tracked or repository files."""

    rule: str
    path: str
    detail: str

    def to_dict(self) -> dict[str, Any]:
        """Serialize hygiene finding to a plain dictionary."""
        return asdict(self)
