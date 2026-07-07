import scanner.db as sdb
from scanner.insider import _amount_mid, _role_weight, rank_congress, rank_insider


def _p(symbol="ACME", name="A Buyer", owner="director", price=10.0, shares=1000,
       tx="2026-07-01"):
    return {"symbol": symbol, "reportingName": name, "typeOfOwner": owner,
            "price": price, "securitiesTransacted": shares, "transactionDate": tx,
            "acquisitionOrDisposition": "A", "transactionType": "P-Purchase"}


def test_amount_bracket_midpoint():
    assert _amount_mid("$1,001 - $15,000") == 8000.5
    assert _amount_mid("$100,001 - $250,000") == 175000.5
    assert _amount_mid("") == 0.0


def test_role_weighting():
    assert _role_weight("officer: Chief Executive Officer") == 1.5
    assert _role_weight("officer: VP Sales") == 1.3
    assert _role_weight("director") == 1.0
    assert _role_weight("10 percent owner") == 0.8


def test_rank_insider_floor_and_clusters():
    rows = rank_insider([
        _p("BIG", "CEO Jane", "officer: Chief Executive Officer", 50.0, 5000),  # $250k solo
        _p("TINY", "Bob", "director", 5.0, 100),                     # $500 solo -> dropped
        _p("CLUS", "A", "director", 4.0, 1000),                      # $4k but...
        _p("CLUS", "B", "director", 4.0, 1000),                      # ...2 buyers -> kept
        _p("GRANT", "C", "director", 0, 5000),                       # price 0 -> ignored
    ], min_dollars=50_000)
    by = {r["ticker"]: r for r in rows}
    assert set(by) == {"BIG", "CLUS"}
    assert by["BIG"]["det_score"] > by["CLUS"]["det_score"]  # officer + $ outranks tiny cluster
    assert "officer" in by["BIG"]["details"]
    assert by["BIG"]["disclosure_lag_days"] is None


def test_rank_congress_lag_and_cap():
    rows = rank_congress([
        {"symbol": "UBS", "firstName": "Pat", "lastName": "Smith", "chamber": "senate",
         "type": "Purchase", "amount": "$100,001 - $250,000",
         "transactionDate": "2026-06-01", "disclosureDate": "2026-07-03"},
        {"symbol": "UBS", "firstName": "Lee", "lastName": "Wong", "chamber": "house",
         "type": "Purchase", "amount": "$1,001 - $15,000",
         "transactionDate": "2026-06-10", "disclosureDate": "2026-07-05"},
    ])
    assert len(rows) == 1
    r = rows[0]
    assert r["disclosure_lag_days"] == round((32 + 25) / 2)
    assert len(r["buyers"]) == 2
    assert "disclosed" in r["details"]
    # congress cap: an insider cluster of the same size AND dollars outranks it
    ins = rank_insider([_p("X", "A", "director", 45.75, 2000),
                        _p("X", "B", "director", 45.75, 2000)],  # ~$183k like UBS
                       min_dollars=50_000)
    assert ins[0]["det_score"] > r["det_score"]


def test_scan_insider_end_to_end(tmp_path, monkeypatch):
    import scanner.insider as mod

    monkeypatch.setattr(sdb, "DB_PATH", tmp_path / "t.db")
    conn = sdb.connect()
    (tmp_path / "server.py").touch()

    monkeypatch.setattr(mod.fmp, "fetch_insider_purchases",
                        lambda *a, **k: [_p("BIG", "CEO Jane",
                                            "officer: Chief Executive Officer",
                                            50.0, 5000)])
    monkeypatch.setattr(mod.fmp, "fetch_congress_purchases", lambda *a, **k: [])
    monkeypatch.setattr(mod, "_run_vet", lambda *a, **k: ({"vettings": [
        {"ticker": "BIG", "verdict": "supported", "score": 7.5,
         "bull": "b", "bear": "r", "note": "numbers back the buy",
         "key_numbers": ["fwd P/E: 9"]}]}, "ok"))
    monkeypatch.setattr(mod.fmp, "enrich_ticker", lambda c, t: {"price": 51.2})
    monkeypatch.setattr("scanner.digest.maybe_email_insider",
                        lambda *a, **k: False)

    cfg = {"insider": {"vet_top": 5}, "vet": {"enabled": True},
           "stock_assist": {"path": str(tmp_path)}}
    n = mod.scan_insider(conn, cfg, progress=lambda *_: None)
    assert n == 1
    rows = sdb.latest_insider_batch(conn)
    assert rows[0]["ticker"] == "BIG"
    assert rows[0]["vet_verdict"] == "supported" and rows[0]["vet_score"] == 7.5
    assert rows[0]["flag_price"] == 51.2      # joins the backtest later
    assert rows[0]["vet_numbers"] == ["fwd P/E: 9"]


def test_insider_prompt_carries_lag_warning():
    from scanner.insider import INSIDER_PROMPT
    assert "30-45 days late" in INSIDER_PROMPT
    assert "disclosure_lag_days" in INSIDER_PROMPT
    assert "never from memory" in INSIDER_PROMPT


def test_congress_gets_reserved_slots(tmp_path, monkeypatch):
    # dollar-heavy insider clusters must not crowd congress out of the batch
    import scanner.insider as mod

    monkeypatch.setattr(sdb, "DB_PATH", tmp_path / "t.db")
    conn = sdb.connect()
    monkeypatch.setattr(mod.fmp, "fetch_insider_purchases", lambda *a, **k: [
        _p(f"IN{i}", "CEO", "officer: Chief Executive Officer", 100.0, 10000)
        for i in range(30)])
    monkeypatch.setattr(mod.fmp, "fetch_congress_purchases", lambda *a, **k: [
        {"symbol": "CG1", "firstName": "P", "lastName": "S", "chamber": "senate",
         "type": "Purchase", "amount": "$1,001 - $15,000",
         "transactionDate": "2026-06-01", "disclosureDate": "2026-07-01"}])
    cfg = {"insider": {"keep_top": 10, "congress_slots": 2},
           "vet": {"enabled": False}}
    n = mod.scan_insider(conn, cfg, progress=lambda *_: None)
    rows = sdb.latest_insider_batch(conn)
    assert n == len(rows) == 10         # 9 insider + the 1 existing congress row
    assert sum(1 for r in rows if r["source"] == "congress") == 1
