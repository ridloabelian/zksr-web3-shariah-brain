"""Command-line interface for zksr-web3-shariah-brain."""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path
from typing import Any, Optional

from zksr_brain import __version__
from zksr_brain.auditor import audit_opportunity, format_audit_markdown
from zksr_brain.classifier import classify_all_threads, reconstruct_threads
from zksr_brain.collector import collect_urls_fxtwitter, collect_with_agent_reach, sync_profile_fxtwitter
from zksr_brain.distiller import distill_bundles, write_playbook_artifacts
from zksr_brain.hygiene import run_hygiene_check
from zksr_brain.models import load_persona_config
from zksr_brain.parsers import load_raw_directory
from zksr_brain.storage import _sqlite_fts_available, build_sqlite_index, search_brain

SUBCOMMANDS = (
    "collect-reach",
    "collect-urls",
    "sync-profile",
    "build",
    "search",
    "audit-opportunity",
    "status",
    "hygiene-check",
)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="zksr-brain",
        description="Distilled Web3 Shariah Second Brain, Agent-Reach X thread pipeline & 12-rule Sharia auditor.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # 1. collect-reach
    p_reach = sub.add_parser(
        "collect-reach",
        help="Collect tweets and reply threads via Agent-Reach (run on workstation with Chrome).",
    )
    p_reach.add_argument("--handle", default="zksrzkshmr")
    p_reach.add_argument("--since", default=None, help="Start date YYYY-MM-DD for search windows.")
    p_reach.add_argument("--until", default=None, help="End date YYYY-MM-DD for search windows.")
    p_reach.add_argument("--window-days", type=int, default=30)
    p_reach.add_argument("--max-per-window", type=int, default=100)
    p_reach.add_argument("--delay-seconds", type=float, default=12.0)
    p_reach.add_argument("--fetch-threads", action="store_true")
    p_reach.add_argument("--max-threads", type=int, default=50)
    p_reach.add_argument("--raw-dir", type=Path, default=Path("data/raw"))
    p_reach.add_argument("--checkpoint", type=Path, default=Path("data/checkpoints/collect_state.json"))
    p_reach.add_argument("--agent-reach-bin", default="agent-reach")
    p_reach.add_argument("--dry-run", action="store_true")

    # 2. collect-urls
    p_urls = sub.add_parser(
        "collect-urls",
        help="Fetch individual public X status URLs or X Articles via api.fxtwitter.com.",
    )
    p_urls.add_argument("--urls-file", type=Path, default=None)
    p_urls.add_argument("--url", action="append", default=[], help="Direct X status URL to fetch (repeatable).")
    p_urls.add_argument("--out", type=Path, default=Path("data/raw/fxtwitter_urls.jsonl"))
    p_urls.add_argument("--delay-seconds", type=float, default=1.0)
    p_urls.add_argument(
        "--follow-parents",
        action="store_true",
        help="Recursively fetch parent tweets in reply chains via api.fxtwitter.com.",
    )
    p_urls.add_argument("--max-parent-depth", type=int, default=10)
    p_urls.add_argument("--dry-run", action="store_true")

    # 3. sync-profile
    p_sync = sub.add_parser(
        "sync-profile",
        help="Sync live public X profile snapshot counts into config/persona.json via api.fxtwitter.com.",
    )
    p_sync.add_argument("--handle", default="zksrzkshmr")
    p_sync.add_argument("--config", type=Path, default=None)
    p_sync.add_argument("--dry-run", action="store_true")

    # 4. build
    p_build = sub.add_parser(
        "build",
        help="Reconstruct threads, classify signal, distill PlaybookCards, and build FTS5 index + HTML portal.",
    )
    p_build.add_argument("--config", type=Path, default=None)
    p_build.add_argument("--raw-dir", type=Path, default=Path("data/raw"))
    p_build.add_argument("--out-dir", type=Path, default=Path("playbook"))
    p_build.add_argument("--db", type=Path, default=Path("data/index/brain.sqlite"))
    p_build.add_argument("--portal", type=Path, default=Path("docs/index.html"))
    p_build.add_argument("--allow-empty", action="store_true")

    # 5. search
    p_search = sub.add_parser(
        "search",
        help="Search distilled PlaybookCards via local SQLite FTS5 or fallback Okapi BM25.",
    )
    p_search.add_argument("query", help="Search keywords.")
    p_search.add_argument("--db", type=Path, default=Path("data/index/brain.sqlite"))
    p_search.add_argument("--cards-json", type=Path, default=Path("playbook/cards.json"))
    p_search.add_argument("--domain", default=None)
    p_search.add_argument("--exclude-shariah-flags", action="store_true")
    p_search.add_argument("--limit", type=int, default=10)
    p_search.add_argument("--json", action="store_true", dest="as_json")

    # 6. audit-opportunity
    p_audit = sub.add_parser(
        "audit-opportunity",
        help="Audit a Web3 yield/arbitrage/airdrop opportunity against 12 deterministic Shariah & risk rules.",
    )
    p_audit.add_argument("proposal", nargs="?", default=None, help="Proposal or execution plan text to audit.")
    p_audit.add_argument(
        "--proposal-file",
        type=Path,
        default=None,
        help="Read proposal text from a file path (or '-' for stdin).",
    )
    p_audit.add_argument("--db", type=Path, default=Path("data/index/brain.sqlite"))
    p_audit.add_argument("--cards-json", type=Path, default=Path("playbook/cards.json"))
    p_audit.add_argument("--format", choices=("text", "json", "markdown"), default="text")
    p_audit.add_argument("--json", action="store_true", dest="as_json")

    # 7. status
    p_status = sub.add_parser(
        "status",
        help="Inspect corpus readiness, checkpoint state, local FTS5 index, and public hygiene.",
    )
    p_status.add_argument("--config", type=Path, default=None)
    p_status.add_argument("--raw-dir", type=Path, default=Path("data/raw"))
    p_status.add_argument("--cards-json", type=Path, default=Path("playbook/cards.json"))
    p_status.add_argument("--db", type=Path, default=Path("data/index/brain.sqlite"))
    p_status.add_argument("--checkpoint", type=Path, default=Path("data/checkpoints/collect_state.json"))
    p_status.add_argument("--repo", type=Path, default=Path("."))
    p_status.add_argument("--json", action="store_true", dest="as_json")

    # 8. hygiene-check
    p_hygiene = sub.add_parser(
        "hygiene-check",
        help="Verify public repo hygiene (no raw JSONL/SQLite dumps, secrets, cookies, or >160 char excerpts).",
    )
    p_hygiene.add_argument("--repo", type=Path, default=Path("."))
    p_hygiene.add_argument("--json", action="store_true", dest="as_json")

    return parser


