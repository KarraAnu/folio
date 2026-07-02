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
    from .enrich import enrich
    from .report import render, write_report

    prior_themes = db.prior_theme_summaries(conn, before_run=run_id)
    candidates = analyze(short, cfg, prior_themes)
    print(f"candidates from analysis: {len(candidates)}")
    candidates = enrich(candidates, cfg)
    print(f"candidates after enrichment: {len(candidates)}")

    recurring = db.prior_tickers(conn, run_id)
    db.save_results(conn, run_id, candidates)
    db.save_term_stats(conn, run_id, counts)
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
def performance():
    """Returns since flag date for every tracked candidate (needs FMP key)."""
    import httpx

    from .config import fmp_api_key
    from .sources.fmp import enrich_ticker

    load_config()
    if not fmp_api_key():
        raise click.ClickException("FMP_API_KEY required for performance tracking")
    conn = db.connect()
    rows = conn.execute(
        """SELECT c.run_id, c.ticker, c.flag_price, c.flag_date, c.composite,
                  t.name AS theme, t.status
           FROM candidates c JOIN themes t ON t.id = c.theme_id
           WHERE c.flag_price IS NOT NULL ORDER BY c.run_id, c.composite DESC"""
    ).fetchall()
    if not rows:
        print("no tracked candidates yet")
        return

    from datetime import datetime, timezone

    prices: dict[str, float | None] = {}
    with httpx.Client(timeout=20) as client:
        for r in rows:
            if r["ticker"] not in prices:
                data = enrich_ticker(client, r["ticker"])
                prices[r["ticker"]] = data.get("price") if data else None

    print(f"{'run':>3}  {'ticker':<7}{'flagged':<12}{'days':>5}  {'flag$':>9}  "
          f"{'now$':>9}  {'return':>8}  score  theme")
    total_ret, counted = 0.0, 0
    for r in rows:
        now = prices.get(r["ticker"])
        days = (datetime.now(timezone.utc)
                - datetime.fromisoformat(r["flag_date"])).days if r["flag_date"] else "?"
        if now and r["flag_price"]:
            ret = (now / r["flag_price"] - 1) * 100
            total_ret += ret
            counted += 1
            ret_s = f"{ret:+.1f}%"
        else:
            ret_s = "?"
        print(f"{r['run_id']:>3}  {r['ticker']:<7}{(r['flag_date'] or '?')[:10]:<12}"
              f"{days:>5}  {r['flag_price'] or 0:>9.2f}  {now or 0:>9.2f}  {ret_s:>8}  "
              f"{r['composite'] or '?':<5}  {r['theme'][:50]}")
    if counted:
        print(f"\navg return across {counted} tracked candidates: {total_ret / counted:+.1f}%")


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
