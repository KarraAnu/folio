"""Holdings evaluation (Phase 2): turn the bull/bear/judge engine on positions the
user already owns. Per holding, pull FRESH current events, then judge hold/add/trim
against the numbers — so a held name is always re-evaluated against what's happening
now, not just its fundamentals.
"""
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

from . import db
from .cancel import CancelToken
from .numbers import load_stock_assist

# the 19 positions + cash read from the user's brokerage snapshot (2026-07-05)
SEED = [
    ("BWXT", 0.8411, 159.99), ("CCJ", 1.1609, 129.99), ("CEG", 1.951, 519.96),
    ("ETN", 0.4775, 199.99), ("FAF", 2.5858, 180.00), ("FCX", 2.3869, 150.00),
    ("GEV", 0.1689, 160.00), ("IBM", 2.62, 680.00), ("IONQ", 1.4284, 80.00),
    ("MSFT", 1.735, 639.96), ("NRG", 0.7462, 99.99), ("ORI", 4.1175, 160.00),
    ("PEG", 2.2541, 180.00), ("PODD", 2.5862, 379.99), ("TTWO", 0.8438, 200.00),
    ("VST", 0.5921, 90.00), ("XOM", 1.1027, 150.00), ("GLD", 0.4065, 149.97),
    ("QTUM", 1.2016, 200.32), ("CASH", 5486.67, None),
]


def seed_holdings(conn):
    for ticker, qty, cost in SEED:
        db.set_holding(conn, ticker, qty, cost)
    return len(SEED)


def parse_import(text: str) -> list[tuple[str, float, float | None]]:
    """Parse pasted lines 'TICKER qty [cost_basis]' → (ticker, qty, cost)."""
    out = []
    for line in text.splitlines():
        parts = line.replace(",", " ").split()
        if len(parts) < 2:
            continue
        ticker = parts[0].upper()
        try:
            qty = float(parts[1])
            cost = float(parts[2]) if len(parts) > 2 else None
        except ValueError:
            continue
        out.append((ticker, qty, cost))
    return out


def _recent_catalysts(sa, ticker: str) -> list[str]:
    """Fresh per-ticker news — the always-re-run current-events step."""
    fn = sa.get("get_recent_news") if sa else None
    if not fn:
        return []
    try:
        out = fn(ticker, limit=5)
    except Exception:
        return []
    items = out.get("items") if isinstance(out, dict) else None
    return [i.get("title", "") for i in (items or []) if i.get("title")][:5]


def _book_context(sa, conn) -> dict:
    """Push holdings to stock_assist and pull portfolio_report for book-level context."""
    if not sa or not sa.get("set_holdings") or not sa.get("portfolio_report"):
        return {}
    positions = {h["ticker"]: h["qty"] for h in db.get_holdings(conn)}
    try:
        sa["set_holdings"](positions)
        rep = sa["portfolio_report"]()
        return rep if isinstance(rep, dict) and "error" not in rep else {}
    except Exception:
        return {}


def evaluate_holdings(conn, cfg: dict, progress: Callable[[str], None] = print,
                      cancel: CancelToken | None = None) -> int:
    """Evaluate every non-cash holding → persist hold/add/trim. Returns count done."""
    from .vet import vet_holdings

    sa = load_stock_assist(cfg)  # bridge also exposes get_recent_news/set_holdings/portfolio_report
    holdings = [h for h in db.get_holdings(conn) if h["ticker"] != "CASH"]
    if not holdings:
        progress("no holdings to evaluate — add positions first")
        return 0

    cash = next((h["qty"] for h in db.get_holdings(conn) if h["ticker"] == "CASH"), 0.0)
    book = _book_context(sa, conn)
    progress(f"evaluating {len(holdings)} positions (${cash:,.0f} cash available)…")
    progress(f"@stage news 0/{len(holdings)}")

    if cancel:
        cancel.check()
    with ThreadPoolExecutor(max_workers=8) as pool:
        catalysts = list(pool.map(lambda h: _recent_catalysts(sa, h["ticker"]), holdings))
    prior = db.latest_holding_evals(conn)  # judgment memory: the judge's last calls
    watch = {r["ticker"]: r["flags"] for r in db.holdings_watch(conn)}
    edates = db.earnings_dates(conn)
    briefs = []
    for i, (h, cats) in enumerate(zip(holdings, catalysts), 1):
        progress(f"  {h['ticker']}: {len(cats)} recent headlines pulled")
        brief = {
            "ticker": h["ticker"],
            "qty": h["qty"],
            "cost_basis": h["cost_basis"],
            "recent_catalysts": cats,
        }
        pe = prior.get(h["ticker"])
        if pe:
            brief["prior_eval"] = {"date": (pe.get("evaluated_at") or "")[:10],
                                   "action": pe.get("action"),
                                   "score": pe.get("score"),
                                   "note": pe.get("note")}
        # deterministic early-warning flags from the latest sweep (see prompt)
        if h["ticker"] in watch:
            brief["scanner_warnings"] = watch[h["ticker"]]
        # confirmed upcoming report date — event risk for the position call
        if h["ticker"] in edates:
            brief["next_earnings"] = edates[h["ticker"]]
        briefs.append(brief)
    progress(f"@stage news {len(holdings)}/{len(holdings)}")

    progress("@stage vet")
    evals = vet_holdings(briefs, cash, book, cfg, progress, cancel=cancel)
    for e in evals:
        db.save_holding_eval(conn, e)
    progress(f"done — {len(evals)} positions evaluated")
    if evals:
        from .digest import maybe_email_holdings
        maybe_email_holdings(conn, cfg, progress)
    return len(evals)
