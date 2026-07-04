import sys

import click

from . import db
from .config import load_config
from .sources import fmp, hackernews, reddit, rss

SOURCES = {
    "reddit": reddit.fetch,
    "hackernews": hackernews.fetch,
    "rss": rss.fetch,
    "fmp": fmp.fetch,
}


@click.group()
def main():
    """Media scanner: find candidate stocks from media chatter."""
    # line-buffer stdout so progress streams when run in the background / cron
    sys.stdout.reconfigure(line_buffering=True)


@main.command()
@click.option("--dry-run", is_flag=True, help="Ingest + prefilter only; show what would go to Claude.")
def scan(dry_run: bool):
    """Run the full pipeline: ingest -> prefilter -> analyze -> enrich -> report."""
    from .prefilter import shortlist, spiking_terms, term_doc_counts

    cfg = load_config()
    conn = db.connect()
    # dry runs don't get a run row — they'd inflate run numbering
    run_id = None if dry_run else db.start_run(conn)

    items = []
    for name, fetch in SOURCES.items():
        fetched = fetch(cfg)
        print(f"{name}: {len(fetched)} items")
        items.extend(fetched)
    new_count = db.upsert_items(conn, run_id, items)
    print(f"total: {len(items)} items ({new_count} new)")

    next_run = run_id if run_id is not None else (db.latest_run_id(conn) or 0) + 1
    baseline = db.baseline_term_counts(conn, before_run=next_run)
    counts = term_doc_counts(items)
    spikes = []
    if baseline:
        spikes = spiking_terms(counts, baseline)
        if spikes:
            print("spiking terms vs recent runs: "
                  + ", ".join(f"{t} ({n} items, {r}x baseline)" for t, n, r in spikes[:10]))
    else:
        print("spiking terms: no baseline yet — builds up over the next scans")

    short = shortlist(items, cfg, baseline)
    print(f"shortlist: {len(short)} items")

    if dry_run:
        print("\n--- shortlist preview (top 30) ---")
        for it in short[:30]:
            print(f"  [{it.source}] {it.title[:100]}")
        return

    from .analyze import analyze
    from .content import enrich_content
    from .enrich import enrich
    from .report import render, write_report

    enrich_content(short, cfg)
    prior_themes = db.prior_theme_summaries(conn, before_run=run_id)
    candidates = analyze(short, cfg, prior_themes, spiking=spikes)
    print(f"candidates from analysis: {len(candidates)}")
    candidates = enrich(candidates, cfg)
    print(f"candidates after enrichment: {len(candidates)}")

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

    stats = {"item_count": len(items), "new_item_count": new_count, "shortlist_count": len(short)}
    path = write_report(render(candidates, run_id, recurring, stats), run_id)
    print(f"report written: {path}")

    from .dashboard import write_dashboard
    print(f"dashboard updated: {write_dashboard(conn)}")


@main.command()
def report():
    """Re-render the report for the latest completed run."""
    from .report import render, write_report

    conn = db.connect()
    run_id = db.latest_run_id(conn)
    if not run_id:
        raise click.ClickException("no completed runs yet — run `scanner scan` first")
    row = conn.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
    stats = {k: row[k] for k in ("item_count", "new_item_count", "shortlist_count")}
    candidates = db.candidates_for_run(conn, run_id)
    recurring = db.prior_tickers(conn, run_id)
    path = write_report(render(candidates, run_id, recurring, stats), run_id)
    print(f"report written: {path}")


@main.command()
@click.option("--no-open", is_flag=True, help="Generate only; don't open in browser.")
def dashboard(no_open: bool):
    """Generate reports/dashboard.html from the scan history and open it."""
    import webbrowser

    from .dashboard import write_dashboard

    conn = db.connect()
    path = write_dashboard(conn)
    print(f"dashboard written: {path}")
    if not no_open:
        webbrowser.open(f"file://{path}")


