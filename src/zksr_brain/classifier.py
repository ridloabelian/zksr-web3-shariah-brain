"""Thread reconstruction, author/reply separation, noise filtering, and Shariah signal scoring."""

from __future__ import annotations

import math
import re
from collections import defaultdict
from typing import Any

from zksr_brain.models import ThreadBundle, TweetRecord, ensure_finite
from zksr_brain.parsers import canonicalize_x_url
from zksr_brain.text_rules import compile_keyword_pattern, is_match_negated

_URL_RE = re.compile(r"https?://\S+")
_MENTION_RE = re.compile(r"@[A-Za-z0-9_]+")
_ACTIONABLE_MARKER_RE = re.compile(
    r"(?:\b\d+(?:\.\d+)?%|\$\d+|\b0x[a-fA-F0-9]{4,}\b|\bgas\b|\bslippage\b|\bfee tier\b|\bspread\b|\bapr\b|\bapy\b|\bfd[v]?\b)",
    re.IGNORECASE,
)


def _strip_urls_and_mentions(text: str) -> str:
    """Remove URLs and @mentions to measure pure substantive text."""
    no_url = _URL_RE.sub(" ", text or "")
    no_mention = _MENTION_RE.sub(" ", no_url)
    return re.sub(r"\s+", " ", no_mention).strip()


def _resolve_conversation_id(
    record: TweetRecord,
    by_id: dict[str, TweetRecord],
) -> str:
    """Resolve effective conversation_id by following `in_reply_to_id` chains safely."""
    if record.conversation_id and record.conversation_id != record.tweet_id:
        return record.conversation_id

    visited = {record.tweet_id}
    curr = record
    while curr.in_reply_to_id and curr.in_reply_to_id in by_id:
        parent_id = curr.in_reply_to_id
        if parent_id in visited:
            break
        visited.add(parent_id)
        parent = by_id[parent_id]
        if parent.conversation_id and parent.conversation_id != parent.tweet_id:
            return parent.conversation_id
        curr = parent
    return curr.conversation_id or curr.tweet_id


def reconstruct_threads(
    records: list[TweetRecord],
    core_handle: str,
) -> list[ThreadBundle]:
    """Group records into conversations and strictly separate core author tweets from external replies."""
    core_lower = core_handle.strip().lstrip("@").lower()
    by_id = {r.tweet_id: r for r in records}
    grouped: dict[str, list[TweetRecord]] = defaultdict(list)

    for rec in records:
        conv_id = _resolve_conversation_id(rec, by_id)
        grouped[conv_id].append(rec)

    bundles: list[ThreadBundle] = []
    for conv_id, members in grouped.items():
        sorted_members = sorted(members, key=lambda r: (r.published_at, int(r.tweet_id)))
        author_tweets = [
            m for m in sorted_members if m.author_handle.strip().lstrip("@").lower() == core_lower
        ]
        if not author_tweets:
            continue
        external_replies = [
            m for m in sorted_members if m.author_handle.strip().lstrip("@").lower() != core_lower
        ]

        root_tweet = next(
            (m for m in sorted_members if m.tweet_id == conv_id),
            author_tweets[0],
        )
        root_handle = root_tweet.author_handle or core_handle
        root_url = canonicalize_x_url(root_tweet.url, handle=root_handle, tweet_id=root_tweet.tweet_id)
        published = root_tweet.published_at or author_tweets[0].published_at

        bundles.append(
            ThreadBundle(
                conversation_id=conv_id,
                root_tweet_id=root_tweet.tweet_id,
                root_url=root_url,
                published_at=published,
                author_tweets=author_tweets,
                external_replies=external_replies,
            )
        )

    return sorted(bundles, key=lambda b: (b.published_at, int(b.root_tweet_id)))


def _match_domains(text: str, domains_cfg: dict[str, Any]) -> list[str]:
    """Return sorted domain slugs whose keywords match `text`."""
    matched: list[str] = []
    for slug, spec in domains_cfg.items():
        keywords = spec.get("keywords") or []
        if any(compile_keyword_pattern(kw).search(text) for kw in keywords if kw):
            matched.append(slug)
    return sorted(matched)


