# MacBook / Mac Mini Agent-Reach Ingestion Runbook

This guide explains how to collect `@zksrzkshmr` tweets and reply threads safely on a workstation with Chrome (**MacBook or Mac Mini**), build the local SQLite FTS5 index, and push **distilled-only updates** to GitHub.

---

## 1. Prerequisites & Red Lines (Read First)

- **Workstation requirement:** Agent-Reach's `twitter` channel relies on `opencli` + Chrome (do **not** run interactive X login on a headless VPS).
- **Dedicated alt-account recommended:** Agent-Reach (`README.md`) strongly recommends logging into a secondary/alt X account inside its isolated browser profile rather than exposing your primary X account to automated reads.
- **Read-only boundary:** Never post, reply, like, or DM. Never dump cookies, `.env`, `auth_token`, `ct0`, or raw `.jsonl` archives into git.
- **Stop rules (zero retry loops):**
  - If `zksr-brain collect-reach` exits with code **`42`** (`RATE_LIMITED`), wait until `retry_after_seconds` expires before resuming from the saved checkpoint (`data/checkpoints/collect_state.json`).
  - If it exits with code **`43`** (`PLATFORM_BLOCKED`, `NEED_LOGIN`, `NEED_SETUP`, or `BUSY`), stop immediately and resolve the verification or login manually in the official browser window.

---

## 2. One-Time Workstation Setup

```bash
# 1. Clone this repository and install in editable mode (zero third-party runtime deps)
git clone https://github.com/ridloabelian/zksr-web3-shariah-brain.git
cd zksr-web3-shariah-brain
pip3 install -e .

# 2. Verify Agent-Reach and enable the Twitter/X channel
agent-reach doctor --text
agent-reach add twitter

# 3. Log in manually using a dedicated alt X account (only if no valid session exists)
agent-reach login twitter
agent-reach check twitter --text
```

---

## 3. Resumable Collection (`collect-reach`)

Always preview the exact planned commands with `--dry-run` first:

```bash
zksr-brain collect-reach \
  --handle zksrzkshmr \
  --since 2024-01-01 \
  --until 2026-12-04 \
  --window-days 30 \
  --max-per-window 100 \
  --delay-seconds 12 \
  --dry-run
```

Execute bounded collection (timeline + 30-day search windows + thread replies):

```bash
zksr-brain collect-reach \
  --handle zksrzkshmr \
  --since 2024-01-01 \
  --until 2026-12-04 \
  --window-days 30 \
  --max-per-window 100 \
  --delay-seconds 12 \
  --fetch-threads \
  --max-threads 50
```

- Raw JSONL envelopes are appended strictly under gitignored `data/raw/`.
- Progress is checkpointed after every window/thread under gitignored `data/checkpoints/collect_state.json`. Re-running the same command resumes cleanly from where it stopped.

### Optional Supplement: Curated Public X Status / X Article URLs (`Rp 0`, No Login)

For specific high-value thread URLs or long-form X Articles, either create a plain list (`data/raw/curated_urls.txt`, one URL per line) or pass `--url` directly, and optionally enable `--follow-parents` to fetch parent tweets in reply chains automatically:

```bash
zksr-brain collect-urls --urls-file data/raw/curated_urls.txt --out data/raw/fxtwitter_urls.jsonl --follow-parents
zksr-brain collect-urls --url "https://x.com/zksrzkshmr/status/<id>" --follow-parents --max-parent-depth 10
```

---

## 4. Build Playbook, FTS5 Search Index & Offline Portal

```bash
zksr-brain build \
  --raw-dir data/raw \
  --out-dir playbook \
  --db data/index/brain.sqlite \
  --portal docs/index.html
```

Test local queries and pre-execution Shariah audit:

```bash
zksr-brain search "arbitrase spot dex ujrah"
zksr-brain audit-opportunity "Spot DEX LP fee ujrah USDC/PAXG setelah hitung gas dan slippage, wallet terpisah, modal dingin 5%"
```

---

## 5. Hygiene Gate & Public Git Push

Before staging or pushing **anything**, inspect status and verify that raw archives, cookies, SQLite databases, and oversized excerpts are excluded:

```bash
zksr-brain status --json
zksr-brain hygiene-check --repo .
git status
```

Only `playbook/` (`INDEX.md`, `EVIDENCE_MATRIX.md`, `cards.json`, `domains/*.md`) and `docs/index.html` should show as modified. Then commit and push:

```bash
git add playbook/ docs/index.html
git commit -m "docs(playbook): update distilled Web3 Shariah cards from Agent-Reach ingest"
git push origin main
```
