"""StockTwits trending symbols — free, no key. A crowding/attention signal:
what retail is piling into RIGHT NOW, with a short editorial summary of why.
"""
import httpx

URL = "https://api.stocktwits.com/api/2/trending/symbols.json"


def fetch_signals(cfg: dict) -> list[dict]:
    scfg = cfg.get("signals", {})
    if not scfg.get("stocktwits", True):
        return []
    try:
        r = httpx.get(URL, timeout=15, headers={"User-Agent": "media-stock-scanner"})
        r.raise_for_status()
        symbols = r.json().get("symbols", [])
    except Exception as e:
        print(f"  stocktwits: fetch failed ({e}) — skipping")
        return []

    out = []
    for s in symbols[: scfg.get("stocktwits_top", 15)]:
        ticker = (s.get("symbol") or "").upper()
        if not ticker or s.get("instrument_class") not in (None, "Stock"):
            continue
        rank = s.get("rank") or 99
        watchers = s.get("watchlist_count") or 0
        summary = ((s.get("trends") or {}).get("summary") or "").strip()
        if len(summary) > 220:
            summary = summary[:217] + "..."
        label = f"trending #{rank} on StockTwits ({watchers:,} watchers)"
        if summary:
            label += f": {summary}"
        out.append({"ticker": ticker, "source": "stocktwits", "signal": label,
                    "strength": round(max(0.0, (31 - rank) / 30), 3)})
    return out
