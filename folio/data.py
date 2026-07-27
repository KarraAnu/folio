"""Market data ingest + point-in-time accessors.

The ONLY module that talks to FMP. Everything downstream reads from SQLite via
the `as_of` accessors, which enforce the point-in-time contract:
a value is visible on date d only if it was knowable on date d.
"""
import os
import time
from bisect import bisect_left, bisect_right
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta

import httpx

BASE = "https://financialmodelingprep.com"
HIST_START = "2019-01-01"
FILING_LAG_DAYS = 45          # fallback when a filing date is missing


def api_key() -> str | None:
    return os.environ.get("FMP_API_KEY") or None


def _get(client, path, tries=3, **params):
    params["apikey"] = api_key()
    for a in range(tries):
        try:
            r = client.get(f"{BASE}{path}", params=params)
            if r.status_code == 200:
                return r.json()
            if r.status_code in (402, 404):
                return None
            time.sleep(1.2 * (a + 1))
        except httpx.HTTPError:
            time.sleep(1.2 * (a + 1))
    return None


# ---------------- ingest ----------------
def fetch_universe(min_mcap=2e9, max_names=1200) -> list[dict]:
    if not api_key():
        return []
    out, seen = [], set()
    with httpx.Client(timeout=45) as c:
        for page in range(3):
            d = _get(c, "/stable/company-screener", marketCapMoreThan=int(min_mcap),
                     country="US", isActivelyTrading="true", isEtf="false",
                     isFund="false", limit=1000, page=page)
            if not isinstance(d, list) or not d:
                break
            for x in d:
                s = (x.get("symbol") or "").upper()
                if not s or "." in s or s in seen:
                    continue
                seen.add(s)
                out.append({"ticker": s, "name": x.get("companyName", ""),
                            "sector": x.get("sector"), "industry": x.get("industry"),
                            "exchange": x.get("exchangeShortName"), "beta": x.get("beta"),
                            "_mcap": x.get("marketCap") or 0})
            if len(d) < 1000:
                break
    out.sort(key=lambda r: -(r["_mcap"] or 0))
    return out[:max_names]


def _prices(c, t):
    d = _get(c, "/stable/historical-price-eod/light", symbol=t,
             **{"from": HIST_START, "to": date.today().isoformat()})
    if not d:
        return None
    return {r["date"][:10]: (r.get("price") or r.get("close"))
            for r in d if r.get("date")}


def _mcaps(c, t):
    d = _get(c, "/stable/historical-market-capitalization", symbol=t,
             **{"from": HIST_START, "to": date.today().isoformat()})
    if not d:
        return None
    return {r["date"][:10]: r["marketCap"] for r in d if r.get("date") and r.get("marketCap")}


def _known_at(row) -> str:
    """When a filing became public. Falls back to period end + lag."""
    fd = (row.get("filingDate") or "")[:10]
    pe = (row.get("date") or "")[:10]
    if fd and pe and fd > pe:
        return fd
    if pe:
        return (date.fromisoformat(pe) + timedelta(days=FILING_LAG_DAYS)).isoformat()
    return fd or ""


def _fundamentals(c, t):
    inc = _get(c, "/stable/income-statement", symbol=t, period="quarter", limit=28) or []
    bal = _get(c, "/stable/balance-sheet-statement", symbol=t, period="quarter", limit=28) or []
    cfl = _get(c, "/stable/cash-flow-statement", symbol=t, period="quarter", limit=28) or []
    by = {}
    for r in inc:
        pe = (r.get("date") or "")[:10]
        if not pe:
            continue
        by[pe] = {"period_end": pe, "known_at": _known_at(r),
                  "revenue": r.get("revenue"), "gross_profit": r.get("grossProfit"),
                  "operating_income": r.get("operatingIncome"), "net_income": r.get("netIncome")}
    for r in bal:
        pe = (r.get("date") or "")[:10]
        if pe in by:
            by[pe].update(total_assets=r.get("totalAssets"),
                          equity=r.get("totalStockholdersEquity"),
                          total_debt=r.get("totalDebt"))
            by[pe]["known_at"] = max(by[pe]["known_at"], _known_at(r))
    for r in cfl:
        pe = (r.get("date") or "")[:10]
        if pe in by:
            by[pe].update(operating_cf=r.get("operatingCashFlow"), free_cf=r.get("freeCashFlow"))
            by[pe]["known_at"] = max(by[pe]["known_at"], _known_at(r))
    return [v for v in by.values() if v.get("known_at")] or None


