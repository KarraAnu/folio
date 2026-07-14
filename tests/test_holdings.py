import scanner.holdings as holdings
import scanner.vet as vet
from scanner.holdings import parse_import, seed_holdings


def test_paste_parser():
    rows = parse_import("BWXT 0.8411 159.99\nCEG,1.951,519.96\njunk\nMSFT 1.735")
    assert rows == [("BWXT", 0.8411, 159.99), ("CEG", 1.951, 519.96), ("MSFT", 1.735, None)]


def test_seed_and_storage_roundtrip(tmp_path, monkeypatch):
    import scanner.db as sdb
    monkeypatch.setattr(sdb, "DB_PATH", tmp_path / "t.db")
    conn = sdb.connect()
    n = seed_holdings(conn)
    assert n == 20
    got = {h["ticker"]: h for h in sdb.get_holdings(conn)}
    assert got["IBM"]["qty"] == 2.62 and got["IBM"]["cost_basis"] == 680.0
    assert got["CASH"]["qty"] == 5486.67
    # update in place
    sdb.set_holding(conn, "IBM", 3.0, 700.0)
    assert {h["ticker"]: h["qty"] for h in sdb.get_holdings(conn)}["IBM"] == 3.0
    sdb.delete_holding(conn, "IBM")
    assert "IBM" not in {h["ticker"] for h in sdb.get_holdings(conn)}


def test_holding_eval_persist(tmp_path, monkeypatch):
    import scanner.db as sdb
    monkeypatch.setattr(sdb, "DB_PATH", tmp_path / "t.db")
    conn = sdb.connect()
    sdb.save_holding_eval(conn, {"ticker": "MSFT", "action": "add", "score": 8.0,
                                 "bull": "b", "bear": "r", "note": "n",
                                 "numbers": ["x: 1"], "catalysts": ["news"]})
    latest = sdb.latest_holding_evals(conn)
    assert latest["MSFT"]["action"] == "add"
    assert latest["MSFT"]["numbers"] == ["x: 1"]
    assert latest["MSFT"]["catalysts"] == ["news"]


def test_holdings_brief_carries_warnings_and_earnings(monkeypatch, tmp_path):
    """The position judge sees the sweep's early-warning flags + report date."""
    import scanner.db as sdb
    monkeypatch.setattr(sdb, "DB_PATH", tmp_path / "t.db")
    conn = sdb.connect()
    sdb.set_holding(conn, "MSFT", 2.0, 800.0)
    sdb.save_holdings_watch(conn, [{"ticker": "MSFT",
                                    "flags": ["insider selling $9.0M (30d)"]}])
    sdb.save_earnings_dates(conn, {"MSFT": "2099-07-29"})
    monkeypatch.setattr(holdings, "load_stock_assist", lambda cfg: {})
    monkeypatch.setattr(holdings, "_book_context", lambda sa, conn: {})
    monkeypatch.setattr(holdings, "_recent_catalysts", lambda sa, t: [])
    seen = {}

    def fake_vet(briefs, cash, book, cfg, progress=print, cancel=None):
        seen["briefs"] = briefs
        return []

    monkeypatch.setattr(vet, "vet_holdings", fake_vet)
    holdings.evaluate_holdings(conn, {}, progress=lambda *_: None)
    b = seen["briefs"][0]
    assert b["scanner_warnings"] == ["insider selling $9.0M (30d)"]
    assert b["next_earnings"] == "2099-07-29"
    # and the prompt tells the judge what to do with both
    assert "scanner_warnings" in vet.HOLDINGS_PROMPT
    assert "next_earnings" in vet.HOLDINGS_PROMPT


def test_vet_holdings_maps_actions(monkeypatch, tmp_path):
    # patch the shared launcher to return a canned judge response
    (tmp_path / "server.py").touch()   # self-contained fake numbers repo
    monkeypatch.setattr(vet, "_run_vet", lambda *a, **k: ({"evals": [
        {"ticker": "MSFT", "action": "add", "score": 8, "bull": "b", "bear": "r",
         "note": "n", "key_numbers": ["fwd P/E: 30"]},
        {"ticker": "CEG", "action": "trim", "score": 3, "bull": "b", "bear": "r", "note": "n"},
        {"ticker": "BAD", "action": "nonsense", "score": 5},           # dropped: bad action
    ]}, "ok"))
    briefs = [{"ticker": "MSFT", "recent_catalysts": ["hi"]},
              {"ticker": "CEG", "recent_catalysts": []},
              {"ticker": "BAD", "recent_catalysts": []}]
    cfg = {"vet": {"enabled": True}, "stock_assist": {"path": str(tmp_path)}}
    out = vet.vet_holdings(briefs, 1000.0, {}, cfg, progress=lambda *_: None)
    by = {e["ticker"]: e for e in out}
    assert by["MSFT"]["action"] == "add" and by["MSFT"]["score"] == 8.0
    assert by["MSFT"]["catalysts"] == ["hi"]        # catalysts carried from brief
    assert by["CEG"]["action"] == "trim"
    assert "BAD" not in by


def test_vet_holdings_disabled_returns_empty():
    assert vet.vet_holdings([{"ticker": "X"}], 0, {}, {"vet": {"enabled": False}}) == []


def test_evaluate_degrades_without_stock_assist(tmp_path, monkeypatch, capsys):
    import scanner.db as sdb
    monkeypatch.setattr(sdb, "DB_PATH", tmp_path / "t.db")
    conn = sdb.connect()
    seed_holdings(conn)
    cfg = {"vet": {"enabled": True}, "stock_assist": {"enabled": True, "path": "/nonexistent"}}
    monkeypatch.setattr(holdings, "load_stock_assist", lambda c: None)
    n = holdings.evaluate_holdings(conn, cfg, progress=lambda *_: None)
    assert n == 0  # no server -> vet_holdings returns [], nothing persisted
