"""Bridge to stock_assist (github.com/KarraAnu/stock_assist) — the deterministic
concrete-numbers layer. Its tools are plain Python functions; we import the repo
from a local clone via sys.path (it isn't packaged, and its top-level package is
the generic name `tools` — acceptable for a personal setup, documented here).

Everything degrades gracefully: if the clone is missing or an import fails, the
scanner falls back to its thin FMP enrichment and says so.
"""
import sys
from pathlib import Path

_cache: dict | None = None


def load_stock_assist(cfg: dict) -> dict | None:
    """Import analyze_stocks/expand_theme from the local clone. None on failure."""
    global _cache
    if _cache is not None:
        return _cache or None
    sa = cfg.get("stock_assist", {})
    if not sa.get("enabled", False):
        return None
    path = Path(sa.get("path", "~/stock_assist")).expanduser()
    if not (path / "tools" / "battery.py").exists():
        print(f"  numbers: stock_assist not found at {path} — skipping deep scorecards")
        _cache = {}
        return None
    try:
        if str(path) not in sys.path:
            sys.path.insert(0, str(path))
        from tools.battery import analyze_stocks
        from tools.discover import expand_theme
        from tools.estimates import get_estimates
        from tools.market import get_recent_news
        from tools.portfolio import portfolio_report, set_holdings
        # yfinance logs "$XXX: possibly delisted" for dead ETFs probed by
        # expand_theme — noise, not signal (stock_assist handles the misses)
        import logging
        logging.getLogger("yfinance").setLevel(logging.CRITICAL)
        _cache = {"analyze_stocks": analyze_stocks, "expand_theme": expand_theme,
                  "get_recent_news": get_recent_news, "set_holdings": set_holdings,
                  "portfolio_report": portfolio_report, "get_estimates": get_estimates}
        return _cache
    except Exception as e:
        print(f"  numbers: stock_assist import failed ({e}) — skipping deep scorecards")
        _cache = {}
        return None


def deep_scorecards(tickers: list[str], cfg: dict) -> dict[str, dict]:
    """One battery call for the whole candidate basket -> {ticker: compact row}."""
    sa = load_stock_assist(cfg)
    if not sa or not tickers:
        return {}
    try:
        out = sa["analyze_stocks"](tickers, compact=True)
    except Exception as e:
        print(f"  numbers: analyze_stocks failed ({e}) — continuing without scorecards")
        return {}
    if "error" in out:
        print(f"  numbers: battery error: {out['error']}")
        return {}
    for f in out.get("failed") or []:
        print(f"  numbers: {f.get('ticker')}: {str(f.get('error'))[:80]}")
    rows = {r["ticker"]: r for r in out.get("results", []) if r.get("ticker")}
    print(f"  numbers: deep scorecards for {len(rows)}/{len(tickers)} candidates")
    return rows


def theme_peers(keyword: str, exclude: set[str], cfg: dict) -> list[str]:
    """ETF-holdings expansion of a theme keyword, minus already-known tickers."""
    sa = load_stock_assist(cfg)
    limit = cfg.get("stock_assist", {}).get("theme_peers", 5)
    if not sa or not keyword or not limit:
        return []
    try:
        out = sa["expand_theme"](keyword)
    except Exception as e:
        print(f"  numbers: expand_theme({keyword!r}) failed ({e})")
        return []
    if "error" in out:
        return []
    peers = []
    for c in out.get("candidates", []):
        t = str(c.get("ticker", "")).upper()
        if t and t not in exclude:
            peers.append(t)
        if len(peers) >= limit:
            break
    return peers


def scorecard_summary(row: dict) -> list[str]:
    """The decision-relevant facts from a compact battery row, as short strings.

    Field names match tools/battery.py's row assembly (verified against source).
    """
    if not row:
        return []
    if row.get("instrument") == "fund":
        return ["fund — evaluate on mandate/holdings/cost, not stock ratios"]
    facts: list[str] = []
    val = row.get("valuation") or {}
    q = row.get("quality") or {}

    sp = row.get("speculative")
    if sp and sp.get("potential_score") is not None:
        s = f"speculative: {sp.get('bucket', '?')} · potential {sp['potential_score']}/100"
        be = sp.get("reverse_breakeven_years")
        if isinstance(be, dict):  # scenario dict, e.g. {"at_40pct_growth": 3.1, ...}
            be = be.get("at_40pct_growth")
        if isinstance(be, (int, float)):
            s += f" · breakeven ~{be}y at 40% growth"
        facts.append(s)
    if val.get("pe_forward") is not None:
        s = f"fwd P/E {val['pe_forward']}"
        prem = (val.get("vs_peers") or {}).get("pe_premium_pct")
        # premium is meaningless when the peer median P/E is negative/degenerate
        if prem is not None and -95 <= prem <= 500:
            s += f" ({prem:+.0f}% vs peers)"
        facts.append(s)
    if val.get("implied_fcf_growth_pct") is not None:
        facts.append(f"price implies {val['implied_fcf_growth_pct']}%/yr FCF growth")
    if q.get("distress_severity"):
        facts.append(f"distress: {q['distress_severity']} "
                     f"({q.get('distress_red_flags', '?')} red flags)")
    fin = row.get("financials") or {}
    if fin.get("stage"):
        facts.append(f"stage: {fin['stage']}"
                     + (f" · runway {fin['cash_runway_years']}y"
                        if fin.get("cash_runway_years") is not None else ""))
    if row.get("pct_off_52w_high") is not None:
        facts.append(f"{row['pct_off_52w_high']}% off 52wk high")
    if row.get("analyst_upside_pct") is not None:
        facts.append(f"analyst target {row['analyst_upside_pct']:+.0f}%")
    si = (row.get("ownership") or {}).get("short_pct_of_float")
    if si is not None and si >= 10:
        facts.append(f"short interest {si}% of float")
    return facts
