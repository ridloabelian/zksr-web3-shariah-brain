"""Data collection wrappers for Agent-Reach (MacBook Chrome) and fxtwitter public URLs."""

from __future__ import annotations

import datetime as dt
import json
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Optional

from zksr_brain.models import load_persona_config
from zksr_brain.parsers import canonicalize_x_url, extract_tweet_id, parse_agent_reach_envelope

_STOP_ERROR_CODES = frozenset(
    {
        "RATE_LIMITED",
        "PLATFORM_BLOCKED",
        "NEED_LOGIN",
        "NEED_SETUP",
        "BUSY",
        "UPSTREAM_BROKEN",
        "TIMEOUT",
    }
)


def generate_date_windows(
    since: str,
    until: str,
    window_days: int = 30,
) -> list[tuple[str, str]]:
    """Generate deterministic `(start_date, end_date)` YYYY-MM-DD windows from `since` to `until`."""
    if window_days <= 0:
        raise ValueError("window_days must be positive")
    start_dt = dt.date.fromisoformat(since)
    end_dt = dt.date.fromisoformat(until)
    if start_dt >= end_dt:
        raise ValueError(f"since ({since}) must be earlier than until ({until})")

    windows: list[tuple[str, str]] = []
    cursor = start_dt
    step = dt.timedelta(days=window_days)
    while cursor < end_dt:
        nxt = min(cursor + step, end_dt)
        windows.append((cursor.isoformat(), nxt.isoformat()))
        cursor = nxt
    return windows


def run_agent_reach_command(
    agent_reach_bin: str,
    args: list[str],
    timeout: int = 120,
) -> dict[str, Any]:
    """Execute `agent-reach <args>` and parse its single JSON output envelope."""
    cmd = [agent_reach_bin, *args]
    try:
        import subprocess

        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError as exc:
        return {
            "schema_version": 1,
            "ok": False,
            "channel": "twitter",
            "action": args[1] if len(args) > 1 else "unknown",
            "backend": None,
            "items": [],
            "meta": {},
            "error": {
                "code": "NEED_SETUP",
                "message": f"Executable not found: {exc.filename or agent_reach_bin}",
                "hint": "Install Agent-Reach on your MacBook/Mac Mini with Chrome and run `agent-reach add twitter`.",
            },
        }
    except subprocess.TimeoutExpired:
        return {
            "schema_version": 1,
            "ok": False,
            "channel": "twitter",
            "action": args[1] if len(args) > 1 else "unknown",
            "backend": None,
            "items": [],
            "meta": {},
            "error": {
                "code": "TIMEOUT",
                "message": f"Command timed out after {timeout}s",
                "hint": "Check `agent-reach doctor --text` without retrying in a loop.",
            },
        }

    stdout = (proc.stdout or "").strip()
    stderr = (proc.stderr or "").strip()
    if not stdout:
        return {
            "schema_version": 1,
            "ok": False,
            "channel": "twitter",
            "action": args[1] if len(args) > 1 else "unknown",
            "backend": None,
            "items": [],
            "meta": {},
            "error": {
                "code": "UPSTREAM_BROKEN",
                "message": stderr[:400] or f"Empty output (exit code {proc.returncode})",
                "hint": "Run `agent-reach doctor --text` to inspect channel status.",
            },
        }

    try:
        parsed = json.loads(stdout)
    except json.JSONDecodeError:
        return {
            "schema_version": 1,
            "ok": False,
            "channel": "twitter",
            "action": args[1] if len(args) > 1 else "unknown",
            "backend": None,
            "items": [],
            "meta": {},
            "error": {
                "code": "UPSTREAM_BROKEN",
                "message": f"Non-JSON output from agent-reach: {stdout[:300]}",
                "hint": "Ensure agent-reach prints unified JSON output.",
            },
        }
    return parsed if isinstance(parsed, dict) else {"ok": False, "error": {"code": "UPSTREAM_BROKEN", "message": "Unexpected JSON type"}}