def _cmd_build(args: argparse.Namespace) -> int:
    persona_cfg = load_persona_config(args.config)
    core_handle = str((persona_cfg.get("persona") or {}).get("handle", "zksrzkshmr"))
    records = load_raw_directory(args.raw_dir, core_handle=core_handle)

    if not records and not args.allow_empty:
        print(
            json.dumps(
                {
                    "ok": False,
                    "error": f"No raw records found under {args.raw_dir}. Pass --allow-empty to generate the initial scaffold.",
                },
                indent=2,
            )
        )
        return 1

    bundles = classify_all_threads(reconstruct_threads(records, core_handle=core_handle), persona_cfg)
    cards = distill_bundles(bundles, core_handle=core_handle, persona_cfg=persona_cfg)
    stats = write_playbook_artifacts(
        cards=cards,
        bundles=bundles,
        persona_cfg=persona_cfg,
        total_raw_tweets=len(records),
        out_dir=args.out_dir,
        portal_path=args.portal,
    )
    build_sqlite_index(args.db, bundles, cards)
    print(json.dumps({"ok": True, **stats, "db": str(args.db), "portal": str(args.portal)}, indent=2))
    return 0


def _collect_status_payload(args: argparse.Namespace) -> dict[str, Any]:
    persona_cfg = load_persona_config(args.config)
    persona = persona_cfg.get("persona") or {}
    domains_cfg = persona_cfg.get("domains") or {}

    raw_files_count = 0
    if args.raw_dir.exists():
        raw_files_count = sum(
            1
            for p in args.raw_dir.rglob("*")
            if p.is_file() and p.suffix.lower() in {".json", ".jsonl"}
        )

    ckpt_summary: dict[str, Any] = {
        "exists": False,
        "completed_timeline": False,
        "completed_windows_count": 0,
        "fetched_threads_count": 0,
        "pending_threads_count": 0,
        "seen_tweet_ids_count": 0,
        "last_error": None,
    }
    if args.checkpoint.exists():
        try:
            ckpt = json.loads(args.checkpoint.read_text(encoding="utf-8"))
            if isinstance(ckpt, dict):
                ckpt_summary = {
                    "exists": True,
                    "completed_timeline": bool(ckpt.get("completed_timeline")),
                    "completed_windows_count": len(ckpt.get("completed_windows") or []),
                    "fetched_threads_count": len(ckpt.get("fetched_thread_ids") or []),
                    "pending_threads_count": len(ckpt.get("pending_thread_ids") or []),
                    "seen_tweet_ids_count": len(ckpt.get("seen_tweet_ids") or []),
                    "last_error": ckpt.get("last_error"),
                }
        except (json.JSONDecodeError, OSError):
            ckpt_summary["exists"] = True

    corpus_status = "awaiting_agent_reach_ingest"
    public_card_count = 0
    domain_counts: dict[str, int] = {slug: 0 for slug in domains_cfg}
    if args.cards_json.exists():
        try:
            cards_doc = json.loads(args.cards_json.read_text(encoding="utf-8"))
            if isinstance(cards_doc, dict):
                corpus_status = str(cards_doc.get("corpus_status") or corpus_status)
                cards_list = cards_doc.get("cards") if isinstance(cards_doc.get("cards"), list) else []
                public_card_count = len(cards_list)
                stats_obj = cards_doc.get("stats") if isinstance(cards_doc.get("stats"), dict) else {}
                if isinstance(stats_obj.get("domain_counts"), dict):
                    domain_counts = {str(k): int(v) for k, v in stats_obj["domain_counts"].items()}
        except (json.JSONDecodeError, OSError, ValueError):
            pass

    fts_available = _sqlite_fts_available(args.db)
    sqlite_card_count = 0
    if fts_available:
        try:
            con = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
            row = con.execute("SELECT COUNT(*) FROM playbook_cards").fetchone()
            con.close()
            sqlite_card_count = int(row[0]) if row else 0
        except sqlite3.Error:
            sqlite_card_count = 0

    findings = run_hygiene_check(args.repo)
    return {
        "version": __version__,
        "persona": persona,
        "corpus_status": corpus_status,
        "raw_files_count": raw_files_count,
        "checkpoint_summary": ckpt_summary,
        "sqlite_fts_available": fts_available,
        "sqlite_card_count": sqlite_card_count,
        "public_card_count": public_card_count,
        "domain_counts": domain_counts,
        "hygiene_ok": len(findings) == 0,
        "hygiene_findings_count": len(findings),
    }


