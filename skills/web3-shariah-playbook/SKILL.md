---
name: web3-shariah-playbook
description: >-
  Query the distilled @zksrzkshmr Web3 Shariah Second Brain and run deterministic
  12-rule Shariah and risk audits before executing DeFi, spot arbitrage, or
  airdrop opportunities.
---

# Web3 Shariah Playbook & Opportunity Auditor

Use this skill whenever the user wants to research halal Web3 strategies, search distilled insights from `@zksrzkshmr`, or audit a DeFi/arbitrage/airdrop plan before deploying capital.

## Core Guardrails

1. **Public Distilled-Only Hygiene:** Never copy raw `.jsonl` tweet archives, `.sqlite` files, cookies, or `.env` secrets into tracked directories (`playbook/`, `docs/`). Run `zksr-brain hygiene-check --repo .` before committing.
2. **Honest Evidence Grounding:** If `playbook/cards.json` has `0` ingested cards (`corpus_status: awaiting_agent_reach_ingest`), clearly state that no ingested tweets exist yet and rely transparently on the deterministic 12-rule Shariah & risk engine instead of inventing quotes.
3. **Cross-Check Fiqh & Dalil:** For formal contemporary fatwa or classical Islamic jurisprudence questions beyond heuristic screening, cross-check against `fiqh-muashir` and verify any cited Quran/Hadith texts with `dalil-guard`.
4. **Stop Rules on Ingestion:** Never retry `zksr-brain collect-reach` in a loop after exit code `42` (`RATE_LIMITED`) or `43` (`PLATFORM_BLOCKED`, `NEED_LOGIN`, `NEED_SETUP`, `BUSY`).

## Workflow

### 1. Search the Playbook

Query either the local SQLite FTS5 database or the public Okapi BM25 fallback (`playbook/cards.json`):

```bash
zksr-brain search "spot arbitrage gas slippage" --domain arbitrage-execution --exclude-shariah-flags
```

### 2. Audit a Proposed Web3 Opportunity

Always run the 12-rule deterministic auditor before recommending capital deployment:

```bash
zksr-brain audit-opportunity "<proposal text with asset, yield mechanism, gas/slippage, wallet setup, and allocation %>" --json
zksr-brain audit-opportunity --proposal-file plan.txt --format markdown
```

Interpretation:
- `FAIL_SHARIAH`: Hard stop — contains debt lending/borrowing (`SH-01`), leverage/perp/margin (`SH-02`), maysir/betting (`SH-03`), opaque/ponzi yield (`SH-04`), or meme/degen speculation (`SH-05`).
- `FAIL_RISK`: Hard stop — ignores transaction costs (`RK-01`), unsafe wallet approvals (`RK-02`), >10% sizing or hot money (`RK-03`), unbacked algo stablecoin (`RK-04`), or unaudited/rug risk (`RK-06`).
- `CAUTION`: Verify missing items (audit report, wallet isolation, tokenomics unlock schedule, or missing Playbook Card match) before executing.
- `PASS_PRECHECK`: Passes all deterministic Shariah, risk, and evidence checks.

### 3. Update & Verify After Workstation Ingest

Inspect repository status, sync live profile snapshot counts, or collect tweets on a Chrome-equipped MacBook/Mac Mini:

```bash
zksr-brain status --json
zksr-brain sync-profile --handle zksrzkshmr
zksr-brain collect-reach --handle zksrzkshmr --since 2026-01-01 --until 2026-12-06 --window-days 30 --dry-run
zksr-brain build --raw-dir data/raw --out-dir playbook --db data/index/brain.sqlite --portal docs/index.html
zksr-brain hygiene-check --repo .
```

To fetch individual public X status URLs or X Articles (and optionally chase parent threads) via `api.fxtwitter.com`:

```bash
zksr-brain collect-urls --urls-file data/raw/curated_urls.txt --out data/raw/fxtwitter_urls.jsonl --follow-parents
zksr-brain collect-urls --url "https://x.com/zksrzkshmr/status/<id>" --follow-parents
```
