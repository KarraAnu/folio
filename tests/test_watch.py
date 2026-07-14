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


def test_fragility_divergence_flag():
    """Pre-crash IBM signature: above target + targets/estimates not rising."""
    today = date(2026, 7, 14)
    ibm = {"pt_momentum_pct": -2.3, "rev_90d_pct": 0.6}
    flags = holding_flags(ibm, {}, None, None, today, price=290.0, target=288.0)
    assert flags == ["priced past consensus target ($290 vs $288) "
                     "with targets/estimates not rising"]
    # rising targets suppress it (momentum name the street is chasing)
    mu = {"pt_momentum_pct": 9.6, "rev_90d_pct": 53.1}
    assert holding_flags(mu, {}, None, None, today,
                         price=985.0, target=900.0) == []
    # estimates chasing also suppress it, even with flat targets
    chased = {"pt_momentum_pct": 0.0, "rev_90d_pct": 12.0}
    assert holding_flags(chased, {}, None, None, today,
                         price=100.0, target=95.0) == []
    # below target never fires regardless of momentum
    assert holding_flags(ibm, {}, None, None, today,
                         price=250.0, target=288.0) == []
    # above target with NO coverage data at all -> flag (nothing underwrites it)
    assert holding_flags({}, {}, None, None, today,
                         price=100.0, target=90.0) != []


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
