import sys

import click

from . import db
from .config import load_config


@click.group()
def main():
    """Media scanner: find candidate stocks from media chatter."""
    # line-buffer stdout so progress streams when run in the background / cron
    sys.stdout.reconfigure(line_buffering=True)


def _echo_progress(line: str):
    """CLI progress: stage markers are for the app's progress strip — skip them."""
    if not str(line).startswith("@stage "):
        click.echo(line)


@main.command()
@click.option("--dry-run", is_flag=True, help="Sweep only; preview the pending pool.")
def scan(dry_run: bool):
    """Full pass: sweep every channel, then judge the pending pool."""
    from .pipeline import run_scan

    run_scan(load_config(), db.connect(), progress=_echo_progress, dry_run=dry_run)


@main.command()
def sweep():
    """Daily discovery sweep: all channels -> pending pool (no Claude quota)."""
    from .sweep import run_sweep

    run_sweep(load_config(), db.connect(), progress=_echo_progress)


@main.command()
@click.argument("tickers", nargs=-1)
def judge(tickers):
    """Judge the pending pool — or judge TICKERS directly (channel=manual).

    e.g. `scanner judge` (pool) or `scanner judge MU PLTR` (your own names)."""
    from .judgment import run_judgment

    run_judgment(load_config(), db.connect(), progress=_echo_progress,
                 tickers=[t for arg in tickers for t in arg.replace(",", " ").split()]
                 or None)


@main.command()
def themes():
    """List the theme catalog with each theme's live tip (seeds on first run)."""
    from . import themes as themes_mod
    conn = db.connect()
    if not conn.execute("SELECT 1 FROM theme_catalog LIMIT 1").fetchone():
        themes_mod.seed_default_themes(conn, progress=_echo_progress)
    for t in db.themes_with_members(conn):
        tip = t["top"]
        line = f"{t['name']:<28} {t['n_members']:>2} names · {t['n_judged']} judged"
        if tip:
            line += f"  → tip {tip['ticker']} {tip['latest_score']} {tip['latest_verdict']}"
        print(line)


@main.command("find-members")
@click.argument("theme")
def find_members_cmd(theme):
    """Scan for names belonging to THEME (name or id) via the LLM member-finder."""
    from . import themes as themes_mod
    conn = db.connect()
    row = conn.execute(
        "SELECT id FROM theme_catalog WHERE name=? OR id=?",
        (theme, theme if theme.isdigit() else -1)).fetchone()
    if not row:
        raise click.ClickException(f"no theme matching '{theme}' — see `scanner themes`")
    added = themes_mod.find_theme_members(conn, row["id"], load_config(),
                                          progress=_echo_progress)
    print(f"added {len(added)}: {', '.join(added) or '(none)'}")


@main.command("judge-theme")
@click.argument("theme")
def judge_theme_cmd(theme):
    """Judge every stock under THEME (name or id) as a set."""
    from . import themes as themes_mod
    conn = db.connect()
    row = conn.execute(
        "SELECT id FROM theme_catalog WHERE name=? OR id=?",
        (theme, theme if theme.isdigit() else -1)).fetchone()
    if not row:
        raise click.ClickException(f"no theme matching '{theme}' — see `scanner themes`")
    themes_mod.judge_theme(conn, row["id"], load_config(), progress=_echo_progress)


@main.command("refresh-prices")
def refresh_prices_cmd():
    """Refresh spot prices for every judged ticker (free — no Claude quota)."""
    from .prices import refresh_prices
    load_config()  # loads .env (FMP key)
    conn = db.connect()
    n = refresh_prices(conn, progress=_echo_progress)
    from .dashboard import write_dashboard
    write_dashboard(conn)
    print(f"refreshed {n} prices; dashboard updated")


@main.command()
def pending():
    """List the pending candidate pool."""
    conn = db.connect()
    rows = db.get_pending(conn)
    if not rows:
        print("pool is empty — run `scanner sweep`")
        return
    for p in rows:
        print(f"[{p['channel']:<9}] {p['ticker']:<6} {p['det_score'] or '?':<5} "
              f"{(p['first_seen'] or '')[:10]}  {p['why'][:90]}")
    print(f"\n{len(rows)} pending")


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
def app():
    """Launch the standalone desktop app (native window with a Run Scan button)."""
    try:
        from .app import launch
    except ImportError as e:
        raise click.ClickException(
            f"pywebview not installed ({e}). Run: uv sync") from e
    launch()


