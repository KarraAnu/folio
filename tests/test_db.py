import scanner.db as sdb


def _conn(tmp_path, monkeypatch):
    monkeypatch.setattr(sdb, "DB_PATH", tmp_path / "t.db")
    return sdb.connect()


def _save(conn, run_id, ticker, verdict=None, score=None, note="", numbers=None):
    sdb.save_results(conn, run_id, [{
        "ticker": ticker, "theme": f"theme-{run_id}", "thesis": "th",
        "composite": 5.0, "vet_verdict": verdict, "vet_score": score,
        "vet_note": note, "vet_numbers": numbers or []}])


def test_prior_judgments_latest_only(tmp_path, monkeypatch):
    conn = _conn(tmp_path, monkeypatch)
    r1, r2, r3 = (sdb.start_run(conn) for _ in range(3))
    _save(conn, r1, "MU", "mixed", 5.5, "early doubts", ["fwd P/E: 12"])
    _save(conn, r2, "MU", "supported", 7.0, "backlog inflected", ["fwd P/E: 6.5"])
    _save(conn, r2, "XYZ")                     # never vetted -> excluded
    _save(conn, r3, "MU", "supported", 7.5)    # current run -> excluded by before_run

    prior = sdb.prior_judgments(conn, ["MU", "XYZ", "NEW"], before_run=r3)
    assert set(prior) == {"MU"}
    assert prior["MU"]["score"] == 7.0          # latest BEFORE r3, not r1's 5.5
    assert prior["MU"]["verdict"] == "supported"
    assert prior["MU"]["key_numbers_then"] == ["fwd P/E: 6.5"]
    assert prior["MU"]["date"]                  # run date attached


def test_prior_judgments_empty_inputs(tmp_path, monkeypatch):
    conn = _conn(tmp_path, monkeypatch)
    assert sdb.prior_judgments(conn, [], before_run=5) == {}
    assert sdb.prior_judgments(conn, ["MU"], before_run=1) == {}


def test_leaderboard_aggregates(tmp_path, monkeypatch):
    conn = _conn(tmp_path, monkeypatch)
    r1, r2 = sdb.start_run(conn), sdb.start_run(conn)
    _save(conn, r1, "MU", "mixed", 5.5)
    _save(conn, r2, "MU", "supported", 7.0)
    _save(conn, r2, "SOLO")                    # flagged once, never vetted

    lb = {d["ticker"]: d for d in sdb.leaderboard(conn)}
    mu = lb["MU"]
    assert mu["times_seen"] == 2
    assert mu["trajectory"] == [5.5, 7.0]      # oldest -> newest
    assert mu["latest_score"] == 7.0 and mu["best_score"] == 7.0
    assert mu["latest_verdict"] == "supported"
    assert lb["SOLO"]["latest_score"] is None
    # vetted tickers rank above never-vetted ones
    order = [d["ticker"] for d in sdb.leaderboard(conn)]
    assert order.index("MU") < order.index("SOLO")


def test_leaderboard_standing_verdict_survives_unjudged_appearance(tmp_path, monkeypatch):
    """Ticker-first view: a later unjudged appearance must not blank the
    standing judgment (the leaderboard is the comparison surface now)."""
    conn = _conn(tmp_path, monkeypatch)
    r1, r2 = sdb.start_run(conn), sdb.start_run(conn)
    sdb.save_results(conn, r1, [{
        "ticker": "MU", "theme": "t", "thesis": "th", "composite": 5.0,
        "vet_verdict": "supported", "vet_score": 7.0, "vet_priced_in": "low",
        "vet_p_beat": 0.58, "channel": "revisions"}])
    sdb.save_results(conn, r2, [{  # re-surfaced, vet didn't run
        "ticker": "MU", "theme": "t2", "thesis": "th", "composite": 6.0,
        "channel": "screen"}])
    mu = {d["ticker"]: d for d in sdb.leaderboard(conn)}["MU"]
    assert mu["latest_score"] == 7.0 and mu["latest_verdict"] == "supported"
    assert mu["latest_priced_in"] == "low" and mu["latest_p_beat"] == 0.58
    assert mu["last_judged"]                       # date of r1, not r2
    assert mu["channels"] == ["revisions", "screen"]  # both discovery paths kept