def _match_shariah_flags(text: str, triggers_cfg: dict[str, list[str]]) -> list[str]:
    """Return sorted deterministic Shariah review flag codes triggered by unnegated terms in `text`."""
    flags: list[str] = []
    for flag_code, keywords in triggers_cfg.items():
        triggered = False
        for kw in keywords:
            if not kw:
                continue
            pat = compile_keyword_pattern(kw)
            for match in pat.finditer(text):
                if not is_match_negated(text, match.start(), allow_example_clause=True):
                    triggered = True
                    break
            if triggered:
                break
        if triggered:
            flags.append(flag_code)
    return sorted(flags)


def classify_thread(bundle: ThreadBundle, persona_cfg: dict[str, Any]) -> ThreadBundle:
    """Classify a ThreadBundle across Web3 Shariah domains, noise filters, and Shariah flags."""
    domains_cfg = persona_cfg.get("domains") or {}
    noise_cfg = persona_cfg.get("noise_rules") or {}
    triggers_cfg = persona_cfg.get("shariah_review_triggers") or {}

    non_rt_author = [t for t in bundle.author_tweets if not t.is_retweet]
    author_source_tweets = non_rt_author if non_rt_author else bundle.author_tweets
    author_raw_text = "\n".join(t.text for t in author_source_tweets if t.text)
    author_clean_text = _strip_urls_and_mentions(author_raw_text)

    # Strictly attribute domains from core author tweets only (never attribute external reply chatter)
    domains = _match_domains(author_raw_text, domains_cfg)
    has_article = any(t.has_article for t in bundle.author_tweets)
    min_chars = int(noise_cfg.get("min_substantive_chars", 40))

    noise_flags: list[str] = []
    if bundle.author_tweets and not non_rt_author:
        noise_flags.append("RT_WITHOUT_COMMENTARY")

    sports_kws = noise_cfg.get("sports_and_offtopic_keywords") or []
    if not domains and any(compile_keyword_pattern(kw).search(author_raw_text) for kw in sports_kws if kw):
        noise_flags.append("SPORTS_OR_OFFTOPIC_NOISE")

    bare_greetings = {str(g).strip().lower() for g in (noise_cfg.get("bare_greetings") or [])}
    normalized_clean = re.sub(r"[^a-z0-9\s]", "", author_clean_text.lower()).strip()
    if not has_article:
        if not author_clean_text:
            noise_flags.append("LINK_ONLY_POST")
        elif normalized_clean in bare_greetings:
            noise_flags.append("BARE_GREETING_OR_REACTION")
        elif len(author_clean_text) < 15:
            noise_flags.append("LINK_ONLY_POST")
        elif len(author_clean_text) < min_chars and not domains:
            noise_flags.append("SHORT_NON_SUBSTANTIVE")

    shariah_flags = _match_shariah_flags(author_raw_text, triggers_cfg)

    # Compute deterministic finite signal score [0.0, 100.0]
    length_pts = min(30.0, len(author_clean_text) / 25.0)
    depth_pts = min(20.0, max(0, len(non_rt_author) - 1) * 7.0) + (15.0 if has_article else 0.0)
    domain_pts = min(25.0, len(domains) * 10.0)
    total_likes = sum(t.likes for t in author_source_tweets)
    total_replies = sum(t.replies for t in author_source_tweets)
    engagement_pts = min(15.0, math.log1p(max(0, total_likes + 2 * total_replies)) * 2.5)
    marker_pts = 10.0 if _ACTIONABLE_MARKER_RE.search(author_raw_text) else 0.0
    penalty = 60.0 if noise_flags else 0.0

    raw_score = length_pts + depth_pts + domain_pts + engagement_pts + marker_pts - penalty
    clamped_score = round(max(0.0, min(100.0, ensure_finite(raw_score, "signal_score"))), 2)

    is_signal = (not noise_flags) and (len(domains) > 0 or clamped_score >= 35.0) and clamped_score >= 25.0

    bundle.domains = domains
    bundle.shariah_flags = shariah_flags
    bundle.noise_flags = sorted(set(noise_flags))
    bundle.signal_score = clamped_score
    bundle.is_signal = is_signal
    return bundle


def classify_all_threads(
    bundles: list[ThreadBundle],
    persona_cfg: dict[str, Any],
) -> list[ThreadBundle]:
    """Classify all reconstructed threads against persona taxonomy and filters."""
    return [classify_thread(bundle, persona_cfg) for bundle in bundles]
