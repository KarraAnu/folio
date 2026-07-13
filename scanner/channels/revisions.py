"""Revisions channel: analyst estimate-revision momentum.

Investors underreact to consensus revisions (among the most robust documented
factors). Daily rotation: check the most-overdue slice of the universe via the
battery's get_estimates (yfinance eps_trend gives 30/90-day revision history
same-day; FMP adds price-target momentum), cache every snapshot (the screen
channel reads the cache), and surface names with strong upward revisions.
"""
from concurrent.futures import ThreadPoolExecutor, as_completed

from .. import db
from ..numbers import load_stock_assist


def _metrics(est: dict) -> dict:
    """Flatten the get_estimates payload to the fields the channels use."""
    revs = est.get("eps_revisions") or {}
    nfy = revs.get("next_fy") or {}
    cfy = revs.get("current_fy") or {}
    pt = est.get("price_target") or {}
    return {
        "rev_90d_pct": nfy.get("revision_90d_pct")
                       if nfy.get("revision_90d_pct") is not None
                       else cfy.get("revision_90d_pct"),
        "rev_30d_pct": nfy.get("revision_30d_pct")
                       if nfy.get("revision_30d_pct") is not None
                       else cfy.get("revision_30d_pct"),
        "pt_momentum_pct": pt.get("momentum_pct"),
        "fwd_peg": est.get("fwd_peg"),
        "fwd_eps_growth_pct": est.get("fwd_eps_growth_pct"),
    }


def sweep(conn, cfg: dict, progress=print, cancel=None) -> list[dict]:
    ccfg = cfg.get("channels", {}).get("revisions", {})
    sa = load_stock_assist(cfg)
    if not sa or not sa.get("get_estimates"):
        progress("  revisions: stock_assist bridge unavailable — skipping")
        return []

    daily = ccfg.get("daily_tickers", 100)
    tickers = db.stale_cache_tickers(conn, limit=daily,
                                     max_age_days=ccfg.get("recheck_days", 7))
    if not tickers:
        progress("  revisions: cache fresh — no rotation slice today")
    else:
        progress(f"  revisions: checking {len(tickers)} tickers (rotation)")
        import httpx

        from ..sources import fmp

        def check(t):
            try:
                m = _metrics(sa["get_estimates"](t))
            except Exception:
                m = {}
            try:  # momentum piggybacks the rotation — the screen channel reads it
                with httpx.Client(timeout=15) as client:
                    m.update(fmp.fetch_price_change(client, t))
            except Exception:
                pass
            return t, m

        # the rotation is the sweep's longest network stretch — save each result
        # as it lands, honor abort between completions, cap the whole stage
        pool = ThreadPoolExecutor(max_workers=ccfg.get("workers", 6))
        futs = [pool.submit(check, t) for t in tickers]
        try:
            for fut in as_completed(futs, timeout=60 + 10 * len(tickers)):
                if cancel:
                    cancel.check()
                t, m = fut.result()
                db.save_estimate_cache(conn, t, m)
        except TimeoutError:
            progress("  revisions: rotation timed out — surfacing from what landed")
        finally:
            pool.shutdown(wait=False, cancel_futures=True)

    # surface from the WHOLE fresh cache, not just today's slice
    cache = db.all_estimate_cache(conn, max_age_days=ccfg.get("recheck_days", 7) * 2)
    min_rev = ccfg.get("min_rev_90d_pct", 5.0)
    out = []
    for t, m in cache.items():
        r90, r30 = m.get("rev_90d_pct"), m.get("rev_30d_pct")
        if r90 is None or r90 < min_rev:
            continue
        pt = m.get("pt_momentum_pct") or 0
        # clamp scoring inputs: tiny-base EPS flips produce +5000% "revisions"
        # that would own the channel's rank — informative, not 50x better
        score = (3.0 + min(r90, 100) / 4 + max(0, min(r30 or 0, 100)) / 4
                 + max(0, min(pt, 50)) / 5)
        why = f"consensus EPS revised {r90:+.0f}% (90d)"
        if r30 is not None:
            why += f", {r30:+.0f}% (30d)"
        if pt:
            why += f"; price targets {pt:+.0f}% (m/q)"
        out.append({
            "ticker": t, "channel": "revisions",
            "det_score": round(score, 2), "why": why, "payload": m,
        })
    out.sort(key=lambda x: x["det_score"], reverse=True)
    return out[: ccfg.get("keep_top", 15)]
