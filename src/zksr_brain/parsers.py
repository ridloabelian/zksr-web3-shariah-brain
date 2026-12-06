"""Parsers for Agent-Reach envelopes, fxtwitter payloads, X API v2, and Apify exports."""

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlparse

from zksr_brain.models import TweetRecord

_STATUS_ID_RE = re.compile(r"/status/(\d+)")
_DIGITS_ONLY_RE = re.compile(r"^\d{5,}$")


def extract_tweet_id(url_or_id: Optional[str]) -> Optional[str]:
    """Extract numeric tweet status ID from a status URL or raw ID string."""
    if not url_or_id:
        return None
    raw = str(url_or_id).strip()
    if _DIGITS_ONLY_RE.match(raw):
        return raw
    match = _STATUS_ID_RE.search(raw)
    if match:
        return match.group(1)
    return None


def canonicalize_x_url(
    url: Optional[str] = None,
    handle: Optional[str] = None,
    tweet_id: Optional[str] = None,
) -> str:
    """Normalize an X/Twitter status URL to `https://x.com/<handle>/status/<id>` without query params."""
    clean_handle = (handle or "").strip().lstrip("@")
    tid = extract_tweet_id(tweet_id) or extract_tweet_id(url)

    if url:
        parsed = urlparse(str(url).strip())
        parts = [p for p in parsed.path.split("/") if p]
        if not clean_handle and len(parts) >= 3 and parts[1] == "status" and parts[0] != "i":
            clean_handle = parts[0]
        if not tid and len(parts) >= 3 and parts[1] == "status":
            tid = extract_tweet_id(parts[2])

    if tid:
        owner = clean_handle or "i"
        return f"https://x.com/{owner}/status/{tid}"

    if url:
        parsed = urlparse(str(url).strip())
        host = parsed.netloc.lower().replace("twitter.com", "x.com").replace("www.", "")
        if host in {"x.com", "fxtwitter.com", "api.fxtwitter.com", "vxtwitter.com", "api.vxtwitter.com"}:
            return f"https://x.com{parsed.path.rstrip('/')}"
        if parsed.scheme and parsed.netloc:
            return f"{parsed.scheme}://{parsed.netloc}{parsed.path}"
    if clean_handle:
        return f"https://x.com/{clean_handle}"
    return ""


def _safe_int(val: Any) -> int:
    """Convert numeric metrics (including dict count wrappers) to non-negative int."""
    if val is None or isinstance(val, bool):
        return 0
    if isinstance(val, dict):
        for key in ("count", "total", "value"):
            if key in val:
                return _safe_int(val[key])
        return 0
    try:
        parsed_f = float(str(val).replace(",", "").strip())
        if not math.isfinite(parsed_f):
            return 0
        return max(0, int(parsed_f))
    except (ValueError, TypeError, OverflowError):
        return 0


def _pick_first(mapping: dict[str, Any], *keys: str) -> Any:
    """Return the first non-None, non-empty value for any candidate key."""
    for key in keys:
        if key in mapping and mapping[key] not in (None, ""):
            return mapping[key]
    return None


def _extract_handle_from_url(url: Optional[str]) -> str:
    """Extract handle from an X status URL when author field is absent."""
    if not url:
        return ""
    parsed = urlparse(str(url).strip())
    parts = [p for p in parsed.path.split("/") if p]
    if len(parts) >= 3 and parts[1] == "status" and parts[0].lower() != "i":
        return parts[0]
    return ""


def _normalize_handle(raw_author: Any, fallback_url: Optional[str] = None) -> str:
    """Normalize author field from string, nested OpenCLI object, or URL."""
    if isinstance(raw_author, dict):
        candidate = _pick_first(
            raw_author,
            "screen_name",
            "username",
            "userName",
            "handle",
            "nickname",
            "name",
        )
        if candidate:
            return str(candidate).strip().lstrip("@")
    elif isinstance(raw_author, str) and raw_author.strip():
        return raw_author.strip().lstrip("@")
    return _extract_handle_from_url(fallback_url)


def _merge_legacy_fields(raw: dict[str, Any]) -> dict[str, Any]:
    """Flatten Twitter GraphQL `legacy` and `core.user_results` sub-objects if present."""
    merged = dict(raw)
    legacy = raw.get("legacy")
    if isinstance(legacy, dict):
        for k, v in legacy.items():
            merged.setdefault(k, v)
    core = raw.get("core")
    if isinstance(core, dict):
        user_legacy = (
            core.get("user_results", {})
            .get("result", {})
            .get("legacy", {})
        )
        if isinstance(user_legacy, dict) and user_legacy.get("screen_name"):
            merged.setdefault("screen_name", user_legacy["screen_name"])
    return merged


