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
    return [r["ticker"] for r in conn.execute(
        "SELECT DISTINCT ticker FROM candidates WHERE vet_verdict IS NOT NULL")]


def refresh_prices(conn, progress=print, tickers: list[str] | None = None) -> int:
    """Fetch + store spot prices for judged names. Returns count refreshed."""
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
            for t, p in pool.map(one, tickers):
                if p:
                    prices[t] = p
    db.save_price_snapshot(conn, prices)
    progress(f"  prices: refreshed {len(prices)}/{len(tickers)} judged tickers")
    return len(prices)
