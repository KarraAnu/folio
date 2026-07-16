"""v6: channel discovery — pool mechanics, PEAD/revisions/screen, selection."""
import scanner.db as sdb
from scanner.channels import pead, revisions, screen
from scanner.judgment import _select, _to_candidate


def _conn(tmp_path, monkeypatch):
    monkeypatch.setattr(sdb, "DB_PATH", tmp_path / "t.db")
    return sdb.connect()


# ---- pending pool mechanics ----

def test_pool_upsert_refresh_and_expiry(tmp_path, monkeypatch):
    conn = _conn(tmp_path, monkeypatch)
    n = sdb.upsert_pending(conn, [{"ticker": "AAA", "channel": "pead",
                                   "det_score": 7.0, "why": "beat"}])
    assert n == 1
    # same signal again -> refresh, not new
    n = sdb.upsert_pending(conn, [{"ticker": "AAA", "channel": "pead",
                                   "det_score": 8.0, "why": "bigger beat"}])
    assert n == 0
    rows = sdb.get_pending(conn)
    assert len(rows) == 1 and rows[0]["det_score"] == 8.0
    assert rows[0]["why"] == "bigger beat"
    # same ticker, different channel -> separate row
    sdb.upsert_pending(conn, [{"ticker": "AAA", "channel": "insider",
                               "det_score": 5.0}])
    assert len(sdb.get_pending(conn)) == 2
    # expiry
    conn.execute("UPDATE pending_candidates SET last_seen=datetime('now','-20 days')")
    conn.commit()
    assert sdb.expire_pending(conn, ttl_days=14) == 2
    assert sdb.get_pending(conn) == []


def test_pool_judged_blocks_then_reopens(tmp_path, monkeypatch):
    conn = _conn(tmp_path, monkeypatch)
    sdb.upsert_pending(conn, [{"ticker": "AAA", "channel": "pead", "det_score": 7.0}])
    row = sdb.get_pending(conn)[0]
    sdb.mark_pending_judged(conn, [row["id"]], run_id=1)
    # re-firing right away does NOT re-pend (same event)
    sdb.upsert_pending(conn, [{"ticker": "AAA", "channel": "pead", "det_score": 7.5}])
    assert sdb.get_pending(conn) == []
    # ...but a firing 3+ weeks later is a NEW event and re-enters
    conn.execute("UPDATE pending_candidates SET last_seen=datetime('now','-22 days')")
    conn.commit()
    sdb.upsert_pending(conn, [{"ticker": "AAA", "channel": "pead", "det_score": 9.0}])
    rows = sdb.get_pending(conn)
    assert len(rows) == 1 and rows[0]["det_score"] == 9.0


def test_judging_one_channel_marks_sibling_rows(tmp_path, monkeypatch):
    """A ticker in two channels must not be re-judged via the second row
    (run 21 re-judged 5 of run 20's tickers through duplicate channel rows)."""
    conn = _conn(tmp_path, monkeypatch)
    sdb.upsert_pending(conn, [
        {"ticker": "MU", "channel": "revisions", "det_score": 27.0},
        {"ticker": "MU", "channel": "screen", "det_score": 22.0},
        {"ticker": "MU", "channel": "media", "det_score": 6.0},
        {"ticker": "XX", "channel": "screen", "det_score": 9.0},
    ])
    rev_id = next(r["id"] for r in sdb.get_pending(conn)
                  if r["ticker"] == "MU" and r["channel"] == "revisions")
    sdb.mark_pending_judged(conn, [rev_id], run_id=5)
    left = sdb.get_pending(conn)
    assert [r["ticker"] for r in left] == ["XX"]  # all MU rows judged
    judged = conn.execute(
        "SELECT channel, judged_run_id FROM pending_candidates "
        "WHERE ticker='MU' AND status='judged'").fetchall()
    assert len(judged) == 3 and all(r["judged_run_id"] == 5 for r in judged)


# ---- PEAD channel ----

def _cal(sym, eps_a, eps_e, rev_a=110, rev_e=100, date="2026-07-09"):
    return {"symbol": sym, "epsActual": eps_a, "epsEstimated": eps_e,
            "revenueActual": rev_a, "revenueEstimated": rev_e, "date": date}


