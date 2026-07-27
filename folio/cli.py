"""folio CLI — a portfolio system, not an idea feed."""
import click

from . import db as fdb


def _panel(conn):
    from .data import Panel
    return Panel(conn)


@click.group()
def main():
    """folio — factor-ranked target book with an LLM risk gate."""
    from dotenv import load_dotenv
    load_dotenv()


@main.command()
@click.option("--names", default=1100, help="universe size (by market cap)")
@click.option("--min-mcap", default=2e9)
def sync(names, min_mcap):
    """Refresh market data (universe, prices, fundamentals, earnings, insider)."""
    from . import data
    conn = fdb.connect()
    uni = data.fetch_universe(min_mcap=min_mcap, max_names=names)
    if not uni:
        raise click.ClickException("no universe — is FMP_API_KEY set?")
    fdb.put_universe(conn, uni)
    click.echo(f"universe: {len(uni)} names")
    data.sync(conn, tickers=[u["ticker"] for u in uni], progress=click.echo)
    click.echo("sync complete")


@main.command()
@click.option("--asof", default=None, help="date to build for (default: latest)")
@click.option("--n", default=None, type=int, help="core positions")
@click.option("--no-llm", is_flag=True, help="deterministic gates only (no quota)")
@click.option("--dry-run", is_flag=True, help="don't persist")
def rebalance(asof, n, no_llm, dry_run):
    """Build the target book for today (or --asof) and persist it."""
    from . import evaluate, gate, portfolio
    conn = fdb.connect()
    p = _panel(conn)
    d = asof or p.calendar[-1]
    rows = portfolio.build_target(p, d, core_n=n or portfolio.CORE_N)
    if not rows:
        raise click.ClickException("not enough data to build a book — run `folio sync`")
    gate.apply_deterministic(p, rows, d)
    rid = None
    if not dry_run:
        rid = fdb.start_rebalance(conn, d, kind="live")
    if not no_llm:
        gate.llm_veto(rows, p, d, conn=conn, rebalance_id=rid, progress=click.echo)
    if not dry_run:
        fdb.put_targets(conn, rid, rows)
        kept = evaluate.record_paper(conn, rid, rows)
        click.echo(f"rebalance #{rid} saved — {kept} paper positions")
    click.echo(f"\n{'#':>3} {'ticker':<7}{'sleeve':<9}{'sector':<22}{'comp':>6} {'gate':<7} reason")
    for r in rows:
        click.echo(f"{r['rank']:>3} {r['ticker']:<7}{r['sleeve']:<9}"
                   f"{(r.get('sector') or '?')[:20]:<22}{r['composite']:>+6.2f} "
                   f"{r['gate']:<7} {r.get('gate_reason','')[:44]}")


@main.command()
def book():
    """Show the latest target book and what to change vs your holdings."""
    from . import portfolio
    conn = fdb.connect()
    row = fdb.latest_rebalance(conn)
    if not row:
        raise click.ClickException("no rebalance yet — run `folio rebalance`")
    p = _panel(conn)
    tgt = fdb.get_targets(conn, row["id"])
    holds = fdb.get_holdings(conn)
    px = {t: p.price(t, p.calendar[-1], "last")
          for t in {r["ticker"] for r in tgt} | {h["ticker"] for h in holds}}
    click.echo(f"target book as of {row['asof']} (rebalance #{row['id']})\n")
    for d_ in portfolio.deltas(tgt, holds, {k: v for k, v in px.items() if v}):
        click.echo(f"  {d_['action'].upper():<5} {d_['ticker']:<7}"
                   f" target {d_['target_w']*100:>5.1f}%  current {d_['current_w']*100:>5.1f}%")
    conc = portfolio.concentration(holds, {k: v for k, v in px.items() if v}, p.sector)
    if conc["total"]:
        click.echo(f"\nconcentration — top name {conc['names'][0][0]} "
                   f"{conc['names'][0][1]*100:.0f}% of ${conc['total']:,.0f}")
        for s, w in conc["sectors"][:4]:
            click.echo(f"  {s:<26}{w*100:>5.0f}%")