def _earnings(c, t):
    d = _get(c, "/stable/earnings", symbol=t, limit=40)
    if not d:
        return None
    return [{"day": r["date"][:10], "eps_actual": r.get("epsActual"),
             "eps_est": r.get("epsEstimated"), "rev_actual": r.get("revenueActual"),
             "rev_est": r.get("revenueEstimated")} for r in d if r.get("date")]


def _insider(c, t):
    rows = []
    for side, ttype, pages in (("buy", "P-Purchase", 2), ("sell", "S-Sale", 3)):
        for pg in range(pages):
            d = _get(c, "/stable/insider-trading/search", symbol=t,
                     transactionType=ttype, page=pg, limit=100)
            if not isinstance(d, list) or not d:
                break
            rows += [{"filed": (x.get("filingDate") or "")[:10],
                      "txn": (x.get("transactionDate") or "")[:10], "side": side,
                      "shares": x.get("securitiesTransacted") or 0,
                      "price": x.get("price") or 0,
                      "owner_type": x.get("typeOfOwner") or "",
                      "owner_cik": x.get("reportingCik") or ""}
                     for x in d if x.get("filingDate")]
            if len(d) < 100:
                break
    return rows or None


def sync(conn, tickers=None, what=("prices", "mcaps", "fundamentals", "earnings", "insider"),
         workers=12, progress=print):
    """Fetch and store everything needed for the factor engine."""
    from . import db
    if tickers is None:
        tickers = [r["ticker"] for r in conn.execute("SELECT ticker FROM universe")]
    jobs = {"prices": (_prices, db.put_prices), "mcaps": (_mcaps, db.put_mcaps),
            "fundamentals": (_fundamentals, db.put_fundamentals),
            "earnings": (_earnings, db.put_earnings), "insider": (_insider, db.put_insider)}
    with httpx.Client(timeout=60) as c:
        for name in what:
            fetch, store = jobs[name]
            t0, got = time.time(), 0
            with ThreadPoolExecutor(max_workers=workers) as pool:
                for t, v in zip(tickers, pool.map(lambda x: fetch(c, x), tickers)):
                    if v:
                        store(conn, t, v)
                        got += 1
            conn.commit()
            progress(f"  {name}: {got}/{len(tickers)} ({time.time() - t0:.0f}s)")
    # benchmark series
    with httpx.Client(timeout=60) as c:
        for b in ("SPY",):
            v = _prices(c, b)
            if v:
                db.put_prices(conn, b, v)
    conn.commit()


