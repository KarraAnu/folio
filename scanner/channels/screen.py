"""Screen channel: momentum-with-sanity factor screen.

Classic 6-12 month price momentum (skip the crowded mega-caps everyone owns),
gated by forward-valuation sanity (PEG) and non-deteriorating estimates. Runs
entirely off the estimate cache the revisions rotation fills — coverage grows
as the rotation walks the universe, no extra API calls.
"""
from .. import db


def sweep(conn, cfg: dict, progress=print) -> list[dict]:
    ccfg = cfg.get("channels", {}).get("screen", {})
    cache = db.all_estimate_cache(conn, max_age_days=ccfg.get("max_age_days", 14))
    if len(cache) < ccfg.get("min_coverage", 50):
        progress(f"  screen: cache covers {len(cache)} names — "
                 "needs more rotation days before screening is meaningful")
        return []

    min_6m = ccfg.get("min_chg_6m_pct", 25.0)
    max_peg = ccfg.get("max_fwd_peg", 2.5)
    out = []
    for t, m in cache.items():
        c6, c3 = m.get("chg_6m_pct"), m.get("chg_3m_pct")
        if c6 is None or c6 < min_6m:
            continue
        if c3 is not None and c3 < -10:      # broken momentum — trend rolling over
            continue
        r90 = m.get("rev_90d_pct")
        if r90 is not None and r90 < -2:     # estimates deteriorating under the price
            continue
        peg = m.get("fwd_peg")
        if peg is not None and (peg > max_peg or peg < 0):
            continue
        score = (3.0 + c6 / 25 + max(0, (r90 or 0)) / 5
                 + (1.0 if peg is not None and 0 < peg < 1.5 else 0))
        why = f"6m momentum {c6:+.0f}%"
        if r90 is not None:
            why += f", revisions {r90:+.0f}%"
        if peg is not None:
            why += f", fwd PEG {peg}"
        out.append({
            "ticker": t, "channel": "screen",
            "det_score": round(score, 2), "why": why, "payload": m,
        })
    out.sort(key=lambda x: x["det_score"], reverse=True)
    return out[: ccfg.get("keep_top", 10)]
