"""Backtest: interim read helpers (fixed horizons are network-bound, not unit-tested)."""
import scanner.db as sdb
from scanner.backtest import _spearman, interim_read


def test_spearman_orderings():
    up = [(1, 10), (2, 20), (3, 30), (4, 40)]
    down = [(1, 40), (2, 30), (3, 20), (4, 10)]
    assert _spearman(up) == 1.0
    assert _spearman(down) == -1.0
    assert _spearman(up[:3]) is None  # too few pairs to mean anything


def test_interim_read_empty_db_touches_no_network(tmp_path, monkeypatch):
    monkeypatch.setattr(sdb, "DB_PATH", tmp_path / "t.db")
    conn = sdb.connect()
    # no judged candidates -> {} before any HTTP client is built
    monkeypatch.setattr("scanner.backtest._daily_closes",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("network hit")))
    assert interim_read(conn) == {}
