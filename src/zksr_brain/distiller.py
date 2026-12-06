"""Copyright-safe knowledge distillation, Markdown playbooks, and standalone HTML portal builder."""

from __future__ import annotations

import html
import json
import re
from pathlib import Path
from typing import Any

from zksr_brain.models import PlaybookCard, ThreadBundle, ensure_finite

_WS_RE = re.compile(r"\s+")
_URL_RE = re.compile(r"https?://\S+")
_THREAD_PREFIX_RE = re.compile(r"^\d+/\s*")


def _cap_text(text: str, limit: int) -> str:
    """Normalize whitespace and cap text strictly at `<= limit` characters."""
    cleaned = _WS_RE.sub(" ", (text or "")).strip()
    if len(cleaned) <= limit:
        return cleaned
    if limit <= 3:
        return cleaned[:limit]
    sliced = cleaned[: limit - 3].rsplit(" ", 1)[0].strip()
    if not sliced:
        sliced = cleaned[: limit - 3]
    return f"{sliced}..."


def _strip_thread_prefix(text: str) -> str:
    """Remove leading thread numbering like `1/ ` or `2/ ` for distilled summaries."""
    return _THREAD_PREFIX_RE.sub("", (text or "").strip())


def _extract_title(bundle: ThreadBundle, domains_cfg: dict[str, Any]) -> str:
    """Build a concise distilled card title from lead clause and primary domain."""
    lead = next((t for t in bundle.author_tweets if not t.is_retweet and t.text), bundle.author_tweets[0])
    stripped = _strip_thread_prefix(_URL_RE.sub("", lead.text).strip())
    first_line = stripped.splitlines()[0] if stripped else ""
    first_clause = re.split(r"[.!?]\s+", first_line)[0].strip()
    if len(first_clause) >= 12:
        return _cap_text(first_clause, 84)
    if bundle.domains:
        dom_title = (domains_cfg.get(bundle.domains[0]) or {}).get("title") or bundle.domains[0]
        return _cap_text(f"{dom_title} ({bundle.published_at[:10] or bundle.root_tweet_id})", 84)
    return f"Thread {bundle.root_tweet_id}"


def _build_shariah_guidance(shariah_flags: list[str]) -> str:
    """Produce deterministic Shariah review guidance for a PlaybookCard."""
    if not shariah_flags:
        return (
            "No debt/leverage/maysir triggers detected in distilled author thesis. "
            "Still verify smart contract permissions, tokenomics, and akad before execution."
        )
    joined = ", ".join(shariah_flags)
    return (
        f"SHARIAH REVIEW REQUIRED ({joined}): Verify zero-riba, zero-leverage, and zero-maysir compliance; "
        "treat referenced mechanics strictly as risk warnings or analytical context until verified."
    )


def _extract_article_section_bullets(text: str, title: str) -> list[str]:
    """Split multi-paragraph/X Article posts into combined heading+body distilled bullets."""
    raw_paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    if not raw_paras:
        return []

    title_norm = _WS_RE.sub(" ", title.rstrip(".")).strip().lower()
    sections: list[str] = []
    idx = 0
    while idx < len(raw_paras):
        para = _WS_RE.sub(" ", raw_paras[idx]).strip()
        para_no_hash = para.lstrip("#").strip()
        if idx == 0 and title_norm and para_no_hash.lower().startswith(title_norm[:40]):
            idx += 1
            continue
        if para.startswith("## ") or para.startswith("# "):
            heading = para.lstrip("#").strip()
            if idx + 1 < len(raw_paras):
                nxt = _WS_RE.sub(" ", raw_paras[idx + 1]).strip()
                if not nxt.startswith("#"):
                    sections.append(f"{heading}: {nxt}")
                    idx += 2
                    continue
            sections.append(heading)
            idx += 1
            continue
        sections.append(para)
        idx += 1
    return sections


def _distill_takeaways(bundle: ThreadBundle, shariah_flags: list[str], title: str = "") -> list[str]:
    """Synthesize up to 4 copyright-safe distilled bullet takeaways from author posts."""
    bullets: list[str] = []
    seen: set[str] = set()
    non_rt = [t for t in bundle.author_tweets if not t.is_retweet and t.text]

    if len(non_rt) == 1 and (non_rt[0].has_article or "\n\n" in non_rt[0].text):
        cleaned_doc = _URL_RE.sub("", non_rt[0].text).strip()
        for sec in _extract_article_section_bullets(cleaned_doc, title):
            bullet = f"Author thesis: {_cap_text(_strip_thread_prefix(sec), 120)}"
            if bullet.lower() not in seen:
                seen.add(bullet.lower())
                bullets.append(bullet)
            if len(bullets) >= 3:
                break
    else:
        for tweet in non_rt[:3]:
            cleaned = _strip_thread_prefix(_URL_RE.sub("", tweet.text).strip())
            if not cleaned:
                continue
            bullet = f"Author thesis: {_cap_text(cleaned, 120)}"
            if bullet.lower() not in seen:
                seen.add(bullet.lower())
                bullets.append(bullet)

    if bundle.external_replies:
        bullets.append(
            f"Community context: {len(bundle.external_replies)} external reply item(s) isolated from core thesis."
        )
    if shariah_flags:
        bullets.append(f"Shariah guardrail flag(s): {', '.join(shariah_flags)}.")
    return bullets[:4]


def _distill_external_qa(bundle: ThreadBundle) -> list[str]:
    """Extract up to 3 short sanitized question prompts from external replies."""
    prompts: list[str] = []
    for reply in bundle.external_replies:
        cleaned = _URL_RE.sub("", reply.text).strip()
        if not cleaned:
            continue
        if "?" in cleaned or reply.in_reply_to_id:
            who = f"@{reply.author_handle}" if reply.author_handle else "Community"
            prompts.append(_cap_text(f"{who}: {cleaned}", 120))
        if len(prompts) >= 3:
            break
    return prompts


def distill_bundles(
    bundles: list[ThreadBundle],
    core_handle: str,
    persona_cfg: dict[str, Any] | None = None,
) -> list[PlaybookCard]:
    """Distill signal-only ThreadBundles into copyright-safe PlaybookCards."""
    domains_cfg = (persona_cfg or {}).get("domains") or {}
    signal_bundles = [b for b in bundles if b.is_signal]
    ordered = sorted(
        signal_bundles,
        key=lambda b: (-ensure_finite(b.signal_score, "signal_score"), b.published_at, b.conversation_id),
    )

    cards: list[PlaybookCard] = []
    for idx, bundle in enumerate(ordered, start=1):
        card_id = f"PLAY-{idx:03d}"
        non_rt = [t for t in bundle.author_tweets if not t.is_retweet and t.text]
        lead_text = non_rt[0].text if non_rt else (bundle.author_tweets[0].text if bundle.author_tweets else "")
        short_excerpt = _cap_text(_URL_RE.sub("", lead_text), 160)
        card_title = _extract_title(bundle, domains_cfg)

        dom_labels = [
            str((domains_cfg.get(d) or {}).get("title") or d)
            for d in bundle.domains
        ] or ["Unclassified Web3"]

        summary = (
            f"Distilled from @{core_handle} thread ({len(bundle.author_tweets)} author post(s), "
            f"{len(bundle.external_replies)} external reply(ies)) across {', '.join(dom_labels)}. "
            f"Signal score: {bundle.signal_score:.2f}/100."
        )
        if bundle.shariah_flags:
            summary += f" Triggered Shariah review flags: {', '.join(bundle.shariah_flags)}."

        source_urls = list(dict.fromkeys([bundle.root_url] + [t.url for t in bundle.author_tweets if t.url]))

        cards.append(
            PlaybookCard(
                card_id=card_id,
                title=card_title,
                conversation_id=bundle.conversation_id,
                published_at=bundle.published_at,
                domains=list(bundle.domains),
                summary=summary,
                key_takeaways=_distill_takeaways(bundle, bundle.shariah_flags, title=card_title),
                short_excerpt=short_excerpt,
                shariah_flags=list(bundle.shariah_flags),
                shariah_guidance=_build_shariah_guidance(bundle.shariah_flags),
                external_qa_prompts=_distill_external_qa(bundle),
                source_urls=source_urls,
                signal_score=ensure_finite(bundle.signal_score, "signal_score"),
            )
        )
    return cards


