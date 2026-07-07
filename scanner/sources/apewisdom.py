"""ApeWisdom Reddit mention counts — free, no key. Mentions + 24h velocity
across WSB-style subreddits: an attention/crowding signal with acceleration.
"""
import httpx

URL = "https://apewisdom.io/api/v1.0/filter/all-stocks/page/1"


def fetch_signals(cfg: dict) -> list[dict]:
    scfg = cfg.get("signals", {})
    if not scfg.get("apewisdom", True):
        return []
    try:
        r = httpx.get(URL, timeout=15, headers={"User-Agent": "media-stock-scanner"})
        r.raise_for_status()
        results = r.json().get("results", [])
    except Exception as e:
        print(f"  apewisdom: fetch failed ({e}) — skipping")
        return []

    out = []
    for s in results[: scfg.get("apewisdom_top", 15)]:
        ticker = (s.get("ticker") or "").upper()
        if not ticker:
            continue
        mentions = int(s.get("mentions") or 0)
        prev = int(s.get("mentions_24h_ago") or 0)
        rank = int(s.get("rank") or 99)
        ratio = mentions / prev if prev else None
        label = f"reddit mentions {mentions} (rank #{rank}"
        if ratio is not None:
            label += f", {ratio:.1f}x vs 24h ago"
        label += ")"
        accel = min(1.0, (ratio or 1.0) / 4)
        out.append({"ticker": ticker, "source": "apewisdom", "signal": label,
                    "strength": round(max(0.0, (16 - rank) / 15) * accel, 3)})
    return out
