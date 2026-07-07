"""Deterministic ticker-mention extraction from fetched media items.

Catches tickers named directly in titles/bodies ($CASHTAG or validated bare
uppercase) across ALL fetched items — not just the shortlist the LLM sees —
and tracks mention velocity across runs, mirroring the keyword-velocity signal.
"""
import re

from . import db
from .db import Item

# real tickers that are also everyday words / finance jargon — these count
# ONLY when cashtagged ($ON, $NOW, $AI), never as bare uppercase words
AMBIGUOUS = {
    "A", "B", "C", "D", "E", "F", "G", "H", "I", "J", "K", "L", "M", "O", "R",
    "S", "T", "U", "V", "W", "X", "Y", "Z",
    "ALL", "AI", "ARE", "AN", "BE", "BIG", "BUY", "CAN", "CEO", "COST", "DD",
    "EAT", "EDIT", "EV", "EVER", "FAST", "FOR", "FUND", "GAIN", "GO", "GOOD",
    "HAS", "HE", "HOLD", "HOPE", "HUGE", "IT", "JOB", "LIFE", "LOVE", "LOW",
    "MAIN", "MAN", "NEW", "NEXT", "NICE", "NOW", "ON", "ONE", "OPEN", "OR",
    "OUT", "PAY", "PEAK", "PLAY", "POST", "PSA", "REAL", "RUN", "SAFE", "SEE",
    "SELF", "SHIP", "SO", "STAY", "SUB", "TALK", "TECH", "TELL", "TWO", "UP",
    "USA", "VERY", "WELL", "WHO", "WIN", "YOU",
}

_CASHTAG = re.compile(r"\$([A-Za-z]{1,5})\b")
_BARE = re.compile(r"\b([A-Z]{2,5})\b")

SYMBOLS_MAX_AGE_DAYS = 7


def refresh_symbols(conn, cfg: dict, progress=print) -> int:
    """Refresh the FMP symbol-universe cache if stale (validation list only —
    live signals are always fetched fresh). Returns cached symbol count."""
    age = db.symbols_age_days(conn)
    if age is not None and age < SYMBOLS_MAX_AGE_DAYS:
        return len(db.all_symbols(conn))
    from .sources.fmp import fetch_stock_list
    rows = fetch_stock_list()
    if rows:
        db.replace_symbols(conn, rows)
        progress(f"  symbols: universe cache refreshed ({len(rows)} tickers)")
    elif age is None:
        progress("  symbols: no universe cache (FMP key missing?) — "
                 "bare-word ticker mentions disabled, cashtags still count")
    return len(db.all_symbols(conn))


def extract_mentions(items: list[Item], universe: set[str]) -> dict[str, int]:
    """Per-ticker count of items mentioning it. Cashtags always count (when in
    the universe, or when there is no universe to check against); bare
    uppercase words must be in the universe and not AMBIGUOUS."""
    counts: dict[str, int] = {}
    for it in items:
        text = f"{it.title} {it.body or ''}"
        found = set()
        for m in _CASHTAG.finditer(text):
            t = m.group(1).upper()
            if not universe or t in universe:
                found.add(t)
        for m in _BARE.finditer(text):
            t = m.group(1)
            if universe and t in universe and t not in AMBIGUOUS:
                found.add(t)
        for t in found:
            counts[t] = counts.get(t, 0) + 1
    return counts


def mention_signals(counts: dict[str, int], baseline: dict[str, float],
                    min_count: int = 3, min_ratio: float = 3.0) -> list[dict]:
    """Tickers whose media mentions are accelerating vs the recent-run baseline."""
    out = []
    for t, c in counts.items():
        if c < min_count:
            continue
        base = baseline.get(t, 0.0)
        ratio = c / base if base else None
        if ratio is not None and ratio < min_ratio:
            continue
        label = (f"media mentions {c} this scan ({ratio:.1f}x baseline)" if ratio
                 else f"media mentions {c} this scan (new — no baseline)")
        strength = min(1.0, c / 10) * (0.5 if ratio is None else min(1.0, ratio / 6))
        out.append({"ticker": t, "source": "media", "signal": label,
                    "strength": round(strength, 3)})
    return out
