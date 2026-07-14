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


def fetch_stock_list() -> list[tuple[str, str]]:
    """Full symbol universe (ticker, name) for mention validation. [] if no key."""
    if not fmp_api_key():
        return []
    with httpx.Client(timeout=30) as client:
        data = _get(client, "/stable/stock-list", quiet=True)
        if data is None:
            data = _get(client, "/api/v3/stock/list", quiet=True)
    if not isinstance(data, list):
        return []
    return [((d.get("symbol") or "").upper(), d.get("companyName") or d.get("name") or "")
            for d in data if d.get("symbol")]


def fetch_universe(min_market_cap: float = 300e6, max_pages: int = 5) -> list[dict]:
    """Liquid US universe via the company screener (weekly refresh)."""
    if not fmp_api_key():
        return []
    out: list[dict] = []
    seen: set[str] = set()  # screener pages overlap — dedupe so counts are honest
    with httpx.Client(timeout=30) as client:
        for page in range(max_pages):
            data = _get(client, "/stable/company-screener", quiet=True,
                        marketCapMoreThan=int(min_market_cap), country="US",
                        isActivelyTrading="true", isEtf="false", isFund="false",
                        limit=1000, page=page)
            if not isinstance(data, list) or not data:
                break
            for d in data:
                sym = (d.get("symbol") or "").upper()
                if not sym or "." in sym or sym in seen:  # skip foreign share classes
                    continue
                seen.add(sym)
                out.append({
                    "ticker": sym, "name": d.get("companyName", ""),
                    "sector": d.get("sector", ""), "industry": d.get("industry", ""),
                    "market_cap": d.get("marketCap"), "price": d.get("price"),
                    "volume": d.get("volume"), "beta": d.get("beta"),
                    "exchange": d.get("exchangeShortName", ""),
                })
            if len(data) < 1000:
                break
    return out


def fetch_earnings_calendar(days_back: int = 3) -> list[dict]:
    """Recent earnings reports with actual vs estimated EPS/revenue (PEAD)."""
    if not fmp_api_key():
        return []
    from datetime import date, timedelta
    to = date.today()
    frm = to - timedelta(days=days_back)
    with httpx.Client(timeout=20) as client:
        data = _get(client, "/stable/earnings-calendar", quiet=True,
                    **{"from": frm.isoformat(), "to": to.isoformat()})
    return data if isinstance(data, list) else []


def fetch_price_change(client: httpx.Client, ticker: str) -> dict:
    """Momentum snapshot {chg_1m/3m/6m/1y_pct} for one ticker."""
    perf = _get(client, "/stable/stock-price-change", quiet=True, symbol=ticker)
    p = (perf[0] if isinstance(perf, list) and perf else {}) or {}
    return {"chg_1m_pct": p.get("1M"), "chg_3m_pct": p.get("3M"),
            "chg_6m_pct": p.get("6M"), "chg_1y_pct": p.get("1Y")}


def fetch_earnings_next(days: int = 21) -> dict[str, str]:
    """Earliest scheduled report date per symbol over the next N days."""
    if not fmp_api_key():
        return {}
    from datetime import date, timedelta
    today = date.today()
    out: dict[str, str] = {}
    with httpx.Client(timeout=30) as client:
        data = _get(client, "/stable/earnings-calendar", quiet=True,
                    **{"from": today.isoformat(),
                       "to": (today + timedelta(days=days)).isoformat()})
    for r in data if isinstance(data, list) else []:
        sym = (r.get("symbol") or "").upper()
        d = (r.get("date") or "")[:10]
        if sym and d and (sym not in out or d < out[sym]):
            out[sym] = d
    return out


def fetch_quote_price(client: httpx.Client, ticker: str) -> float | None:
    data = _get(client, "/stable/quote", quiet=True, symbol=ticker)
    if isinstance(data, list) and data and data[0].get("price") is not None:
        return float(data[0]["price"])
    return None


def fetch_target_consensus(client: httpx.Client, ticker: str) -> float | None:
    """Analyst consensus price target (None when uncovered/unavailable)."""
    data = _get(client, "/stable/price-target-consensus", quiet=True, symbol=ticker)
    if isinstance(data, list) and data and data[0].get("targetConsensus"):
        return float(data[0]["targetConsensus"])
    return None


def fetch_insider_sales_dollars(client: httpx.Client, ticker: str,
                                days: int = 30) -> float | None:
    """Open-market insider sales ($, S-Sale filings) in the window; None on error."""
    from datetime import date, timedelta
    data = _get(client, "/stable/insider-trading/search", quiet=True,
                symbol=ticker, transactionType="S-Sale", page=0, limit=100)
    if not isinstance(data, list):
        return None
    cutoff = (date.today() - timedelta(days=days)).isoformat()
    return sum((r.get("securitiesTransacted") or 0) * (r.get("price") or 0)
               for r in data if (r.get("transactionDate") or "") >= cutoff)