def _render_portal_html(
    cards: list[PlaybookCard],
    stats: dict[str, Any],
    persona_cfg: dict[str, Any],
) -> str:
    """Build a standalone offline HTML portal with Playbook Explorer and interactive 12-Rule Auditor."""
    persona = persona_cfg.get("persona") or {}
    domains_cfg = persona_cfg.get("domains") or {}

    payload = {
        "stats": stats,
        "persona": {
            "handle": persona.get("handle", "zksrzkshmr"),
            "user_id": persona.get("user_id", ""),
            "profile_url": persona.get("profile_url", "https://x.com/zksrzkshmr"),
            "snapshot_date": persona.get("snapshot_date", ""),
            "snapshot_tweet_count": persona.get("snapshot_tweet_count", 0),
            "snapshot_followers": persona.get("snapshot_followers", 0),
        },
        "domains": {k: v.get("title", k) for k, v in domains_cfg.items()},
        "cards": [c.to_dict() for c in cards],
    }
    # Prevent `</script>` inside embedded JSON from prematurely closing the script tag.
    safe_json = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")

    handle_escaped = html.escape(str(persona.get("handle", "zksrzkshmr")))
    status_escaped = html.escape(str(stats["corpus_status"]))
    snapshot_count = int(persona.get("snapshot_tweet_count", 0))
    snapshot_followers = int(persona.get("snapshot_followers", 0))
    snapshot_date = html.escape(str(persona.get("snapshot_date", "")))

    return f"""<!DOCTYPE html>
<html lang="id">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>@{handle_escaped} — Distilled Web3 Shariah Second Brain</title>
  <style>
    :root {{
      --bg: #0b1116;
      --panel: #131c24;
      --panel-alt: #0f171e;
      --border: #233240;
      --text: #e6edf3;
      --muted: #93a4b5;
      --accent: #10b981;
      --accent-soft: rgba(16, 185, 129, 0.14);
      --warn: #f59e0b;
      --warn-soft: rgba(245, 158, 11, 0.14);
      --danger: #ef4444;
      --danger-soft: rgba(239, 68, 68, 0.14);
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      font-family: ui-sans-serif, system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
      background: var(--bg);
      color: var(--text);
      line-height: 1.5;
    }}
    .wrap {{ max-width: 1100px; margin: 0 auto; padding: 28px 18px 64px; }}
    header {{
      border: 1px solid var(--border);
      background: var(--panel);
      border-radius: 12px;
      padding: 20px;
      margin-bottom: 16px;
    }}
    h1 {{ margin: 0 0 6px; font-size: 1.45rem; }}
    .sub {{ color: var(--muted); font-size: 0.94rem; margin: 0 0 12px; }}
    .stats {{ display: flex; flex-wrap: wrap; gap: 10px; }}
    .stat {{
      background: #0e161d;
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 6px 12px;
      font-size: 0.85rem;
    }}
    .tabs {{
      display: flex;
      gap: 10px;
      margin-bottom: 16px;
      flex-wrap: wrap;
    }}
    .tab-btn {{
      background: var(--panel);
      color: var(--text);
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 10px 16px;
      font-size: 0.92rem;
      font-weight: 600;
      cursor: pointer;
    }}
    .tab-btn.active {{
      border-color: var(--accent);
      background: var(--accent-soft);
      color: var(--accent);
    }}
    .tab-panel {{ display: none; }}
    .tab-panel.active {{ display: block; }}
    .controls {{
      display: flex;
      flex-wrap: wrap;
      gap: 10px;
      margin-bottom: 14px;
      align-items: center;
    }}
    input[type="search"], textarea {{
      width: 100%;
      background: var(--panel);
      color: var(--text);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 10px 12px;
      font-size: 0.95rem;
      font-family: inherit;
    }}
    input[type="search"] {{ flex: 1 1 280px; width: auto; }}
    textarea {{ min-height: 110px; resize: vertical; }}
    .pills {{ display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 18px; }}
    .pill, .btn {{
      background: var(--panel);
      color: var(--text);
      border: 1px solid var(--border);
      border-radius: 999px;
      padding: 6px 12px;
      font-size: 0.82rem;
      cursor: pointer;
    }}
    .btn {{ border-radius: 8px; font-weight: 600; padding: 8px 14px; }}
    .btn.primary {{
      background: var(--accent);
      color: #052e16;
      border-color: var(--accent);
    }}
    .pill.active {{ border-color: var(--accent); color: var(--accent); font-weight: 600; }}
    .card {{
      background: var(--panel);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 16px 18px;
      margin-bottom: 12px;
    }}
    .card h2 {{ margin: 0 0 6px; font-size: 1.05rem; }}
    .meta {{ color: var(--muted); font-size: 0.82rem; margin-bottom: 8px; }}
    .badge {{
      display: inline-block;
      font-size: 0.75rem;
      padding: 2px 8px;
      border-radius: 999px;
      border: 1px solid var(--border);
      margin-right: 6px;
    }}
    .badge.ok {{ border-color: var(--accent); color: var(--accent); background: var(--accent-soft); }}
    .badge.warn {{ border-color: var(--warn); color: var(--warn); background: var(--warn-soft); }}
    .badge.fail {{ border-color: var(--danger); color: var(--danger); background: var(--danger-soft); }}
    .excerpt {{
      border-left: 3px solid var(--accent);
      padding-left: 10px;
      color: #c8d5e1;
      font-size: 0.9rem;
      margin: 10px 0;
    }}
    .verdict-box {{
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 16px;
      margin: 14px 0;
      background: var(--panel-alt);
    }}
    .verdict-box.PASS_PRECHECK {{ border-color: var(--accent); background: var(--accent-soft); }}
    .verdict-box.CAUTION {{ border-color: var(--warn); background: var(--warn-soft); }}
    .verdict-box.FAIL_RISK, .verdict-box.FAIL_SHARIAH {{ border-color: var(--danger); background: var(--danger-soft); }}
    .rule-row {{
      display: grid;
      grid-template-columns: 78px 92px 82px 1fr;
      gap: 10px;
      align-items: start;
      padding: 10px 12px;
      border-bottom: 1px solid var(--border);
      font-size: 0.88rem;
    }}
    .rule-row:last-child {{ border-bottom: none; }}
    @media (max-width: 720px) {{
      .rule-row {{ grid-template-columns: 1fr; gap: 4px; }}
    }}
    .preset-bar {{ display: flex; flex-wrap: wrap; gap: 8px; margin: 10px 0; }}
    ul {{ margin: 8px 0; padding-left: 18px; }}
    a {{ color: #38bdf8; text-decoration: none; }}
    a:hover {{ text-decoration: underline; }}
    code {{ background: #0e161d; padding: 1px 5px; border-radius: 4px; font-size: 0.86em; }}
    .empty {{
      border: 1px dashed var(--border);
      border-radius: 12px;
      padding: 24px;
      background: var(--panel-alt);
    }}
  </style>
</head>
<body>
  <div class="wrap">
    <header>
      <h1>@{handle_escaped} — Distilled Web3 Shariah Second Brain</h1>
      <p class="sub">
        Corpus status: <strong>{status_escaped}</strong> ·
        X profile snapshot ({snapshot_date}): {snapshot_count:,} tweets · {snapshot_followers:,} followers ·
        Public distilled-only edition (zero external CDN).
      </p>
      <div class="stats" id="stats-bar"></div>
    </header>

    <div class="tabs" role="tablist">
      <button class="tab-btn active" data-tab="explorer" role="tab">Playbook Explorer</button>
      <button class="tab-btn" data-tab="auditor" role="tab">12-Rule Shariah &amp; Risk Auditor</button>
    </div>

    <section id="tab-explorer" class="tab-panel active">
      <div class="controls">
        <input type="search" id="search-box" placeholder="Cari playbook, akad, arbitrase, testnet, risiko..." />
        <label style="font-size:0.88rem;color:var(--muted);">
          <input type="checkbox" id="hide-flagged" /> Sembunyikan card berisiko Syariah
        </label>
      </div>
      <div class="pills" id="domain-pills"></div>
      <div id="cards-root"></div>
    </section>

    <section id="tab-auditor" class="tab-panel">
      <div class="card">
        <h2>Pre-Execution 12-Rule Shariah &amp; Risk Auditor</h2>
        <p class="meta">Evaluasi deterministik offline (SH-01..SH-05 Syariah, RK-01..RK-06 Risiko, EV-01 Bukti Playbook) mengacu standar AAOIFI &amp; DSN-MUI.</p>
        <textarea id="audit-proposal" placeholder="Tulis rencana transaksi/peluang Web3 (aset, mekanisme yield/akad, gas & slippage, wallet terpisah, alokasi % modal dingin)..."></textarea>
        <div class="preset-bar">
          <button class="pill" data-preset="Spot DEX LP fee ujrah 15% APR pada pasangan USDC/PAXG di pool audited dengan multisig, setelah hitung gas dan slippage dengan wallet terpisah, alokasi 5% modal dingin">Preset: Spot DEX Halal</button>
          <button class="pill" data-preset="Deposit USDC ke pool lending Aave lalu pinjam ETH dengan leverage 5x">Preset: Riba + Leverage</button>
          <button class="pill" data-preset="Pasang bet di Polymarket election prediction market">Preset: Maysir Betting</button>
          <button class="pill" data-preset="Spot swap USDC di unaudited contract dengan blind sign pakai 50% uang panas tanpa hitung gas">Preset: Risk Hazard</button>
        </div>
        <div class="controls" style="margin-bottom:0;">
          <button id="run-audit-btn" class="btn primary">Jalankan Audit 12 Aturan</button>
          <button id="copy-audit-btn" class="btn">Salin Laporan Markdown</button>
          <span id="copy-audit-status" class="meta" style="margin:0;"></span>
        </div>
      </div>
      <div id="audit-result-root"></div>
    </section>
  </div>

  <script id="brain-data" type="application/json">{safe_json}</script>
  <script>
    (function() {{
      const data = JSON.parse(document.getElementById("brain-data").textContent);
      const statsBar = document.getElementById("stats-bar");
      const pillsEl = document.getElementById("domain-pills");
      const cardsRoot = document.getElementById("cards-root");
      const searchBox = document.getElementById("search-box");
      const hideFlagged = document.getElementById("hide-flagged");
      const auditInput = document.getElementById("audit-proposal");
      const auditRunBtn = document.getElementById("run-audit-btn");
      const auditCopyBtn = document.getElementById("copy-audit-btn");
      const auditCopyStatus = document.getElementById("copy-audit-status");
      const auditResultRoot = document.getElementById("audit-result-root");
      let activeDomain = "all";
      let lastReport = null;

      function esc(str) {{
        return String(str || "")
          .replace(/&/g, "&amp;")
          .replace(/</g, "&lt;")
          .replace(/>/g, "&gt;")
          .replace(/"/g, "&quot;");
      }}

      function tokenizeText(text) {{
        return (String(text || "").match(/[0-9A-Za-z_\\u00C0-\\u024F\\u0600-\\u06FF]+/g) || []).map(t => t.toLowerCase());
      }}

      // Clause-aware negation parity with Python text_rules.py
      const TRIGGER_ALT = "tanpa|no|zero|non|bukan|bebas|anti|hindari|menghindari|avoid|avoiding|exclude|excluding|jangan|tidak|tak|dilarang|forbid|without";
      const AUX_ALT = "ada|adanya|pakai|memakai|gunakan|menggunakan|unsur|praktik|sistem|use|using|any";
      const CLAUSE_BOUNDARY_RE = /(?:\\.(?=\\s|$)|[;!?\\n]|\\b(?:tapi|tetapi|namun|melainkan|kecuali|however|but|instead|except)\\b)/gi;
      const DIRECT_NEG_RE = new RegExp("(?<![a-z0-9])(?:" + TRIGGER_ALT + ")(?:[-\\\\s]+(?:" + AUX_ALT + "))?[-\\\\s]+$", "i");
      const NEG_TRIGGER_TOKEN_RE = new RegExp("(?<![a-z0-9])(?:" + TRIGGER_ALT + ")(?![a-z0-9])", "gi");
      const LEADING_AUX_RE = new RegExp("^(?:" + AUX_ALT + ")(?:[-\\\\s]+|$)", "i");
      const COMMA_POSITIVE_PIVOT_RE = /(?:,|;|\\bdan\\b|\\batau\\b|\\band\\b|\\bor\\b|\\blalu\\b|\\bkemudian\\b|\\bplus\\b|\\bsambil\\b)\\s*(?:pakai|memakai|gunakan|menggunakan|fokus|focus|lanjut|ambil|deposit|pinjam|buka|pasang|masuk|beli|jual|taruh|stake|farm|use|open|borrow|enter|buy|take|deploy|with|dengan)\\b/i;
      const TAIL_POSITIVE_PIVOT_RE = /\\b(?:deposit|buka|pasang|masuk|beli|jual|taruh|ambil|deploy|open|enter|buy|take|lalu|kemudian|dengan|with|fokus|focus|pakai|memakai|gunakan|menggunakan|use|using)\\b/i;
      const EXAMPLE_MARKER_RE = /\\b(?:seperti|such\\s+as|misal(?:nya)?|contoh(?:nya)?|for\\s+example|e\\.g\\.)\\b/i;
      const COMMA_BORROW_RE = /,\\s*(?:pinjam|borrow)\\b/i;

      function extractCurrentClause(text, matchStart, lookback) {{
        const lb = lookback || 120;
        const prefix = text.slice(Math.max(0, matchStart - lb), matchStart);
        let lastEnd = 0;
        CLAUSE_BOUNDARY_RE.lastIndex = 0;
        let m;
        while ((m = CLAUSE_BOUNDARY_RE.exec(prefix)) !== null) {{
          lastEnd = m.index + m[0].length;
        }}
        return prefix.slice(lastEnd);
      }}

      function isMatchNegated(text, matchStart, allowExampleClause) {{
        const clause = extractCurrentClause(text, matchStart, 120);
        if (!clause) return false;
        if (DIRECT_NEG_RE.test(clause)) return true;

        NEG_TRIGGER_TOKEN_RE.lastIndex = 0;
        let lastTrigger = null;
        let tm;
        while ((tm = NEG_TRIGGER_TOKEN_RE.exec(clause)) !== null) {{
          lastTrigger = tm;
        }}
        if (!lastTrigger) return false;

        const between = clause.slice(lastTrigger.index + lastTrigger[0].length);
        if (!between || !/^[-\\s]/.test(between)) return false;

        const betweenClean = between.replace(/^[- \\t]+/, "");
        if (betweenClean.length > 80) return false;
        if (COMMA_POSITIVE_PIVOT_RE.test(betweenClean)) return false;

        const tail = betweenClean.replace(LEADING_AUX_RE, "").trim();
        if (TAIL_POSITIVE_PIVOT_RE.test(tail)) return false;

        if (!allowExampleClause) {{
          if (EXAMPLE_MARKER_RE.test(tail)) return false;
          if (COMMA_BORROW_RE.test(tail)) return false;
          if (tail.endsWith(",") && /^(?:pinjam|borrow)\\b/i.test(text.slice(matchStart))) return false;
        }}
        return true;
      }}

      function findUnnegatedMatches(text, patterns) {{
        const hits = [];
        const seen = new Set();
        for (const pat of patterns) {{
          const re = new RegExp(pat.source, "gi");
          let m;
          while ((m = re.exec(text)) !== null) {{
            if (isMatchNegated(text, m.index, false)) continue;
            const tok = m[0].trim();
            const low = tok.toLowerCase();
            if (!seen.has(low)) {{
              seen.add(low);
              hits.push(tok);
            }}
          }}
        }}
        return hits;
      }}

      function hasAny(text, patterns) {{
        const hits = [];
        const seen = new Set();
        for (const pat of patterns) {{
          const re = new RegExp(pat.source, "gi");
          let m;
          while ((m = re.exec(text)) !== null) {{
            const tok = m[0].trim();
            const low = tok.toLowerCase();
            if (!seen.has(low)) {{
              seen.add(low);
              hits.push(tok);
            }}
          }}
        }}
        return hits;
      }}

      const RIBA_PATTERNS = [
        /\\baave\\b/, /\\bcompound\\b/, /\\bborrow(?:ing|ed)?\\b/, /\\blending\\b/, /\\blend\\b/,
        /\\bpinjam(?:an)?\\b/, /\\bbunga\\b/, /\\binterest(?:\\s+rate|\\s+yield)?\\b/, /\\bloan\\b/,
        /\\butang\\b/, /\\bhutang\\b/, /\\bfixed\\s+apy\\b/, /\\bapy\\s+tetap\\b/, /\\briba\\b/,
        /\\bcdp\\b/, /\\bkredit\\b/
      ];
      const LEVERAGE_PATTERNS = [
        /\\bleverage\\b/, /\\bperp(?:etual)?s?\\b/, /\\bfutures?\\b/, /\\bmargin\\b/,
        /\\bshort\\s*sell(?:ing)?\\b/, /\\bshorting\\b/, /\\b(?:[2-9]|[1-9]\\d+)x\\b/,
        /\\bhyperliquid\\b/, /\\bgmx\\b/, /\\bdydx\\b/, /\\bfunding\\s+rate\\b/,
        /\\bliquidation\\b/, /\\blikuidasi\\b/
      ];
      const MAYSIR_PATTERNS = [
        /\\bpolymarket\\b/, /\\bbetting\\b/, /\\btaruhan\\b/, /\\bjudi\\b/, /\\bcasino\\b/,
        /\\blottery\\b/, /\\bundian\\b/, /\\bprediction\\s+market\\b/, /\\bbinary\\s+option\\b/,
        /\\bgambl(?:e|ing)\\b/, /\\bmaysir\\b/, /\\bmaisir\\b/
      ];
      const OPAQUE_YIELD_PATTERNS = [
        /\\bponzi\\b/, /\\bguaranteed\\s+return\\b/, /\\bpasti\\s+profit\\b/,
        /\\bauto\\s+cuan\\b/, /\\bblack[-\\s]?box\\s+vault\\b/, /\\bopaque\\s+yield\\b/
      ];
      const HALAL_PROVENANCE_PATTERNS = [
        /\\bujrah\\b/, /\\bmusyarakah\\b/, /\\bmudharabah\\b/, /\\bwakalah\\b/, /\\bsarf\\b/,
        /\\bspot\\s+fee\\b/, /\\bdex\\s+fee\\b/, /\\blp\\s+fee\\b/, /\\bfee\\s+ujrah\\b/,
        /\\btrading\\s+fee\\b/, /\\breal\\s+yield\\b/, /\\bairdrop\\b/, /\\btestnet\\b/,
        /\\barbitrase\\b/, /\\barbitrage\\b/, /\\bspread\\b/
      ];
      const MEME_SPECULATION_PATTERNS = [
        /\\bmemecoin\\b/, /\\bmeme\\s+coin\\b/, /\\bpump\\.?fun\\b/, /\\bshitcoin\\b/,
        /\\bdegen\\b/, /\\bsnipe\\b/, /\\bape\\s+in\\b/, /\\bmicin\\b/
      ];

      const HIGH_ALLOC_PCT_RE = /\\b(\\d+(?:\\.\\d+)?)\\s*%/g;
      const NON_ALLOC_PCT_CTX_RE = /\\b(?:apr|apy|yield|return|roi|fee|fees|slippage|spread|gas|unlock|vesting|float|circulating|supply|inflasi|inflation|drawdown|diskon|discount|tax|pajak|emisi|emission|tvl|volume|dominance|probabilitas|probability|win\\s*rate|il|impermanent\\s+loss)\\b/gi;
      const ALLOC_PCT_CTX_RE = /\\b(?:alokasi|allocation|sizing|position|posisi|modal|capital|porto|portfolio|portofolio|saldo|balance|dana|ekuitas|equity|nav|aum|maks(?:imal)?|max|cap|uang\\s+panas|hot\\s+money|modal\\s+dingin|cold\\s+money|pakai|gunakan|taruh|masuk|deploy|invest|risk\\s+cap)\\b/gi;
      const CLAUSE_SEP_RE = /[,.;!?\\n]/g;

      function nearestCtxDistance(left, right, re) {{
        let best = Infinity;
        re.lastIndex = 0;
        let m;
        while ((m = re.exec(left)) !== null) {{
          const dist = left.length - (m.index + m[0].length);
          if (dist < best) best = dist;
        }}
        re.lastIndex = 0;
        while ((m = re.exec(right)) !== null) {{
          const dist = m.index;
          if (dist < best) best = dist;
        }}
        return best;
      }}

      function extractAllocationPercentages(text) {{
        const oversized = [];
        const bounded = [];
        let hasNonFinite = false;
        HIGH_ALLOC_PCT_RE.lastIndex = 0;
        let match;
        while ((match = HIGH_ALLOC_PCT_RE.exec(text)) !== null) {{
          const rawLeft = text.slice(Math.max(0, match.index - 28), match.index);
          let lastSepEnd = 0;
          CLAUSE_SEP_RE.lastIndex = 0;
          let s;
          while ((s = CLAUSE_SEP_RE.exec(rawLeft)) !== null) {{
            lastSepEnd = s.index + s[0].length;
          }}
          const leftCtx = rawLeft.slice(lastSepEnd);

          const rawRight = text.slice(match.index + match[0].length, Math.min(text.length, match.index + match[0].length + 28));
          CLAUSE_SEP_RE.lastIndex = 0;
          const firstSep = CLAUSE_SEP_RE.exec(rawRight);
          const rightCtx = firstSep ? rawRight.slice(0, firstSep.index) : rawRight;

          const distNonAlloc = nearestCtxDistance(leftCtx, rightCtx, NON_ALLOC_PCT_CTX_RE);
          const distAlloc = nearestCtxDistance(leftCtx, rightCtx, ALLOC_PCT_CTX_RE);
          if (Number.isFinite(distNonAlloc) && distNonAlloc <= distAlloc) continue;

          const val = Number(match[1]);
          if (!Number.isFinite(val)) {{
            hasNonFinite = true;
          }} else if (val > 10.0) {{
            oversized.push(val);
          }} else if (val > 0.0) {{
            bounded.push(val);
          }}
        }}
        return {{ oversized, bounded, hasNonFinite }};
      }}

      function searchCardsBm25(cards, query, limit) {{
        if (!Array.isArray(cards) || cards.length === 0) return [];
        const qTokens = Array.from(new Set(tokenizeText(query)));
        if (qTokens.length === 0) return [];
        const docsTokens = cards.map(c => {{
          const blob = [
            c.title || "", c.summary || "", c.short_excerpt || "",
            (c.key_takeaways || []).join(" "), (c.domains || []).join(" "),
            c.shariah_guidance || "", (c.external_qa_prompts || []).join(" ")
          ].join(" ");
          return tokenizeText(blob);
        }});
        const nDocs = docsTokens.length;
        const avgdl = docsTokens.reduce((acc, dt) => acc + dt.length, 0) / Math.max(1, nDocs);
        const df = {{}};
        for (const tok of qTokens) {{
          df[tok] = docsTokens.filter(dt => dt.includes(tok)).length;
        }}
        const k1 = 1.5;
        const b = 0.75;
        const scored = [];
        for (let i = 0; i < cards.length; i++) {{
          const dt = docsTokens[i];
          const tf = new Map();
          for (const t of dt) tf.set(t, (tf.get(t) || 0) + 1);
          const dl = dt.length;
          let score = 0.0;
          for (const tok of qTokens) {{
            const freq = tf.get(tok) || 0;
            if (freq <= 0) continue;
            const nq = df[tok];
            const idf = Math.log((nDocs - nq + 0.5) / (nq + 0.5) + 1.0);
            const denom = freq + k1 * (1.0 - b + b * (dl / Math.max(1.0, avgdl)));
            score += idf * ((freq * (k1 + 1.0)) / Math.max(1e-9, denom));
          }}
          if (score > 0.0) {{
            scored.push({{ score: Number(score.toFixed(4)), card: cards[i] }});
          }}
        }}
        scored.sort((a, b2) => (b2.score - a.score) || ((Number(b2.card.signal_score) || 0) - (Number(a.card.signal_score) || 0)));
        return scored.slice(0, limit || 3).map(s => Object.assign({{}}, s.card, {{ score: s.score, backend: "okapi-bm25-fallback" }}));
      }}

      function auditOpportunity(proposalText, cards) {{
        const text = String(proposalText || "").trim();
        if (!text) throw new Error("proposalText must not be empty");
        const rules = [];

        const ribaHits = findUnnegatedMatches(text, RIBA_PATTERNS);
        rules.push({{
          rule_id: "SH-01", category: "Shariah", name: "Zero-Riba Lending & Borrowing Check",
          status: ribaHits.length ? "FAIL" : "PASS", severity: "SHARIAH",
          reason: ribaHits.length ? "Detected interest-bearing debt/lending mechanics: " + ribaHits.join(", ") + "." : "No interest-bearing lending or borrowing triggers detected.",
          matched_terms: ribaHits, reference: "AAOIFI SS No. 21 / DSN-MUI Fatwa No. 1/2004 (Zero Riba)"
        }});

        const levHits = findUnnegatedMatches(text, LEVERAGE_PATTERNS);
        rules.push({{
          rule_id: "SH-02", category: "Shariah", name: "Zero-Leverage & Derivatives Check",
          status: levHits.length ? "FAIL" : "PASS", severity: "SHARIAH",
          reason: levHits.length ? "Detected leverage, margin, or perpetual derivatives exposure: " + levHits.join(", ") + "." : "No leverage, margin, or perpetual derivative triggers detected.",
          matched_terms: levHits, reference: "AAOIFI SS No. 20 / DSN-MUI (Zero Margin & Derivatives)"
        }});

        const maysirHits = findUnnegatedMatches(text, MAYSIR_PATTERNS);
        rules.push({{
          rule_id: "SH-03", category: "Shariah", name: "Zero-Maysir & Betting Check",
          status: maysirHits.length ? "FAIL" : "PASS", severity: "SHARIAH",
          reason: maysirHits.length ? "Detected zero-sum wagering or gambling mechanics: " + maysirHits.join(", ") + "." : "No maysir, lottery, or prediction-betting triggers detected.",
          matched_terms: maysirHits, reference: "QS Al-Ma'idah:90 / DSN-MUI (Zero Maysir & Wagering)"
        }});

        const opaqueHits = findUnnegatedMatches(text, OPAQUE_YIELD_PATTERNS);
        const halalHits = hasAny(text, HALAL_PROVENANCE_PATTERNS);
        const yieldClaim = hasAny(text, [/\\byield\\b/, /\\bapy\\b/, /\\bapr\\b/, /\\bstaking\\b/, /\\bfarm(?:ing)?\\b/, /\\bcuan\\b/]);
        let sh04Status = "PASS", sh04Reason = "No unverified yield provenance issue detected.", sh04Terms = [];
        if (opaqueHits.length) {{
          sh04Status = "FAIL"; sh04Reason = "Detected opaque or guaranteed-return yield claim: " + opaqueHits.join(", ") + "."; sh04Terms = opaqueHits;
        }} else if (halalHits.length) {{
          sh04Status = "PASS"; sh04Reason = "Yield/return mechanism grounded in non-debt economic activity (" + halalHits.join(", ") + ")."; sh04Terms = halalHits;
        }} else if (yieldClaim.length) {{
          sh04Status = "CAUTION"; sh04Reason = "Yield/farming mentioned without explicit ujrah/musyarakah/spot-fee provenance."; sh04Terms = yieldClaim;
        }}
        rules.push({{
          rule_id: "SH-04", category: "Shariah", name: "Halal Yield Provenance Check",
          status: sh04Status, severity: "SHARIAH", reason: sh04Reason, matched_terms: sh04Terms,
          reference: "DSN-MUI Akad Ujrah & Musyarakah (Real Economic Provenance)"
        }});

        const memeHits = findUnnegatedMatches(text, MEME_SPECULATION_PATTERNS);
        const screenedAssets = hasAny(text, [/\\bbtc\\b/, /\\beth\\b/, /\\bweth\\b/, /\\busdc\\b/, /\\bpaxg\\b/, /\\bxaut\\b/, /\\bspot\\b/, /\\bdex\\b/, /\\brwa\\b/]);
        let sh05Status = "CAUTION", sh05Reason = "Verify underlying asset halal screening (AAOIFI/DSN-MUI) and real utility before entry.", sh05Terms = [];
        if (memeHits.length) {{
          sh05Status = "FAIL"; sh05Reason = "Detected high-gharar meme/degen speculation triggers: " + memeHits.join(", ") + "."; sh05Terms = memeHits;
        }} else if (screenedAssets.length) {{
          sh05Status = "PASS"; sh05Reason = "References concrete spot/commodity/infrastructure assets (" + screenedAssets.join(", ") + ")."; sh05Terms = screenedAssets;
        }}
        rules.push({{
          rule_id: "SH-05", category: "Shariah", name: "Token Utility & Gharar Screening",
          status: sh05Status, severity: "SHARIAH", reason: sh05Reason, matched_terms: sh05Terms,
          reference: "AAOIFI / DSN-MUI Crypto Screening (Utility & Zero Gharar)"
        }});

        const ignoredCost = findUnnegatedMatches(text, [/\\btanpa\\s+hitung\\s+gas\\b/, /\\babaikan\\s+(?:gas|slippage|fee)\\b/, /\\bignore\\s+(?:gas|slippage|fees?)\\b/]);
        const costMarkers = hasAny(text, [/\\bgas\\b/, /\\bfee\\b/, /\\bslippage\\b/, /\\bbiaya\\b/, /\\bspread\\b/, /\\bbreak[-\\s]?even\\b/]);
        const execIntent = hasAny(text, [/\\bdex\\b/, /\\bswap\\b/, /\\barbitras[ei]\\b/, /\\barbitrage\\b/, /\\bbridge\\b/, /\\blp\\b/, /\\bpool\\b/]);
        let rk01Status = "PASS", rk01Reason = "No unmodeled execution cost warning triggered.";
        if (ignoredCost.length) {{ rk01Status = "FAIL"; rk01Reason = "Plan explicitly ignores gas/slippage transaction costs."; }}
        else if (costMarkers.length) {{ rk01Status = "PASS"; rk01Reason = "Execution cost factors accounted for (" + costMarkers.join(", ") + ")."; }}
        else if (execIntent.length) {{ rk01Status = "CAUTION"; rk01Reason = "On-chain execution plan should explicitly model gas, bridge fees, and slippage."; }}
        rules.push({{
          rule_id: "RK-01", category: "Risk", name: "Net Edge After Gas, Bridge & Slippage",
          status: rk01Status, severity: "RISK", reason: rk01Reason,
          matched_terms: ignoredCost.length ? ignoredCost : costMarkers,
          reference: "Execution Microstructure (Net Edge After Gas, Bridge & Slippage)"
        }});

        const badWallet = findUnnegatedMatches(text, [/\\bblind\\s*sign\\b/, /\\bunlimited\\s+approval\\b/, /\\bwallet\\s+utama\\b/, /\\bmain\\s+wallet\\b/]);
        const goodWallet = hasAny(text, [/\\bwallet\\s+terpisah\\b/, /\\bisolated\\s+wallet\\b/, /\\bburner\\b/, /\\bcold\\s+wallet\\b/, /\\bmultisig\\b/, /\\brevoke\\b/, /\\bhardware\\s+wallet\\b/]);
        let rk02Status = "CAUTION", rk02Reason = "Specify isolated/burner wallet and capped ERC-20 approvals before signing.";
        if (badWallet.length) {{ rk02Status = "FAIL"; rk02Reason = "Unsafe wallet/approval practice detected: " + badWallet.join(", ") + "."; }}
        else if (goodWallet.length) {{ rk02Status = "PASS"; rk02Reason = "Wallet compartmentalization verified (" + goodWallet.join(", ") + ")."; }}
        rules.push({{
          rule_id: "RK-02", category: "Risk", name: "Wallet Isolation & Approval Hygiene",
          status: rk02Status, severity: "RISK", reason: rk02Reason,
          matched_terms: badWallet.length ? badWallet : goodWallet,
          reference: "On-Chain Security Hygiene (Burner Isolation & Capped Approvals)"
        }});

        const recklessSize = findUnnegatedMatches(text, [/\\ball[-\\s]?in\\b/, /\\buang\\s+panas\\b/, /\\bhot\\s+money\\b/, /\\bpinjol\\b/]);
        const pctInfo = extractAllocationPercentages(text);
        const safeSize = hasAny(text, [/\\bmodal\\s+dingin\\b/, /\\bcold\\s+money\\b/, /\\bsizing\\b/, /\\bstop\\s+loss\\b/, /\\brisk\\s+cap\\b/]);
        let rk03Status = "CAUTION", rk03Reason = "State explicit % portfolio allocation (<=10%) and cold-money boundary.", rk03Terms = [];
        if (recklessSize.length || pctInfo.oversized.length || pctInfo.hasNonFinite) {{
          rk03Status = "FAIL";
          rk03Reason = "Violates position sizing / cold-money rule (all-in, hot money, non-finite %, or >10% single allocation).";
          rk03Terms = recklessSize.concat(pctInfo.oversized.map(p => String(p) + "%")).concat(pctInfo.hasNonFinite ? ["non-finite%"] : []);
        }} else if (safeSize.length || pctInfo.bounded.length) {{
          rk03Status = "PASS";
          rk03Reason = "Cold-money and <=10% position sizing discipline stated.";
          rk03Terms = safeSize.concat(pctInfo.bounded.map(p => String(p) + "%"));
        }}
        rules.push({{
          rule_id: "RK-03", category: "Risk", name: "Position Sizing & Cold-Money Discipline",
          status: rk03Status, severity: "RISK", reason: rk03Reason, matched_terms: rk03Terms,
          reference: "Capital Preservation Policy (Cold Money & <=10% Position Cap)"
        }});

        const algoStable = findUnnegatedMatches(text, [/\\balgo\\s+stable\\b/, /\\balgorithmic\\s+stablecoin\\b/, /\\bunbacked\\s+stable\\b/]);
        const backedStable = hasAny(text, [
          /\\busdc\\b/, /\\bpaxg\\b/, /\\bxaut\\b/, /\\bpyusd\\b/,
          /\\bmitigasi\\s+depeg\\b/, /\\bcek\\s+depeg\\b/, /\\bdepeg\\s+(?:check|defense|contingency|mitigation)\\b/, /\\baudited\\s+reserve\\b/
        ]);
        const unverifiedStable = hasAny(text, [/\\busdt\\b/, /\\bdai\\b/, /\\busde\\b/, /\\bstablecoin\\b/]);
        const depegWarning = hasAny(text, [/\\bdepeg\\b/]);
        let rk04Status = "PASS", rk04Reason = "No unbacked stablecoin risk triggered.", rk04Terms = [];
        if (algoStable.length) {{
          rk04Status = "FAIL"; rk04Reason = "High-risk algorithmic/unbacked stablecoin detected: " + algoStable.join(", ") + "."; rk04Terms = algoStable;
        }} else if (backedStable.length) {{
          rk04Status = "PASS"; rk04Reason = "Uses reserved/commodity-backed stable assets or depeg check (" + backedStable.join(", ") + ")."; rk04Terms = backedStable;
        }} else if (unverifiedStable.length || depegWarning.length) {{
          rk04Status = "CAUTION"; rk04Reason = "Verify stablecoin reserve backing, blacklist risk, and depeg contingency.";
          rk04Terms = Array.from(new Set(unverifiedStable.concat(depegWarning)));
        }}
        rules.push({{
          rule_id: "RK-04", category: "Risk", name: "Stablecoin Backing & Depeg Risk",
          status: rk04Status, severity: "RISK", reason: rk04Reason, matched_terms: rk04Terms,
          reference: "Stablecoin Reserve & Depeg Contingency Standard"
        }});

        const dilutionRisk = hasAny(text, [/\\bhigh\\s+fdv\\b/, /\\blow\\s+float\\b/, /\\bcliff\\s+unlock\\b/]);
        const tokenomicsChecked = hasAny(text, [/\\btokenomics\\b/, /\\bunlock\\b/, /\\bvesting\\b/, /\\bfdv\\b/, /\\bmcap\\b/, /\\bbtc\\b/, /\\beth\\b/, /\\busdc\\b/, /\\bpaxg\\b/]);
        let rk05Status = "CAUTION", rk05Reason = "Inspect FDV, circulating float, and upcoming unlock schedule before holding.";
        if (dilutionRisk.length) {{ rk05Status = "CAUTION"; rk05Reason = "Token unlock / low-float dilution risk flagged: " + dilutionRisk.join(", ") + "."; }}
        else if (tokenomicsChecked.length) {{ rk05Status = "PASS"; rk05Reason = "Tokenomics or mature non-dilutive asset class referenced."; }}
        rules.push({{
          rule_id: "RK-05", category: "Risk", name: "Tokenomics & Unlock Dilution Check",
          status: rk05Status, severity: "RISK", reason: rk05Reason,
          matched_terms: dilutionRisk.length ? dilutionRisk : tokenomicsChecked,
          reference: "Tokenomics Dilution & Unlock Schedule Check"
        }});

        const rugRisk = findUnnegatedMatches(text, [/\\bunaudited\\b/, /\\btanpa\\s+audit\\b/, /\\bunverified\\s+contract\\b/, /\\brug\\b/, /\\bhoneypot\\b/]);
        const auditOk = hasAny(text, [/\\baudited\\b/, /\\baudit\\b/, /\\bmultisig\\b/, /\\btimelock\\b/, /\\bverified\\s+contract\\b/, /\\bbasescan\\b/, /\\betherscan\\b/]);
        let rk06Status = "CAUTION", rk06Reason = "Verify smart contract source, external audit report, and multisig/timelock governance.";
        if (rugRisk.length) {{ rk06Status = "FAIL"; rk06Reason = "Smart contract security hazard flagged: " + rugRisk.join(", ") + "."; }}
        else if (auditOk.length) {{ rk06Status = "PASS"; rk06Reason = "Security / contract verification criteria mentioned (" + auditOk.join(", ") + ")."; }}
        rules.push({{
          rule_id: "RK-06", category: "Risk", name: "Smart Contract Audit & Admin Key Check",
          status: rk06Status, severity: "RISK", reason: rk06Reason,
          matched_terms: rugRisk.length ? rugRisk : auditOk,
          reference: "Smart Contract Audit, Multisig & Timelock Verification"
        }});

        const totalCards = Array.isArray(cards) ? cards.length : 0;
        const hits = searchCardsBm25(cards || [], text, 3);
        let evidenceStatus = "no_matching_cards", evStatus = "CAUTION", evReason = totalCards + " Playbook Card(s) indexed, but none matched this query directly.";
        if (totalCards === 0) {{
          evidenceStatus = "no_ingested_cards_yet";
          evStatus = "CAUTION";
          evReason = "0 distilled Playbook Cards ingested yet (corpus awaiting MacBook Agent-Reach ingest); verdict relies on deterministic 12-rule Shariah & risk guardrails.";
        }} else if (hits.length) {{
          evidenceStatus = "grounded_in_playbook";
          evStatus = "PASS";
          evReason = "Matched " + hits.length + " distilled Playbook Card(s): " + hits.map(h => h.card_id).join(", ") + ".";
        }}
        rules.push({{
          rule_id: "EV-01", category: "Evidence", name: "Playbook Evidence Grounding",
          status: evStatus, severity: "EVIDENCE", reason: evReason,
          matched_terms: hits.map(h => String(h.card_id)),
          reference: "Playbook Evidence Grounding (FTS5 / Okapi BM25)"
        }});

        let verdict = "PASS_PRECHECK";
        if (rules.some(r => r.severity === "SHARIAH" && r.status === "FAIL")) verdict = "FAIL_SHARIAH";
        else if (rules.some(r => r.severity === "RISK" && r.status === "FAIL")) verdict = "FAIL_RISK";
        else if (rules.some(r => r.status === "CAUTION")) verdict = "CAUTION";

        return {{ proposal: text, verdict, evidence_status: evidenceStatus, rules, matched_cards: hits }};
      }}

      function formatAuditMarkdown(report) {{
        const lines = [
          "# 12-Rule Web3 Shariah & Risk Audit Report",
          "",
          "- **Verdict:** `" + report.verdict + "`",
          "- **Evidence Status:** `" + report.evidence_status + "`",
          "- **Proposal:** " + report.proposal,
          "",
          "| Rule ID | Severity | Status | Rule | Assessment | Reference |",
          "| :--- | :--- | :---: | :--- | :--- | :--- |"
        ];
        for (const r of report.rules) {{
          const termsNote = (r.matched_terms && r.matched_terms.length) ? " (`" + r.matched_terms.join(", ") + "`)" : "";
          const reasonSafe = (r.reason + termsNote).replace(/\\|/g, "\\\\|");
          const refSafe = (r.reference || "—").replace(/\\|/g, "\\\\|");
          lines.push("| `" + r.rule_id + "` | " + r.severity + " | **" + r.status + "** | " + r.name + " | " + reasonSafe + " | " + refSafe + " |");
        }}
        return lines.join("\\n");
      }}

      if (typeof window !== "undefined") {{
        window.__zksrAuditOpportunity = function(text) {{
          return auditOpportunity(text, data.cards || []);
        }};
      }}

      statsBar.innerHTML = [
        `<span class="stat">Ingested Tweets: <strong>${{data.stats.total_raw_tweets}}</strong></span>`,
        `<span class="stat">Threads: <strong>${{data.stats.total_bundles}}</strong></span>`,
        `<span class="stat">Signal Cards: <strong>${{data.stats.signal_cards}}</strong></span>`,
        `<span class="stat">Noise Filtered: <strong>${{data.stats.noise_filtered}}</strong></span>`,
        `<span class="stat">Shariah Flagged: <strong>${{data.stats.shariah_flagged_cards || 0}}</strong></span>`
      ].join("");

      document.querySelectorAll(".tab-btn").forEach(btn => {{
        btn.addEventListener("click", () => {{
          const target = btn.getAttribute("data-tab");
          document.querySelectorAll(".tab-btn").forEach(b => b.classList.toggle("active", b === btn));
          document.querySelectorAll(".tab-panel").forEach(p => p.classList.toggle("active", p.id === "tab-" + target));
        }});
      }});

      function renderPills() {{
        const domCounts = (data.stats && data.stats.domain_counts) || {{}};
        const domEntries = [["all", `Semua Domain (${{data.cards.length}})`], ...Object.entries(data.domains).map(([slug, label]) => [slug, `${{label}} (${{domCounts[slug] || 0}})`])];
        pillsEl.innerHTML = domEntries.map(([slug, label]) =>
          `<button class="pill ${{activeDomain === slug ? "active" : ""}}" data-domain="${{esc(slug)}}">${{esc(label)}}</button>`
        ).join("");
        pillsEl.querySelectorAll("button").forEach(btn => {{
          btn.addEventListener("click", () => {{
            activeDomain = btn.getAttribute("data-domain");
            renderPills();
            renderCards();
          }});
        }});
      }}

      function renderCards() {{
        const qTokens = tokenizeText(searchBox.value);
        const filtered = data.cards.filter(c => {{
          if (activeDomain !== "all" && !(c.domains || []).includes(activeDomain)) return false;
          if (hideFlagged.checked && (c.shariah_flags || []).length > 0) return false;
          if (!qTokens.length) return true;
          const hay = [c.card_id, c.title, c.summary, c.short_excerpt, ...(c.key_takeaways || []), ...(c.domains || [])]
            .join(" ").toLowerCase();
          return qTokens.every(t => hay.includes(t));
        }});
        if (qTokens.length) {{
          filtered.sort((a, b) => {{
            const scoreCard = c => {{
              const titleLow = String(c.title || "").toLowerCase();
              const bodyLow = [c.summary, c.short_excerpt, ...(c.key_takeaways || [])].join(" ").toLowerCase();
              let s = 0;
              for (const t of qTokens) {{
                if (titleLow.includes(t)) s += 3;
                if (bodyLow.includes(t)) s += 1;
              }}
              return s;
            }};
            return (scoreCard(b) - scoreCard(a)) || ((Number(b.signal_score) || 0) - (Number(a.signal_score) || 0));
          }});
        }}

        if (data.cards.length === 0) {{
          cardsRoot.innerHTML = `
            <div class="empty">
              <h3>Corpus Status: <code>${{esc(data.stats.corpus_status)}}</code></h3>
              <p>Belum ada twit yang di-ingest di repo publik ini (<code>0</code> ingested tweets).
              Anda punya dua jalur resmi untuk mengisi korpus secara aman:</p>
              <ul>
                <li><strong>MacBook/Mac Mini + Chrome (Agent-Reach):</strong> jalankan <code>zksr-brain collect-reach</code> sesuai <code>docs/MACBOOK_AGENT_REACH_RUNBOOK.md</code>.</li>
                <li><strong>Curated Public URLs (Rp 0, tanpa login):</strong> jalankan <code>zksr-brain collect-urls --url &lt;status_url&gt; --follow-parents</code> via <code>api.fxtwitter.com</code>.</li>
              </ul>
              <p>Setelah data terkumpul di <code>data/raw/</code>, jalankan <code>zksr-brain build</code>. Anda tetap dapat langsung memakai tab <strong>12-Rule Shariah &amp; Risk Auditor</strong> di portal ini.</p>
            </div>`;
          return;
        }}
        if (filtered.length === 0) {{
          cardsRoot.innerHTML = `<div class="empty">Tidak ada card yang cocok dengan filter saat ini.</div>`;
          return;
        }}
        cardsRoot.innerHTML = filtered.map(c => {{
          const domBadges = (c.domains || []).map(d => `<span class="badge ok">${{esc(d)}}</span>`).join("");
          const flagBadges = (c.shariah_flags || []).map(f => `<span class="badge warn">${{esc(f)}}</span>`).join("");
          const bullets = (c.key_takeaways || []).map(b => `<li>${{esc(b)}}</li>`).join("");
          const qaItems = (c.external_qa_prompts || []).map(q => `<li>${{esc(q)}}</li>`).join("");
          const qaBlock = qaItems ? `<div class="meta"><strong>Konteks Q&amp;A Komunitas (Terisolasi):</strong><ul>${{qaItems}}</ul></div>` : "";
          const safeUrls = (c.source_urls || []).filter(u => /^https?:\\/\\//i.test(String(u || "")));
          const links = safeUrls.slice(0, 3).map((u, i) => `<a href="${{esc(u)}}" target="_blank" rel="noopener">Source #${{i+1}}</a>`).join(" · ");
          return `
            <article class="card">
              <div class="meta">${{esc(c.card_id)}} · ${{esc((c.published_at || "").slice(0, 10))}} · Signal: ${{Number(c.signal_score || 0).toFixed(1)}}/100</div>
              <h2>${{esc(c.title)}}</h2>
              <div>${{domBadges}}${{flagBadges}}</div>
              <p>${{esc(c.summary)}}</p>
              <div class="excerpt">${{esc(c.short_excerpt)}}</div>
              <ul>${{bullets}}</ul>
              ${{qaBlock}}
              <div class="meta">${{esc(c.shariah_guidance)}}</div>
              <div class="meta">${{links}}</div>
            </article>`;
        }}).join("");
      }}

      function renderAudit() {{
        const proposal = auditInput.value.trim();
        if (!proposal) {{
          lastReport = null;
          auditResultRoot.innerHTML = `<div class="empty">Masukkan deskripsi rencana transaksi atau pilih salah satu preset di atas untuk menjalankan audit 12 aturan.</div>`;
          return;
        }}
        const report = auditOpportunity(proposal, data.cards || []);
        lastReport = report;
        const statusBadge = st => st === "PASS" ? "ok" : (st === "CAUTION" ? "warn" : "fail");
        const rowsHtml = report.rules.map(r => {{
          const terms = (r.matched_terms && r.matched_terms.length) ? `<div><code>${{esc(r.matched_terms.join(", "))}}</code></div>` : "";
          return `
            <div class="rule-row">
              <div><strong>${{esc(r.rule_id)}}</strong></div>
              <div><span class="badge ${{statusBadge(r.status)}}">${{esc(r.status)}}</span></div>
              <div class="meta">${{esc(r.severity)}}</div>
              <div>
                <div><strong>${{esc(r.name)}}</strong> — ${{esc(r.reason)}}</div>
                ${{terms}}
                <div class="meta" style="margin-bottom:0;">Ref: ${{esc(r.reference)}}</div>
              </div>
            </div>`;
        }}).join("");

        const matchedHtml = (report.matched_cards && report.matched_cards.length)
          ? `<div class="card"><h3>Matched Playbook Cards</h3><ul>${{report.matched_cards.map(c => `<li><strong>${{esc(c.card_id)}}</strong> (score=${{esc(c.score)}}): ${{esc(c.title)}}</li>`).join("")}}</ul></div>`
          : "";

        auditResultRoot.innerHTML = `
          <div class="verdict-box ${{esc(report.verdict)}}">
            <strong>VERDICT: ${{esc(report.verdict)}}</strong> · Evidence: <code>${{esc(report.evidence_status)}}</code>
          </div>
          <div class="card" style="padding:0 16px;">${{rowsHtml}}</div>
          ${{matchedHtml}}`;
      }}

      document.querySelectorAll("[data-preset]").forEach(btn => {{
        btn.addEventListener("click", () => {{
          auditInput.value = btn.getAttribute("data-preset") || "";
          renderAudit();
        }});
      }});
      auditRunBtn.addEventListener("click", renderAudit);
      auditCopyBtn.addEventListener("click", () => {{
        if (!lastReport) renderAudit();
        if (!lastReport) return;
        const md = formatAuditMarkdown(lastReport);
        if (navigator.clipboard && navigator.clipboard.writeText) {{
          navigator.clipboard.writeText(md).then(() => {{
            auditCopyStatus.textContent = "Tersalin!";
            setTimeout(() => {{ auditCopyStatus.textContent = ""; }}, 2000);
          }});
        }} else {{
          const ta = document.createElement("textarea");
          ta.value = md;
          document.body.appendChild(ta);
          ta.select();
          document.execCommand("copy");
          document.body.removeChild(ta);
          auditCopyStatus.textContent = "Tersalin!";
          setTimeout(() => {{ auditCopyStatus.textContent = ""; }}, 2000);
        }}
      }});

      searchBox.addEventListener("input", renderCards);
      hideFlagged.addEventListener("change", renderCards);
      renderPills();
      renderCards();
      renderAudit();
    }})();
  </script>
</body>
</html>
"""


