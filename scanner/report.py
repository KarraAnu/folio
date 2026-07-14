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
           stats: dict, watchlist: list[dict] | None = None) -> str:
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    # rank by the JUDGE's final conviction (falls back to the media score when the
    # vet pass didn't run for a candidate)
    def rank(c):
        return c["vet_score"] if c.get("vet_score") is not None else c.get("composite", 0)
    candidates = sorted(candidates, key=rank, reverse=True)

    _badge = {"supported": "✅", "mixed": "🟡", "contradicted": "❌"}
    lines = [
        f"# Stock Scan — Candidates — {today}",
        "",
        f"Run #{run_id}: {stats['item_count']} items ingested "
        f"({stats['new_item_count']} new), {stats['shortlist_count']} shortlisted, "
        f"{len(candidates)} candidates.",
        "",
        "> Not investment advice. Ideas surfaced by discovery channels; verify everything.",
        "> Ranked by the **judge score** (final conviction after vetting the numbers), "
        "not the discovery score.",
        "",
    ]
    if watchlist:
        picks = " · ".join(f"**{w['ticker']}** ({w['times']}× supported, "
                           f"best {w['best_score'] or '?'})" for w in watchlist)
        lines += [f"⭐ **Conviction watchlist** (judge-supported in 2+ recent runs): {picks}", ""]
    lines += [
        "| # | Ticker | Channel | Company | Theme | Judge score | Verdict | Priced in | Det score | Theme status |",
        "|---|--------|---------|---------|-------|:-----------:|:-------:|:---------:|:---------:|--------------|",
    ]
    for i, c in enumerate(candidates, 1):
        status = c.get("theme_status", "new")
        if status == "new":
            status = "**new**"
        if c["ticker"] in recurring:
            status += " · ticker seen before"
        verdict = c.get("vet_verdict")
        verdict_cell = f"{_badge.get(verdict, '')} {verdict}" if verdict else "—"
        pi = c.get("vet_priced_in")
        pi_cell = {"low": "🟢 low", "partial": "🟡 partial",
                   "high": "🔴 high"}.get(pi, "—")
        judge = c["vet_score"] if c.get("vet_score") is not None else "—"
        lines.append(
            f"| {i} | {c['ticker']} | {c.get('channel', 'media')} | {c.get('company', '')} "
            f"| {c['theme']} | {judge} | {verdict_cell} | {pi_cell} "
            f"| {c.get('composite') or c.get('det_score') or '—'} | {status} |"
        )
    lines.append("")

    for c in candidates:
        e = c.get("enrichment", {})
        lines.append(f"## {c['ticker']} — {c.get('company', '')}")
        lines.append("")
        lines.append(f"**Theme:** {c['theme']}  ")
        if c.get("role"):
            lines.append(f"**Role:** {c['role']}  ")
        if c.get("composite") is not None:  # media scoring — other channels rank by det score
            lines.append(
                f"**Scores:** novelty {c.get('novelty', '?')}/10 · "
                f"demand {c.get('demand', '?')}/10 · upside {c.get('upside', '?')}/10 · "
                f"composite {c.get('composite', '?')}"
            )
        elif c.get("det_score") is not None:
            lines.append(f"**Discovery score:** {c['det_score']} ({c.get('channel', '?')})")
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
            pj = e.get("prior_judgment")
            prev = (f", prev {pj['verdict']} {pj['score']} on {pj['date']}"
                    if pj and pj.get("score") is not None else "")
            if c.get("vet_bull"):
                lines.append(f"**Bull:** {c['vet_bull']}  ")
            if c.get("vet_bear"):
                lines.append(f"**Bear:** {c['vet_bear']}  ")
            lines.append(f"**Judge** ({badge}{prev}): {c.get('vet_note', '')}")
            if c.get("vet_numbers"):
                lines.append("  — " + " · ".join(c["vet_numbers"]))
            if c.get("vet_p_beat") is not None:
                lines.append(f"  — P(beats SPY, 3m): {c['vet_p_beat']:.0%}")
            if c.get("vet_priced_in"):
                lines.append(f"  — Priced in: {c['vet_priced_in']}")
        if c.get("next_earnings"):
            lines.append(f"📅 reports {c['next_earnings']}")
            lines.append("")
            lines.append("")
        if c.get("flags"):
            lines.append("⚠️ " + " · ".join(c["flags"]))
            lines.append("")
        if e.get("signals"):
            lines.append("**Signals** (cross-channel): " + " · ".join(e["signals"]))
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