def _extract_quote_fields(raw_quote: Any) -> tuple[str, Optional[str]]:
    """Extract normalized `(quoted_text, quoted_url)` from a nested quote payload if present."""
    if not isinstance(raw_quote, dict):
        return "", None
    flat_q = _merge_legacy_fields(raw_quote)
    q_url_raw = _pick_first(flat_q, "url", "link", "tweet_url")
    q_tid = extract_tweet_id(_pick_first(flat_q, "tweet_id", "id_str", "rest_id", "id", "tweetId")) or extract_tweet_id(
        q_url_raw
    )
    q_author = _normalize_handle(
        _pick_first(
            flat_q,
            "author_handle",
            "screen_name",
            "username",
            "userName",
            "author",
            "user",
            "handle",
        ),
        q_url_raw,
    )
    q_text = str(
        _pick_first(flat_q, "full_text", "fullText", "text", "content", "body", "note_text") or ""
    ).strip()
    q_url = canonicalize_x_url(q_url_raw, handle=q_author, tweet_id=q_tid) if (q_url_raw or q_tid) else None
    return q_text, (q_url or None)


def _build_record_from_raw(
    raw: dict[str, Any],
    *,
    core_handle: str,
    source_backend: str,
    fallback_url: Optional[str] = None,
    fallback_author: Optional[str] = None,
    fallback_published: Optional[str] = None,
    fallback_text: Optional[str] = None,
) -> Optional[TweetRecord]:
    """Build a normalized TweetRecord from an unstructured dict."""
    flat = _merge_legacy_fields(raw)
    url_raw = _pick_first(flat, "url", "link", "tweet_url") or fallback_url
    tweet_id = extract_tweet_id(
        _pick_first(flat, "tweet_id", "id_str", "rest_id", "id", "tweetId")
    ) or extract_tweet_id(url_raw)

    if not tweet_id:
        return None

    author = _normalize_handle(
        _pick_first(
            flat,
            "author_handle",
            "screen_name",
            "username",
            "userName",
            "author",
            "user",
            "handle",
        )
        or fallback_author,
        url_raw,
    )

    text_val = (
        _pick_first(flat, "full_text", "fullText", "text", "content", "body", "note_text")
        or fallback_text
        or ""
    )
    text_str = str(text_val).strip()

    conv_id = extract_tweet_id(
        _pick_first(flat, "conversation_id_str", "conversation_id", "conversationId")
    ) or tweet_id
    reply_to_id = extract_tweet_id(
        _pick_first(
            flat,
            "in_reply_to_status_id_str",
            "in_reply_to_status_id",
            "inReplyToId",
            "reply_to_id",
            "in_reply_to_id",
        )
    )
    reply_to_user = _pick_first(
        flat,
        "in_reply_to_screen_name",
        "inReplyToUsername",
        "in_reply_to_user",
    )
    if isinstance(reply_to_user, str):
        reply_to_user = reply_to_user.strip().lstrip("@") or None
    else:
        reply_to_user = None

    published = str(
        _pick_first(flat, "published_at", "created_at", "createdAt", "time", "date")
        or fallback_published
        or ""
    ).strip()

    is_rt = bool(flat.get("is_retweet") or flat.get("isRetweet") or flat.get("retweeted_status"))
    if not is_rt and text_str.startswith("RT @"):
        is_rt = True

    canonical_url = canonicalize_x_url(url_raw, handle=author, tweet_id=tweet_id)
    is_core = bool(author and author.lower() == core_handle.strip().lstrip("@").lower())
    quoted_text, quoted_url = _extract_quote_fields(
        _pick_first(flat, "quote", "quoted_status", "quoted_tweet", "quotedTweet")
    )

    return TweetRecord(
        tweet_id=tweet_id,
        url=canonical_url,
        author_handle=author,
        published_at=published,
        text=text_str,
        conversation_id=conv_id,
        in_reply_to_id=reply_to_id,
        in_reply_to_user=reply_to_user,
        is_core_author=is_core,
        is_retweet=is_rt,
        has_article=bool(flat.get("has_article") or flat.get("article")),
        likes=_safe_int(_pick_first(flat, "likes", "like_count", "favorite_count", "likeCount")),
        retweets=_safe_int(_pick_first(flat, "retweets", "retweet_count", "retweetCount")),
        replies=_safe_int(_pick_first(flat, "replies", "reply_count", "replyCount")),
        views=_safe_int(_pick_first(flat, "views", "view_count", "viewCount")),
        source_backend=source_backend,
        quoted_text=quoted_text,
        quoted_url=quoted_url,
    )


