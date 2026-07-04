from datetime import datetime, timezone

from .config import REPORTS_DIR


def _fmt_mcap(mcap) -> str:
    if not mcap:
        return "?"
    if mcap >= 1e12:
        return f"${mcap / 1e12:.1f}T"
    if mcap >= 1e9:
        return f"${mcap / 1e9:.1f}B"
    return f"${mcap / 1e6:.0f}M"


def render(candidates: list[dict], run_id: int, recurring: set[str],
           stats: dict) -> str:
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    lines = [
        f"# Media Scan — Candidate Stocks — {today}",
        "",
        f"Run #{run_id}: {stats['item_count']} items ingested "
        f"({stats['new_item_count']} new), {stats['shortlist_count']} shortlisted, "
        f"{len(candidates)} candidates.",
        "",
        "> Not investment advice. Ideas surfaced from media chatter; verify everything.",
        "",
        "| # | Ticker | Company | Theme | Score | Status |",
        "|---|--------|---------|-------|-------|--------|",
    ]
    for i, c in enumerate(candidates, 1):
        status = c.get("theme_status", "new")
        if status == "new":
            status = "**new**"
        if c["ticker"] in recurring:
            status += " · ticker seen before"
        lines.append(
            f"| {i} | {c['ticker']} | {c.get('company', '')} | {c['theme']} "
            f"| {c.get('composite', '?')} | {status} |"
        )
    lines.append("")

    for c in candidates:
        e = c.get("enrichment", {})
        lines.append(f"## {c['ticker']} — {c.get('company', '')}")
        lines.append("")
        lines.append(f"**Theme:** {c['theme']}  ")
        if c.get("role"):
            lines.append(f"**Role:** {c['role']}  ")
        lines.append(
            f"**Scores:** novelty {c.get('novelty', '?')}/10 · "
            f"demand {c.get('demand', '?')}/10 · upside {c.get('upside', '?')}/10 · "
            f"composite {c.get('composite', '?')}"
        )
        lines.append("")
        lines.append(c["thesis"])
        lines.append("")
        if e:
            perf = " · ".join(
                f"{label} {e[k]:+.0f}%" for label, k in
                [("1M", "chg_1m_pct"), ("3M", "chg_3m_pct"), ("1Y", "chg_1y_pct")]
                if e.get(k) is not None
            )
            lines.append(
                f"*{e.get('sector', '?')} / {e.get('industry', '?')} · "
                f"mkt cap {_fmt_mcap(e.get('market_cap'))} · "
                f"{e.get('exchange', '?')}"
                + (f" · {perf}" if perf else "")
            )
            lines.append("")
        e = c.get("enrichment") or {}
        if e.get("scorecard_facts"):
            lines.append("**Numbers** (stock_assist): " + " · ".join(e["scorecard_facts"]))
            lines.append("")
        if c.get("vet_verdict"):
            badge = {"supported": "✅ SUPPORTED", "mixed": "🟡 MIXED",
                     "contradicted": "❌ CONTRADICTED"}[c["vet_verdict"]]
            if c.get("vet_bull"):
                lines.append(f"**Bull:** {c['vet_bull']}  ")
            if c.get("vet_bear"):
                lines.append(f"**Bear:** {c['vet_bear']}  ")
            lines.append(f"**Judge** ({badge}): {c.get('vet_note', '')}")
            if c.get("vet_numbers"):
                lines.append("  — " + " · ".join(c["vet_numbers"]))
            lines.append("")
        if c.get("flags"):
            lines.append("⚠️ " + " · ".join(c["flags"]))
            lines.append("")
        notes = e.get("battery_notes") or []
        if notes:
            shown = notes[:8]
            more = f" *(+{len(notes) - 8} more in dashboard)*" if len(notes) > 8 else ""
            lines.append("**Notes** (deterministic checks): " + " · ".join(shown) + more)
            lines.append("")
        if c.get("etf_peers"):
            lines.append("**ETF-mapped peers to consider:** " + ", ".join(c["etf_peers"]))
            lines.append("")
        if c.get("evidence_urls"):
            lines.append("**Evidence:**")
            for u in c["evidence_urls"][:6]:
                if u:
                    lines.append(f"- {u}")
            lines.append("")
    return "\n".join(lines)


def write_report(content: str, run_id: int) -> str:
    REPORTS_DIR.mkdir(exist_ok=True)
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    path = REPORTS_DIR / f"{today}-run{run_id}.md"
    path.write_text(content)
    return str(path)
