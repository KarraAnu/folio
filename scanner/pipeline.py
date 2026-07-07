"""The scan pipeline, extracted so both the CLI and the desktop app can run it
and stream progress. `progress` is a callback taking one string per step
(the CLI passes click.echo; the app pushes each line into the window).
Lines starting with "@stage " are machine hints for the app's progress strip.

`cancel` is an optional CancelToken: checked between stages, and live claude -p
subprocesses register with it so Abort kills them mid-call.
"""
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

from . import db
from .cancel import CancelToken, ScanAborted
from .sources import fmp, hackernews, reddit, rss

SOURCES = {
    "reddit": reddit.fetch,
    "hackernews": hackernews.fetch,
    "rss": rss.fetch,
    "fmp": fmp.fetch,
}


def run_scan(cfg: dict, conn, progress: Callable[[str], None] = print,
             dry_run: bool = False, cancel: CancelToken | None = None) -> int | None:
    """Full pipeline: ingest -> prefilter -> analyze -> enrich -> numbers -> vet
    -> persist -> report/dashboard. Returns the run_id (None for a dry run/abort)."""
    # dry runs don't get a run row — they'd inflate run numbering
    run_id = None if dry_run else db.start_run(conn)

    def stage(name: str):
        if cancel:
            cancel.check()
        progress(f"@stage {name}")
        if run_id is not None:
            db.set_run_status(conn, run_id, stage=name)

    try:
        return _run(cfg, conn, progress, dry_run, cancel, run_id, stage)
    except ScanAborted:
        if run_id is not None:
            db.set_run_status(conn, run_id, status="aborted")
        progress("scan aborted — items fetched so far are saved (they feed the next run)")
        return None
    except Exception:
        if run_id is not None:
            db.set_run_status(conn, run_id, status="failed")
        raise


def _run(cfg, conn, progress, dry_run, cancel, run_id, stage) -> int | None:
    from .prefilter import shortlist, spiking_terms, term_doc_counts

    stage("sources")
    items = []
    # sources are independent — fetch them concurrently (each fetcher handles
    # its own pacing/rate limits internally)
    with ThreadPoolExecutor(max_workers=len(SOURCES)) as pool:
        futures = {name: pool.submit(fetch, cfg) for name, fetch in SOURCES.items()}
        for name, fut in futures.items():
            try:
                fetched = fut.result()
            except Exception as e:  # one dead source must not kill the scan
                progress(f"{name}: FAILED ({e}) — continuing without it")
                continue
            progress(f"{name}: {len(fetched)} items")
            items.extend(fetched)
    new_count = db.upsert_items(conn, run_id, items)
    progress(f"total: {len(items)} items ({new_count} new)")

    # ticker-first activity layer: trending/mention/insider/congress signals,
    # gathered fresh every run (additive — a failure never blocks the scan)
    stage("signals")
    from .signals import gather_signals
    sig = gather_signals(conn, run_id, items, cfg, progress)

    stage("shortlist")
    next_run = run_id if run_id is not None else (db.latest_run_id(conn) or 0) + 1
    baseline = db.baseline_term_counts(conn, before_run=next_run)
    counts = term_doc_counts(items)
    spikes = []
    if baseline:
        spikes = spiking_terms(counts, baseline)
        if spikes:
            progress("spiking terms vs recent scans: "
                     + ", ".join(f"{t} ({n} items, {r}x baseline)" for t, n, r in spikes[:10]))
    else:
        progress("spiking terms: no baseline yet — builds up over the next scans")

    short = shortlist(items, cfg, baseline)
    progress(f"shortlist: {len(short)} items")

    if dry_run:
        if sig["hint_lines"]:
            progress("\n--- ticker signals ---")
            for ln in sig["hint_lines"]:
                progress(f"  {ln[:140]}")
        progress("\n--- shortlist preview (top 30) ---")
        for it in short[:30]:
            progress(f"  [{it.source}] {it.title[:100]}")
        return None

    from .analyze import analyze
    from .content import enrich_content
    from .enrich import enrich
    from .report import render, write_report

    stage("content")
    enrich_content(short, cfg)
    prior_themes = db.prior_theme_summaries(conn, before_run=run_id)

    stage("extract")
    candidates = analyze(short, cfg, prior_themes, spiking=spikes,
                         progress=progress, cancel=cancel,
                         signal_lines=sig["hint_lines"])
    progress(f"candidates from analysis: {len(candidates)}")

    stage("numbers")
    candidates = enrich(candidates, cfg)
    progress(f"candidates after enrichment: {len(candidates)}")

    # attach each candidate's cross-channel signals (vet reads them as
    # crowding cautions / corroboration; enrichment persists them)
    for c in candidates:
        sigs = sig["by_ticker"].get(c["ticker"])
        if sigs:
            c["signals"] = sigs
            c.setdefault("enrichment", {})["signals"] = sigs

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
    stage("vet")
    from .vet import vet_candidates
    # judgment memory: the judge's own latest verdict per repeat ticker —
    # reasoning for continuity; its numbers are stale by definition
    prior = db.prior_judgments(conn, [c["ticker"] for c in candidates], run_id)
    if prior:
        progress(f"  vet: prior judgments found for {len(prior)} repeat ticker(s)")
    for c in candidates:
        if c["ticker"] in prior:
            c.setdefault("enrichment", {})["prior_judgment"] = prior[c["ticker"]]
    vet_note = vet_candidates(candidates, cfg, progress=progress, cancel=cancel,
                              prior=prior)
    db.set_run_status(conn, run_id, vet_note=vet_note)

    stage("report")
    recurring = db.prior_tickers(conn, run_id)
    db.save_results(conn, run_id, candidates)
    db.save_term_stats(conn, run_id, counts)
    db.finish_run(conn, run_id, len(items), new_count, len(short))

    stats = {"item_count": len(items), "new_item_count": new_count,
             "shortlist_count": len(short)}
    watchlist = db.conviction_watchlist(
        conn, cfg.get("watchlist", {}).get("window_days", 14))
    path = write_report(render(candidates, run_id, recurring, stats, watchlist), run_id)
    progress(f"report written: {path}")

    from .dashboard import write_dashboard
    progress(f"dashboard updated: {write_dashboard(conn)}")

    from .digest import maybe_email_scan
    maybe_email_scan(conn, run_id, cfg, progress)
    return run_id
