"""Holdings early-warning flag logic + earnings/watch persistence."""
from datetime import date

import scanner.db as sdb
from scanner.watch import holding_flags


def test_holding_flags_thresholds():
    today = date(2026, 7, 14)
    # quiet holding -> no flags
    assert holding_flags({"rev_30d_pct": 1.0}, {"chg_1m_pct": -2.0},
                         50_000, None, today) == []
    # every alarm at once
    flags = holding_flags({"rev_30d_pct": -6.0}, {"chg_1m_pct": -14.0},
                          2_500_000, "2026-07-18", today)
    assert flags == ["consensus EPS cut -6% (30d)", "price -14% in a month",
                     "insider selling $2.5M (30d)", "reports 2026-07-18"]
    # deep 90d cut fires only when 30d is quiet; distant earnings stays silent
    assert holding_flags({"rev_90d_pct": -12.0}, {}, None,
                         "2026-08-30", today) == ["consensus EPS cut -12% (90d)"]
    # missing data never flags
    assert holding_flags({}, {}, None, None, today) == []


def test_earnings_and_watch_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setattr(sdb, "DB_PATH", tmp_path / "t.db")
    conn = sdb.connect()
    sdb.save_earnings_dates(conn, {"MU": "2099-01-05", "OLD": "2000-01-01"})
    dates = sdb.earnings_dates(conn)
    assert dates == {"MU": "2099-01-05"}  # past dates dropped on read
    sdb.save_holdings_watch(conn, [{"ticker": "csco", "flags": ["price -12%"]}])
    w = sdb.holdings_watch(conn)
    assert w[0]["ticker"] == "CSCO" and w[0]["flags"] == ["price -12%"]
    sdb.save_holdings_watch(conn, [])  # snapshot semantics: replaced wholesale
    assert sdb.holdings_watch(conn) == []