def _load_checkpoint(path: Path) -> dict[str, Any]:
    """Load resumable collection checkpoint JSON if present."""
    default: dict[str, Any] = {
        "completed_timeline": False,
        "completed_windows": [],
        "fetched_thread_ids": [],
        "pending_thread_ids": [],
        "seen_tweet_ids": [],
        "last_error": None,
    }
    if not path.exists():
        return default
    try:
        with path.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
        if not isinstance(data, dict):
            return default
        for key, val in default.items():
            data.setdefault(key, val)
        return data
    except (json.JSONDecodeError, OSError):
        return default


def _save_checkpoint(path: Path, state: dict[str, Any]) -> None:
    """Persist resumable collection checkpoint atomically."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(".tmp")
    with tmp_path.open("w", encoding="utf-8") as fh:
        json.dump(state, fh, indent=2, ensure_ascii=False)
    tmp_path.replace(path)


def _append_jsonl(path: Path, obj: dict[str, Any]) -> None:
    """Append one compact JSON line to a JSONL archive file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(obj, ensure_ascii=False) + "\n")


def _stop_exit_code_for_error(envelope: dict[str, Any]) -> Optional[tuple[int, dict[str, Any]]]:
    """Map an Agent-Reach failure envelope to a hard-stop exit code (`42` or `43`)."""
    if envelope.get("ok") is not False:
        return None
    err = envelope.get("error") if isinstance(envelope.get("error"), dict) else {}
    code = str(err.get("code") or "UPSTREAM_BROKEN").upper()
    if code == "RATE_LIMITED":
        return 42, err
    if code in _STOP_ERROR_CODES:
        return 43, err
    return 43, err