def fetch_insider_purchases(lookback_days: int = 30, max_pages: int = 10) -> list[dict]:
    """Raw open-market insider purchase filings (Form 4, P-Purchase) within the
    lookback window. Server-side filtered — purchases are ~5-10% of filings, so
    a few pages cover weeks."""
    if not fmp_api_key():
        return []
    from datetime import datetime, timedelta, timezone
    cutoff = (datetime.now(timezone.utc) - timedelta(days=lookback_days)).strftime("%Y-%m-%d")
    out: list[dict] = []
    with httpx.Client(timeout=20) as client:
        for page in range(max_pages):
            data = _get(client, "/stable/insider-trading/search", quiet=True,
                        transactionType="P-Purchase", page=page, limit=100)
            if not isinstance(data, list) or not data:
                break
            out.extend(d for d in data if (d.get("filingDate") or "") >= cutoff)
            if (data[-1].get("filingDate") or "") < cutoff:
                break
    return out


def fetch_congress_purchases(pages: int = 2) -> list[dict]:
    """Recent senate + house PURCHASE disclosures (STOCK Act filings — note the
    30-45 day legal disclosure lag)."""
    if not fmp_api_key():
        return []
    out: list[dict] = []
    with httpx.Client(timeout=20) as client:
        for chamber, path in (("senate", "/stable/senate-latest"),
                              ("house", "/stable/house-latest")):
            for page in range(pages):
                data = _get(client, path, quiet=True, page=page, limit=100)
                if not isinstance(data, list) or not data:
                    break
                out.extend({**d, "chamber": chamber} for d in data
                           if "purchase" in str(d.get("type", "")).lower())
    return out


def fetch_signals(cfg: dict) -> list[dict]:
    """Ticker-first activity signals from FMP endpoints already on the plan:
    insider-buy clusters, congress (senate+house) purchases, biggest gainers."""
    scfg = cfg.get("signals", {})
    if not fmp_api_key():
        return []
    out: list[dict] = []
    with httpx.Client(timeout=20) as client:
        if scfg.get("fmp_insider", True):
            out.extend(_insider_signals(client))
        if scfg.get("fmp_congress", True):
            out.extend(_congress_signals(client))
        if scfg.get("fmp_gainers", True):
            out.extend(_gainer_signals(client, scfg.get("gainers_top", 10)))
    return out


def _insider_signals(client: httpx.Client) -> list[dict]:
    """Open-market insider BUY clusters in the latest filings (2+ distinct
    buyers, or one buy over $100k). Insiders buying is rare and informative."""
    buys: dict[str, list[dict]] = {}
    for page in range(3):
        data = _get(client, "/stable/insider-trading/latest", quiet=True,
                    page=page, limit=100)
        if not isinstance(data, list) or not data:
            break
        for d in data:
            # P-Purchase + Acquisition = real open-market buy (F-InKind, S-Sale etc. are not)
            if d.get("acquisitionOrDisposition") != "A" or \
                    not str(d.get("transactionType", "")).startswith("P"):
                continue
            sym = (d.get("symbol") or "").upper()
            if sym:
                buys.setdefault(sym, []).append(d)
    out = []
    for sym, rows in buys.items():
        buyers = {r.get("reportingName") for r in rows}
        dollars = sum((r.get("price") or 0) * (r.get("securitiesTransacted") or 0)
                      for r in rows)
        if len(buyers) < 2 and dollars < 100_000:
            continue
        label = (f"insider buying: {len(buyers)} insider(s), "
                 f"~${dollars:,.0f} in recent filings")
        out.append({"ticker": sym, "source": "insider", "signal": label,
                    "strength": round(min(1.0, 0.3 * len(buyers)
                                          + min(0.4, dollars / 1e6)), 3)})
    return out


def _congress_signals(client: httpx.Client) -> list[dict]:
    """Recent senate + house PURCHASES grouped per ticker."""
    buys: dict[str, list[dict]] = {}
    for path in ("/stable/senate-latest", "/stable/house-latest"):
        data = _get(client, path, quiet=True, page=0, limit=100)
        for d in data or []:
            if "purchase" not in str(d.get("type", "")).lower():
                continue
            sym = (d.get("symbol") or "").upper()
            if sym:
                buys.setdefault(sym, []).append(d)
    out = []
    for sym, rows in buys.items():
        names = {f"{r.get('firstName', '')} {r.get('lastName', '')}".strip() for r in rows}
        amounts = {r.get("amount") for r in rows if r.get("amount")}
        label = (f"congress buying: {len(names)} member(s) "
                 f"({' / '.join(sorted(amounts)[:2]) or 'undisclosed amount'})")
        out.append({"ticker": sym, "source": "congress", "signal": label,
                    "strength": round(min(1.0, 0.35 * len(names)), 3)})
    return out


def _gainer_signals(client: httpx.Client, top: int) -> list[dict]:
    """Today's biggest gainers — an 'already moved' marker (crowding side)."""
    data = _get(client, "/stable/biggest-gainers", quiet=True)
    if data is None:
        data = _get(client, "/api/v3/stock_market/gainers", quiet=True)
    out = []
    for d in (data or [])[:top]:
        sym = (d.get("symbol") or "").upper()
        pct = d.get("changesPercentage")
        if not sym or pct is None:
            continue
        out.append({"ticker": sym, "source": "gainers",
                    "signal": f"top gainer today ({float(pct):+.0f}%) — move already happened",
                    "strength": 0.2})
    return out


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
