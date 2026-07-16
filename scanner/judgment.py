"""The judgment pass (v6): spend Claude quota deliberately on the pending pool.

1. Media theme extraction (the one LLM discovery step) runs here — over the
   items accumulated by sweeps since the last judgment — and its candidates
   join the pool like any other channel's.
2. Selection: channel floor slots + rank-normalized deterministic scores pick
   the basket (det scores are only comparable within a channel).
3. The basket flows through the existing machinery: FMP enrichment →
   deterministic battery → bull/bear/judge (batched, judgment memory,
   provenance, p_beat) → report/dashboard/digest.
"""
from collections.abc import Callable

from . import db
from .cancel import CancelToken, ScanAborted

CHANNEL_THEME = {
    "pead": "Post-earnings-announcement drift (fresh beat)",
    "revisions": "Analyst estimate-revision momentum",
    "screen": "Momentum + quality factor screen",
    "insider": "Insider / congress buying",
    "manual": "Manual analysis request",
}


def run_judgment(cfg: dict, conn, progress: Callable[[str], None] = print,
                 cancel: CancelToken | None = None,
                 tickers: list[str] | None = None) -> int | None:
    """Judge the pool's best — or, when `tickers` is given, judge exactly those
    (channel='manual': no media extract, no selection, no pool marking)."""
    run_id = db.start_run(conn, kind="judgment")

    def stage(name: str):
        if cancel:
            cancel.check()
        progress(f"@stage {name}")
        db.set_run_status(conn, run_id, stage=name)

    from . import llmlog
    llmlog.set_run(run_id)
    try:
        return _run(cfg, conn, progress, run_id, stage, cancel, tickers)
    except ScanAborted:
        db.set_run_status(conn, run_id, status="aborted")
        progress("judgment aborted — pool unchanged")
        return None
    except Exception:
        db.set_run_status(conn, run_id, status="failed")
        raise
    finally:
        llmlog.set_run(None)


def _media_extract(cfg, conn, progress, run_id, cancel) -> int:
    """LLM theme extraction over items accumulated since the last judgment;
    results enter the pool as media-channel candidates."""
    from .analyze import analyze
    from .content import enrich_content
    from .prefilter import shortlist, spiking_terms, term_doc_counts

    last = db.last_run_of_kind(conn, "judgment") or db.last_run_of_kind(conn, "scan")
    items = db.items_since(conn, last)
    if not items:
        progress("media: no new items since last judgment — skipping extraction")
        return 0
    baseline = db.baseline_term_counts(conn, before_run=run_id)
    spikes = spiking_terms(term_doc_counts(items), baseline) if baseline else []
    short = shortlist(items, cfg, baseline)
    progress(f"media: {len(items)} accumulated items -> shortlist {len(short)}")
    enrich_content(short, cfg)

    hints = _signal_hints(conn)
    prior_themes = db.prior_theme_summaries(conn, before_run=run_id)
    cands = analyze(short, cfg, prior_themes, spiking=spikes,
                    progress=progress, cancel=cancel, signal_lines=hints)
    rows = [{
        "ticker": c["ticker"], "channel": "media",
        "det_score": c.get("composite"),
        "why": (c.get("thesis") or "")[:160],
        "payload": c,          # full media candidate — restored at selection
    } for c in cands]
    return db.upsert_pending(conn, rows, run_id)


def _signal_hints(conn) -> list[str]:
    """Rebuild judge-facing signal lines from the latest sweep's stored signals."""
    row = conn.execute(
        "SELECT MAX(run_id) AS r FROM ticker_signals").fetchone()
    if not row["r"]:
        return []
    by: dict[str, list[str]] = {}
    strength: dict[str, float] = {}
    for s in conn.execute(
            "SELECT ticker, signal, strength FROM ticker_signals WHERE run_id=?",
            (row["r"],)):
        by.setdefault(s["ticker"], []).append(s["signal"])
        strength[s["ticker"]] = strength.get(s["ticker"], 0) + (s["strength"] or 0)
    top = sorted(strength, key=strength.get, reverse=True)[:12]
    return [f"{t}: " + "; ".join(by[t]) for t in top]