def parse_agent_reach_envelope(payload: dict[str, Any], core_handle: str) -> list[TweetRecord]:
    """Parse an Agent-Reach unified JSON envelope (`schema_version=1`) into TweetRecords."""
    if not isinstance(payload, dict) or "items" not in payload:
        return []
    if payload.get("ok") is False:
        return []

    backend = str(payload.get("backend") or "agent-reach")
    records: list[TweetRecord] = []
    for item in payload.get("items") or []:
        if not isinstance(item, dict):
            continue
        raw = item.get("raw") if isinstance(item.get("raw"), dict) else {}
        rec = _build_record_from_raw(
            raw if raw else item,
            core_handle=core_handle,
            source_backend=backend,
            fallback_url=item.get("url"),
            fallback_author=item.get("author"),
            fallback_published=item.get("published_at"),
            fallback_text=item.get("text") or item.get("title"),
        )
        if rec is not None:
            records.append(rec)
    return records


def _extract_article_markdown(article: dict[str, Any]) -> str:
    """Extract readable plain/markdown text from fxtwitter's X Article block structure."""
    title = str(article.get("title") or "").strip()
    blocks = (article.get("content") or {}).get("blocks") or []
    parts: list[str] = []
    if title:
        parts.append(title)
    for blk in blocks:
        if not isinstance(blk, dict):
            continue
        btype = blk.get("type", "unstyled")
        btext = str(blk.get("text") or "").strip()
        if btype == "atomic" or not btext:
            continue
        if btype in {"header-two", "header-three"}:
            parts.append(f"## {btext}")
        else:
            parts.append(btext)
    return "\n\n".join(parts)


def parse_fxtwitter_payload(payload: dict[str, Any], core_handle: str) -> Optional[TweetRecord]:
    """Parse an `api.fxtwitter.com` status response (including X Articles) into a TweetRecord."""
    if not isinstance(payload, dict):
        return None
    tweet = payload.get("tweet")
    if not isinstance(tweet, dict):
        return None

    tweet_id = extract_tweet_id(_pick_first(tweet, "id", "url"))
    if not tweet_id:
        return None

    author_obj = tweet.get("author") or {}
    author = _normalize_handle(author_obj, tweet.get("url"))
    article = tweet.get("article")
    has_article = isinstance(article, dict) and bool(article.get("content") or article.get("title"))

    text = str(tweet.get("text") or "").strip()
    if has_article:
        article_text = _extract_article_markdown(article)
        if article_text:
            if text and not text.startswith("https://t.co/"):
                text = f"{text}\n\n{article_text}"
            else:
                text = article_text

    conv_id = extract_tweet_id(_pick_first(tweet, "conversation_id", "conversationId")) or tweet_id
    reply_id = extract_tweet_id(_pick_first(tweet, "replying_to_status", "in_reply_to_status_id"))
    reply_user = tweet.get("replying_to")
    if isinstance(reply_user, str):
        reply_user = reply_user.strip().lstrip("@") or None
    else:
        reply_user = None
    quoted_text, quoted_url = _extract_quote_fields(tweet.get("quote"))

    return TweetRecord(
        tweet_id=tweet_id,
        url=canonicalize_x_url(tweet.get("url"), handle=author, tweet_id=tweet_id),
        author_handle=author,
        published_at=str(tweet.get("created_at") or "").strip(),
        text=text,
        conversation_id=conv_id,
        in_reply_to_id=reply_id,
        in_reply_to_user=reply_user,
        is_core_author=bool(author and author.lower() == core_handle.strip().lstrip("@").lower()),
        is_retweet=text.startswith("RT @"),
        has_article=has_article,
        likes=_safe_int(tweet.get("likes")),
        retweets=_safe_int(tweet.get("retweets")),
        replies=_safe_int(tweet.get("replies")),
        views=_safe_int(tweet.get("views")),
        source_backend="fxtwitter",
        quoted_text=quoted_text,
        quoted_url=quoted_url,
    )


