"""The scan pipeline, extracted so both the CLI and the desktop app can run it
and stream progress. `progress` is a callback taking one string per step
(the CLI passes click.echo; the app pushes each line into the window).
"""
from collections.abc import Callable

from . import db
from .sources import fmp, hackernews, reddit, rss

SOURCES = {
    "reddit": reddit.fetch,
    "hackernews": hackernews.fetch,
    "rss": rss.fetch,
    "fmp": fmp.fetch,
}


def run_scan(cfg: dict, conn, progress: Callable[[str], None] = print,
             dry_run: bool = False) -> int | None:
    """Full pipeline: ingest -> prefilter -> analyze -> enrich -> numbers -> vet
    -> persist -> report/dashboard. Returns the run_id (None for a dry run)."""
    from .prefilter import shortlist, spiking_terms, term_doc_counts

    # dry runs don't get a run row — they'd inflate run numbering
    run_id = None if dry_run else db.start_run(conn)

    items = []
    for name, fetch in SOURCES.items():
        fetched = fetch(cfg)
        progress(f"{name}: {len(fetched)} items")
        items.extend(fetched)
    new_count = db.upsert_items(conn, run_id, items)
    progress(f"total: {len(items)} items ({new_count} new)")

    next_run = run_id if run_id is not None else (db.latest_run_id(conn) or 0) + 1
    baseline = db.baseline_term_counts(conn, before_run=next_run)
    counts = term_doc_counts(items)
    spikes = []
    if baseline:
        spikes = spiking_terms(counts, baseline)
        if spikes:
            progress("spiking terms vs recent runs: "
                     + ", ".join(f"{t} ({n} items, {r}x baseline)" for t, n, r in spikes[:10]))
    else:
        progress("spiking terms: no baseline yet — builds up over the next scans")

    short = shortlist(items, cfg, baseline)
    progress(f"shortlist: {len(short)} items")

    if dry_run:
        progress("\n--- shortlist preview (top 30) ---")
        for it in short[:30]:
            progress(f"  [{it.source}] {it.title[:100]}")
        return None

    from .analyze import analyze
    from .content import enrich_content
    from .enrich import enrich
    from .report import render, write_report

    enrich_content(short, cfg)
    prior_themes = db.prior_theme_summaries(conn, before_run=run_id)
    candidates = analyze(short, cfg, prior_themes, spiking=spikes)
    progress(f"candidates from analysis: {len(candidates)}")
    candidates = enrich(candidates, cfg)
    progress(f"candidates after enrichment: {len(candidates)}")

    # stock_assist: deterministic deep scorecards + ETF theme expansion
    from .numbers import deep_scorecards, scorecard_summary, theme_peers

    scorecards = deep_scorecards([c["ticker"] for c in candidates], cfg)
    for c in candidates:
        row = scorecards.get(c["ticker"])
        if not row:
            continue
        c.setdefault("enrichment", {})
        c.setdefault("flags", [])
        c["enrichment"]["scorecard"] = row
        c["enrichment"]["scorecard_facts"] = scorecard_summary(row)
        # battery flags are high-signal FACTS (positive and negative), not
        # warnings — keep them separate from the scanner's ⚠️ flags
        c["enrichment"]["battery_notes"] = row.get("flags", [])
    flagged = {c["ticker"] for c in candidates}
    peers_by_keyword: dict[str, list[str]] = {}
    for c in candidates:
        kw = c.get("etf_keyword", "")
        if kw and kw not in peers_by_keyword:
            peers_by_keyword[kw] = theme_peers(kw, flagged, cfg)
        c["etf_peers"] = peers_by_keyword.get(kw, [])

    # tool-using verification pass: Claude interrogates the numbers via the
    # stock_assist MCP server and issues a per-candidate verdict (VETTING.md)
    from .vet import vet_candidates
    vet_candidates(candidates, cfg)

    recurring = db.prior_tickers(conn, run_id)
    db.save_results(conn, run_id, candidates)
    db.save_term_stats(conn, run_id, counts)
    db.finish_run(conn, run_id, len(items), new_count, len(short))

    stats = {"item_count": len(items), "new_item_count": new_count,
             "shortlist_count": len(short)}
    path = write_report(render(candidates, run_id, recurring, stats), run_id)
    progress(f"report written: {path}")

    from .dashboard import write_dashboard
    progress(f"dashboard updated: {write_dashboard(conn)}")
    return run_id