def _select(pending: list[dict], cfg: dict) -> list[dict]:
    """Channel floor slots first, then fill by within-channel rank percentile
    (det scores aren't comparable across channels)."""
    ccfg = cfg.get("channels", {})
    floors = ccfg.get("floor_slots",
                      {"pead": 3, "revisions": 3, "screen": 2,
                       "insider": 3, "media": 4})
    total = cfg.get("analyze", {}).get("max_candidates", 15)

    by_ch: dict[str, list[dict]] = {}
    for p in pending:
        by_ch.setdefault(p["channel"], []).append(p)
    for rows in by_ch.values():
        rows.sort(key=lambda r: r["det_score"] or 0, reverse=True)
        n = len(rows)
        for i, r in enumerate(rows):
            r["_pct"] = 1 - i / n          # within-channel rank percentile

    picked, seen = [], set()
    for ch, rows in by_ch.items():
        for r in rows[: floors.get(ch, 0)]:
            if r["ticker"] not in seen:
                picked.append(r)
                seen.add(r["ticker"])
    rest = sorted((r for rows in by_ch.values() for r in rows
                   if r["ticker"] not in seen),
                  key=lambda r: r["_pct"], reverse=True)
    for r in rest:
        if len(picked) >= total:
            break
        if r["ticker"] not in seen:
            picked.append(r)
            seen.add(r["ticker"])
    return picked[:total]


def _to_candidate(p: dict, universe_names: dict[str, str]) -> dict:
    """Pool row -> the candidate dict the battery/judge machinery expects."""
    if p["channel"] == "media" and isinstance(p.get("payload"), dict) \
            and p["payload"].get("thesis"):
        c = dict(p["payload"])
    else:
        c = {
            "ticker": p["ticker"],
            "company": universe_names.get(p["ticker"], ""),
            "theme": CHANNEL_THEME.get(p["channel"], p["channel"]),
            "thesis": p.get("why", ""),
            "theme_status": "new",
            "role": "",
            "evidence_urls": [],
        }
    c["channel"] = p["channel"]
    c["det_score"] = p.get("det_score")
    c["_pending_id"] = p["id"]
    return c