def test_leaderboard_price_drift_since_judged(tmp_path, monkeypatch):
    """Refreshed spot price -> move-since-judged, so stale scores show context."""
    conn = _conn(tmp_path, monkeypatch)
    r = sdb.start_run(conn)
    sdb.save_results(conn, r, [{
        "ticker": "MU", "theme": "t", "thesis": "th", "composite": 5.0,
        "vet_verdict": "supported", "vet_score": 7.0,
        "enrichment": {"price": 900.0}}])  # judged at $900 (flag_price)
    # before any refresh: no drift
    assert {d["ticker"]: d for d in sdb.leaderboard(conn)}["MU"]["move_since_judged"] is None
    sdb.save_price_snapshot(conn, {"MU": 810.0})   # now $810
    mu = {d["ticker"]: d for d in sdb.leaderboard(conn)}["MU"]
    assert mu["price_now"] == 810.0
    assert mu["move_since_judged"] == -10.0        # the 7.0 predates a -10% move
    assert sdb.price_snapshot(conn)["MU"]["price"] == 810.0

    # vs-SPY: strip out a market that also fell over the same window
    jd = mu["last_judged"]                          # the run's date (today)
    sdb.save_price_snapshot(conn, {"MU": 810.0, "SPY": 95.0})
    sdb.save_spy_closes(conn, {jd: 100.0})          # SPY 100 -> 95 = -5% same window
    mu = {d["ticker"]: d for d in sdb.leaderboard(conn)}["MU"]
    assert mu["move_vs_spy"] == -5.0               # -10% name minus -5% market


def test_mark_pending_judged_by_ticker(tmp_path, monkeypatch):
    """Manual judgments carry no pending id but still settle pool rows."""
    conn = _conn(tmp_path, monkeypatch)
    sdb.upsert_pending(conn, [{"ticker": "HPE", "channel": "revisions",
                               "det_score": 9.0}])
    sdb.mark_pending_judged(conn, [], run_id=7, tickers=["hpe"])
    assert sdb.get_pending(conn) == []
    row = conn.execute("SELECT status, judged_run_id FROM pending_candidates "
                       "WHERE ticker='HPE'").fetchone()
    assert row["status"] == "judged" and row["judged_run_id"] == 7


def test_dossier_assembles_cross_run_view(tmp_path, monkeypatch):
    from scanner.dossier import build_dossier
    conn = _conn(tmp_path, monkeypatch)
    r1, r2 = sdb.start_run(conn), sdb.start_run(conn)
    sdb.save_results(conn, r1, [{"ticker": "MU", "company": "Micron", "theme": "t1",
                                 "thesis": "th", "composite": 6.0,
                                 "vet_verdict": "mixed", "vet_score": 5.5}])
    sdb.save_results(conn, r2, [{"ticker": "MU", "company": "Micron", "theme": "t2",
                                 "thesis": "th", "composite": 7.0,
                                 "vet_verdict": "supported", "vet_score": 7.0,
                                 "vet_p_beat": 0.65, "vet_model": "opus",
                                 "vet_prompt_ver": "abcd1234"}])
    sdb.save_ticker_signals(conn, r2, [{"ticker": "MU", "source": "apewisdom",
                                        "signal": "reddit 542", "strength": 0.8}])
    sdb.set_holding(conn, "MU", 2.0, 1800.0)

    d = build_dossier(conn, "mu")           # case-insensitive
    assert d["ticker"] == "MU" and d["company"] == "Micron"
    assert d["times_seen"] == 2
    assert d["trajectory"] == [5.5, 7.0]    # oldest -> newest
    assert d["appearances"][0]["run_id"] == r2   # newest first
    assert d["appearances"][0]["vet_p_beat"] == 0.65
    assert d["appearances"][0]["judged_by"] == "opus/abcd1234"
    assert d["signals"][0]["signal"] == "reddit 542"
    assert d["holding"]["qty"] == 2.0


def test_dossier_unknown_ticker_is_empty(tmp_path, monkeypatch):
    from scanner.dossier import build_dossier
    conn = _conn(tmp_path, monkeypatch)
    d = build_dossier(conn, "NOPE")
    assert d["times_seen"] == 0 and d["appearances"] == [] and d["holding"] is None
