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