def main(argv: Optional[list[str]] = None) -> int:
    """CLI entrypoint for `zksr-brain`."""
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.command == "collect-reach":
        res = collect_with_agent_reach(
            handle=args.handle,
            since=args.since,
            until=args.until,
            window_days=args.window_days,
            max_per_window=args.max_per_window,
            delay_seconds=args.delay_seconds,
            fetch_threads=args.fetch_threads,
            max_threads=args.max_threads,
            raw_dir=args.raw_dir,
            checkpoint_path=args.checkpoint,
            agent_reach_bin=args.agent_reach_bin,
            dry_run=args.dry_run,
        )
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return int(res.get("exit_code", 0 if res.get("ok") else 1))

    if args.command == "collect-urls":
        res = collect_urls_fxtwitter(
            urls_file=args.urls_file,
            urls=args.url or None,
            out_jsonl=args.out,
            delay_seconds=args.delay_seconds,
            follow_parents=args.follow_parents,
            max_parent_depth=args.max_parent_depth,
            dry_run=args.dry_run,
        )
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return int(res.get("exit_code", 0 if res.get("ok") else 1))

    if args.command == "sync-profile":
        res = sync_profile_fxtwitter(
            handle=args.handle,
            config_path=args.config,
            dry_run=args.dry_run,
        )
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return int(res.get("exit_code", 0 if res.get("ok") else 1))

    if args.command == "build":
        return _cmd_build(args)

    if args.command == "search":
        hits = search_brain(
            args.query,
            db_path=args.db,
            cards_json=args.cards_json,
            domain=args.domain,
            exclude_shariah_flags=args.exclude_shariah_flags,
            limit=args.limit,
        )
        if args.as_json:
            print(json.dumps({"query": args.query, "count": len(hits), "hits": hits}, indent=2, ensure_ascii=False))
        elif not hits:
            print(f"No PlaybookCards matched query: {args.query!r}")
        else:
            for hit in hits:
                print(
                    f"[{hit['card_id']}] ({hit['backend']}, score={hit['score']}) {hit['title']}\n"
                    f"  Domains: {', '.join(hit['domains'])} | Flags: {', '.join(hit['shariah_flags']) or 'None'}\n"
                    f"  Excerpt: {hit['short_excerpt']}\n"
                    f"  Source: {(hit['source_urls'] or [''])[0]}"
                )
        return 0

    if args.command == "audit-opportunity":
        proposal_text = args.proposal
        if args.proposal_file is not None:
            if str(args.proposal_file) == "-":
                proposal_text = sys.stdin.read()
            elif not args.proposal_file.exists():
                print(f"Proposal file not found: {args.proposal_file}", file=sys.stderr)
                return 1
            else:
                proposal_text = args.proposal_file.read_text(encoding="utf-8")
        if not (proposal_text or "").strip():
            parser.error("Provide a non-empty proposal argument or --proposal-file.")

        report = audit_opportunity(proposal_text, db_path=args.db, cards_json=args.cards_json)
        out_fmt = "json" if args.as_json else args.format
        if out_fmt == "json":
            print(json.dumps(report.to_dict(), indent=2, ensure_ascii=False))
        elif out_fmt == "markdown":
            print(format_audit_markdown(report))
        else:
            print(f"VERDICT: {report.verdict} | EVIDENCE: {report.evidence_status}")
            for rule in report.rules:
                print(f"  [{rule.status}] {rule.rule_id} ({rule.severity}) — {rule.name}: {rule.reason}")
        return 0

    if args.command == "status":
        payload = _collect_status_payload(args)
        if args.as_json:
            print(json.dumps(payload, indent=2, ensure_ascii=False))
        else:
            p = payload["persona"]
            print(
                f"zksr-brain v{payload['version']} | @{p.get('handle', 'zksrzkshmr')} "
                f"(snapshot {p.get('snapshot_date', '')}: {p.get('snapshot_tweet_count', 0):,} tweets, "
                f"{p.get('snapshot_followers', 0):,} followers)"
            )
            print(
                f"Corpus: {payload['corpus_status']} | Raw files: {payload['raw_files_count']} | "
                f"Public cards: {payload['public_card_count']} | SQLite FTS5: {payload['sqlite_fts_available']} ({payload['sqlite_card_count']} cards)"
            )
            print(
                f"Hygiene: {'OK' if payload['hygiene_ok'] else 'FAIL'} ({payload['hygiene_findings_count']} findings)"
            )
        return 0

    if args.command == "hygiene-check":
        findings = run_hygiene_check(args.repo)
        if args.as_json:
            print(
                json.dumps(
                    {
                        "ok": len(findings) == 0,
                        "finding_count": len(findings),
                        "findings": [f.to_dict() for f in findings],
                    },
                    indent=2,
                    ensure_ascii=False,
                )
            )
        elif not findings:
            print("HYGIENE OK: 0 findings.")
        else:
            for f in findings:
                print(f"[FAIL] {f.rule} ({f.path}): {f.detail}")
        return 0 if not findings else 1

    return 1
