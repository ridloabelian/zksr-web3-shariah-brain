"""SQLite FTS5 indexing and Okapi BM25 fallback search engine."""

from __future__ import annotations

import json
import math
import re
import sqlite3
from collections import Counter
from pathlib import Path
from typing import Any, Optional

from zksr_brain.models import PlaybookCard, ThreadBundle, ensure_finite

_TOKEN_RE = re.compile(r"[0-9A-Za-z_\u00C0-\u024F\u0600-\u06FF]+")


def safe_finite_float(val: Any, *, name: str = "score", default: float = 0.0) -> float:
    """Parse optional float and enforce finiteness, rejecting explicit NaN/Inf values."""
    if val is None or val == "":
        return ensure_finite(default, name)
    return ensure_finite(float(val), name)


def tokenize_text(text: str) -> list[str]:
    """Extract lowercase alphanumeric/unicode search tokens."""
    return [tok.lower() for tok in _TOKEN_RE.findall(text or "") if tok]


def sanitize_fts5_query(query: str, *, use_or: bool = False) -> str:
    """Escape punctuation safely into quoted FTS5 terms (`"tok1" AND "tok2"`)."""
    tokens: list[str] = []
    seen: set[str] = set()
    for tok in tokenize_text(query):
        if tok not in seen:
            seen.add(tok)
            tokens.append(f'"{tok}"')
    if not tokens:
        return ""
    joiner = " OR " if use_or else " AND "
    return joiner.join(tokens)


