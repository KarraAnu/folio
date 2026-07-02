import httpx

from .config import fmp_api_key
from .sources.fmp import enrich_ticker


def enrich(candidates: list[dict], cfg: dict) -> list[dict]:
    """Attach FMP fundamentals + risk flags. Unknown tickers are dropped."""
    if not fmp_api_key():
        print("  enrich: FMP_API_KEY not set — skipping enrichment/validation")
        return candidates

    ec = cfg["enrich"]
    kept = []
    with httpx.Client(timeout=20) as client:
        for c in candidates:
            data = enrich_ticker(client, c["ticker"])
            if not data:
                print(f"  enrich: {c['ticker']} not found on FMP — dropping")
                continue
            c["enrichment"] = data
            if not c.get("company"):
                c["company"] = data["company"]
            flags = []
            mcap = data.get("market_cap") or 0
            if mcap and mcap < ec["microcap_threshold_usd"]:
                flags.append(f"microcap (${mcap / 1e6:.0f}M)")
            chg3m = data.get("chg_3m_pct")
            if chg3m is not None and chg3m > ec["ran_up_3mo_pct"]:
                flags.append(f"already ran up {chg3m:.0f}% in 3mo — idea may be priced in")
            c["flags"] = flags
            kept.append(c)
    return kept