def collect_with_agent_reach(
    *,
    handle: str,
    since: Optional[str] = None,
    until: Optional[str] = None,
    window_days: int = 30,
    max_per_window: int = 100,
    delay_seconds: float = 12.0,
    fetch_threads: bool = False,
    max_threads: int = 50,
    raw_dir: Path = Path("data/raw"),
    checkpoint_path: Path = Path("data/checkpoints/collect_state.json"),
    agent_reach_bin: str = "agent-reach",
    dry_run: bool = False,
    runner: Callable[[str, list[str], int], dict[str, Any]] = run_agent_reach_command,
    sleeper: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    """Collect tweets and reply threads via Agent-Reach with checkpoints and hard safety stops."""
    clean_handle = handle.strip().lstrip("@")
    windows = generate_date_windows(since, until, window_days) if (since and until) else []

    planned_commands: list[list[str]] = [
        [agent_reach_bin, "twitter", "tweets", clean_handle, "--limit", str(max_per_window)]
    ]
    for w_start, w_end in windows:
        query = f"from:{clean_handle} since:{w_start} until:{w_end}"
        planned_commands.append(
            [agent_reach_bin, "twitter", "search", query, "--limit", str(max_per_window)]
        )

    if dry_run:
        return {
            "ok": True,
            "exit_code": 0,
            "dry_run": True,
            "handle": clean_handle,
            "windows": windows,
            "fetch_threads": fetch_threads,
            "max_threads": max_threads,
            "planned_commands": [" ".join(cmd) for cmd in planned_commands],
        }

    state = _load_checkpoint(checkpoint_path)
    seen_ids = set(state.get("seen_tweet_ids", []))
    completed_windows = set(state.get("completed_windows", []))
    fetched_threads = set(state.get("fetched_thread_ids", []))
    pending_threads = list(dict.fromkeys(state.get("pending_thread_ids", [])))

    tweets_jsonl = raw_dir / "agent_reach_tweets.jsonl"
    threads_jsonl = raw_dir / "agent_reach_threads.jsonl"
    collected_records = []
    requests_made = 0

    def _record_candidates(recs: list[Any]) -> None:
        for rec in recs:
            seen_ids.add(rec.tweet_id)
            if (
                rec.is_core_author
                and not rec.is_retweet
                and rec.tweet_id not in fetched_threads
                and rec.tweet_id not in pending_threads
                and (rec.replies > 0 or len(rec.text) >= 80)
            ):
                pending_threads.append(rec.tweet_id)

    def _polite_wait() -> None:
        if requests_made > 0 and delay_seconds > 0:
            sleeper(delay_seconds)

    def _abort(exit_code: int, err: dict[str, Any], stage: str) -> dict[str, Any]:
        state["seen_tweet_ids"] = sorted(seen_ids)
        state["completed_windows"] = sorted(completed_windows)
        state["fetched_thread_ids"] = sorted(fetched_threads)
        state["pending_thread_ids"] = [tid for tid in pending_threads if tid not in fetched_threads]
        state["last_error"] = {"stage": stage, "exit_code": exit_code, **err}
        _save_checkpoint(checkpoint_path, state)
        return {
            "ok": False,
            "exit_code": exit_code,
            "stage": stage,
            "error": err,
            "new_tweets_captured": len(collected_records),
            "checkpoint_path": str(checkpoint_path),
        }

    # 1. Recent user timeline sweep
    if not state.get("completed_timeline"):
        _polite_wait()
        env = runner(agent_reach_bin, ["twitter", "tweets", clean_handle, "--limit", str(max_per_window)], 120)
        requests_made += 1
        stop = _stop_exit_code_for_error(env)
        if stop:
            return _abort(stop[0], stop[1], "timeline")
        _append_jsonl(tweets_jsonl, env)
        recs = parse_agent_reach_envelope(env, clean_handle)
        _record_candidates(recs)
        collected_records.extend(recs)
        state["completed_timeline"] = True
        state["seen_tweet_ids"] = sorted(seen_ids)
        state["pending_thread_ids"] = [tid for tid in pending_threads if tid not in fetched_threads]
        state["last_error"] = None
        _save_checkpoint(checkpoint_path, state)

    # 2. Bounded date-windowed search sweep
    for w_start, w_end in windows:
        w_key = f"{w_start}..{w_end}"
        if w_key in completed_windows:
            continue
        _polite_wait()
        query = f"from:{clean_handle} since:{w_start} until:{w_end}"
        env = runner(agent_reach_bin, ["twitter", "search", query, "--limit", str(max_per_window)], 120)
        requests_made += 1
        stop = _stop_exit_code_for_error(env)
        if stop:
            return _abort(stop[0], stop[1], f"window:{w_key}")
        _append_jsonl(tweets_jsonl, env)
        recs = parse_agent_reach_envelope(env, clean_handle)
        _record_candidates(recs)
        collected_records.extend(recs)
        completed_windows.add(w_key)
        state["completed_windows"] = sorted(completed_windows)
        state["seen_tweet_ids"] = sorted(seen_ids)
        state["pending_thread_ids"] = [tid for tid in pending_threads if tid not in fetched_threads]
        state["last_error"] = None
        _save_checkpoint(checkpoint_path, state)

    # 3. Optional thread + replies sweep (core non-RT author tweets only)
    threads_fetched_now = 0
    if fetch_threads and max_threads > 0:
        candidate_ids = [tid for tid in pending_threads if tid not in fetched_threads]
        for tid in candidate_ids[:max_threads]:
            _polite_wait()
            env = runner(agent_reach_bin, ["twitter", "thread", tid], 120)
            requests_made += 1
            stop = _stop_exit_code_for_error(env)
            if stop:
                return _abort(stop[0], stop[1], f"thread:{tid}")
            _append_jsonl(threads_jsonl, env)
            recs = parse_agent_reach_envelope(env, clean_handle)
            for rec in recs:
                seen_ids.add(rec.tweet_id)
            fetched_threads.add(tid)
            threads_fetched_now += 1
            state["fetched_thread_ids"] = sorted(fetched_threads)
            state["pending_thread_ids"] = [t for t in pending_threads if t not in fetched_threads]
            state["seen_tweet_ids"] = sorted(seen_ids)
            state["last_error"] = None
            _save_checkpoint(checkpoint_path, state)

    return {
        "ok": True,
        "exit_code": 0,
        "dry_run": False,
        "handle": clean_handle,
        "windows_completed": len(completed_windows),
        "new_tweets_captured": len(collected_records),
        "threads_fetched": threads_fetched_now,
        "total_seen_ids": len(seen_ids),
        "checkpoint_path": str(checkpoint_path),
    }


def _default_fxtwitter_fetch(url: str, timeout: int = 20) -> dict[str, Any]:
    """Fetch JSON from `api.fxtwitter.com` using stdlib urllib."""
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "zksr-web3-shariah-brain/0.2.0 (+https://github.com/ridloabelian/zksr-web3-shariah-brain)",
            "Accept": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _is_valid_fxtwitter_tweet_payload(payload: Any) -> bool:
    """Return True if an fxtwitter status payload contains code 200 and a `tweet` dict."""
    if not isinstance(payload, dict):
        return False
    code = payload.get("code", 200)
    return code == 200 and isinstance(payload.get("tweet"), dict)


def collect_urls_fxtwitter(
    *,
    urls_file: Optional[Path] = None,
    urls: Optional[list[str]] = None,
    out_jsonl: Path = Path("data/raw/fxtwitter_urls.jsonl"),
    delay_seconds: float = 1.0,
    follow_parents: bool = False,
    max_parent_depth: int = 10,
    dry_run: bool = False,
    fetcher: Callable[[str], dict[str, Any]] = _default_fxtwitter_fetch,
    sleeper: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    """Fetch individual public X status URLs or X Articles via `api.fxtwitter.com`."""
    if urls_file is None and not urls:
        return {"ok": False, "exit_code": 1, "error": "Provide --urls-file or at least one --url."}
    if urls_file is not None and not urls_file.exists():
        return {"ok": False, "exit_code": 1, "error": f"URLs file not found: {urls_file}"}

    raw_lines: list[str] = []
    if urls_file is not None:
        raw_lines.extend(urls_file.read_text(encoding="utf-8").splitlines())
    if urls:
        raw_lines.extend(urls)

    targets: list[tuple[str, str]] = []
    seen_target_ids: set[str] = set()
    for raw_line in raw_lines:
        line = str(raw_line).strip()
        if not line or line.startswith("#"):
            continue
        tid = extract_tweet_id(line)
        if not tid or tid in seen_target_ids:
            continue
        seen_target_ids.add(tid)
        canonical = canonicalize_x_url(line, tweet_id=tid)
        api_url = canonical.replace("https://x.com/", "https://api.fxtwitter.com/", 1)
        targets.append((tid, api_url))

    already_fetched: set[str] = set()
    if out_jsonl.exists():
        for line in out_jsonl.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                doc = json.loads(line)
                tid = extract_tweet_id((doc.get("tweet") or {}).get("id"))
                if tid:
                    already_fetched.add(tid)
            except (json.JSONDecodeError, AttributeError):
                continue

    pending = [(tid, url) for tid, url in targets if tid not in already_fetched]
    if dry_run:
        return {
            "ok": True,
            "exit_code": 0,
            "dry_run": True,
            "total_urls": len(targets),
            "pending_urls": len(pending),
            "follow_parents": follow_parents,
            "max_parent_depth": max_parent_depth,
            "planned_api_urls": [url for _, url in pending],
        }

    fetched_count = 0
    parents_fetched = 0
    requests_made = 0
    errors: list[dict[str, str]] = []
    for tid, api_url in pending:
        if requests_made > 0 and delay_seconds > 0:
            sleeper(delay_seconds)
        try:
            payload = fetcher(api_url)
            requests_made += 1
        except (urllib.error.URLError, TimeoutError, ValueError) as exc:
            requests_made += 1
            errors.append({"tweet_id": tid, "api_url": api_url, "error": str(exc)})
            continue

        if not _is_valid_fxtwitter_tweet_payload(payload):
            msg = str((payload or {}).get("message") if isinstance(payload, dict) else "Invalid fxtwitter response")
            errors.append({"tweet_id": tid, "api_url": api_url, "error": msg})
            continue

        _append_jsonl(out_jsonl, payload)
        already_fetched.add(tid)
        fetched_count += 1

        if follow_parents and max_parent_depth > 0:
            curr_tweet = payload["tweet"]
            depth = 0
            while depth < max_parent_depth:
                parent_id = extract_tweet_id(
                    curr_tweet.get("replying_to_status") or curr_tweet.get("in_reply_to_status_id")
                )
                if not parent_id or parent_id in already_fetched:
                    break
                parent_handle_raw = curr_tweet.get("replying_to")
                parent_handle = (
                    parent_handle_raw.strip().lstrip("@")
                    if isinstance(parent_handle_raw, str) and parent_handle_raw.strip()
                    else "i"
                )
                parent_api_url = canonicalize_x_url(handle=parent_handle, tweet_id=parent_id).replace(
                    "https://x.com/", "https://api.fxtwitter.com/", 1
                )
                if requests_made > 0 and delay_seconds > 0:
                    sleeper(delay_seconds)
                try:
                    parent_payload = fetcher(parent_api_url)
                    requests_made += 1
                except (urllib.error.URLError, TimeoutError, ValueError) as exc:
                    requests_made += 1
                    errors.append({"tweet_id": parent_id, "api_url": parent_api_url, "error": str(exc)})
                    break
                if not _is_valid_fxtwitter_tweet_payload(parent_payload):
                    msg = str(
                        (parent_payload or {}).get("message")
                        if isinstance(parent_payload, dict)
                        else "Invalid fxtwitter parent response"
                    )
                    errors.append({"tweet_id": parent_id, "api_url": parent_api_url, "error": msg})
                    break
                _append_jsonl(out_jsonl, parent_payload)
                already_fetched.add(parent_id)
                parents_fetched += 1
                curr_tweet = parent_payload["tweet"]
                depth += 1

    return {
        "ok": len(errors) == 0,
        "exit_code": 0 if not errors else 1,
        "total_urls": len(targets),
        "skipped_existing": len(targets) - len(pending),
        "fetched": fetched_count,
        "parents_fetched": parents_fetched,
        "errors": errors,
        "out_jsonl": str(out_jsonl),
    }


def sync_profile_fxtwitter(
    *,
    handle: str = "zksrzkshmr",
    config_path: Optional[Path] = None,
    dry_run: bool = False,
    fetcher: Callable[[str], dict[str, Any]] = _default_fxtwitter_fetch,
) -> dict[str, Any]:
    """Sync live public X profile snapshot counts into `config/persona.json` via `api.fxtwitter.com`."""
    clean_handle = handle.strip().lstrip("@") or "zksrzkshmr"
    cfg_path = config_path or (Path(__file__).resolve().parents[2] / "config" / "persona.json")
    api_url = f"https://api.fxtwitter.com/{clean_handle}"

    if dry_run:
        return {
            "ok": True,
            "exit_code": 0,
            "dry_run": True,
            "handle": clean_handle,
            "api_url": api_url,
            "config_path": str(cfg_path),
        }

    try:
        payload = fetcher(api_url)
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        return {"ok": False, "exit_code": 1, "api_url": api_url, "error": str(exc)}

    if not isinstance(payload, dict) or payload.get("code") != 200 or not isinstance(payload.get("user"), dict):
        return {
            "ok": False,
            "exit_code": 1,
            "api_url": api_url,
            "error": f"Unexpected fxtwitter profile payload for @{clean_handle}.",
        }

    user = payload["user"]
    cfg = load_persona_config(cfg_path)
    persona = dict(cfg.get("persona") or {})

    persona["handle"] = str(user.get("screen_name") or clean_handle).strip().lstrip("@")
    if user.get("id"):
        persona["user_id"] = str(user["id"])
    if user.get("url"):
        persona["profile_url"] = canonicalize_x_url(str(user["url"]), handle=persona["handle"])
    if isinstance(user.get("location"), str) and user["location"].strip():
        persona["location"] = user["location"].strip()
    if isinstance(user.get("description"), str) and user["description"].strip():
        persona["bio"] = user["description"].strip()
    persona["snapshot_date"] = dt.datetime.now(dt.timezone.utc).date().isoformat()
    if user.get("tweets") is not None:
        persona["snapshot_tweet_count"] = int(user["tweets"])
    if user.get("followers") is not None:
        persona["snapshot_followers"] = int(user["followers"])

    cfg["persona"] = persona
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = cfg_path.with_suffix(".tmp")
    with tmp_path.open("w", encoding="utf-8") as fh:
        json.dump(cfg, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    tmp_path.replace(cfg_path)

    return {
        "ok": True,
        "exit_code": 0,
        "dry_run": False,
        "api_url": api_url,
        "config_path": str(cfg_path),
        "persona": persona,
    }
