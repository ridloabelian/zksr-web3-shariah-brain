"""Deterministic 12-rule Web3 Shariah and risk pre-execution opportunity auditor."""

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Optional

from zksr_brain.models import AuditReport, AuditRuleResult
from zksr_brain.storage import search_brain
from zksr_brain.text_rules import find_unnegated_matches

_RIBA_PATTERNS = [
    r"\baave\b",
    r"\bcompound\b",
    r"\bborrow(?:ing|ed)?\b",
    r"\blending\b",
    r"\blend\b",
    r"\bpinjam(?:an)?\b",
    r"\bbunga\b",
    r"\binterest(?:\s+rate|\s+yield)?\b",
    r"\bloan\b",
    r"\butang\b",
    r"\bhutang\b",
    r"\bfixed\s+apy\b",
    r"\bapy\s+tetap\b",
    r"\briba\b",
    r"\bcdp\b",
    r"\bkredit\b",
]

_LEVERAGE_PATTERNS = [
    r"\bleverage\b",
    r"\bperp(?:etual)?s?\b",
    r"\bfutures?\b",
    r"\bmargin\b",
    r"\bshort\s*sell(?:ing)?\b",
    r"\bshorting\b",
    r"\b(?:[2-9]|[1-9]\d+)x\b",
    r"\bhyperliquid\b",
    r"\bgmx\b",
    r"\bdydx\b",
    r"\bfunding\s+rate\b",
    r"\bliquidation\b",
    r"\blikuidasi\b",
]

_MAYSIR_PATTERNS = [
    r"\bpolymarket\b",
    r"\bbetting\b",
    r"\btaruhan\b",
    r"\bjudi\b",
    r"\bcasino\b",
    r"\blottery\b",
    r"\bundian\b",
    r"\bprediction\s+market\b",
    r"\bbinary\s+option\b",
    r"\bgambl(?:e|ing)\b",
    r"\bmaysir\b",
    r"\bmaisir\b",
]

_OPAQUE_YIELD_PATTERNS = [
    r"\bponzi\b",
    r"\bguaranteed\s+return\b",
    r"\bpasti\s+profit\b",
    r"\bauto\s+cuan\b",
    r"\bblack[-\s]?box\s+vault\b",
    r"\bopaque\s+yield\b",
]

_HALAL_PROVENANCE_PATTERNS = [
    r"\bujrah\b",
    r"\bmusyarakah\b",
    r"\bmudharabah\b",
    r"\bwakalah\b",
    r"\bsarf\b",
    r"\bspot\s+fee\b",
    r"\bdex\s+fee\b",
    r"\blp\s+fee\b",
    r"\bfee\s+ujrah\b",
    r"\btrading\s+fee\b",
    r"\breal\s+yield\b",
    r"\bairdrop\b",
    r"\btestnet\b",
    r"\barbitrase\b",
    r"\barbitrage\b",
    r"\bspread\b",
]

_MEME_SPECULATION_PATTERNS = [
    r"\bmemecoin\b",
    r"\bmeme\s+coin\b",
    r"\bpump\.?fun\b",
    r"\bshitcoin\b",
    r"\bdegen\b",
    r"\bsnipe\b",
    r"\bape\s+in\b",
    r"\bmicin\b",
]

_HIGH_ALLOC_PCT_RE = re.compile(r"\b(\d+(?:\.\d+)?)\s*%")

_NON_ALLOC_PCT_CTX_RE = re.compile(
    r"\b(?:apr|apy|yield|return|roi|fee|fees|slippage|spread|gas|unlock|vesting|float|"
    r"circulating|supply|inflasi|inflation|drawdown|diskon|discount|tax|pajak|emisi|"
    r"emission|tvl|volume|dominance|probabilitas|probability|win\s*rate|il|impermanent\s+loss)\b",
    re.IGNORECASE,
)

_ALLOC_PCT_CTX_RE = re.compile(
    r"\b(?:alokasi|allocation|sizing|position|posisi|modal|capital|porto|portfolio|"
    r"portofolio|saldo|balance|dana|ekuitas|equity|nav|aum|maks(?:imal)?|max|cap|"
    r"uang\s+panas|hot\s+money|modal\s+dingin|cold\s+money|pakai|gunakan|taruh|masuk|"
    r"deploy|invest|risk\s+cap)\b",
    re.IGNORECASE,
)

