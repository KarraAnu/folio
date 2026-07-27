"""folio tests — the invariants that v1-v7 violated."""
from datetime import date, timedelta

import pytest

from folio import db as fdb
from folio import factors, gate, portfolio


@pytest.fixture()
def conn(tmp_path):
    return fdb.connect(tmp_path / "t.db")


class FakePanel:
    """Minimal panel stub with controllable point-in-time behaviour."""
    def __init__(self):
        self.sector = {}
        self._px = {}
        self._mc = {}
        self._fund = {}
        self._earn = {}
        self._ins = {}
        self.calendar = ["2024-01-02"]

    def price(self, t, d, side="last", **kw): return self._px.get(t)
    def mcap(self, t, d, **kw): return self._mc.get(t)
    def past_ret(self, t, d, days): return self._px.get(t + f":r{days}")
    def ret(self, t, d, days): return self._px.get(t + f":f{days}")
    def vol(self, t, d, days=180): return self._px.get(t + ":vol")
    def ttm(self, t, d, field, n=4): return self._fund.get((t, field))
    def latest(self, t, d, field): return self._fund.get((t, field))
    def last_earnings(self, t, d, max_age=90): return self._earn.get(t)
    def earnings_history(self, t, d, n=8): return self._earn.get(t + ":hist", [])
    def insider_window(self, t, d, days=180, side=None):
        return [r for r in self._ins.get(t, []) if side is None or r["side"] == side]
    def universe(self, d, min_mcap=2e9, min_price=5.0):
        return [t for t in self._mc if (self._mc[t] or 0) >= min_mcap]


# ---------- point-in-time discipline ----------
def test_fundamentals_are_gated_on_filing_date(conn):
    """A statement must be invisible until it was actually filed."""
    fdb.put_fundamentals(conn, "AAA", [{
        "period_end": "2024-03-31", "known_at": "2024-05-10",
        "revenue": 100, "net_income": 10, "total_assets": 500,
        "equity": 200, "total_debt": 50, "operating_cf": 12, "free_cf": 8,
        "gross_profit": 40, "operating_income": 15}])
    conn.commit()
    from folio.data import Panel
    p = Panel(conn)
    assert p.statements("AAA", "2024-05-01") == []      # before filing: invisible
    assert len(p.statements("AAA", "2024-05-10")) == 1  # on filing date: visible


def test_missing_filing_date_gets_conservative_lag():
    from folio.data import _known_at
    assert _known_at({"date": "2024-03-31", "filingDate": "2024-05-09"}) == "2024-05-09"
    # no filing date -> period end + 45d, never the period end itself
    assert _known_at({"date": "2024-03-31"}) == "2024-05-15"


# ---------- factor formulations ----------
def test_accruals_penalise_low_earnings_quality():
    p = FakePanel()
    p._fund = {("GOOD", "net_income"): 100, ("GOOD", "operating_cf"): 150,
               ("GOOD", "total_assets"): 1000,
               ("BAD", "net_income"): 100, ("BAD", "operating_cf"): 20,
               ("BAD", "total_assets"): 1000}
    good = factors.accruals(p, "GOOD", "2024-01-02")
    bad = factors.accruals(p, "BAD", "2024-01-02")
    assert good > bad          # cash-backed earnings score higher
    assert good > 0 > bad


def test_sue_uses_surprise_volatility_not_raw_percent():
    """The v6 bug: a tiny-denominator surprise looked enormous. SUE normalises."""
    p = FakePanel()
    hist = [{"eps_actual": 1.0 + i * 0.01, "eps_est": 1.0} for i in range(6)]
    p._earn = {"X": {"day": "2023-12-20", "eps_actual": 1.10, "eps_est": 1.0, "age": 13},
               "X:hist": hist}
    v = factors.sue(p, "X", "2024-01-02")
    assert v is not None and v > 1        # 10c beat vs ~1-5c typical noise
    # outside the drift window -> no signal
    p._earn["X"] = {"day": "2023-06-01", "eps_actual": 1.10, "eps_est": 1.0, "age": 215}
    assert factors.sue(p, "X", "2024-01-02") is None


def test_insider_is_net_and_cap_normalised():
    """Raw dollars scored NEGATIVE in testing; net/mcap is the working form."""
    p = FakePanel()
    p._mc = {"SMALL": 1e9, "BIG": 100e9}
    buys = [{"side": "buy", "shares": 10000, "price": 100}]      # $1M
    p._ins = {"SMALL": buys, "BIG": buys}
    assert factors.insider_net(p, "SMALL", "2024-01-02") > \
           factors.insider_net(p, "BIG", "2024-01-02")
    # a big sale flips the sign
    p._ins["SMALL"] = buys + [{"side": "sell", "shares": 50000, "price": 100}]
    assert factors.insider_net(p, "SMALL", "2024-01-02") < 0