@main.command()
@click.option("--no-open", is_flag=True, help="Generate only; don't open in browser.")
def dashboard(no_open: bool):
    """Write the static reports/dashboard.html (offline fallback for the app)."""
    import webbrowser

    from .dashboard import write_dashboard

    conn = db.connect()
    path = write_dashboard(conn)
    print(f"dashboard written: {path}")
    if not no_open:
        webbrowser.open(f"file://{path}")


@main.command()
@click.argument("run_id", type=int, required=False)
@click.option("--holdings", "send_holdings", is_flag=True,
              help="Email the latest holdings calls instead of a scan digest.")
def email(run_id: int | None, send_holdings: bool):
    """(Re)send the results digest to your Gmail (needs GMAIL_* in .env)."""
    from .digest import email_enabled, render_holdings_digest, render_scan_digest, send_email

    cfg = load_config()
    conn = db.connect()
    if not email_enabled(cfg):
        raise click.ClickException(
            "email not configured — set GMAIL_ADDRESS and GMAIL_APP_PASSWORD in .env "
            "(Google Account → Security → 2-Step Verification → App passwords)")
    if send_holdings:
        subject, body = render_holdings_digest(conn, cfg)
    else:
        rid = run_id or db.latest_run_id(conn)
        if not rid:
            raise click.ClickException("no completed runs to email")
        subject, body = render_scan_digest(conn, rid, cfg)
    if not send_email(subject, body):
        raise click.ClickException("send failed — check the app password")


@main.command()
def insider():
    """Insider channel: fetch insider/congress purchases, rank, judge the top names."""
    from .insider import scan_insider
    scan_insider(db.connect(), load_config(), progress=_echo_progress)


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

    # interim read: return-since-flag vs SPY on live quotes — available from
    # day one, ages mixed (avg age shown); the horizons above stay canonical
    from .backtest import interim_read
    interim = interim_read(conn)
    if interim:
        print("\n--- INTERIM (since flag vs SPY, live quotes — unmatured, ages vary) ---")
        for v in ("supported", "mixed", "contradicted"):
            a = interim["by_verdict"].get(v)
            if a:
                print(f"  {v:<13} n={a['n']:>3}  avg {a['avg']:+.1f}%  "
                      f"win {a['win']}%  (avg age {a['avg_age']}d)")
        print("  by channel:")
        for chn, a in sorted(interim["by_channel"].items(),
                             key=lambda kv: -kv[1]["avg"]):
            print(f"    {chn:<11} n={a['n']:>3}  avg {a['avg']:+.1f}%  "
                  f"(avg age {a['avg_age']}d — don't compare unequal ages)")
        if interim["spearman"] is not None:
            print(f"  Spearman(judge score, excess) = {interim['spearman']:+.2f} "
                  f"(n={len(interim['picks'])})")

    if not any_elapsed:
        print("\nno horizons matured yet — shortest window is 2 weeks after flag date")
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

    # the v6 question: which DISCOVERY CHANNEL earns its judge slots?
    ch = [r for r in db.channel_performance(conn) if r["n_1m"]]
    if ch:
        print("\n--- per-channel cohorts (1m vs first flag) ---")
        for r in ch:
            hit = 100 * r["wins_1m"] / r["n_1m"]
            print(f"  {r['channel']:<9} avg {r['avg_1m']:+.1f}%  hit {hit:.0f}%  (n={r['n_1m']})")


@main.command(name="holdings-seed")
def holdings_seed():
    """Seed the holdings table with the positions from the brokerage snapshot."""
    from .holdings import seed_holdings
    n = seed_holdings(db.connect())
    print(f"seeded {n} positions (incl. CASH)")


@main.command()
def holdings():
    """List holdings + their latest hold/add/trim evaluations."""
    conn = db.connect()
    rows = db.get_holdings(conn)
    if not rows:
        print("no holdings — run `scanner holdings-seed` or add them in the app")
        return
    evals = db.latest_holding_evals(conn)
    _badge = {"hold": "= HOLD", "add": "+ ADD", "trim": "- TRIM"}
    for h in rows:
        if h["ticker"] == "CASH":
            print(f"CASH   ${h['qty']:,.2f}")
            continue
        e = evals.get(h["ticker"])
        tail = (f"  {_badge.get(e['action'], '?')} ({e['score']}) {e['note'][:70]}"
                if e else "  (not evaluated)")
        print(f"{h['ticker']:<6} qty {h['qty']:<9.4f} cost ${h['cost_basis'] or 0:<8.2f}{tail}")


@main.command(name="holdings-eval")
def holdings_eval():
    """Evaluate holdings: fresh events + bull/bear/judge -> hold/add/trim (needs FMP + claude)."""
    from .holdings import evaluate_holdings
    evaluate_holdings(db.connect(), load_config(), progress=_echo_progress)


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
