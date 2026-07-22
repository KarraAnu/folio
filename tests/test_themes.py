"""v7: theme catalog — membership, seed, scanners, theme judgment."""
import scanner.db as sdb
import scanner.themes as th


def _conn(tmp_path, monkeypatch):
    monkeypatch.setattr(sdb, "DB_PATH", tmp_path / "t.db")
    return sdb.connect()


def test_catalog_roundtrip_and_membership(tmp_path, monkeypatch):
    conn = _conn(tmp_path, monkeypatch)
    tid = sdb.create_theme(conn, "Nuclear", "smr", "uranium,nuclear")
    sdb.add_theme_member(conn, tid, "leu")
    sdb.add_theme_member(conn, tid, "CCJ", source="scanner")
    sdb.add_theme_member(conn, tid, "LEU")            # dup -> ignored
    assert sdb.theme_member_tickers(conn, tid) == ["CCJ", "LEU"]
    # create with same name updates, doesn't duplicate
    assert sdb.create_theme(conn, "Nuclear", "new desc") == tid
    sdb.remove_theme_member(conn, tid, "ccj")
    assert sdb.theme_member_tickers(conn, tid) == ["LEU"]
    sdb.delete_theme(conn, tid)
    assert sdb.themes_with_members(conn) == []


def test_themes_with_members_carries_verdict_and_top(tmp_path, monkeypatch):
    conn = _conn(tmp_path, monkeypatch)
    r = sdb.start_run(conn)
    sdb.save_results(conn, r, [
        {"ticker": "MU", "theme": "t", "thesis": "th", "vet_verdict": "supported",
         "vet_score": 7.0, "vet_priced_in": "partial"},
        {"ticker": "WDC", "theme": "t", "thesis": "th", "vet_verdict": "mixed",
         "vet_score": 6.0}])
    tid = sdb.create_theme(conn, "Memory", "dram")
    for t in ("MU", "WDC", "STX"):     # STX never judged
        sdb.add_theme_member(conn, tid, t)
    theme = sdb.themes_with_members(conn)[0]
    assert theme["n_members"] == 3 and theme["n_judged"] == 2
    assert theme["top"]["ticker"] == "MU"          # best judged = the tip
    m = {x["ticker"]: x for x in theme["members"]}
    assert m["MU"]["latest_priced_in"] == "partial"
    assert m["STX"]["latest_score"] is None        # unjudged shows blank


def test_seed_maps_known_members(tmp_path, monkeypatch):
    conn = _conn(tmp_path, monkeypatch)
    sdb.replace_universe(conn, [{"ticker": t} for t in ("MU", "SNDK", "WDC", "LEU")])
    n = th.seed_default_themes(conn, progress=lambda *_: None)
    assert n == len(th.SEED_THEMES)
    mem = {t["name"]: t for t in sdb.themes_with_members(conn)}
    # only names present in the universe get mapped
    assert set(t["ticker"] for t in mem["Memory & Storage"]["members"]) == {"MU", "SNDK", "WDC"}


def test_find_members_filters_to_universe(tmp_path, monkeypatch):
    conn = _conn(tmp_path, monkeypatch)
    sdb.replace_universe(conn, [{"ticker": t} for t in ("OKLO", "SMR", "LEU")])
    tid = sdb.create_theme(conn, "Nuclear", "smr", "nuclear")
    monkeypatch.setattr("scanner.analyze._run_claude",
                        lambda *a, **k: {"tickers": ["OKLO", "SMR", "PRIVATECO", "LEU"]})
    added = th.find_theme_members(conn, tid, {}, progress=lambda *_: None)
    assert set(added) == {"OKLO", "SMR", "LEU"}      # PRIVATECO dropped (not in universe)
    assert th.find_theme_members(conn, tid, {}, progress=lambda *_: None) == []  # all dup now


def test_suggested_excludes_channels_and_catalog(tmp_path, monkeypatch):
    conn = _conn(tmp_path, monkeypatch)
    r = sdb.start_run(conn)
    sdb.save_results(conn, r, [
        {"ticker": "AAA", "theme": "Insider / congress buying", "thesis": "t",
         "vet_verdict": "mixed", "vet_score": 5.0},
        {"ticker": "BBB", "theme": "Humanoid robotics commercialization", "thesis": "t",
         "vet_verdict": "mixed", "vet_score": 5.0}])
    names = [s["name"] for s in th.suggested_themes(conn)]
    assert "Humanoid robotics commercialization" in names
    assert "Insider / congress buying" not in names     # channel pseudo-theme excluded


def test_judge_theme_no_members(tmp_path, monkeypatch):
    conn = _conn(tmp_path, monkeypatch)
    tid = sdb.create_theme(conn, "Empty", "")
    assert th.judge_theme(conn, tid, {}, progress=lambda *_: None) is None