_CLAUSE_SEP_LEFT_RE = re.compile(r"[,.;!?\n]")
_CLAUSE_SEP_RIGHT_RE = re.compile(r"[,.;!?\n]")


def _has_any(text: str, patterns: list[str]) -> list[str]:
    """Return matched tokens regardless of negation."""
    hits: list[str] = []
    seen_lower: set[str] = set()
    for pat in patterns:
        for m in re.finditer(pat, text, flags=re.IGNORECASE):
            token = m.group(0).strip()
            low = token.lower()
            if low not in seen_lower:
                seen_lower.add(low)
                hits.append(token)
    return hits


def _nearest_ctx_distance(left: str, right: str, pattern: re.Pattern[str]) -> float:
    """Return minimum character distance from match edges to `pattern` in `left`/`right`."""
    best = math.inf
    for m in pattern.finditer(left):
        dist = len(left) - m.end()
        if dist < best:
            best = dist
    for m in pattern.finditer(right):
        dist = m.start()
        if dist < best:
            best = dist
    return best


def _extract_allocation_percentages(text: str) -> tuple[list[float], list[float], bool]:
    """Classify `%` literals into `(oversized_pcts, bounded_pcts, has_non_finite)` skipping APR/fee/unlock %."""
    oversized: list[float] = []
    bounded: list[float] = []
    has_non_finite = False

    for match in _HIGH_ALLOC_PCT_RE.finditer(text):
        raw_left = text[max(0, match.start() - 28) : match.start()]
        last_sep = None
        for sep in _CLAUSE_SEP_LEFT_RE.finditer(raw_left):
            last_sep = sep
        left_ctx = raw_left[last_sep.end() :] if last_sep else raw_left

        raw_right = text[match.end() : min(len(text), match.end() + 28)]
        first_sep = _CLAUSE_SEP_RIGHT_RE.search(raw_right)
        right_ctx = raw_right[: first_sep.start()] if first_sep else raw_right

        dist_non_alloc = _nearest_ctx_distance(left_ctx, right_ctx, _NON_ALLOC_PCT_CTX_RE)
        dist_alloc = _nearest_ctx_distance(left_ctx, right_ctx, _ALLOC_PCT_CTX_RE)

        if math.isfinite(dist_non_alloc) and dist_non_alloc <= dist_alloc:
            continue

        val = float(match.group(1))
        if not math.isfinite(val):
            has_non_finite = True
        elif val > 10.0:
            oversized.append(val)
        elif val > 0.0:
            bounded.append(val)

    return oversized, bounded, has_non_finite


def _count_ingested_cards(db_path: Optional[Path], cards_json: Optional[Path]) -> int:
    """Determine how many PlaybookCards exist across local index or public cards.json."""
    if cards_json is not None and cards_json.exists():
        try:
            doc = json.loads(cards_json.read_text(encoding="utf-8"))
            cards = doc.get("cards") if isinstance(doc, dict) else []
            if isinstance(cards, list) and len(cards) > 0:
                return len(cards)
        except (json.JSONDecodeError, OSError):
            pass
    if db_path is not None and db_path.exists():
        import sqlite3

        try:
            con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
            row = con.execute("SELECT COUNT(*) FROM playbook_cards").fetchone()
            con.close()
            return int(row[0]) if row else 0
        except sqlite3.Error:
            return 0
    return 0