def parse_x_api_v2_payload(payload: dict[str, Any], core_handle: str) -> list[TweetRecord]:
    """Parse an Official X API v2 timeline/search payload (`data[]` + `includes.users[]`)."""
    data_list = payload.get("data")
    if not isinstance(data_list, list):
        return []

    users_by_id: dict[str, str] = {}
    for user in (payload.get("includes") or {}).get("users") or []:
        if isinstance(user, dict) and user.get("id") and user.get("username"):
            users_by_id[str(user["id"])] = str(user["username"]).lstrip("@")

    records: list[TweetRecord] = []
    for item in data_list:
        if not isinstance(item, dict):
            continue
        enriched = dict(item)
        aid = str(item.get("author_id") or "")
        if aid and aid in users_by_id:
            enriched["username"] = users_by_id[aid]

        for ref in item.get("referenced_tweets") or []:
            if not isinstance(ref, dict):
                continue
            if ref.get("type") == "replied_to" and ref.get("id"):
                enriched.setdefault("in_reply_to_status_id", ref["id"])
            elif ref.get("type") == "retweeted":
                enriched["is_retweet"] = True

        metrics = item.get("public_metrics") or {}
        if isinstance(metrics, dict):
            enriched["likes"] = metrics.get("like_count", 0)
            enriched["retweets"] = metrics.get("retweet_count", 0)
            enriched["replies"] = metrics.get("reply_count", 0)
            enriched["views"] = metrics.get("impression_count", 0)

        rec = _build_record_from_raw(enriched, core_handle=core_handle, source_backend="x-api-v2")
        if rec is not None:
            records.append(rec)
    return records


def parse_generic_records(obj: Any, core_handle: str) -> list[TweetRecord]:
    """Auto-detect payload schema and parse into normalized TweetRecords."""
    if isinstance(obj, list):
        records: list[TweetRecord] = []
        for elem in obj:
            records.extend(parse_generic_records(elem, core_handle))
        return records

    if not isinstance(obj, dict):
        return []

    if "items" in obj and ("schema_version" in obj or "channel" in obj or "ok" in obj):
        return parse_agent_reach_envelope(obj, core_handle)

    if isinstance(obj.get("tweet"), dict):
        tweet_obj = obj["tweet"]
        is_fx = (
            "code" in obj
            or "author" in tweet_obj
            or "article" in tweet_obj
            or "replies" in tweet_obj
        )
        if is_fx:
            rec = parse_fxtwitter_payload(obj, core_handle)
        else:
            rec = _build_record_from_raw(
                tweet_obj,
                core_handle=core_handle,
                source_backend="x-archive",
                fallback_author=core_handle,
            )
        return [rec] if rec is not None else []

    if isinstance(obj.get("data"), list) and (
        "includes" in obj or any(isinstance(x, dict) and "text" in x for x in obj["data"])
    ):
        return parse_x_api_v2_payload(obj, core_handle)

    rec = _build_record_from_raw(
        obj,
        core_handle=core_handle,
        source_backend=str(obj.get("source_backend") or "generic-json"),
    )
    return [rec] if rec is not None else []


def _record_richness(rec: TweetRecord) -> tuple[int, int, int, int]:
    """Score record completeness for deterministic deduplication."""
    has_text = 1 if rec.text else 0
    has_non_self_conv = 1 if (rec.conversation_id and rec.conversation_id != rec.tweet_id) else 0
    metric_sum = rec.likes + rec.retweets + rec.replies + rec.views
    return (has_text, has_non_self_conv, len(rec.text), metric_sum)


def deduplicate_records(records: list[TweetRecord]) -> list[TweetRecord]:
    """Deduplicate TweetRecords by `tweet_id`, retaining the richest version."""
    best: dict[str, TweetRecord] = {}
    for rec in records:
        prev = best.get(rec.tweet_id)
        if prev is None or _record_richness(rec) > _record_richness(prev):
            best[rec.tweet_id] = rec
    return sorted(best.values(), key=lambda r: (r.published_at, int(r.tweet_id)))


def load_raw_directory(raw_dir: Path, core_handle: str) -> list[TweetRecord]:
    """Load and deduplicate all `.json` and `.jsonl` files under `raw_dir`."""
    if not raw_dir.exists():
        return []

    collected: list[TweetRecord] = []
    for path in sorted(raw_dir.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in {".json", ".jsonl"}:
            continue
        if path.suffix.lower() == ".jsonl":
            with path.open("r", encoding="utf-8") as fh:
                for line in fh:
                    stripped = line.strip()
                    if not stripped:
                        continue
                    try:
                        obj = json.loads(stripped)
                    except json.JSONDecodeError:
                        continue
                    collected.extend(parse_generic_records(obj, core_handle))
        else:
            try:
                with path.open("r", encoding="utf-8") as fh:
                    obj = json.load(fh)
            except (json.JSONDecodeError, OSError):
                continue
            collected.extend(parse_generic_records(obj, core_handle))

    return deduplicate_records(collected)
