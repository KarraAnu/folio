"""Refresh spot prices for every judged ticker — free (no Claude quota).

The judge's verdict is expensive to refresh (re-run bull/bear/judge); the
market reality around it is not. This pulls a current quote per judged name
so the leaderboard shows each standing score against what the stock has
actually done since — stale scores get context, not concealment.
"""
from concurrent.futures import ThreadPoolExecutor

import httpx

from . import db
from .sources import fmp


def judged_tickers(conn) -> list[str]:
    """Every judged name plus current holdings — both want live drift."""
    judged = {r["ticker"] for r in conn.execute(
        "SELECT DISTINCT ticker FROM candidates WHERE vet_verdict IS NOT NULL")}
    held = {h["ticker"] for h in db.get_holdings(conn) if h["ticker"] != "CASH"}
    return sorted(judged | held)


def refresh_prices(conn, progress=print, tickers: list[str] | None = None) -> int:
    """Fetch + store spot prices for judged names, plus SPY spot + recent EOD
    history so the leaderboard can benchmark each name's drift to the market.
    Returns count of names refreshed."""
    from datetime import date, timedelta
    tickers = tickers if tickers is not None else judged_tickers(conn)
    if not tickers:
        return 0
    prices: dict[str, float] = {}
    with httpx.Client(timeout=15) as client:
        def one(t):
            try:
                return t, fmp.fetch_quote_price(client, t)
            except Exception:
                return t, None
        with ThreadPoolExecutor(max_workers=8) as pool:
            for t, p in pool.map(one, [*tickers, "SPY"]):  # SPY spot for the benchmark
                if p:
                    prices[t] = p
        try:  # SPY EOD history covering the oldest live judgment window (~90d)
            start = (date.today() - timedelta(days=95)).isoformat()
            hist = fmp._get(client, "/stable/historical-price-eod/light", quiet=True,
                            symbol="SPY", **{"from": start, "to": date.today().isoformat()})
            closes = {r["date"][:10]: (r.get("price") or r.get("close"))
                      for r in (hist or []) if r.get("date")}
            if closes:
                db.save_spy_closes(conn, closes)
        except Exception:
            pass  # names still get raw drift; only the vs-SPY column degrades
    db.save_price_snapshot(conn, prices)
    n = len([t for t in prices if t != "SPY"])
    progress(f"  prices: refreshed {n}/{len(tickers)} judged tickers (+SPY benchmark)")
    return n
