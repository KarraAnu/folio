import re

import httpx

from ..config import fmp_api_key
from ..db import Item

BASE = "https://financialmodelingprep.com"

# templated aggregator headlines (Zacks etc.) — listicle churn, not idea signal,
# and their repeated phrasing pollutes the keyword-velocity baseline
_BOILERPLATE_RE = re.compile(
    r"here'?s why|is a great (dividend|value|growth|momentum)|zacks (rank|industry)"
    r"|should you (buy|invest)|reasons? to (buy|hold|sell)|stocks? to (buy|watch)"
    r"|what you need to know|top \d+ (stocks|picks)|best .* stocks"
    # securities-lawsuit PR spam (law firms mass-post these for any dip)
    r"|class action|lead plaintiff|investor alert|shareholder alert|law (firm|offices)"
    r"|investors? who lost|deadline reminder|securities fraud",
    re.I,
)


def _get(client: httpx.Client, path: str, quiet: bool = False, **params) -> list | dict | None:
    params["apikey"] = fmp_api_key()
    try:
        resp = client.get(f"{BASE}{path}", params=params)
        resp.raise_for_status()
        return resp.json()
    except httpx.HTTPStatusError as e:
        if not quiet:
            print(f"  fmp {path}: HTTP {e.response.status_code} — check FMP plan/endpoint access")
        return None
    except httpx.HTTPError as e:
        if not quiet:
            print(f"  fmp {path}: fetch failed ({e})")
        return None


def fetch(cfg: dict) -> list[Item]:
    """Latest stock news + press releases. Skipped (with a notice) if no API key."""
    if not fmp_api_key():
        print("  fmp: FMP_API_KEY not set — skipping FMP news/press releases")
        return []
    items: list[Item] = []
    with httpx.Client(timeout=20) as client:
        # Stable endpoints first; fall back to legacy v3 paths if the plan doesn't cover them.
        news = _get(client, "/stable/news/stock-latest", limit=cfg["fmp"]["news_limit"])
        if news is None:
            news = _get(client, "/api/v3/stock_news", limit=cfg["fmp"]["news_limit"])
        for n in news or []:
            url = n.get("url", "")
            if not n.get("title") or not url or _BOILERPLATE_RE.search(n["title"]):
                continue
            items.append(Item(
                source="fmp/news",
                external_id=url,
                title=f"[{n.get('symbol') or '?'}] {n['title']}",
                body=(n.get("text") or "")[:1500],
                url=url,
                engagement=1.0,
                published_at=n.get("publishedDate"),
            ))
        releases = _get(client, "/stable/news/press-releases-latest", quiet=True,
                        limit=cfg["fmp"]["press_release_limit"])
        if releases is None:
            releases = _get(client, "/api/v3/press-releases", quiet=True,
                            limit=cfg["fmp"]["press_release_limit"])
        if releases is None:
            print("  fmp: press releases not available on this FMP plan — skipping")
        for r in releases or []:
            title = r.get("title")
            if not title:
                continue
            ext_id = f"{r.get('symbol', '')}-{r.get('date') or r.get('publishedDate', '')}-{title[:60]}"
            items.append(Item(
                source="fmp/press",
                external_id=ext_id,
                title=f"[{r.get('symbol') or '?'}] {title}",
                body=(r.get("text") or "")[:1500],
                url=r.get("url", ""),
                engagement=1.0,
                published_at=r.get("date") or r.get("publishedDate"),
            ))
        items.extend(_fetch_transcripts(client, cfg))
    return items


def _fetch_transcripts(client: httpx.Client, cfg: dict) -> list[Item]:
    """Latest earnings-call transcripts; the opening prepared remarks carry the
    demand-inflection signal. Quietly skipped if the plan doesn't include them."""
    limit = cfg["fmp"].get("transcripts_limit", 0)
    if not limit:
        return []
    data = _get(client, "/stable/earning-call-transcript-latest", quiet=True, limit=limit)
    if data is None:
        data = _get(client, "/api/v4/batch_earning_call_transcript", quiet=True, limit=limit)
    if not isinstance(data, list):
        print("  fmp: earnings transcripts not available on this FMP plan — skipping")
        return []
    items = []
    for t in data[:limit]:
        sym = t.get("symbol")
        content = (t.get("content") or "").strip()
        if not sym or len(content) < 200:
            continue
        period = f"Q{t.get('quarter', '?')} {t.get('year', '?')}"
        items.append(Item(
            source="fmp/transcript",
            external_id=f"{sym}-{period}",
            title=f"[{sym}] earnings call {period} — prepared remarks",
            body=content[:1500],
            url="",
            engagement=1.0,
            published_at=t.get("date"),
        ))
    return items


def enrich_ticker(client: httpx.Client, ticker: str) -> dict | None:
    """Profile + price performance for one ticker. Returns None if unknown ticker."""
    profile = _get(client, f"/stable/profile", symbol=ticker)
    if profile is None:
        profile = _get(client, f"/api/v3/profile/{ticker}")
    if not profile:
        return None
    p = profile[0] if isinstance(profile, list) else profile
    perf = _get(client, "/stable/stock-price-change", symbol=ticker)
    if perf is None:
        perf = _get(client, f"/api/v3/stock-price-change/{ticker}")
    pc = (perf[0] if perf else {}) or {}
    return {
        "company": p.get("companyName", ""),
        "sector": p.get("sector", ""),
        "industry": p.get("industry", ""),
        "market_cap": p.get("mktCap") or p.get("marketCap"),
        "price": p.get("price"),
        "exchange": p.get("exchangeShortName") or p.get("exchange", ""),
        "chg_1m_pct": pc.get("1M"),
        "chg_3m_pct": pc.get("3M"),
        "chg_1y_pct": pc.get("1Y"),
    }