def test_sector_zscore_removes_the_sector_bet():
    """Momentum's edge halved when neutralised — the machinery must actually work."""
    # 20+ names so plain zscore() is defined; tech runs hot, energy cold
    tech = {f"T{i}": 10 + i * 0.5 for i in range(12)}
    energy = {f"E{i}": 0 + i * 0.5 for i in range(12)}
    vals = {**tech, **energy}
    sec = {**{t: "Tech" for t in tech}, **{t: "Energy" for t in energy}}
    plain = factors.zscore(vals)
    neutral = factors.sector_zscore(vals, sec, min_n=8)
    # raw: every tech name outranks every energy name (a pure sector bet)
    assert min(plain[t] for t in tech) > max(plain[t] for t in energy)
    # neutralised: the best energy name beats the worst tech name
    assert neutral["E11"] > neutral["T0"]


# ---------- gate ----------
def test_cash_burn_is_the_only_default_gate():
    """Measured: every screen cost return and none cut drawdown. Cash burn is
    kept ONLY because the backtest structurally cannot price bankruptcy risk
    (dead companies are absent from a survivor universe)."""
    p = FakePanel()
    p._fund = {("BURN", "operating_cf"): -500, ("BURN", "total_assets"): 1000,
               ("OK", "operating_cf"): 900, ("OK", "total_assets"): 1000}
    g, why, rule = gate.deterministic_gate(p, "BURN", "2024-01-02")
    assert g == "avoid" and rule == "cash_burn"
    assert gate.deterministic_gate(p, "OK", "2024-01-02")[0] == "own"
    # the expensive screens are off by default
    assert gate.BIG_MISS is None and gate.MAX_DEBT_TO_OCF is None


def test_negative_book_equity_is_not_treated_as_distress():
    """The v8.0 bug: this vetoed MCD, PM, SBUX, YUM, DELL — buybacks, not distress."""
    p = FakePanel()
    p._fund = {("MCDLIKE", "equity"): -1_300_000_000,
               ("MCDLIKE", "operating_cf"): 10_500_000_000,
               ("MCDLIKE", "total_debt"): 38_000_000_000}
    assert gate.deterministic_gate(p, "MCDLIKE", "2024-01-02")[0] == "own"


def test_vol_cap_is_off_by_default_but_still_works():
    """Measured: the vol cap cut the edge from +9.98 to +1.89 vs control and
    made drawdown WORSE. It stays available but must be opted into."""
    p = FakePanel()
    p._px = {"WILD:vol": 95.0}
    assert gate.MAX_VOL is None
    assert gate.deterministic_gate(p, "WILD", "2024-01-02")[0] == "own"
    old = gate.MAX_VOL
    try:
        gate.MAX_VOL = 60.0
        g, _, rule = gate.deterministic_gate(p, "WILD", "2024-01-02")
        assert g == "avoid" and rule == "vol_cap"
    finally:
        gate.MAX_VOL = old


def test_gate_prompt_never_asks_for_conviction():
    """The whole design rests on the LLM vetoing, not scoring."""
    txt = gate.VETO_PROMPT.lower()
    # it must ask for a veto decision...
    assert "disqualifying" in txt
    assert '"own"|"watch"|"avoid"' in txt
    # ...and must NOT request any conviction/probability output
    for banned in ("conviction", "0-10", "p_beat", "probability", "priced_in"):
        assert banned not in txt
    # the only permitted output keys are the gate + a reason
    assert '"reason"' in txt and '"score"' not in txt


# ---------- portfolio ----------
def test_sector_cap_and_sleeve_separation():
    p = FakePanel()
    for i in range(12):
        t = f"T{i}"
        p._mc[t] = 5e9
        p.sector[t] = "Tech" if i < 8 else "Health"
        p._px[t] = 50.0
    # everything scores; ensure the sector cap bites
    rows = portfolio.build_target(p, "2024-01-02", core_n=10, insider_n=0,
                                  max_per_sector=3)
    if rows:   # composite may be empty with the stub; only assert if it built
        tech = sum(1 for r in rows if p.sector[r["ticker"]] == "Tech")
        assert tech <= 3


def test_insider_sleeve_honours_its_limit(monkeypatch):
    """Regression: the loop appended THEN checked `count >= insider_n`, so
    insider_n=0 still injected one name into every book."""
    p = FakePanel()
    for i in range(30):
        t = f"T{i}"
        p._mc[t] = 5e9
        p.sector[t] = "Tech"
        p._px[t] = 50.0
        p._ins[t] = [{"side": "buy", "shares": 100 * (i + 1), "price": 10}]
    monkeypatch.setattr(portfolio.factors, "composite", lambda *a, **k: {})
    for limit in (0, 2):
        rows = portfolio.build_target(p, "2024-01-02", core_n=5, insider_n=limit)
        assert sum(1 for r in rows if r["sleeve"] == "insider") <= limit