@main.command()
@click.option("--gate/--no-gate", "use_gate", default=True)
def evaluate_cmd(use_gate):
    """Walk the strategy forward vs SPY and vs a RANDOM control arm."""
    from . import evaluate
    conn = fdb.connect()
    p = _panel(conn)
    rows = evaluate.backtest(p, use_gate=use_gate, progress=click.echo)
    s = evaluate.summarize(rows)
    if not s["periods"]:
        raise click.ClickException("not enough history — run `folio sync`")
    click.echo(f"\n{s['periods']} overlapping quarters ({s['years']:.1f}yr of "
               f"non-overlapping holds used for compounding)")
    click.echo(f"  cumulative   strategy {s['cum_strategy']:+.0f}%   "
               f"random control {s['cum_control']:+.0f}%   SPY {s['cum_spy']:+.0f}%")
    click.echo(f"  annualized   strategy {s['ann_strategy']:+.1f}%/yr gross   "
               f"{s['ann_net']:+.1f}%/yr NET of costs   SPY {s['ann_spy']:+.1f}%/yr")
    click.echo(f"  turnover     {s['turnover']*100:.0f}% of the book per rebalance "
               f"→ {s['cost_per_period']:.2f}%/period at {s['bps']:.0f}bps/side")
    click.echo(f"  vs SPY       {s['avg_vs_spy']:+.2f}%/period  win {s['win_vs_spy']:.0f}%  "
               f"p={evaluate.permutation_p(rows,'vs_spy'):.3f}")
    click.echo(f"  vs CONTROL   {s['avg_vs_control']:+.2f}%/period  win {s['win_vs_control']:.0f}%  "
               f"p={evaluate.permutation_p(rows,'vs_control'):.3f}   <- the honest test")
    click.echo(f"  IR {s['ir']:.2f}   max drawdown {s['max_dd']:.1f}%")


main.add_command(evaluate_cmd, name="evaluate")


@main.command()
def mark():
    """Mark the live paper portfolio to market."""
    from . import evaluate
    conn = fdb.connect()
    m = evaluate.mark_paper(conn, _panel(conn))
    if not m:
        raise click.ClickException("no paper positions yet — run `folio rebalance`")
    click.echo(f"since {m['since']} ({m['n']} positions): strategy {m['strategy']:+.2f}%  "
               f"SPY {m['spy']:+.2f}%  excess {m['excess']:+.2f}%")


@main.command()
@click.argument("ticker")
@click.argument("qty", type=float)
@click.argument("cost", type=float, required=False)
def hold(ticker, qty, cost):
    """Record a holding: folio hold MU 3 2700"""
    conn = fdb.connect()
    fdb.set_holding(conn, ticker, qty, cost)
    click.echo(f"{ticker.upper()}: qty {qty} cost {cost}")


@main.command("import-holdings")
@click.option("--from", "src", default="scanner.db", help="source sqlite file")
def import_holdings(src):
    """One-time import of positions from the v7 scanner database."""
    import sqlite3
    from pathlib import Path
    path = Path(src)
    if not path.exists():
        raise click.ClickException(f"{path} not found")
    old = sqlite3.connect(path)
    old.row_factory = sqlite3.Row
    try:
        rows = list(old.execute("SELECT ticker, qty, cost_basis FROM holdings"))
    except sqlite3.OperationalError as e:
        raise click.ClickException(f"no holdings table in {path}: {e}") from e
    finally:
        old.close()
    conn = fdb.connect()
    n = 0
    for r in rows:
        fdb.set_holding(conn, r["ticker"], r["qty"], r["cost_basis"])
        n += 1
    click.echo(f"imported {n} positions from {path}")


@main.command()
def app():
    """Open the desktop app (native window — no browser)."""
    from .app import launch
    launch()


@main.command()
@click.option("--port", default=8808)
def serve(port):
    """Serve the same UI over HTTP (for an always-on box / phone access)."""
    from .web import serve as _serve
    _serve(port=port)
