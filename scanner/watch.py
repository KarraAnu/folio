"""Holdings early-warning + earnings-catalyst awareness (deterministic, no LLM).

Runs inside the daily sweep. Nothing here is a monitor — the tool only knows
things when a run happens, so absolute dates are stored and every UI computes
"in N days" at view time.
"""
from datetime import date

import httpx

from . import db
from .sources import fmp

# flag thresholds — deliberately loud-only; a watch line should mean something
REV_CUT_30D = -3.0        # consensus EPS cut % over 30d
REV_CUT_90D = -8.0        # or a deeper cut over 90d
PRICE_DROP_1M = -10.0     # 1-month drawdown %
INSIDER_SALES_MIN = 1e6   # $ of open-market sales in 30d
EARNINGS_SOON_DAYS = 7


def holding_flags(est: dict, chg: dict, sold_dollars: float | None,
                  next_earnings: str | None, today: date,
                  price: float | None = None,
                  target: float | None = None) -> list[str]:
    """Pure flag logic: which loud, checkable warnings apply to one holding."""
    flags = []
    # fragility divergence (the pre-crash IBM signature): price past what
    # analysts will underwrite while targets aren't rising and estimates
    # aren't chasing — rallies WITH street support never qualify
    if price and target and price > target:
        ptm = est.get("pt_momentum_pct")
        r90 = est.get("rev_90d_pct")
        if (ptm is None or ptm <= 0) and (r90 is None or r90 < 5):
            flags.append(f"priced past consensus target (${price:,.0f} vs "
                         f"${target:,.0f}) with targets/estimates not rising")
    r30, r90 = est.get("rev_30d_pct"), est.get("rev_90d_pct")
    if r30 is not None and r30 <= REV_CUT_30D:
        flags.append(f"consensus EPS cut {r30:+.0f}% (30d)")
    elif r90 is not None and r90 <= REV_CUT_90D:
        flags.append(f"consensus EPS cut {r90:+.0f}% (90d)")
    m1 = chg.get("chg_1m_pct")
    if m1 is not None and m1 <= PRICE_DROP_1M:
        flags.append(f"price {m1:+.0f}% in a month")
    if sold_dollars and sold_dollars >= INSIDER_SALES_MIN:
        flags.append(f"insider selling ${sold_dollars / 1e6:.1f}M (30d)")
    if next_earnings:
        days = (date.fromisoformat(next_earnings) - today).days
        if 0 <= days <= EARNINGS_SOON_DAYS:
            flags.append(f"reports {next_earnings}")
    return flags


def run_watch(conn, cfg: dict, progress=print):
    """Refresh earnings dates for pool+holdings tickers, then flag holdings."""
    holds = [h["ticker"] for h in db.get_holdings(conn) if h["ticker"] != "CASH"]
    pool = {p["ticker"] for p in db.get_pending(conn)}

    edates = fmp.fetch_earnings_next(days=21)
    if not edates:  # the sweep just made hundreds of calls — likely rate-limited
        import time
        time.sleep(5)
        edates = fmp.fetch_earnings_next(days=21)
    interest = pool | set(holds)
    known = {t: edates[t] for t in interest if t in edates}
    if edates:
        db.save_earnings_dates(conn, known)
        progress(f"  watch: {len(known)} upcoming report dates "
                 f"for pool/holdings tickers")
    else:
        progress("  watch: earnings calendar unavailable this run — "
                 "keeping previously stored dates")

    if not holds:
        db.save_holdings_watch(conn, [])
        return
    cache = db.all_estimate_cache(conn, max_age_days=14)
    today = date.today()
    rows = []
    with httpx.Client(timeout=15) as client:
        for t in holds:
            try:
                chg = fmp.fetch_price_change(client, t)
            except Exception:
                chg = {}
            try:
                sold = fmp.fetch_insider_sales_dollars(client, t)
            except Exception:
                sold = None
            try:
                price = fmp.fetch_quote_price(client, t)
                target = fmp.fetch_target_consensus(client, t)
            except Exception:
                price = target = None
            flags = holding_flags(cache.get(t, {}), chg, sold,
                                  known.get(t), today,
                                  price=price, target=target)
            if flags:
                rows.append({"ticker": t, "flags": flags})
    db.save_holdings_watch(conn, rows)
    if rows:
        progress("watch: " + "; ".join(
            f"{r['ticker']} ⚠ {' · '.join(r['flags'])}" for r in rows))
    else:
        progress("watch: holdings clean")
