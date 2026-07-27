"""Factor library — every formulation here earned its place in BACKTEST.md.

Backtest results that determined this file (sector-neutral long/short IR,
2019-2026, point-in-time universe):

    momentum 6-1        0.22 @ 63d      value sales yield   0.59 @ 252d
    quality accruals    0.37 @ 126d     value book yield    0.26 @ 63d
    PEAD (SUE)          0.31 @ 126d     insider net/mcap    0.12 @ 126d

    MOM + VALUE + QUALITY composite: IR 0.59, max DD -20.5%
    momentum alone:                  IR 0.53, max DD -40.1%

Deliberately EXCLUDED (measured, failed): ROE and operating margin (negative),
low volatility (negative this period), raw EPS surprise %, insider cluster
counts, analyst-grade momentum, and any media/sentiment signal.
"""
import statistics as st
from datetime import date, timedelta

# factor -> (higher is better, holding-period days it was tuned for)
CORE_WEIGHTS = {"momentum": 1.0, "value": 1.0, "quality": 1.0}


# ---------------- momentum ----------------
def momentum(p, t, d):
    """12-month return skipping the last month (classic; avoids reversal)."""
    a, b = p.past_ret(t, d, 365), p.past_ret(t, d, 30)
    return a - b if a is not None and b is not None else None


def momentum_6_1(p, t, d):
    a, b = p.past_ret(t, d, 180), p.past_ret(t, d, 30)
    return a - b if a is not None and b is not None else None


# ---------------- value ----------------
def sales_yield(p, t, d):
    rv, m = p.ttm(t, d, "revenue"), p.mcap(t, d)
    return rv / m if rv is not None and m else None


def book_yield(p, t, d):
    te, m = p.latest(t, d, "equity"), p.mcap(t, d)
    return te / m if te is not None and m and te > 0 else None


def fcf_yield(p, t, d):
    f, m = p.ttm(t, d, "free_cf"), p.mcap(t, d)
    return f / m if f is not None and m else None


def value(p, t, d):
    """Composite value: mean of available yield z-inputs (raw here, z later)."""
    parts = [sales_yield(p, t, d), book_yield(p, t, d)]
    parts = [x for x in parts if x is not None]
    return st.mean(parts) if parts else None


# ---------------- quality ----------------
def accruals(p, t, d):
    """Sloan (1996): (net income - operating cash flow) / assets.
    High accruals = low earnings quality, so we NEGATE (higher = better)."""
    ni, ocf, ta = p.ttm(t, d, "net_income"), p.ttm(t, d, "operating_cf"), p.latest(t, d, "total_assets")
    if ni is None or ocf is None or not ta:
        return None
    return -((ni - ocf) / ta)


def low_leverage(p, t, d):
    td, te = p.latest(t, d, "total_debt"), p.latest(t, d, "equity")
    if td is None or not te or te <= 0:
        return None
    return -(td / te)


def gross_profitability(p, t, d):
    """Novy-Marx (2013)."""
    gp, ta = p.ttm(t, d, "gross_profit"), p.latest(t, d, "total_assets")
    return gp / ta if gp is not None and ta else None


def quality(p, t, d):
    parts = [accruals(p, t, d), low_leverage(p, t, d)]
    parts = [x for x in parts if x is not None]
    return st.mean(parts) if parts else None


# ---------------- PEAD, done properly ----------------
def sue(p, t, d, max_age=75, drift_only=True):
    """Standardized Unexpected Earnings: surprise / stdev(past surprises).

    Raw surprise % (what v6 used) is dominated by tiny-denominator artifacts.
    drift_only restricts to the 1-60 day post-announcement drift window.
    """
    cur = p.last_earnings(t, d, max_age)
    if not cur:
        return None
    if drift_only and not (1 <= cur["age"] <= 60):
        return None
    hist = p.earnings_history(t, d, 8)
    surp = [r["eps_actual"] - r["eps_est"] for r in hist
            if r.get("eps_actual") is not None and r.get("eps_est") is not None]
    if len(surp) < 4:
        return None
    sd = st.pstdev(surp)
    if not sd:
        return None
    return (cur["eps_actual"] - cur["eps_est"]) / sd


# ---------------- insider (separate sleeve — contrarian, do not blend) ----------------
def insider_net(p, t, d, days=180):
    """Net (buys - sells) dollars / market cap. Cap-normalized is essential;
    raw dollars scored NEGATIVE in testing. No cluster bonus (also negative)."""
    b = sum((r["shares"] or 0) * (r["price"] or 0) for r in p.insider_window(t, d, days, "buy"))
    s = sum((r["shares"] or 0) * (r["price"] or 0) for r in p.insider_window(t, d, days, "sell"))
    m = p.mcap(t, d)
    if not m or (b == 0 and s == 0):
        return None
    return (b - s) / m * 1e6


CORE_FACTORS = {"momentum": momentum_6_1, "value": value, "quality": quality}
EXTRA_FACTORS = {"pead": sue, "insider": insider_net}


# ---------------- cross-sectional machinery ----------------
def zscore(vals: dict, winsor=2.5, min_n=20) -> dict:
    """Cross-sectional z, winsorized. min_n guards against tiny samples where a
    z-score is meaningless (and must be passed through by sector_zscore, or
    small sectors silently disappear from the composite)."""
    xs = list(vals.values())
    if len(xs) < min_n:
        return {}
    mu, sd = st.mean(xs), st.pstdev(xs)
    if not sd:
        return {}
    return {t: max(-winsor, min(winsor, (v - mu) / sd)) for t, v in vals.items()}


def sector_zscore(vals: dict, sectors: dict, winsor=2.5, min_n=8) -> dict:
    """Z-score WITHIN sector. Without this you are making sector bets and
    calling them factors — momentum's edge halved when neutralized.

    Sectors thinner than min_n are dropped rather than scored on noise.
    """
    by = {}
    for t, v in vals.items():
        by.setdefault(sectors.get(t, "?"), {})[t] = v
    out = {}
    for _, group in by.items():
        out.update(zscore(group, winsor, min_n=min_n))
    return out


def raw_factor(p, factor, pool, d) -> dict:
    out = {}
    for t in pool:
        try:
            v = factor(p, t, d)
        except Exception:
            v = None
        if v is not None:
            out[t] = v
    return out


def composite(p, pool, d, weights=None, neutral=True):
    """Blend core factors into one sector-neutral score.

    Returns {ticker: {'composite': z, 'z': {factor: z}}} for names present in
    ALL factors (partial coverage would bias the blend).
    """
    weights = weights or CORE_WEIGHTS
    zs = {}
    for name, fn in CORE_FACTORS.items():
        if name not in weights:
            continue
        raw = raw_factor(p, fn, pool, d)
        if len(raw) < 40:
            return {}
        zs[name] = sector_zscore(raw, p.sector) if neutral else zscore(raw)
    if not zs:
        return {}
    common = set.intersection(*(set(z) for z in zs.values()))
    total_w = sum(weights[n] for n in zs)
    out = {}
    for t in common:
        blend = sum(weights[n] * zs[n][t] for n in zs) / total_w
        out[t] = {"composite": blend, "z": {n: round(zs[n][t], 3) for n in zs}}
    return out
