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


def _extract_title(bundle: ThreadBundle, domains_cfg: dict[str, Any]) -> str:
    """Build a concise distilled card title from lead clause and primary domain."""
    lead = next((t for t in bundle.author_tweets if not t.is_retweet and t.text), bundle.author_tweets[0])
    stripped = _URL_RE.sub("", lead.text).strip()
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


def _distill_takeaways(bundle: ThreadBundle, shariah_flags: list[str]) -> list[str]:
    """Synthesize up to 4 copyright-safe distilled bullet takeaways from author posts."""
    bullets: list[str] = []
    non_rt = [t for t in bundle.author_tweets if not t.is_retweet and t.text]
    for tweet in non_rt[:3]:
        cleaned = _URL_RE.sub("", tweet.text).strip()
        if not cleaned:
            continue
        bullets.append(f"Author thesis: {_cap_text(cleaned, 120)}")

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
                title=_extract_title(bundle, domains_cfg),
                conversation_id=bundle.conversation_id,
                published_at=bundle.published_at,
                domains=list(bundle.domains),
                summary=summary,
                key_takeaways=_distill_takeaways(bundle, bundle.shariah_flags),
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
    """Build a standalone offline HTML portal with zero external CDN dependencies."""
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
        },
        "domains": {k: v.get("title", k) for k, v in domains_cfg.items()},
        "cards": [c.to_dict() for c in cards],
    }
    # Prevent `</script>` inside embedded JSON from prematurely closing the script tag.
    safe_json = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")

    handle_escaped = html.escape(str(persona.get("handle", "zksrzkshmr")))
    status_escaped = html.escape(str(stats["corpus_status"]))
    snapshot_count = int(persona.get("snapshot_tweet_count", 0))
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
      --border: #233240;
      --text: #e6edf3;
      --muted: #93a4b5;
      --accent: #10b981;
      --warn: #f59e0b;
      --danger: #ef4444;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      font-family: ui-sans-serif, system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
      background: var(--bg);
      color: var(--text);
      line-height: 1.5;
    }}
    .wrap {{ max-width: 1080px; margin: 0 auto; padding: 28px 18px 64px; }}
    header {{
      border: 1px solid var(--border);
      background: var(--panel);
      border-radius: 12px;
      padding: 20px;
      margin-bottom: 18px;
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
    .controls {{
      display: flex;
      flex-wrap: wrap;
      gap: 10px;
      margin-bottom: 14px;
      align-items: center;
    }}
    input[type="search"] {{
      flex: 1 1 280px;
      background: var(--panel);
      color: var(--text);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 10px 12px;
      font-size: 0.95rem;
    }}
    .pills {{ display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 18px; }}
    .pill {{
      background: var(--panel);
      color: var(--text);
      border: 1px solid var(--border);
      border-radius: 999px;
      padding: 6px 12px;
      font-size: 0.82rem;
      cursor: pointer;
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
    .badge.ok {{ border-color: var(--accent); color: var(--accent); }}
    .badge.warn {{ border-color: var(--warn); color: var(--warn); }}
    .excerpt {{
      border-left: 3px solid var(--accent);
      padding-left: 10px;
      color: #c8d5e1;
      font-size: 0.9rem;
      margin: 10px 0;
    }}
    ul {{ margin: 8px 0; padding-left: 18px; }}
    a {{ color: #38bdf8; text-decoration: none; }}
    a:hover {{ text-decoration: underline; }}
    .empty {{
      border: 1px dashed var(--border);
      border-radius: 12px;
      padding: 24px;
      background: #0f171e;
    }}
  </style>
</head>
<body>
  <div class="wrap">
    <header>
      <h1>@{handle_escaped} — Distilled Web3 Shariah Second Brain</h1>
      <p class="sub">
        Corpus status: <strong>{status_escaped}</strong> ·
        X profile snapshot ({snapshot_date}): {snapshot_count:,} tweets ·
        Public distilled-only edition (no raw tweet dumps).
      </p>
      <div class="stats" id="stats-bar"></div>
    </header>

    <div class="controls">
      <input type="search" id="search-box" placeholder="Cari playbook, akad, arbitrase, testnet, risiko..." />
      <label style="font-size:0.88rem;color:var(--muted);">
        <input type="checkbox" id="hide-flagged" /> Sembunyikan card berisiko Syariah
      </label>
    </div>
    <div class="pills" id="domain-pills"></div>
    <div id="cards-root"></div>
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
      let activeDomain = "all";

      function esc(str) {{
        return String(str || "")
          .replace(/&/g, "&amp;")
          .replace(/</g, "&lt;")
          .replace(/>/g, "&gt;")
          .replace(/"/g, "&quot;");
      }}

      statsBar.innerHTML = [
        `<span class="stat">Ingested Tweets: <strong>${{data.stats.total_raw_tweets}}</strong></span>`,
        `<span class="stat">Threads: <strong>${{data.stats.total_bundles}}</strong></span>`,
        `<span class="stat">Signal Cards: <strong>${{data.stats.signal_cards}}</strong></span>`,
        `<span class="stat">Noise Filtered: <strong>${{data.stats.noise_filtered}}</strong></span>`
      ].join("");

      function renderPills() {{
        const domEntries = [["all", "Semua Domain"], ...Object.entries(data.domains)];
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
        const q = searchBox.value.trim().toLowerCase();
        const filtered = data.cards.filter(c => {{
          if (activeDomain !== "all" && !(c.domains || []).includes(activeDomain)) return false;
          if (hideFlagged.checked && (c.shariah_flags || []).length > 0) return false;
          if (!q) return true;
          const hay = [c.card_id, c.title, c.summary, c.short_excerpt, ...(c.key_takeaways || []), ...(c.domains || [])]
            .join(" ").toLowerCase();
          return hay.includes(q);
        }});

        if (data.cards.length === 0) {{
          cardsRoot.innerHTML = `
            <div class="empty">
              <h3>Corpus Status: <code>${{esc(data.stats.corpus_status)}}</code></h3>
              <p>Belum ada twit yang di-ingest di repo publik ini (<code>0</code> ingested tweets).
              Jalankan Agent-Reach dari MacBook/Mac Mini ber-Chrome sesuai <code>docs/MACBOOK_AGENT_REACH_RUNBOOK.md</code>,
              lalu jalankan <code>zksr-brain build</code> untuk menghasilkan Playbook Cards &amp; Evidence Matrix terdistilasi.</p>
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
              <div class="meta">${{esc(c.shariah_guidance)}}</div>
              <div class="meta">${{links}}</div>
            </article>`;
        }}).join("");
      }}

      searchBox.addEventListener("input", renderCards);
      hideFlagged.addEventListener("change", renderCards);
      renderPills();
      renderCards();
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
