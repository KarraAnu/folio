from scanner.db import Item
from scanner.tickers import AMBIGUOUS, extract_mentions, mention_signals


def _item(title, body=""):
    return Item("src", title[:20], title, body, "http://u", 1.0, None)


UNIVERSE = {"AVEX", "MU", "NOW", "AI", "NVDA", "IONQ"}


def test_cashtag_always_counts():
    counts = extract_mentions([_item("$AVEX — unjammable military drones")], UNIVERSE)
    assert counts == {"AVEX": 1}


def test_bare_uppercase_needs_universe_and_not_ambiguous():
    counts = extract_mentions(
        [_item("MU rips higher"), _item("BUY NOW before it moons"),
         _item("the FCC ruled today")], UNIVERSE)
    # MU: valid bare mention. NOW/AI are AMBIGUOUS -> bare form ignored.
    # BUY/FCC not in universe.
    assert counts == {"MU": 1}
    assert "NOW" in AMBIGUOUS and "AI" in AMBIGUOUS


def test_ambiguous_counts_when_cashtagged():
    counts = extract_mentions([_item("loading up on $NOW and $AI")], UNIVERSE)
    assert counts == {"NOW": 1, "AI": 1}


def test_one_count_per_item_not_per_occurrence():
    counts = extract_mentions([_item("MU MU MU $MU to the moon")], UNIVERSE)
    assert counts == {"MU": 1}


def test_no_universe_cashtags_only():
    counts = extract_mentions([_item("$WEIRD and NVDA both mentioned")], set())
    assert counts == {"WEIRD": 1}  # bare NVDA needs a universe to validate


def test_mention_signals_velocity_gate():
    counts = {"MU": 9, "NVDA": 4, "IONQ": 2, "AVEX": 3}
    baseline = {"MU": 2.0, "NVDA": 3.0}   # MU 4.5x (spike), NVDA 1.3x (not)
    sigs = {s["ticker"]: s for s in mention_signals(counts, baseline)}
    assert "MU" in sigs and "4.5x" in sigs["MU"]["signal"]
    assert "NVDA" not in sigs            # accelerating? no
    assert "IONQ" not in sigs            # below min_count
    assert "AVEX" in sigs and "no baseline" in sigs["AVEX"]["signal"]


def test_gather_signals_degrades_and_aggregates(tmp_path, monkeypatch):
    import scanner.db as sdb
    import scanner.signals as sigmod

    monkeypatch.setattr(sdb, "DB_PATH", tmp_path / "t.db")
    conn = sdb.connect()
    run_id = sdb.start_run(conn)

    monkeypatch.setattr(sigmod, "refresh_symbols", lambda c, cfg, progress: 0)
    monkeypatch.setattr(sigmod.stocktwits, "fetch_signals", lambda cfg: [
        {"ticker": "MU", "source": "stocktwits", "signal": "trending #2", "strength": 0.9}])
    monkeypatch.setattr(sigmod.apewisdom, "fetch_signals", lambda cfg: [
        {"ticker": "MU", "source": "apewisdom", "signal": "reddit 542", "strength": 0.8}])
    monkeypatch.setattr(sigmod.fmp, "fetch_signals",
                        lambda cfg: (_ for _ in ()).throw(RuntimeError("boom")))

    items = [Item("s", "1", "$AVEX drones", "", "u", 1.0, None)] * 3
    out = sigmod.gather_signals(conn, run_id, items, {"signals": {}},
                                progress=lambda *_: None)
    assert out["by_ticker"]["MU"] == ["trending #2", "reddit 542"]
    assert out["by_ticker"]["AVEX"]           # cashtag mentions, no-universe path
    assert any(ln.startswith("MU:") for ln in out["hint_lines"])
    # persisted
    rows = conn.execute("SELECT ticker, source FROM ticker_signals WHERE run_id=?",
                        (run_id,)).fetchall()
    assert {(r["ticker"], r["source"]) for r in rows} >= {("MU", "stocktwits"),
                                                          ("MU", "apewisdom")}
    mrows = conn.execute("SELECT ticker, doc_count FROM ticker_mentions").fetchall()
    assert {(r["ticker"], r["doc_count"]) for r in mrows} == {("AVEX", 3)}


def test_gather_signals_disabled():
    from scanner.signals import gather_signals
    out = gather_signals(None, None, [], {"signals": {"enabled": False}})
    assert out == {"by_ticker": {}, "hint_lines": []}
