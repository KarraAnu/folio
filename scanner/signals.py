"""Ticker-signal layer (v3): ticker-first activity readings gathered fresh each
run, alongside the theme-first media items.

Sources: StockTwits trending, ApeWisdom reddit mentions, FMP insider-buy
clusters / congress purchases / biggest gainers, plus deterministic media-
mention velocity from our own fetched items.

How they feed the run:
- extraction gets a hint block (connect items <-> active tickers; a strong
  insider/congress signal may seed a candidate by itself)
- the merge pass gets the same table for corroboration while re-scoring
- the vet judge gets each candidate's signals with crowding framing: social
  attention is a BEAR-side caution, insider/congress buys BULL-side support.
Signals never add score points by themselves — the edge is novelty.
"""
from concurrent.futures import ThreadPoolExecutor

from . import db
from .db import Item
from .sources import apewisdom, fmp, stocktwits
from .tickers import extract_mentions, mention_signals, refresh_symbols

# attention sources indicate crowding; action sources indicate conviction money
ATTENTION = {"stocktwits", "apewisdom", "gainers", "media"}
ACTION = {"insider", "congress"}


def gather_signals(conn, run_id: int | None, items: list[Item], cfg: dict,
                   progress=print) -> dict:
    """Fetch + aggregate all ticker signals. Returns
    {"by_ticker": {T: [str,...]}, "hint_lines": [str,...]}. Degrades to empty
    on any failure — signals are additive, never load-bearing."""
    scfg = cfg.get("signals", {})
    if not scfg.get("enabled", True):
        return {"by_ticker": {}, "hint_lines": []}

    signals: list[dict] = []
    try:
        n_symbols = refresh_symbols(conn, cfg, progress)
        universe = db.all_symbols(conn) if n_symbols else set()
        counts = extract_mentions(items, universe)
        next_run = run_id if run_id is not None else (db.latest_run_id(conn) or 0) + 1
        baseline = db.baseline_ticker_mentions(conn, before_run=next_run)
        signals.extend(mention_signals(counts, baseline))
        if run_id is not None and counts:
            db.save_ticker_mentions(conn, run_id, counts)
    except Exception as e:
        progress(f"  signals: media-mention extraction failed ({e}) — continuing")

    fetchers = {"stocktwits": stocktwits.fetch_signals,
                "apewisdom": apewisdom.fetch_signals,
                "fmp": fmp.fetch_signals}
    with ThreadPoolExecutor(max_workers=len(fetchers)) as pool:
        futures = {name: pool.submit(fn, cfg) for name, fn in fetchers.items()}
        for name, fut in futures.items():
            try:
                signals.extend(fut.result())
            except Exception as e:
                progress(f"  signals: {name} failed ({e}) — continuing")

    by_ticker: dict[str, list[str]] = {}
    strength: dict[str, float] = {}
    for s in signals:
        by_ticker.setdefault(s["ticker"], []).append(s["signal"])
        strength[s["ticker"]] = strength.get(s["ticker"], 0.0) + (s.get("strength") or 0)

    if run_id is not None and signals:
        db.save_ticker_signals(conn, run_id, signals)

    top = sorted(strength, key=strength.get, reverse=True)[: scfg.get("hint_lines", 12)]
    hint_lines = [f"{t}: " + "; ".join(by_ticker[t]) for t in top]
    per_source = {}
    for s in signals:
        per_source[s["source"]] = per_source.get(s["source"], 0) + 1
    progress("  signals: " + (", ".join(f"{k} {v}" for k, v in sorted(per_source.items()))
                              if per_source else "none gathered"))
    return {"by_ticker": by_ticker, "hint_lines": hint_lines}
