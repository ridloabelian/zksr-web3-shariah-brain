# zksr-web3-shariah-brain

> Distilled Web3 Shariah Second Brain, Agent-Reach X thread reconstruction pipeline, offline FTS5/BM25 search engine, and interactive 12-rule Shariah opportunity auditor (`v0.2.0`) — inspired by [`@zksrzkshmr`](https://x.com/zksrzkshmr).

[![CI](https://github.com/ridloabelian/zksr-web3-shariah-brain/actions/workflows/ci.yml/badge.svg)](https://github.com/ridloabelian/zksr-web3-shariah-brain/actions/workflows/ci.yml)
[![Live Portal](https://img.shields.io/badge/Portal-GitHub_Pages-10b981.svg)](https://ridloabelian.github.io/zksr-web3-shariah-brain/)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-blue.svg)](https://www.python.org/)
[![Zero Deps](https://img.shields.io/badge/Runtime_Deps-0_(Stdlib_Only)-emerald.svg)](#architecture)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](./LICENSE)

---

## Corpus Status (Transparent Disclosure)

- **Target Persona:** `@zksrzkshmr` (X User ID `981599265918091264`, Sumedang, Jawa Barat; ENS: `zksrzkshmr.base.eth` / `zksr.eth`; verified live snapshot on `2026-12-06`: `6,455` tweets, `45,511` followers).
- **Current Public Repo Status:** `awaiting_agent_reach_ingest` (`0` ingested tweets).
- **Interactive Web Portal & Auditor:** [`https://ridloabelian.github.io/zksr-web3-shariah-brain/`](https://ridloabelian.github.io/zksr-web3-shariah-brain/) (served from `docs/index.html` with zero external CDN — includes the **12-Rule Shariah & Risk Auditor** ready to run offline in-browser).
- Because X timelines require an authenticated browser session, this repository intentionally ships **zero fabricated tweets or quotes**. Run [the MacBook Agent-Reach Runbook](./docs/MACBOOK_AGENT_REACH_RUNBOOK.md) on a workstation with Chrome, or collect curated public X status URLs (`--follow-parents`) via `api.fxtwitter.com` (`Rp 0`).

---

## Architecture

```mermaid
flowchart LR
    X["X Timeline & Replies (@zksrzkshmr)"] -->|"Agent-Reach opencli + Chrome (MacBook)"| Raw["Private Raw Archive (gitignored data/raw/)"]
    URLs["Public Status / X Article URLs"] -->|"api.fxtwitter.com (Rp 0)"| Raw
    Raw -->|"parsers.py + classifier.py"| Threads["Thread Reconstruction & Noise Filter"]
    Threads -->|"distiller.py (<= 160 char excerpts)"| Public["Public Playbook (playbook/ + docs/index.html)"]
    Threads -->|"storage.py (SQLite FTS5)"| LocalDB["Local Index (gitignored data/index/brain.sqlite)"]
    Public -->|"Okapi BM25 fallback + 12 rules"| Auditor["zksr-brain search & audit-opportunity"]
    LocalDB --> Auditor
```

---

## Public vs. Private Hygiene Boundary

| Layer | Location | Committed to Public GitHub? | Purpose |
| :--- | :--- | :---: | :--- |
| Raw tweets & replies | `data/raw/*.jsonl` | **No** (`.gitignore` + `hygiene-check`) | Copyright safety & privacy |
| Checkpoints & local FTS5 | `data/checkpoints/`, `data/index/*.sqlite` | **No** | Resumable runs & fast local full-text search |
| Distilled Playbook | [`playbook/INDEX.md`](./playbook/INDEX.md), [`playbook/EVIDENCE_MATRIX.md`](./playbook/EVIDENCE_MATRIX.md), [`playbook/cards.json`](./playbook/cards.json), [`playbook/domains/`](./playbook/domains/) | **Yes** | Synthesized takeaways, Shariah flags, `<= 160` char reference excerpts, canonical X URLs |
| Static Offline Portal | [`docs/index.html`](./docs/index.html) | **Yes** | Zero-CDN searchable HTML portal (GitHub Pages ready) |

---

## 6 Web3 Shariah Domains

1. [`shariah-screening`](./playbook/domains/shariah-screening.md) — Zero-riba, zero-gharar, zero-maysir screening & akad taxonomy (`ujrah`, `musyarakah`, `sarf`).
2. [`defi-halal-yield`](./playbook/domains/defi-halal-yield.md) — Spot DEX LP fee (`ujrah`), non-debt yield mechanisms, and RWA cashflows.
3. [`arbitrage-execution`](./playbook/domains/arbitrage-execution.md) — Spot cross-venue spreads, gas/bridge break-even math, and slippage controls.
4. [`airdrop-testnet-alpha`](./playbook/domains/airdrop-testnet-alpha.md) — Sybil-safe participation, tx cost budgeting, and burner-wallet workflows.
5. [`onchain-research-risk`](./playbook/domains/onchain-research-risk.md) — Contract audit checks, tokenomics unlocks, approval revocation, and depeg defenses.
6. [`market-cycle-mindset`](./playbook/domains/market-cycle-mindset.md) — Cold-money discipline, `<= 10%` position sizing, and drawdown management.

---

## 12-Rule Pre-Execution Shariah & Risk Auditor

| Rule ID | Category | Check |
| :--- | :--- | :--- |
| `SH-01` | Shariah | Zero-Riba Lending & Borrowing (blocks Aave/Compound debt lending, fixed-APY loans) |
| `SH-02` | Shariah | Zero-Leverage & Derivatives (blocks perpetuals, futures, margin, `2x–100x` leverage) |
| `SH-03` | Shariah | Zero-Maysir & Betting (blocks prediction betting markets, casino/lottery mechanics) |
| `SH-04` | Shariah | Halal Yield Provenance (`ujrah`, `musyarakah`, spot trading fees vs. opaque/ponzi yield) |
| `SH-05` | Shariah | Token Utility & Gharar Screening (blocks blind memecoin gambling; checks asset utility) |
| `RK-01` | Risk | Net Edge After Gas, Bridge & Slippage Math |
| `RK-02` | Risk | Wallet Isolation & Approval Hygiene |
| `RK-03` | Risk | Position Sizing (`<= 10%`) & Cold-Money Discipline |
| `RK-04` | Risk | Stablecoin Backing & Depeg Risk |
| `RK-05` | Risk | Tokenomics & Unlock Dilution Check |
| `RK-06` | Risk | Smart Contract Audit & Admin Key / Rug Risk |
| `EV-01` | Evidence | Grounding in Distilled Playbook Cards (`FTS5` / `Okapi BM25`) |

---

## Quickstart (Zero Runtime Dependencies, Python 3.10+)

```bash
# Inspect corpus, checkpoint, FTS5 index & hygiene readiness
PYTHONPATH=src python3 -m zksr_brain status --json

# Sync public X profile snapshot counts via api.fxtwitter.com (Rp 0, no login)
PYTHONPATH=src python3 -m zksr_brain sync-profile --handle zksrzkshmr

# Preview Agent-Reach collection windows without executing anything
PYTHONPATH=src python3 -m zksr_brain collect-reach --handle zksrzkshmr --since 2026-01-01 --until 2026-12-06 --window-days 30 --dry-run

# Collect individual public X status URLs / Articles and chase parent reply chains (Rp 0)
PYTHONPATH=src python3 -m zksr_brain collect-urls --url "https://x.com/zksrzkshmr/status/<id>" --follow-parents

# Build distilled playbooks, local FTS5 database, and interactive offline HTML portal
PYTHONPATH=src python3 -m zksr_brain build --raw-dir data/raw --out-dir playbook --db data/index/brain.sqlite --portal docs/index.html --allow-empty

# Search PlaybookCards (uses FTS5 locally, or Okapi BM25 fallback over playbook/cards.json)
PYTHONPATH=src python3 -m zksr_brain search "spot dex ujrah"

# Run the 12-rule Shariah & risk pre-execution audit (text, json, or markdown)
PYTHONPATH=src python3 -m zksr_brain audit-opportunity "Deposit USDC ke pool lending Aave lalu pinjam ETH dengan leverage 5x" --format markdown

# Verify public repository hygiene (no raw dumps, cookies, secrets, or >160 char excerpts)
PYTHONPATH=src python3 -m zksr_brain hygiene-check --repo .

# Run full test suite & skill validation
PYTHONPATH=src python3 -m unittest discover -s tests -v && python3 scripts/validate_skills.py
```

---

## Workstation Ingestion & Agent Skill

- **MacBook / Mac Mini Runbook:** [`docs/MACBOOK_AGENT_REACH_RUNBOOK.md`](./docs/MACBOOK_AGENT_REACH_RUNBOOK.md)
- **Agent Skill:** [`skills/web3-shariah-playbook/SKILL.md`](./skills/web3-shariah-playbook/SKILL.md)
