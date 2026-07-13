"""PEAD channel: post-earnings-announcement drift.

Firms that just beat on BOTH earnings and revenue tend to keep drifting for
3-12 months (the most-replicated anomaly in the literature). The channel reads
the last few days of the earnings calendar and surfaces real beats from the
liquid universe — fresh, event-driven, one API call per sweep.
"""
from .. import db
from ..sources import fmp


def _surprise_pct(actual, estimated) -> float | None:
    if actual is None or estimated in (None, 0):
        return None
    return round((actual - estimated) / abs(estimated) * 100, 1)


def sweep(conn, cfg: dict, progress=print) -> list[dict]:
    ccfg = cfg.get("channels", {}).get("pead", {})
    min_eps = ccfg.get("min_eps_surprise_pct", 8.0)
    universe = db.universe_tickers(conn)
    rows = fmp.fetch_earnings_calendar(days_back=ccfg.get("days_back", 3))

    out = []
    for r in rows:
        sym = (r.get("symbol") or "").upper()
        if not sym or (universe and sym not in universe):
            continue
        eps_s = _surprise_pct(r.get("epsActual"), r.get("epsEstimated"))
        rev_s = _surprise_pct(r.get("revenueActual"), r.get("revenueEstimated"))
        if eps_s is None:
            continue
        # a beat that came from missing revenue is cost-cutting, not drift fuel
        if eps_s < min_eps or (rev_s is not None and rev_s < 0):
            continue
        # negative->less-negative "beats" on tiny estimates explode the pct;
        # require the actual to be positive OR the beat to be large in absolutes
        if (r.get("epsActual") or 0) <= 0 and eps_s < 25:
            continue
        score = (4.0 + eps_s / 10
                 + (min(2.0, rev_s / 5) if rev_s and rev_s > 0 else 0))
        why = f"EPS beat {eps_s:+.0f}%"
        if rev_s is not None:
            why += f", revenue {rev_s:+.0f}%"
        why += f" (reported {r.get('date')})"
        out.append({
            "ticker": sym, "channel": "pead",
            "det_score": round(score, 2), "why": why,
            "payload": {"eps_surprise_pct": eps_s, "rev_surprise_pct": rev_s,
                        "reported": r.get("date")},
        })
    out.sort(key=lambda x: x["det_score"], reverse=True)
    return out[: ccfg.get("keep_top", 15)]
