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
    from .prefilter import shortlist

    cfg = load_config()
    conn = db.connect()
    run_id = db.start_run(conn)

    items = []
    for name, fetch in SOURCES.items():
        fetched = fetch(cfg)
        print(f"{name}: {len(fetched)} items")
        items.extend(fetched)
    new_count = db.upsert_items(conn, run_id, items)
    print(f"total: {len(items)} items ({new_count} new)")

    short = shortlist(items, cfg)
    print(f"shortlist: {len(short)} items")

    if dry_run:
        print("\n--- shortlist preview (top 30) ---")
        for it in short[:30]:
            print(f"  [{it.source}] {it.title[:100]}")
        db.finish_run(conn, run_id, len(items), new_count, len(short))
        return

    from .analyze import analyze
    from .enrich import enrich
    from .report import render, write_report

    candidates = analyze(short, cfg)
    print(f"candidates from analysis: {len(candidates)}")
    candidates = enrich(candidates, cfg)
    print(f"candidates after enrichment: {len(candidates)}")

    recurring = db.prior_tickers(conn, run_id)
    db.save_candidates(conn, run_id, candidates)
    db.finish_run(conn, run_id, len(items), new_count, len(short))

    stats = {"item_count": len(items), "new_item_count": new_count, "shortlist_count": len(short)}
    path = write_report(render(candidates, run_id, recurring, stats))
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
    path = write_report(render(candidates, run_id, recurring, stats))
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
def history():
    """Show candidates across all runs."""
    conn = db.connect()
    rows = conn.execute(
        """SELECT c.run_id, r.started_at, c.ticker, c.theme, c.composite
           FROM candidates c JOIN runs r ON r.id = c.run_id
           ORDER BY c.run_id DESC, c.composite DESC"""
    ).fetchall()
    if not rows:
        print("no candidates yet")
        return
    for r in rows:
        print(f"run {r['run_id']} ({r['started_at'][:10]})  {r['ticker']:<6} "
              f"{r['composite'] or '?':<5} {r['theme'][:70]}")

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