def audit_opportunity(
    proposal_text: str,
    *,
    db_path: Optional[Path] = Path("data/index/brain.sqlite"),
    cards_json: Optional[Path] = Path("playbook/cards.json"),
) -> AuditReport:
    """Evaluate a Web3 opportunity or trade plan against 12 deterministic Shariah & risk rules."""
    text = (proposal_text or "").strip()
    if not text:
        raise ValueError("proposal_text must not be empty")

    rules: list[AuditRuleResult] = []

    # SH-01: Zero-Riba Lending / Borrowing Check
    riba_hits = find_unnegated_matches(text, _RIBA_PATTERNS)
    rules.append(
        AuditRuleResult(
            rule_id="SH-01",
            category="Shariah",
            name="Zero-Riba Lending & Borrowing Check",
            status="FAIL" if riba_hits else "PASS",
            severity="SHARIAH",
            reason=(
                f"Detected interest-bearing debt/lending mechanics: {', '.join(riba_hits)}."
                if riba_hits
                else "No interest-bearing lending or borrowing triggers detected."
            ),
            matched_terms=riba_hits,
            reference="AAOIFI SS No. 21 / DSN-MUI Fatwa No. 1/2004 (Zero Riba)",
        )
    )

    # SH-02: Zero-Leverage / Perpetuals / Margin Derivatives Check
    lev_hits = find_unnegated_matches(text, _LEVERAGE_PATTERNS)
    rules.append(
        AuditRuleResult(
            rule_id="SH-02",
            category="Shariah",
            name="Zero-Leverage & Derivatives Check",
            status="FAIL" if lev_hits else "PASS",
            severity="SHARIAH",
            reason=(
                f"Detected leverage, margin, or perpetual derivatives exposure: {', '.join(lev_hits)}."
                if lev_hits
                else "No leverage, margin, or perpetual derivative triggers detected."
            ),
            matched_terms=lev_hits,
            reference="AAOIFI SS No. 20 / DSN-MUI (Zero Margin & Derivatives)",
        )
    )

    # SH-03: Zero-Maysir / Prediction Betting / Gambling Check
    maysir_hits = find_unnegated_matches(text, _MAYSIR_PATTERNS)
    rules.append(
        AuditRuleResult(
            rule_id="SH-03",
            category="Shariah",
            name="Zero-Maysir & Betting Check",
            status="FAIL" if maysir_hits else "PASS",
            severity="SHARIAH",
            reason=(
                f"Detected zero-sum wagering or gambling mechanics: {', '.join(maysir_hits)}."
                if maysir_hits
                else "No maysir, lottery, or prediction-betting triggers detected."
            ),
            matched_terms=maysir_hits,
            reference="QS Al-Ma'idah:90 / DSN-MUI (Zero Maysir & Wagering)",
        )
    )

    # SH-04: Halal Yield Provenance (Ujrah / Musyarakah / Spot Fee) Check
    opaque_hits = find_unnegated_matches(text, _OPAQUE_YIELD_PATTERNS)
    halal_hits = _has_any(text, _HALAL_PROVENANCE_PATTERNS)
    yield_claim = _has_any(
        text, [r"\byield\b", r"\bapy\b", r"\bapr\b", r"\bstaking\b", r"\bfarm(?:ing)?\b", r"\bcuan\b"]
    )
    if opaque_hits:
        sh04_status = "FAIL"
        sh04_reason = f"Detected opaque or guaranteed-return yield claim: {', '.join(opaque_hits)}."
        sh04_terms = opaque_hits
    elif halal_hits:
        sh04_status = "PASS"
        sh04_reason = f"Yield/return mechanism grounded in non-debt economic activity ({', '.join(halal_hits)})."
        sh04_terms = halal_hits
    elif yield_claim:
        sh04_status = "CAUTION"
        sh04_reason = "Yield/farming mentioned without explicit ujrah/musyarakah/spot-fee provenance."
        sh04_terms = yield_claim
    else:
        sh04_status = "PASS"
        sh04_reason = "No unverified yield provenance issue detected."
        sh04_terms = []
    rules.append(
        AuditRuleResult(
            rule_id="SH-04",
            category="Shariah",
            name="Halal Yield Provenance Check",
            status=sh04_status,
            severity="SHARIAH",
            reason=sh04_reason,
            matched_terms=sh04_terms,
            reference="DSN-MUI Akad Ujrah & Musyarakah (Real Economic Provenance)",
        )
    )

    # SH-05: Token & Protocol Utility / Gharar Screening
    meme_hits = find_unnegated_matches(text, _MEME_SPECULATION_PATTERNS)
    screened_assets = _has_any(
        text,
        [r"\bbtc\b", r"\beth\b", r"\bweth\b", r"\busdc\b", r"\bpaxg\b", r"\bxaut\b", r"\bspot\b", r"\bdex\b", r"\brwa\b"],
    )
    if meme_hits:
        sh05_status = "FAIL"
        sh05_reason = f"Detected high-gharar meme/degen speculation triggers: {', '.join(meme_hits)}."
        sh05_terms = meme_hits
    elif screened_assets:
        sh05_status = "PASS"
        sh05_reason = f"References concrete spot/commodity/infrastructure assets ({', '.join(screened_assets)})."
        sh05_terms = screened_assets
    else:
        sh05_status = "CAUTION"
        sh05_reason = "Verify underlying asset halal screening (AAOIFI/DSN-MUI) and real utility before entry."
        sh05_terms = []
    rules.append(
        AuditRuleResult(
            rule_id="SH-05",
            category="Shariah",
            name="Token Utility & Gharar Screening",
            status=sh05_status,
            severity="SHARIAH",
            reason=sh05_reason,
            matched_terms=sh05_terms,
            reference="AAOIFI / DSN-MUI Crypto Screening (Utility & Zero Gharar)",
        )
    )

    # RK-01: Net Edge After Gas, Bridge & Slippage Math
    ignored_cost = find_unnegated_matches(
        text,
        [r"\btanpa\s+hitung\s+gas\b", r"\babaikan\s+(?:gas|slippage|fee)\b", r"\bignore\s+(?:gas|slippage|fees?)\b"],
    )
    cost_markers = _has_any(text, [r"\bgas\b", r"\bfee\b", r"\bslippage\b", r"\bbiaya\b", r"\bspread\b", r"\bbreak[-\s]?even\b"])
    exec_intent = _has_any(text, [r"\bdex\b", r"\bswap\b", r"\barbitras[ei]\b", r"\barbitrage\b", r"\bbridge\b", r"\blp\b", r"\bpool\b"])
    if ignored_cost:
        rk01_status, rk01_reason = "FAIL", "Plan explicitly ignores gas/slippage transaction costs."
    elif cost_markers:
        rk01_status, rk01_reason = "PASS", f"Execution cost factors accounted for ({', '.join(cost_markers)})."
    elif exec_intent:
        rk01_status, rk01_reason = "CAUTION", "On-chain execution plan should explicitly model gas, bridge fees, and slippage."
    else:
        rk01_status, rk01_reason = "PASS", "No unmodeled execution cost warning triggered."
    rules.append(
        AuditRuleResult(
            rule_id="RK-01",
            category="Risk",
            name="Net Edge After Gas, Bridge & Slippage",
            status=rk01_status,
            severity="RISK",
            reason=rk01_reason,
            matched_terms=ignored_cost or cost_markers,
            reference="Execution Microstructure (Net Edge After Gas, Bridge & Slippage)",
        )
    )

    # RK-02: Wallet Isolation & Approval Hygiene
    bad_wallet = find_unnegated_matches(
        text, [r"\bblind\s*sign\b", r"\bunlimited\s+approval\b", r"\bwallet\s+utama\b", r"\bmain\s+wallet\b"]
    )
    good_wallet = _has_any(
        text,
        [r"\bwallet\s+terpisah\b", r"\bisolated\s+wallet\b", r"\bburner\b", r"\bcold\s+wallet\b", r"\bmultisig\b", r"\brevoke\b", r"\bhardware\s+wallet\b"],
    )
    if bad_wallet:
        rk02_status, rk02_reason = "FAIL", f"Unsafe wallet/approval practice detected: {', '.join(bad_wallet)}."
    elif good_wallet:
        rk02_status, rk02_reason = "PASS", f"Wallet compartmentalization verified ({', '.join(good_wallet)})."
    else:
        rk02_status, rk02_reason = "CAUTION", "Specify isolated/burner wallet and capped ERC-20 approvals before signing."
    rules.append(
        AuditRuleResult(
            rule_id="RK-02",
            category="Risk",
            name="Wallet Isolation & Approval Hygiene",
            status=rk02_status,
            severity="RISK",
            reason=rk02_reason,
            matched_terms=bad_wallet or good_wallet,
            reference="On-Chain Security Hygiene (Burner Isolation & Capped Approvals)",
        )
    )

    # RK-03: Position Sizing & Capital Preservation
    reckless_size = find_unnegated_matches(
        text, [r"\ball[-\s]?in\b", r"\buang\s+panas\b", r"\bhot\s+money\b", r"\bpinjol\b"]
    )
    oversized_pcts, bounded_pcts, has_non_finite_pct = _extract_allocation_percentages(text)
    safe_size = _has_any(text, [r"\bmodal\s+dingin\b", r"\bcold\s+money\b", r"\bsizing\b", r"\bstop\s+loss\b", r"\brisk\s+cap\b"])

    if reckless_size or oversized_pcts or has_non_finite_pct:
        rk03_status = "FAIL"
        rk03_reason = (
            "Violates position sizing / cold-money rule (all-in, hot money, non-finite %, or >10% single allocation)."
        )
        rk03_terms = (
            list(reckless_size)
            + [f"{p:g}%" for p in oversized_pcts]
            + (["non-finite%"] if has_non_finite_pct else [])
        )
    elif safe_size or bounded_pcts:
        rk03_status = "PASS"
        rk03_reason = "Cold-money and <=10% position sizing discipline stated."
        rk03_terms = list(safe_size) + [f"{p:g}%" for p in bounded_pcts]
    else:
        rk03_status = "CAUTION"
        rk03_reason = "State explicit % portfolio allocation (<=10%) and cold-money boundary."
        rk03_terms = []
    rules.append(
        AuditRuleResult(
            rule_id="RK-03",
            category="Risk",
            name="Position Sizing & Cold-Money Discipline",
            status=rk03_status,
            severity="RISK",
            reason=rk03_reason,
            matched_terms=rk03_terms,
            reference="Capital Preservation Policy (Cold Money & <=10% Position Cap)",
        )
    )

    # RK-04: Stablecoin Backing & Depeg Risk
    algo_stable = find_unnegated_matches(
        text, [r"\balgo\s+stable\b", r"\balgorithmic\s+stablecoin\b", r"\bunbacked\s+stable\b"]
    )
    backed_stable = _has_any(
        text,
        [
            r"\busdc\b",
            r"\bpaxg\b",
            r"\bxaut\b",
            r"\bpyusd\b",
            r"\bmitigasi\s+depeg\b",
            r"\bcek\s+depeg\b",
            r"\bdepeg\s+(?:check|defense|contingency|mitigation)\b",
            r"\baudited\s+reserve\b",
        ],
    )
    unverified_stable = _has_any(text, [r"\busdt\b", r"\bdai\b", r"\busde\b", r"\bstablecoin\b"])
    depeg_warning = _has_any(text, [r"\bdepeg\b"])
    if algo_stable:
        rk04_status, rk04_reason = "FAIL", f"High-risk algorithmic/unbacked stablecoin detected: {', '.join(algo_stable)}."
        rk04_terms = algo_stable
    elif backed_stable:
        rk04_status, rk04_reason = "PASS", f"Uses reserved/commodity-backed stable assets or depeg check ({', '.join(backed_stable)})."
        rk04_terms = backed_stable
    elif unverified_stable or depeg_warning:
        rk04_status, rk04_reason = "CAUTION", "Verify stablecoin reserve backing, blacklist risk, and depeg contingency."
        rk04_terms = list(dict.fromkeys([*unverified_stable, *depeg_warning]))
    else:
        rk04_status, rk04_reason = "PASS", "No unbacked stablecoin risk triggered."
        rk04_terms = []
    rules.append(
        AuditRuleResult(
            rule_id="RK-04",
            category="Risk",
            name="Stablecoin Backing & Depeg Risk",
            status=rk04_status,
            severity="RISK",
            reason=rk04_reason,
            matched_terms=rk04_terms,
            reference="Stablecoin Reserve & Depeg Contingency Standard",
        )
    )

    # RK-05: Tokenomics & Unlock Dilution Check
    dilution_risk = _has_any(text, [r"\bhigh\s+fdv\b", r"\blow\s+float\b", r"\bcliff\s+unlock\b"])
    tokenomics_checked = _has_any(
        text,
        [r"\btokenomics\b", r"\bunlock\b", r"\bvesting\b", r"\bfdv\b", r"\bmcap\b", r"\bbtc\b", r"\beth\b", r"\busdc\b", r"\bpaxg\b"],
    )
    if dilution_risk:
        rk05_status, rk05_reason = "CAUTION", f"Token unlock / low-float dilution risk flagged: {', '.join(dilution_risk)}."
    elif tokenomics_checked:
        rk05_status, rk05_reason = "PASS", "Tokenomics or mature non-dilutive asset class referenced."
    else:
        rk05_status, rk05_reason = "CAUTION", "Inspect FDV, circulating float, and upcoming unlock schedule before holding."
    rules.append(
        AuditRuleResult(
            rule_id="RK-05",
            category="Risk",
            name="Tokenomics & Unlock Dilution Check",
            status=rk05_status,
            severity="RISK",
            reason=rk05_reason,
            matched_terms=dilution_risk or tokenomics_checked,
            reference="Tokenomics Dilution & Unlock Schedule Check",
        )
    )

    # RK-06: Smart Contract Audit & Admin Key / Rug Risk
    rug_risk = find_unnegated_matches(
        text, [r"\bunaudited\b", r"\btanpa\s+audit\b", r"\bunverified\s+contract\b", r"\brug\b", r"\bhoneypot\b"]
    )
    audit_ok = _has_any(
        text, [r"\baudited\b", r"\baudit\b", r"\bmultisig\b", r"\btimelock\b", r"\bverified\s+contract\b", r"\bbasescan\b", r"\betherscan\b"]
    )
    if rug_risk:
        rk06_status, rk06_reason = "FAIL", f"Smart contract security hazard flagged: {', '.join(rug_risk)}."
    elif audit_ok:
        rk06_status, rk06_reason = "PASS", f"Security / contract verification criteria mentioned ({', '.join(audit_ok)})."
    else:
        rk06_status, rk06_reason = "CAUTION", "Verify smart contract source, external audit report, and multisig/timelock governance."
    rules.append(
        AuditRuleResult(
            rule_id="RK-06",
            category="Risk",
            name="Smart Contract Audit & Admin Key Check",
            status=rk06_status,
            severity="RISK",
            reason=rk06_reason,
            matched_terms=rug_risk or audit_ok,
            reference="Smart Contract Audit, Multisig & Timelock Verification",
        )
    )

    # EV-01: Playbook Evidence Grounding
    total_cards = _count_ingested_cards(db_path, cards_json)
    hits = search_brain(
        text,
        db_path=db_path,
        cards_json=cards_json,
        exclude_shariah_flags=False,
        limit=3,
    )
    if total_cards == 0:
        evidence_status = "no_ingested_cards_yet"
        ev_status = "CAUTION"
        ev_reason = (
            "0 distilled Playbook Cards ingested yet (corpus awaiting MacBook Agent-Reach ingest); "
            "verdict relies on deterministic 12-rule Shariah & risk guardrails."
        )
    elif hits:
        evidence_status = "grounded_in_playbook"
        ev_status = "PASS"
        ev_reason = f"Matched {len(hits)} distilled Playbook Card(s): {', '.join(str(h['card_id']) for h in hits)}."
    else:
        evidence_status = "no_matching_cards"
        ev_status = "CAUTION"
        ev_reason = f"{total_cards} Playbook Card(s) indexed, but none matched this query directly."
    rules.append(
        AuditRuleResult(
            rule_id="EV-01",
            category="Evidence",
            name="Playbook Evidence Grounding",
            status=ev_status,
            severity="EVIDENCE",
            reason=ev_reason,
            matched_terms=[str(h["card_id"]) for h in hits],
            reference="Playbook Evidence Grounding (FTS5 / Okapi BM25)",
        )
    )

    # Final verdict precedence: FAIL_SHARIAH > FAIL_RISK > CAUTION > PASS_PRECHECK
    if any(r.severity == "SHARIAH" and r.status == "FAIL" for r in rules):
        verdict = "FAIL_SHARIAH"
    elif any(r.severity == "RISK" and r.status == "FAIL" for r in rules):
        verdict = "FAIL_RISK"
    elif any(r.status == "CAUTION" for r in rules):
        verdict = "CAUTION"
    else:
        verdict = "PASS_PRECHECK"

    return AuditReport(
        proposal=text,
        verdict=verdict,
        evidence_status=evidence_status,
        rules=rules,
        matched_cards=hits,
    )