def test_pead_filters_and_scores(tmp_path, monkeypatch):
    conn = _conn(tmp_path, monkeypatch)
    sdb.replace_universe(conn, [{"ticker": t} for t in
                                ("BEAT", "COSTCUT", "SMALLB", "NEGEPS")])
    monkeypatch.setattr(pead.fmp, "fetch_earnings_calendar", lambda **k: [
        _cal("BEAT", 1.20, 1.00),                      # +20% eps, +10% rev -> in
        _cal("COSTCUT", 1.20, 1.00, rev_a=90),         # rev MISS -> out
        _cal("SMALLB", 1.02, 1.00),                    # +2% -> below floor
        _cal("NEGEPS", -0.80, -0.90),                  # neg actual, +11% -> out
        _cal("NOTUNIV", 2.0, 1.0),                     # not in universe -> out
        _cal("BEAT2", None, 1.0) | {"symbol": "BEAT"},  # no actual -> skip
    ])
    rows = pead.sweep(conn, {"channels": {"pead": {}}}, progress=lambda *_: None)
    assert [r["ticker"] for r in rows] == ["BEAT"]
    assert rows[0]["channel"] == "pead"
    assert "EPS beat +20%" in rows[0]["why"]
    assert rows[0]["payload"]["eps_surprise_pct"] == 20.0


# ---- revisions + screen off the cache ----

def test_revisions_metrics_flatten():
    m = revisions._metrics({
        "eps_revisions": {"next_fy": {"revision_90d_pct": 12.0,
                                      "revision_30d_pct": 4.0}},
        "price_target": {"momentum_pct": 6.0}, "fwd_peg": 1.1})
    assert m["rev_90d_pct"] == 12.0 and m["rev_30d_pct"] == 4.0
    assert m["pt_momentum_pct"] == 6.0 and m["fwd_peg"] == 1.1


def test_revisions_surfaces_from_cache(tmp_path, monkeypatch):
    conn = _conn(tmp_path, monkeypatch)
    monkeypatch.setattr("scanner.channels.revisions.load_stock_assist",
                        lambda cfg: {"get_estimates": lambda t: {}})
    sdb.save_estimate_cache(conn, "UP", {"rev_90d_pct": 15.0, "rev_30d_pct": 5.0,
                                         "pt_momentum_pct": 3.0})
    sdb.save_estimate_cache(conn, "FLAT", {"rev_90d_pct": 1.0})
    sdb.save_estimate_cache(conn, "DOWN", {"rev_90d_pct": -8.0})
    rows = revisions.sweep(conn, {"channels": {"revisions": {}}},
                           progress=lambda *_: None)
    assert [r["ticker"] for r in rows] == ["UP"]
    assert "revised +15%" in rows[0]["why"]


def test_screen_gates(tmp_path, monkeypatch):
    conn = _conn(tmp_path, monkeypatch)
    cache = {
        "MOMO": {"chg_6m_pct": 60, "chg_3m_pct": 10, "rev_90d_pct": 4, "fwd_peg": 1.2},
        "SLOW": {"chg_6m_pct": 10},                          # no momentum
        "ROLL": {"chg_6m_pct": 50, "chg_3m_pct": -15},       # rolling over
        "DETER": {"chg_6m_pct": 40, "rev_90d_pct": -6},      # estimates falling
        "RICH": {"chg_6m_pct": 40, "fwd_peg": 4.0},          # too expensive
    }
    for t, m in cache.items():
        sdb.save_estimate_cache(conn, t, m)
    rows = screen.sweep(conn, {"channels": {"screen": {"min_coverage": 3}}},
                        progress=lambda *_: None)
    assert [r["ticker"] for r in rows] == ["MOMO"]
    assert rows[0]["channel"] == "screen"


# ---- judgment selection ----

def _pend(t, ch, score, pid=None):
    return {"id": pid or hash((t, ch)) % 10000, "ticker": t, "channel": ch,
            "det_score": score, "why": "w", "payload": {}}


def test_select_floor_slots_and_fill():
    pending = ([_pend(f"P{i}", "pead", 10 - i) for i in range(6)]
               + [_pend(f"M{i}", "media", 9 - i) for i in range(6)]
               + [_pend("I0", "insider", 3.0)])
    cfg = {"analyze": {"max_candidates": 8},
           "channels": {"floor_slots": {"pead": 2, "media": 2, "insider": 1}}}
    picked = _select(pending, cfg)
    assert len(picked) == 8
    by = {}
    for p in picked:
        by[p["channel"]] = by.get(p["channel"], 0) + 1
    assert by["pead"] >= 2 and by["media"] >= 2 and by["insider"] >= 1
    # floors respected AND the single insider row made it despite low raw score
    assert any(p["ticker"] == "I0" for p in picked)


def test_select_dedupes_cross_channel():
    pending = [_pend("X", "pead", 9, pid=1), _pend("X", "insider", 8, pid=2),
               _pend("Y", "media", 7, pid=3)]
    cfg = {"analyze": {"max_candidates": 5},
           "channels": {"floor_slots": {"pead": 1, "insider": 1, "media": 1}}}
    picked = _select(pending, cfg)
    assert sorted(p["ticker"] for p in picked) == ["X", "Y"]  # X only once