def write_playbook_artifacts(
    *,
    cards: list[PlaybookCard],
    bundles: list[ThreadBundle],
    persona_cfg: dict[str, Any],
    total_raw_tweets: int,
    out_dir: Path = Path("playbook"),
    portal_path: Path = Path("docs/index.html"),
) -> dict[str, Any]:
    """Write distilled Markdown playbooks, cards.json, evidence matrix, and offline HTML portal."""
    persona = persona_cfg.get("persona") or {}
    domains_cfg = persona_cfg.get("domains") or {}
    handle = str(persona.get("handle", "zksrzkshmr"))
    user_id = str(persona.get("user_id", "981599265918091264"))
    profile_url = str(persona.get("profile_url", f"https://x.com/{handle}"))
    snapshot_date = str(persona.get("snapshot_date", "2026-12-03"))
    snapshot_tweets = int(persona.get("snapshot_tweet_count", 6442))
    snapshot_followers = int(persona.get("snapshot_followers", 45493))

    corpus_status = "awaiting_agent_reach_ingest" if total_raw_tweets == 0 else "ingested_distilled"
    noise_filtered = sum(1 for b in bundles if not b.is_signal)
    shariah_flagged_cards = sum(1 for c in cards if c.shariah_flags)
    domain_counts = {
        slug: sum(1 for c in cards if slug in c.domains)
        for slug in domains_cfg
    }

    stats = {
        "corpus_status": corpus_status,
        "total_raw_tweets": total_raw_tweets,
        "total_bundles": len(bundles),
        "signal_cards": len(cards),
        "noise_filtered": noise_filtered,
        "shariah_flagged_cards": shariah_flagged_cards,
        "domain_counts": domain_counts,
    }

    out_dir.mkdir(parents=True, exist_ok=True)
    domains_dir = out_dir / "domains"
    domains_dir.mkdir(parents=True, exist_ok=True)

    # 1. Distilled JSON index (public, copyright-safe: excerpts capped <= 160 chars)
    cards_payload = {
        "schema_version": 1,
        "corpus_status": corpus_status,
        "persona": persona,
        "stats": stats,
        "cards": [c.to_dict() for c in cards],
    }
    (out_dir / "cards.json").write_text(
        json.dumps(cards_payload, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    # 2. playbook/INDEX.md
    index_lines = [
        f"# @{handle} — Distilled Web3 Shariah Playbook",
        "",
        "> **Copyright & Data Boundary:** This public playbook stores **distilled summaries, principles, Shariah flags, and canonical X URLs only** (`<= 160` char short reference excerpts). Full raw JSONL tweets and local SQLite indexes stay strictly private in gitignored `data/`.",
        "",
        "## Corpus & Profile Status",
        "",
        "| Field | Value |",
        "| :--- | :--- |",
        f"| `corpus_status` | `{corpus_status}` |",
        f"| Target X Handle | `@{handle}` (User ID `{user_id}`) |",
        f"| Profile URL | {profile_url} |",
        f"| Snapshot on X (`{snapshot_date}`) | `{snapshot_tweets:,}` tweets · `{snapshot_followers:,}` followers |",
        f"| Ingested Tweets in Local Build | `{total_raw_tweets}` |",
        f"| Reconstructed Thread Bundles | `{len(bundles)}` |",
        f"| Distilled Signal Cards | `{len(cards)}` |",
        f"| Noise / Off-Topic Filtered | `{noise_filtered}` |",
        f"| Cards Flagged for Shariah Review | `{shariah_flagged_cards}` |",
        "",
        "## 6 Canonical Web3 Shariah Domains",
        "",
        "| Domain | Cards | Focus |",
        "| :--- | :---: | :--- |",
    ]
    for slug, spec in domains_cfg.items():
        title = spec.get("title", slug)
        desc = spec.get("description", "")
        index_lines.append(f"| [{title}](./domains/{slug}.md) | {domain_counts.get(slug, 0)} | {desc} |")

    index_lines.extend(["", "## Top Distilled Playbook Cards", ""])
    if not cards:
        index_lines.extend(
            [
                f"> **Status (`{corpus_status}`):** `0` tweets have been ingested yet. No synthetic or fabricated tweets are placed in this public playbook.",
                "> Follow [`docs/MACBOOK_AGENT_REACH_RUNBOOK.md`](../docs/MACBOOK_AGENT_REACH_RUNBOOK.md) on a MacBook/Mac Mini with Chrome to collect tweets via Agent-Reach and rebuild.",
            ]
        )
    else:
        for card in cards[:25]:
            flags = ", ".join(card.shariah_flags) if card.shariah_flags else "Clean"
            src = card.source_urls[0] if card.source_urls else profile_url
            index_lines.append(
                f"- **{card.card_id}** ({card.signal_score:.1f}/100, `{flags}`): [{card.title}]({src}) — {card.short_excerpt}"
            )

    (out_dir / "INDEX.md").write_text("\n".join(index_lines) + "\n", encoding="utf-8")

    # 3. playbook/EVIDENCE_MATRIX.md
    matrix_lines = [
        f"# Evidence Matrix — @{handle} Web3 Shariah Second Brain",
        "",
        f"- **Corpus Status:** `{corpus_status}`",
        f"- **Ingested Tweets:** `{total_raw_tweets}` | **Distilled Signal Cards:** `{len(cards)}`",
        "",
        "| Card ID | Date | Signal | Domains | Shariah Flags | Reference Excerpt (<= 160 chars) | Source URL |",
        "| :--- | :--- | :---: | :--- | :--- | :--- | :--- |",
    ]
    if not cards:
        matrix_lines.append(
            f"| *(none)* | — | — | — | — | `awaiting_agent_reach_ingest` (0 ingested tweets) | {profile_url} |"
        )
    else:
        for card in cards:
            doms = ", ".join(card.domains) or "unclassified"
            flags = ", ".join(card.shariah_flags) or "None"
            excerpt_safe = card.short_excerpt.replace("|", "\\|")
            src = card.source_urls[0] if card.source_urls else profile_url
            matrix_lines.append(
                f"| {card.card_id} | {card.published_at[:10]} | {card.signal_score:.1f} | {doms} | {flags} | {excerpt_safe} | {src} |"
            )

    (out_dir / "EVIDENCE_MATRIX.md").write_text("\n".join(matrix_lines) + "\n", encoding="utf-8")

    # 4. playbook/domains/<slug>.md
    for slug, spec in domains_cfg.items():
        dom_cards = [c for c in cards if slug in c.domains]
        dom_lines = [
            f"# {spec.get('title', slug)}",
            "",
            f"- **Domain Slug:** `{slug}`",
            f"- **Corpus Status:** `{corpus_status}`",
            f"- **Distilled Cards:** `{len(dom_cards)}`",
            f"- **Scope:** {spec.get('description', '')}",
            "",
        ]
        if not dom_cards:
            dom_lines.extend(
                [
                    f"No tweets ingested for `{slug}` yet (`corpus_status: {corpus_status}`).",
                    "Run Agent-Reach ingestion on your local Chrome workstation and execute `zksr-brain build` to populate this domain.",
                ]
            )
        else:
            for card in dom_cards:
                dom_lines.extend(
                    [
                        f"## {card.card_id}: {card.title}",
                        "",
                        f"- **Date:** `{card.published_at[:10]}` | **Signal:** `{card.signal_score:.1f}/100`",
                        f"- **Shariah Guidance:** {card.shariah_guidance}",
                        f"- **Reference Excerpt:** > {card.short_excerpt}",
                        "",
                        "**Key Takeaways:**",
                    ]
                )
                for bullet in card.key_takeaways:
                    dom_lines.append(f"- {bullet}")
                if card.external_qa_prompts:
                    dom_lines.append("")
                    dom_lines.append("**External Community Q&A Context (Isolated):**")
                    for prompt in card.external_qa_prompts:
                        dom_lines.append(f"- {prompt}")
                if card.source_urls:
                    dom_lines.append("")
                    dom_lines.append("**Sources:** " + " · ".join(card.source_urls))
                dom_lines.append("")

        (domains_dir / f"{slug}.md").write_text("\n".join(dom_lines) + "\n", encoding="utf-8")

    # 5. Standalone static portal docs/index.html
    portal_path.parent.mkdir(parents=True, exist_ok=True)
    portal_path.write_text(_render_portal_html(cards, stats, persona_cfg), encoding="utf-8")

    return stats