def build_sqlite_index(
    db_path: Path,
    bundles: list[ThreadBundle],
    cards: list[PlaybookCard],
) -> None:
    """Create or rebuild local SQLite FTS5 database over tweets, threads, and PlaybookCards."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if db_path.exists():
        db_path.unlink()

    con = sqlite3.connect(str(db_path))
    try:
        cur = con.cursor()
        cur.executescript(
            """
            PRAGMA journal_mode = WAL;
            CREATE TABLE tweets (
                tweet_id TEXT PRIMARY KEY,
                conversation_id TEXT NOT NULL,
                url TEXT NOT NULL,
                author_handle TEXT NOT NULL,
                published_at TEXT NOT NULL,
                text TEXT NOT NULL,
                in_reply_to_id TEXT,
                in_reply_to_user TEXT,
                is_core_author INTEGER NOT NULL,
                is_retweet INTEGER NOT NULL,
                has_article INTEGER NOT NULL,
                likes INTEGER NOT NULL,
                retweets INTEGER NOT NULL,
                replies INTEGER NOT NULL,
                views INTEGER NOT NULL,
                source_backend TEXT NOT NULL
            );

            CREATE TABLE threads (
                conversation_id TEXT PRIMARY KEY,
                root_tweet_id TEXT NOT NULL,
                root_url TEXT NOT NULL,
                published_at TEXT NOT NULL,
                domains_json TEXT NOT NULL,
                shariah_flags_json TEXT NOT NULL,
                noise_flags_json TEXT NOT NULL,
                signal_score REAL NOT NULL,
                is_signal INTEGER NOT NULL,
                author_tweet_count INTEGER NOT NULL,
                external_reply_count INTEGER NOT NULL
            );

            CREATE TABLE playbook_cards (
                card_id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                conversation_id TEXT NOT NULL,
                published_at TEXT NOT NULL,
                domains_json TEXT NOT NULL,
                summary TEXT NOT NULL,
                key_takeaways_json TEXT NOT NULL,
                short_excerpt TEXT NOT NULL,
                shariah_flags_json TEXT NOT NULL,
                shariah_guidance TEXT NOT NULL,
                external_qa_prompts_json TEXT NOT NULL,
                source_urls_json TEXT NOT NULL,
                signal_score REAL NOT NULL
            );

            CREATE VIRTUAL TABLE cards_fts USING fts5(
                card_id UNINDEXED,
                title,
                summary,
                takeaways,
                domains,
                shariah_flags,
                shariah_guidance,
                qa_prompts,
                tokenize='porter unicode61'
            );
            """
        )

        seen_tweets: set[str] = set()
        for bundle in bundles:
            cur.execute(
                """
                INSERT INTO threads (
                    conversation_id, root_tweet_id, root_url, published_at,
                    domains_json, shariah_flags_json, noise_flags_json,
                    signal_score, is_signal, author_tweet_count, external_reply_count
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    bundle.conversation_id,
                    bundle.root_tweet_id,
                    bundle.root_url,
                    bundle.published_at,
                    json.dumps(bundle.domains),
                    json.dumps(bundle.shariah_flags),
                    json.dumps(bundle.noise_flags),
                    bundle.signal_score,
                    1 if bundle.is_signal else 0,
                    len(bundle.author_tweets),
                    len(bundle.external_replies),
                ),
            )
            for t in bundle.author_tweets + bundle.external_replies:
                if t.tweet_id in seen_tweets:
                    continue
                seen_tweets.add(t.tweet_id)
                cur.execute(
                    """
                    INSERT INTO tweets (
                        tweet_id, conversation_id, url, author_handle, published_at, text,
                        in_reply_to_id, in_reply_to_user, is_core_author, is_retweet,
                        has_article, likes, retweets, replies, views, source_backend
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        t.tweet_id,
                        bundle.conversation_id,
                        t.url,
                        t.author_handle,
                        t.published_at,
                        t.text,
                        t.in_reply_to_id,
                        t.in_reply_to_user,
                        1 if t.is_core_author else 0,
                        1 if t.is_retweet else 0,
                        1 if t.has_article else 0,
                        t.likes,
                        t.retweets,
                        t.replies,
                        t.views,
                        t.source_backend,
                    ),
                )

        for card in cards:
            cur.execute(
                """
                INSERT INTO playbook_cards (
                    card_id, title, conversation_id, published_at, domains_json,
                    summary, key_takeaways_json, short_excerpt, shariah_flags_json,
                    shariah_guidance, external_qa_prompts_json, source_urls_json, signal_score
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    card.card_id,
                    card.title,
                    card.conversation_id,
                    card.published_at,
                    json.dumps(card.domains),
                    card.summary,
                    json.dumps(card.key_takeaways),
                    card.short_excerpt,
                    json.dumps(card.shariah_flags),
                    card.shariah_guidance,
                    json.dumps(card.external_qa_prompts),
                    json.dumps(card.source_urls),
                    card.signal_score,
                ),
            )
            cur.execute(
                """
                INSERT INTO cards_fts (
                    card_id, title, summary, takeaways, domains, shariah_flags, shariah_guidance, qa_prompts
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    card.card_id,
                    card.title,
                    card.summary,
                    "\n".join(card.key_takeaways),
                    " ".join(card.domains),
                    " ".join(card.shariah_flags),
                    card.shariah_guidance,
                    "\n".join(card.external_qa_prompts),
                ),
            )

        con.commit()
    finally:
        con.close()


def _sqlite_fts_available(db_path: Optional[Path]) -> bool:
    """Return True if `db_path` exists and exposes a `cards_fts` FTS5 table."""
    if db_path is None or not db_path.exists():
        return False
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        has_fts = con.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='cards_fts'"
        ).fetchone()
        return has_fts is not None
    except sqlite3.Error:
        return False
    finally:
        con.close()


def _query_sqlite_fts(
    db_path: Path,
    query: str,
    *,
    domain: Optional[str],
    exclude_shariah_flags: bool,
    limit: int,
) -> list[dict[str, Any]]:
    """Query SQLite FTS5 using sanitized AND-then-OR match queries without premature LIMIT truncation."""
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        cur = con.cursor()
        has_fts = cur.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='cards_fts'"
        ).fetchone()
        if not has_fts:
            return []

        has_post_filter = bool(domain or exclude_shariah_flags)
        for use_or in (False, True):
            fts_q = sanitize_fts5_query(query, use_or=use_or)
            if not fts_q:
                return []
            base_sql = """
                SELECT p.card_id, p.title, p.published_at, p.domains_json, p.summary,
                       p.key_takeaways_json, p.short_excerpt, p.shariah_flags_json,
                       p.shariah_guidance, p.source_urls_json, p.signal_score,
                       bm25(cards_fts) AS rank_score
                FROM cards_fts
                JOIN playbook_cards p ON cards_fts.card_id = p.card_id
                WHERE cards_fts MATCH ?
                ORDER BY rank_score ASC, p.signal_score DESC
            """
            if has_post_filter:
                rows = cur.execute(base_sql, (fts_q,)).fetchall()
            else:
                rows = cur.execute(base_sql + " LIMIT ?", (fts_q, limit)).fetchall()

            results: list[dict[str, Any]] = []
            for row in rows:
                domains = json.loads(row[3])
                flags = json.loads(row[7])
                if domain and domain not in domains:
                    continue
                if exclude_shariah_flags and flags:
                    continue
                signal_score = safe_finite_float(row[10], name="signal_score")
                rank_score = safe_finite_float(row[11], name="bm25_rank")
                results.append(
                    {
                        "card_id": row[0],
                        "title": row[1],
                        "published_at": row[2],
                        "domains": domains,
                        "summary": row[4],
                        "key_takeaways": json.loads(row[5]),
                        "short_excerpt": row[6],
                        "shariah_flags": flags,
                        "shariah_guidance": row[8],
                        "source_urls": json.loads(row[9]),
                        "signal_score": signal_score,
                        "score": round(-rank_score, 4),
                        "backend": "sqlite-fts5",
                    }
                )
                if len(results) >= limit:
                    break
            if results or len(tokenize_text(query)) <= 1:
                return results
        return []
    finally:
        con.close()


def _bm25_fallback(
    cards_json: Path,
    query: str,
    *,
    domain: Optional[str],
    exclude_shariah_flags: bool,
    limit: int,
) -> list[dict[str, Any]]:
    """Deterministic Python Okapi BM25 fallback search over public `playbook/cards.json`."""
    if not cards_json.exists():
        return []
    try:
        doc = json.loads(cards_json.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return []

    raw_cards = doc.get("cards") if isinstance(doc, dict) else []
    if not isinstance(raw_cards, list) or not raw_cards:
        return []

    q_tokens = list(dict.fromkeys(tokenize_text(query)))
    if not q_tokens:
        return []

    filtered_cards = []
    docs_tokens: list[list[str]] = []
    for card in raw_cards:
        if not isinstance(card, dict):
            continue
        domains = card.get("domains") or []
        flags = card.get("shariah_flags") or []
        if domain and domain not in domains:
            continue
        if exclude_shariah_flags and flags:
            continue
        blob = " ".join(
            [
                str(card.get("title", "")),
                str(card.get("summary", "")),
                str(card.get("short_excerpt", "")),
                " ".join(card.get("key_takeaways") or []),
                " ".join(domains),
                str(card.get("shariah_guidance", "")),
                " ".join(card.get("external_qa_prompts") or []),
            ]
        )
        filtered_cards.append(card)
        docs_tokens.append(tokenize_text(blob))

    n_docs = len(docs_tokens)
    if n_docs == 0:
        return []

    avgdl = sum(len(dt) for dt in docs_tokens) / max(1, n_docs)
    df = {
        tok: sum(1 for dt in docs_tokens if tok in dt)
        for tok in q_tokens
    }
    k1 = 1.5
    b = 0.75

    scored: list[tuple[float, dict[str, Any]]] = []
    for card, dt in zip(filtered_cards, docs_tokens):
        tf = Counter(dt)
        dl = len(dt)
        score = 0.0
        for tok in q_tokens:
            freq = tf.get(tok, 0)
            if freq <= 0:
                continue
            n_q = df[tok]
            idf = math.log((n_docs - n_q + 0.5) / (n_q + 0.5) + 1.0)
            denom = freq + k1 * (1.0 - b + b * (dl / max(1.0, avgdl)))
            score += idf * ((freq * (k1 + 1.0)) / max(1e-9, denom))
        if score > 0.0:
            scored.append((round(score, 4), card))

    scored.sort(
        key=lambda pair: (
            -pair[0],
            -safe_finite_float(pair[1].get("signal_score"), name="signal_score"),
        )
    )
    results: list[dict[str, Any]] = []
    for score, card in scored[:limit]:
        results.append(
            {
                "card_id": card.get("card_id"),
                "title": card.get("title"),
                "published_at": card.get("published_at"),
                "domains": card.get("domains") or [],
                "summary": card.get("summary"),
                "key_takeaways": card.get("key_takeaways") or [],
                "short_excerpt": card.get("short_excerpt"),
                "shariah_flags": card.get("shariah_flags") or [],
                "shariah_guidance": card.get("shariah_guidance"),
                "source_urls": card.get("source_urls") or [],
                "signal_score": safe_finite_float(card.get("signal_score"), name="signal_score"),
                "score": safe_finite_float(score, name="bm25_score"),
                "backend": "okapi-bm25-fallback",
            }
        )
    return results


def search_brain(
    query: str,
    *,
    db_path: Optional[Path] = Path("data/index/brain.sqlite"),
    cards_json: Optional[Path] = Path("playbook/cards.json"),
    domain: Optional[str] = None,
    exclude_shariah_flags: bool = False,
    limit: int = 10,
) -> list[dict[str, Any]]:
    """Search PlaybookCards via SQLite FTS5 when present, or Okapi BM25 over `cards.json` when no FTS DB exists."""
    if _sqlite_fts_available(db_path):
        assert db_path is not None
        return _query_sqlite_fts(
            db_path,
            query,
            domain=domain,
            exclude_shariah_flags=exclude_shariah_flags,
            limit=limit,
        )
    if cards_json is not None and cards_json.exists():
        return _bm25_fallback(
            cards_json,
            query,
            domain=domain,
            exclude_shariah_flags=exclude_shariah_flags,
            limit=limit,
        )
    return []