def test_to_candidate_media_restores_payload():
    p = {"id": 1, "ticker": "MU", "channel": "media",
         "payload": {"ticker": "MU", "theme": "AI memory", "thesis": "supercycle",
                     "composite": 7.0, "novelty": 6, "theme_status": "escalating"},
         "why": "supercycle"}
    c = _to_candidate(p, {})
    assert c["theme"] == "AI memory" and c["theme_status"] == "escalating"
    assert c["channel"] == "media" and c["_pending_id"] == 1


def test_to_candidate_channel_synthesizes():
    p = {"id": 2, "ticker": "BEAT", "channel": "pead", "payload": {},
         "why": "EPS beat +20%, revenue +10%"}
    c = _to_candidate(p, {"BEAT": "Beat Corp"})
    assert c["company"] == "Beat Corp"
    assert "drift" in c["theme"].lower()
    assert c["thesis"] == "EPS beat +20%, revenue +10%"


# ---- channel provenance downstream ----

def test_channel_persists_and_cohorts(tmp_path, monkeypatch):
    conn = _conn(tmp_path, monkeypatch)
    r = sdb.start_run(conn, kind="judgment")
    sdb.save_results(conn, r, [
        {"ticker": "A", "theme": "t", "thesis": "th", "channel": "pead"},
        {"ticker": "B", "theme": "t", "thesis": "th"},        # defaults to media
    ])
    rows = {c["ticker"]: c for c in sdb.candidates_for_run(conn, r)}
    assert rows["A"]["channel"] == "pead" and rows["B"]["channel"] == "media"
    conn.execute("UPDATE candidates SET ret_1m=5.0 WHERE ticker='A'")
    conn.commit()
    perf = {p["channel"]: p for p in sdb.channel_performance(conn)}
    assert perf["pead"]["n_1m"] == 1 and perf["pead"]["avg_1m"] == 5.0
    assert perf["media"]["n_1m"] == 0


def test_manual_judgment_end_to_end(tmp_path, monkeypatch):
    """`judge TICKERS` runs the whole pass with no pool involved — regression
    for the crash where pending/picked were referenced but never bound."""
    import scanner.judgment as J
    conn = _conn(tmp_path, monkeypatch)

    # stub the expensive externals; keep real db writes
    monkeypatch.setattr("scanner.enrich.enrich", lambda cands, cfg: cands)
    monkeypatch.setattr("scanner.numbers.deep_scorecards", lambda tickers, cfg: {})
    monkeypatch.setattr("scanner.numbers.scorecard_summary", lambda row: [])
    monkeypatch.setattr("scanner.numbers.theme_peers", lambda kw, flagged, cfg: [])
    monkeypatch.setattr("scanner.sources.fmp.fetch_earnings_next", lambda days=21: {})
    monkeypatch.setattr("scanner.report.write_report", lambda md, run_id: "report.md")
    monkeypatch.setattr("scanner.dashboard.write_dashboard", lambda conn: "dash.html")
    monkeypatch.setattr("scanner.digest.maybe_email_scan",
                        lambda conn, run_id, cfg, progress: False)

    def fake_vet(cands, cfg, progress=print, cancel=None, prior=None):
        for c in cands:
            c["vet_verdict"] = "mixed"
            c["vet_score"] = 5.5
        return "ok: verdicts for 1/1"

    monkeypatch.setattr("scanner.vet.vet_candidates", fake_vet)

    # DROP is already pooled with drop context; CSCO is a cold manual name
    sdb.upsert_pending(conn, [{"ticker": "DROP", "channel": "manual",
                               "det_score": 6.2,
                               "why": "dropped -6.2% today in the AI-infra selloff"}])
    run_id = J.run_judgment({}, conn, progress=lambda *_: None,
                            tickers=["csco", "drop"])
    assert run_id is not None
    saved = {c["ticker"]: c for c in sdb.candidates_for_run(conn, run_id)}
    assert saved["CSCO"]["channel"] == "manual"
    assert saved["CSCO"]["vet_verdict"] == "mixed"
    # pooled context inherited: thesis is the queue's why, and the row settles
    assert "AI-infra selloff" in saved["DROP"]["thesis"]
    assert sdb.get_pending(conn) == []


def test_run_kinds_and_items_since(tmp_path, monkeypatch):
    conn = _conn(tmp_path, monkeypatch)
    s1 = sdb.start_run(conn, kind="sweep")
    sdb.finish_run(conn, s1, 0, 0, 0)
    j1 = sdb.start_run(conn, kind="judgment")
    sdb.finish_run(conn, j1, 0, 0, 0)
    s2 = sdb.start_run(conn, kind="sweep")
    sdb.upsert_items(conn, s2, [sdb.Item("s", "e1", "after judgment", "", "u", 1, None)])
    sdb.finish_run(conn, s2, 1, 1, 0)
    assert sdb.last_run_of_kind(conn, "judgment") == j1
    items = sdb.items_since(conn, j1)
    assert [i.title for i in items] == ["after judgment"]
    assert sdb.items_since(conn, None)  # no prior judgment -> everything