def format_audit_markdown(report: AuditReport) -> str:
    """Format an AuditReport as a structured Markdown summary table."""
    lines = [
        "# 12-Rule Web3 Shariah & Risk Audit Report",
        "",
        f"- **Verdict:** `{report.verdict}`",
        f"- **Evidence Status:** `{report.evidence_status}`",
        f"- **Proposal:** {report.proposal}",
        "",
        "| Rule ID | Severity | Status | Rule | Assessment | Reference |",
        "| :--- | :--- | :---: | :--- | :--- | :--- |",
    ]
    for rule in report.rules:
        terms_note = f" (`{', '.join(rule.matched_terms)}`)" if rule.matched_terms else ""
        reason_safe = f"{rule.reason}{terms_note}".replace("|", "\\|")
        ref_safe = (rule.reference or "—").replace("|", "\\|")
        lines.append(
            f"| `{rule.rule_id}` | {rule.severity} | **{rule.status}** | {rule.name} | {reason_safe} | {ref_safe} |"
        )
    if report.matched_cards:
        lines.extend(["", "## Matched Playbook Cards", ""])
        for card in report.matched_cards:
            lines.append(
                f"- **{card.get('card_id')}** ({card.get('backend')}, score={card.get('score')}): {card.get('title')}"
            )
    return "\n".join(lines)