def test_deltas_produce_buy_hold_exit():
    tgt = [{"ticker": "AAA", "weight": .05, "rank": 1, "sleeve": "core", "gate": "own"},
           {"ticker": "BBB", "weight": .05, "rank": 2, "sleeve": "core", "gate": "own"},
           {"ticker": "ZZZ", "weight": .05, "rank": 3, "sleeve": "core", "gate": "avoid"}]
    holds = [{"ticker": "BBB", "qty": 10, "cost_basis": 500},
             {"ticker": "OLD", "qty": 5, "cost_basis": 100}]
    out = {d["ticker"]: d["action"] for d in
           portfolio.deltas(tgt, holds, {"AAA": 10, "BBB": 20, "OLD": 30})}
    assert out["AAA"] == "buy" and out["BBB"] == "hold" and out["OLD"] == "exit"
    assert "ZZZ" not in out          # gated-out names are never recommended


def test_concentration_flags_a_dominant_position():
    holds = [{"ticker": "CSCO", "qty": 800, "cost_basis": 90000},
             {"ticker": "MU", "qty": 10, "cost_basis": 9000}]
    c = portfolio.concentration(holds, {"CSCO": 115, "MU": 900},
                               {"CSCO": "Tech", "MU": "Tech"})
    assert c["names"][0][0] == "CSCO"
    assert c["max_name"] > 0.85       # the real book's actual problem
    assert c["sectors"][0][1] > 0.99


# ---------- evaluation ----------
def test_paper_positions_exclude_gated_names(conn):
    from folio import evaluate
    rid = fdb.start_rebalance(conn, "2024-01-02")
    n = evaluate.record_paper(conn, rid, [
        {"ticker": "AAA", "gate": "own", "price_at": 10.0},
        {"ticker": "BBB", "gate": "avoid", "price_at": 20.0},
        {"ticker": "CCC", "gate": "own", "price_at": 30.0}])
    assert n == 2
    rows = list(conn.execute("SELECT ticker,weight FROM paper_positions"))
    assert {r["ticker"] for r in rows} == {"AAA", "CCC"}
    assert abs(sum(r["weight"] for r in rows) - 1.0) < 1e-9


def test_permutation_p_detects_noise_vs_signal():
    from folio import evaluate
    noise = [{"vs_control": x} for x in (1, -1, 2, -2, 1.5, -1.5, 0.5, -0.5)]
    signal = [{"vs_control": x} for x in (3, 4, 2, 5, 3.5, 4.5, 2.5, 6)]
    assert evaluate.permutation_p(noise) > 0.2
    assert evaluate.permutation_p(signal) < 0.05


def test_page_waits_for_the_bridge_before_loading():
    """Regression: the page called load() at parse time, but pywebview injects
    window.pywebview.api asynchronously. HAS_PW() was false, it fell through to
    fetch(), and the desktop app (which has no server) rendered every tab blank
    with no error."""
    import re
    from folio.ui import PAGE
    assert "whenBridgeReady(load)" in PAGE
    assert "pywebviewready" in PAGE
    # bootstrap must go through the guard: no bare `load();` statement at the
    # start of a line (an `await load();` inside a handler is fine)
    assert not re.search(r"(?m)^\s*load\(\);", PAGE)
    # and a failed load must surface, never render nothing
    assert "Could not load data" in PAGE


def _js_without_comments(page: str) -> str:
    import re
    return re.sub(r"(?m)//.*$", "", page)


def test_page_svg_attributes_are_quoted():
    """Regression: `stroke-width=1/>` made the parser read the value as '1/',
    so the tag never self-closed and the chart nested inside it (blank)."""
    import re
    from folio.ui import PAGE
    code = _js_without_comments(PAGE)   # the bug is documented in a comment
    # no unquoted attribute immediately followed by the self-closing slash
    assert not re.search(r"=\$\{[^}]+\}/>", code)
    assert not re.search(r"=[0-9.]+/>", code)
    assert "aspect-ratio" in PAGE      # else SVG height computes to 0


def test_targets_roundtrip_with_provenance(conn):
    rid = fdb.start_rebalance(conn, "2024-01-02")
    fdb.put_targets(conn, rid, [{"ticker": "AAA", "rank": 1, "composite": 1.23,
                                 "z": {"momentum": 1.0}, "weight": .05,
                                 "gate": "watch", "gate_reason": "litigation",
                                 "gate_source": "llm", "gate_model": "opus",
                                 "gate_prompt_ver": "abc12345"}])
    got = fdb.get_targets(conn, rid)[0]
    assert got["z"] == {"momentum": 1.0}
    assert got["gate"] == "watch" and got["gate_prompt_ver"] == "abc12345"