@main.command()
def performance():
    """Backtest: fixed-horizon returns (2w/1m/3m) per candidate vs SPY (needs FMP key)."""
    from .backtest import HORIZONS, spy_returns, update_returns
    from .config import fmp_api_key

    load_config()
    if not fmp_api_key():
        raise click.ClickException("FMP_API_KEY required for performance tracking")
    conn = db.connect()

    filled = update_returns(conn)
    if filled:
        print(f"computed {filled} newly elapsed horizon returns\n")

    rows = conn.execute(
        """SELECT c.run_id, c.ticker, c.flag_date, c.composite,
                  c.ret_2w, c.ret_1m, c.ret_3m, t.name AS theme, t.status
           FROM candidates c JOIN themes t ON t.id = c.theme_id
           WHERE c.flag_date IS NOT NULL ORDER BY c.run_id, c.composite DESC"""
    ).fetchall()
    if not rows:
        print("no tracked candidates yet")
        return

    def fmt(v):
        return f"{v:+.1f}%" if v is not None else "—"

    print(f"{'run':>3}  {'ticker':<7}{'flagged':<12}{'2w':>8}{'1m':>8}{'3m':>8}  score  theme")
    for r in rows:
        print(f"{r['run_id']:>3}  {r['ticker']:<7}{r['flag_date'][:10]:<12}"
              f"{fmt(r['ret_2w']):>8}{fmt(r['ret_1m']):>8}{fmt(r['ret_3m']):>8}  "
              f"{r['composite'] or '?':<5}  {r['theme'][:45]}")

    # aggregates vs SPY per horizon
    spy = spy_returns(conn)
    print()
    any_elapsed = False
    for col in HORIZONS:
        vals = [(r[col], spy.get(r["run_id"], {}).get(col))
                for r in rows if r[col] is not None]
        if not vals:
            continue
        any_elapsed = True
        avg = sum(v for v, _ in vals) / len(vals)
        spy_vals = [s for _, s in vals if s is not None]
        line = f"{col.removeprefix('ret_')}: avg {avg:+.1f}% across {len(vals)}"
        if spy_vals:
            spy_avg = sum(spy_vals) / len(spy_vals)
            line += f" | SPY {spy_avg:+.1f}% | alpha {avg - spy_avg:+.1f}%"
        print(line)

    if not any_elapsed:
        print("no horizons elapsed yet — shortest window is 2 weeks after flag date")
        return

    # crude calibration: do higher scores earn more?
    for label, lo, hi in (("score >= 7", 7.0, 99.0), ("score < 7", 0.0, 7.0)):
        vals = [r["ret_1m"] for r in rows
                if r["ret_1m"] is not None and r["composite"] is not None
                and lo <= r["composite"] < hi]
        if vals:
            print(f"1m return, {label}: {sum(vals) / len(vals):+.1f}% (n={len(vals)})")

    # and: do the vet verdicts predict? (bull/bear/judge cohorts)
    vrows = conn.execute(
        """SELECT vet_verdict, AVG(ret_1m) AS avg_1m, COUNT(*) AS n
           FROM candidates WHERE vet_verdict IS NOT NULL AND ret_1m IS NOT NULL
           GROUP BY vet_verdict ORDER BY avg_1m DESC"""
    ).fetchall()
    for r in vrows:
        print(f"1m return, vetted {r['vet_verdict']}: {r['avg_1m']:+.1f}% (n={r['n']})")


@main.command()
def history():
    """Show candidates across all runs."""
    conn = db.connect()
    rows = conn.execute(
        """SELECT c.run_id, r.started_at, c.ticker, c.composite, t.name AS theme, t.status
           FROM candidates c
           JOIN runs r ON r.id = c.run_id
           JOIN themes t ON t.id = c.theme_id
           ORDER BY c.run_id DESC, c.composite DESC"""
    ).fetchall()
    if not rows:
        print("no candidates yet")
        return
    for r in rows:
        print(f"run {r['run_id']} ({r['started_at'][:10]})  {r['ticker']:<6} "
              f"{r['composite'] or '?':<5} [{r['status']}] {r['theme'][:60]}")

    recur = conn.execute(
        """SELECT ticker, COUNT(DISTINCT run_id) AS runs, MAX(composite) AS best
           FROM candidates GROUP BY ticker HAVING runs > 1 ORDER BY runs DESC, best DESC"""
    ).fetchall()
    if recur:
        print("\n--- recurring across runs (persistence = demand signal) ---")
        for r in recur:
            print(f"  {r['ticker']:<6} seen in {r['runs']} runs  best score {r['best']}")


if __name__ == "__main__":
    main()
