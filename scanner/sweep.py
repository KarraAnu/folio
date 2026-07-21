"""The daily sweep (v6): every discovery channel walks the market and feeds the
pending pool — entirely deterministic, zero Claude quota, safe to schedule.

Judgment is a separate, on-demand pass (scanner/judgment.py) so discovery
cadence (daily, free) is decoupled from judgment cadence (deliberate, quota).
"""
from collections.abc import Callable

from . import db
from .cancel import CancelToken, ScanAborted
from .channels import pead, revisions, screen
from .insider import rank_congress, rank_insider
from .signals import gather_signals
from .sources import fmp

UNIVERSE_MAX_AGE_DAYS = 7


def run_sweep(cfg: dict, conn, progress: Callable[[str], None] = print,
              cancel: CancelToken | None = None) -> int | None:
    """Returns the sweep run_id, or None on abort."""
    run_id = db.start_run(conn, kind="sweep")

    def stage(name: str):
        if cancel:
            cancel.check()
        progress(f"@stage {name}")
        db.set_run_status(conn, run_id, stage=name)

    try:
        return _run(cfg, conn, progress, run_id, stage, cancel)
    except ScanAborted:
        db.set_run_status(conn, run_id, status="aborted")
        progress("sweep aborted — pool keeps whatever landed")
        return None
    except Exception:
        db.set_run_status(conn, run_id, status="failed")
        raise


def _run(cfg, conn, progress, run_id, stage, cancel=None) -> int:
    from .prefilter import term_doc_counts

    stage("universe")
    age = db.universe_age_days(conn)
    if age is None or age > UNIVERSE_MAX_AGE_DAYS:
        rows = fmp.fetch_universe(
            min_market_cap=cfg.get("universe", {}).get("min_market_cap", 300e6))
        if rows:
            db.replace_universe(conn, rows)
            progress(f"universe: refreshed — {len(rows)} liquid US names")
        elif age is None:
            progress("universe: no FMP key — channels needing it will skip")
    else:
        progress(f"universe: {len(db.universe_tickers(conn))} names "
                 f"(refreshed {age:.0f}d ago)")

    # media items + cross-channel signals accumulate every sweep; the LLM theme
    # extraction over them happens at judgment time
    stage("media")
    from .pipeline import SOURCES
    from concurrent.futures import ThreadPoolExecutor, as_completed
    items = []
    # abort must not wait out a hung fetch: check cancel per completion, cap the
    # whole stage, and never block shutdown on stragglers
    pool = ThreadPoolExecutor(max_workers=len(SOURCES))
    futures = {pool.submit(fetch, cfg): name for name, fetch in SOURCES.items()}
    try:
        for fut in as_completed(futures, timeout=180):
            if cancel:
                cancel.check()
            name = futures[fut]
            try:
                fetched = fut.result()
                progress(f"{name}: {len(fetched)} items")
                items.extend(fetched)
            except Exception as e:
                progress(f"{name}: FAILED ({e}) — continuing")
    except TimeoutError:
        hung = ", ".join(n for f, n in futures.items() if not f.done())
        progress(f"media: {hung} still fetching after 180s — continuing without")
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    new_count = db.upsert_items(conn, run_id, items)
    progress(f"media: {len(items)} items ({new_count} new) accumulated for judgment")
    db.save_term_stats(conn, run_id, term_doc_counts(items))
    gather_signals(conn, run_id, items, cfg, progress)

    counts: dict[str, int] = {}

    stage("pead")
    rows = pead.sweep(conn, cfg, progress)
    counts["pead"] = db.upsert_pending(conn, rows, run_id)
    progress(f"pead: {len(rows)} beats surfaced ({counts['pead']} new)")

    stage("insider")
    icfg = cfg.get("insider", {})
    ins = rank_insider(fmp.fetch_insider_purchases(icfg.get("lookback_days", 30)),
                       icfg.get("min_dollars", 50_000))
    cong = rank_congress(fmp.fetch_congress_purchases())
    # insider filings cover every listed name — hold this channel to the same
    # liquid universe as the rest (nano-caps trading 100 sh/day aren't actionable)
    uni = db.universe_tickers(conn)
    if uni:
        before = len(ins) + len(cong)
        ins = [r for r in ins if r["ticker"] in uni]
        cong = [r for r in cong if r["ticker"] in uni]
        dropped = before - len(ins) - len(cong)
        if dropped:
            progress(f"  insider: {dropped} outside the liquid universe — dropped")
    ins.sort(key=lambda r: r["det_score"], reverse=True)
    cong.sort(key=lambda r: r["det_score"], reverse=True)
    irows = [{"ticker": r["ticker"], "channel": "insider",
              "det_score": r["det_score"], "why": r["details"],
              "payload": {k: r[k] for k in ("source", "buyers", "dollars",
                                            "tx_window", "disclosure_lag_days")}}
             for r in ins[:10] + cong[:4]]
    counts["insider"] = db.upsert_pending(conn, irows, run_id)
    progress(f"insider: {len(irows)} surfaced ({counts['insider']} new)")

    stage("revisions")
    rows = revisions.sweep(conn, cfg, progress, cancel)
    counts["revisions"] = db.upsert_pending(conn, rows, run_id)
    progress(f"revisions: {len(rows)} surfaced ({counts['revisions']} new)")

    stage("screen")
    rows = screen.sweep(conn, cfg, progress)
    counts["screen"] = db.upsert_pending(conn, rows, run_id)
    progress(f"screen: {len(rows)} surfaced ({counts['screen']} new)")

    stage("watch")
    from .config import fmp_api_key
    if fmp_api_key():
        try:
            from .watch import run_watch
            run_watch(conn, cfg, progress)
        except Exception as e:
            progress(f"watch: failed ({e}) — continuing")
        try:  # refresh spot prices so the leaderboard shows drift since judged
            from .prices import refresh_prices
            refresh_prices(conn, progress)
        except Exception as e:
            progress(f"prices: refresh failed ({e}) — continuing")

    stage("pool")
    expired = db.expire_pending(
        conn, cfg.get("channels", {}).get("pending_ttl_days", 14))
    if expired:
        progress(f"pool: {expired} stale candidates expired")

    # returns don't fill themselves: mature any elapsed backtest horizons on the
    # sweep's daily cadence (no-op until the first flags turn 2 weeks old)
    from .config import fmp_api_key
    if fmp_api_key():
        try:
            from .backtest import update_returns
            filled = update_returns(conn)
            if filled:
                progress(f"backtest: {filled} horizon returns matured and filled")
        except Exception as e:
            progress(f"backtest: return fill failed ({e}) — continuing")
    pending = db.get_pending(conn)
    db.finish_run(conn, run_id, len(items), new_count, len(pending))
    by_ch: dict[str, int] = {}
    for p in pending:
        by_ch[p["channel"]] = by_ch.get(p["channel"], 0) + 1
    progress(f"sweep done — {len(pending)} pending: "
             + ", ".join(f"{k} {v}" for k, v in sorted(by_ch.items())))
    return run_id