# ---------------- point-in-time accessors ----------------
class Panel:
    """In-memory point-in-time view. Load once, query many."""

    def __init__(self, conn):
        self.px, self.mc = {}, {}
        for r in conn.execute("SELECT ticker,day,close FROM prices ORDER BY ticker,day"):
            self.px.setdefault(r["ticker"], ([], []))
            self.px[r["ticker"]][0].append(r["day"]); self.px[r["ticker"]][1].append(r["close"])
        for r in conn.execute("SELECT ticker,day,mcap FROM mcaps ORDER BY ticker,day"):
            self.mc.setdefault(r["ticker"], ([], []))
            self.mc[r["ticker"]][0].append(r["day"]); self.mc[r["ticker"]][1].append(r["mcap"])
        self.sector = {r["ticker"]: (r["sector"] or "?")
                       for r in conn.execute("SELECT ticker,sector FROM universe")}
        self.fund = {}
        for r in conn.execute(
                "SELECT * FROM fundamentals ORDER BY ticker, known_at"):
            self.fund.setdefault(r["ticker"], []).append(dict(r))
        self.earn = {}
        for r in conn.execute(
                "SELECT * FROM earnings WHERE eps_actual IS NOT NULL AND eps_est IS NOT NULL "
                "ORDER BY ticker, day"):
            self.earn.setdefault(r["ticker"], []).append(dict(r))
        self.ins = {}
        for r in conn.execute("SELECT * FROM insider ORDER BY ticker, filed"):
            self.ins.setdefault(r["ticker"], []).append(dict(r))
        self.calendar = sorted({d for d, _ in zip(*self.px.get("SPY", ([], [])))}) \
            if "SPY" in self.px else sorted({r for t in self.px for r in self.px[t][0]})

    # -- prices --
    def price(self, t, d, side="last", max_stale=10):
        s = self.px.get(t)
        if not s:
            return None
        days, vals = s
        if side == "last":
            i = bisect_right(days, d) - 1
            if i < 0:
                return None
            if (date.fromisoformat(d) - date.fromisoformat(days[i])).days > max_stale:
                return None
            return vals[i]
        i = bisect_left(days, d)
        if i >= len(days):
            return None
        if (date.fromisoformat(days[i]) - date.fromisoformat(d)).days > max_stale:
            return None
        return vals[i]

    def ret(self, t, d0, days):
        a = self.price(t, d0, "next")
        b = self.price(t, (date.fromisoformat(d0) + timedelta(days=days)).isoformat(), "next")
        return (b / a - 1) * 100 if a and b else None

    def past_ret(self, t, d, days):
        b = self.price(t, d, "last")
        a = self.price(t, (date.fromisoformat(d) - timedelta(days=days)).isoformat(), "last")
        return (b / a - 1) * 100 if a and b else None

    def mcap(self, t, d, max_stale=15):
        s = self.mc.get(t)
        if not s:
            return None
        days, vals = s
        i = bisect_right(days, d) - 1
        if i < 0:
            return None
        if (date.fromisoformat(d) - date.fromisoformat(days[i])).days > max_stale:
            return None
        return vals[i]

    def vol(self, t, d, days=180):
        s = self.px.get(t)
        if not s:
            return None
        dd, vv = s
        hi = bisect_right(dd, d)
        lo = bisect_left(dd, (date.fromisoformat(d) - timedelta(days=days)).isoformat())
        seg = vv[lo:hi]
        if len(seg) < 30:
            return None
        rr = [seg[i] / seg[i - 1] - 1 for i in range(1, len(seg)) if seg[i - 1]]
        if len(rr) < 25:
            return None
        import statistics as st
        return st.pstdev(rr) * (252 ** .5) * 100

    # -- fundamentals (filing-date gated) --
    def statements(self, t, d, n=1):
        rows = self.fund.get(t) or []
        i = bisect_right([r["known_at"] for r in rows], d)
        return rows[max(0, i - n):i][::-1]

    def ttm(self, t, d, field, n=4):
        rs = self.statements(t, d, n)
        if len(rs) < n:
            return None
        vs = [r.get(field) for r in rs]
        return sum(vs) if all(v is not None for v in vs) else None

    def latest(self, t, d, field):
        rs = self.statements(t, d, 1)
        return rs[0].get(field) if rs else None

    # -- earnings --
    def last_earnings(self, t, d, max_age=90):
        rows = self.earn.get(t) or []
        i = bisect_right([r["day"] for r in rows], d) - 1
        if i < 0:
            return None
        r = rows[i]
        age = (date.fromisoformat(d) - date.fromisoformat(r["day"])).days
        return {**r, "age": age} if 0 <= age <= max_age else None

    def earnings_history(self, t, d, n=8):
        rows = self.earn.get(t) or []
        i = bisect_right([r["day"] for r in rows], d) - 1
        return rows[max(0, i - n):i] if i > 0 else []

    # -- insider --
    def insider_window(self, t, d, days=180, side=None):
        rows = self.ins.get(t) or []
        keys = [r["filed"] for r in rows]
        lo = bisect_left(keys, (date.fromisoformat(d) - timedelta(days=days)).isoformat())
        hi = bisect_right(keys, d)
        seg = rows[lo:hi]
        return [r for r in seg if side is None or r["side"] == side]

    def universe(self, d, min_mcap=2e9, min_price=5.0):
        """Names that were ACTUALLY eligible on date d."""
        out = []
        for t in self.px:
            if t == "SPY":
                continue
            m = self.mcap(t, d)
            if m is None or m < min_mcap:
                continue
            p = self.price(t, d, "last")
            if p is None or p < min_price:
                continue
            out.append(t)
        return out