def _run(cfg, conn, progress, run_id, stage, cancel,
         tickers: list[str] | None = None) -> int:
    from .enrich import enrich
    from .report import render, write_report

    names = {r["ticker"]: r["name"]
             for r in conn.execute("SELECT ticker, name FROM universe")}
    # both stay empty for a manual run (no pool, no selection involved)
    pending: list[dict] = []
    picked: list[dict] = []

    if tickers:
        stage("select")
        seen: set[str] = set()
        wanted = []
        for t in tickers:
            t = t.strip().upper()
            if t and t not in seen:
                seen.add(t)
                wanted.append(t)
        progress(f"manual analysis: {', '.join(wanted)}")
        # a manually judged name that's already pooled inherits its discovery
        # context (why/channel) — the judge should see WHY it was queued
        pooled: dict[str, dict] = {}
        for p in db.get_pending(conn):  # det_score DESC -> keep the best row
            if p["ticker"] in set(wanted):
                pooled.setdefault(p["ticker"], p)
        candidates = []
        for t in wanted:
            if t in pooled:
                candidates.append(_to_candidate(pooled[t], names))
            else:
                candidates.append({
                    "ticker": t,
                    "company": names.get(t, ""),
                    "theme": CHANNEL_THEME["manual"],
                    "thesis": "User-requested analysis — no discovery signal; "
                              "judge the standalone case.",
                    "theme_status": "new",
                    "role": "",
                    "evidence_urls": [],
                    "channel": "manual",
                })
    else:
        stage("media")
        n_media = _media_extract(cfg, conn, progress, run_id, cancel)
        progress(f"media: {n_media} new media candidates in the pool")

        stage("select")
        pending = db.get_pending(conn)
        if not pending:
            progress("nothing pending — run a sweep first")
            db.finish_run(conn, run_id, 0, 0, 0)
            return run_id
        picked = _select(pending, cfg)
        by_ch: dict[str, int] = {}
        for p in picked:
            by_ch[p["channel"]] = by_ch.get(p["channel"], 0) + 1
        progress(f"selected {len(picked)}/{len(pending)} pending: "
                 + ", ".join(f"{k} {v}" for k, v in sorted(by_ch.items())))
        candidates = [_to_candidate(p, names) for p in picked]

    stage("numbers")
    # confirmed report dates: real event risk the judge shouldn't have to
    # discover via tool calls (media picks may not be covered by the sweep)
    try:
        from .sources import fmp
        edates = fmp.fetch_earnings_next(days=21)
        fresh = {c["ticker"]: edates[c["ticker"]]
                 for c in candidates if c["ticker"] in edates}
        if fresh:
            db.save_earnings_dates(conn, fresh)
        for c in candidates:
            if c["ticker"] in fresh:
                c["next_earnings"] = fresh[c["ticker"]]
    except Exception:
        pass  # judgment proceeds; the judge can still drill down itself
    candidates = enrich(candidates, cfg)
    from .numbers import deep_scorecards, scorecard_summary, theme_peers
    scorecards = deep_scorecards([c["ticker"] for c in candidates], cfg)
    for c in candidates:
        row = scorecards.get(c["ticker"])
        if not row:
            continue
        c.setdefault("enrichment", {})
        c.setdefault("flags", [])
        c["enrichment"]["scorecard"] = row
        c["enrichment"]["scorecard_facts"] = scorecard_summary(row)
        c["enrichment"]["battery_notes"] = row.get("flags", [])
    flagged = {c["ticker"] for c in candidates}
    peers_seen: dict[str, list[str]] = {}
    for c in candidates:
        kw = c.get("etf_keyword", "")
        if kw and kw not in peers_seen:
            peers_seen[kw] = theme_peers(kw, flagged, cfg)
        c["etf_peers"] = peers_seen.get(kw, [])
    sig_by_ticker = _signals_by_ticker(conn)
    for c in candidates:
        sigs = sig_by_ticker.get(c["ticker"])
        if sigs:
            c["signals"] = sigs
            c.setdefault("enrichment", {})["signals"] = sigs

    stage("vet")
    from .vet import vet_candidates
    prior = db.prior_judgments(conn, [c["ticker"] for c in candidates], run_id)
    if prior:
        progress(f"  vet: prior judgments found for {len(prior)} repeat ticker(s)")
    for c in candidates:
        if c["ticker"] in prior:
            c.setdefault("enrichment", {})["prior_judgment"] = prior[c["ticker"]]
    vet_note = vet_candidates(candidates, cfg, progress=progress, cancel=cancel,
                              prior=prior)
    db.set_run_status(conn, run_id, vet_note=vet_note)

    stage("report")
    recurring = db.prior_tickers(conn, run_id)
    db.save_results(conn, run_id, candidates)
    db.mark_pending_judged(conn, [c["_pending_id"] for c in candidates
                                  if c.get("_pending_id")], run_id,
                           tickers=[c["ticker"] for c in candidates
                                    if c.get("vet_verdict")])
    db.finish_run(conn, run_id, len(pending), len(picked), len(candidates))
    stats = {"item_count": len(pending), "new_item_count": len(picked),
             "shortlist_count": len(candidates)}
    watchlist = db.conviction_watchlist(
        conn, cfg.get("watchlist", {}).get("window_days", 14))
    path = write_report(render(candidates, run_id, recurring, stats, watchlist),
                        run_id)
    progress(f"report written: {path}")
    from .dashboard import write_dashboard
    progress(f"dashboard updated: {write_dashboard(conn)}")
    from .digest import maybe_email_scan
    maybe_email_scan(conn, run_id, cfg, progress)
    return run_id


def _signals_by_ticker(conn) -> dict[str, list[str]]:
    row = conn.execute("SELECT MAX(run_id) AS r FROM ticker_signals").fetchone()
    if not row["r"]:
        return {}
    by: dict[str, list[str]] = {}
    for s in conn.execute(
            "SELECT ticker, signal FROM ticker_signals WHERE run_id=?", (row["r"],)):
        by.setdefault(s["ticker"], []).append(s["signal"])
    return by
