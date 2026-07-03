import scanner.numbers as numbers
from scanner.numbers import deep_scorecards, scorecard_summary, theme_peers


def setup_function(_):
    numbers._cache = None  # reset the module-level import cache between tests


def cfg_with(sa: dict) -> dict:
    return {"stock_assist": sa}


def test_missing_path_degrades(capsys):
    cfg = cfg_with({"enabled": True, "path": "/nonexistent/dir"})
    assert deep_scorecards(["AAPL"], cfg) == {}
    assert "not found" in capsys.readouterr().out


def test_disabled_returns_empty():
    assert deep_scorecards(["AAPL"], cfg_with({"enabled": False})) == {}
    assert theme_peers("robotics", set(), cfg_with({"enabled": False})) == []


def test_deep_scorecards_maps_by_ticker():
    numbers._cache = {
        "analyze_stocks": lambda tickers, compact: {
            "results": [{"ticker": "AAPL", "flags": ["f1"]}],
            "failed": [{"ticker": "BAD", "error": "no data"}],
        },
        "expand_theme": None,
    }
    out = deep_scorecards(["AAPL", "BAD"], cfg_with({"enabled": True}))
    assert set(out) == {"AAPL"}


def test_theme_peers_excludes_known_and_limits():
    numbers._cache = {
        "analyze_stocks": None,
        "expand_theme": lambda kw: {
            "candidates": [{"ticker": t} for t in ("NVDA", "TER", "ROK", "ABB", "FANUY")],
        },
    }
    cfg = cfg_with({"enabled": True, "theme_peers": 3})
    assert theme_peers("robotics", {"TER"}, cfg) == ["NVDA", "ROK", "ABB"]
    assert theme_peers("", set(), cfg) == []


def test_battery_exception_degrades(capsys):
    def boom(tickers, compact):
        raise RuntimeError("rate limited")
    numbers._cache = {"analyze_stocks": boom, "expand_theme": None}
    assert deep_scorecards(["AAPL"], cfg_with({"enabled": True})) == {}
    assert "continuing without scorecards" in capsys.readouterr().out


def test_scorecard_summary_stock():
    row = {
        "instrument": "stock",
        "pct_off_52w_high": -35.2,
        "analyst_upside_pct": 22.0,
        "valuation": {"pe_forward": 18.5, "implied_fcf_growth_pct": 24.0,
                      "vs_peers": {"pe_premium_pct": -12.0}},
        "quality": {"distress_severity": "elevated", "distress_red_flags": 3},
        "financials": {"stage": "scaling", "cash_runway_years": 2.1},
        "ownership": {"short_pct_of_float": 14.2},
    }
    facts = " | ".join(scorecard_summary(row))
    for expected in ("fwd P/E 18.5", "-12% vs peers", "24.0%/yr FCF growth",
                     "distress: elevated", "stage: scaling", "runway 2.1y",
                     "-35.2% off 52wk high", "analyst target +22%",
                     "short interest 14.2% of float"):
        assert expected in facts, expected


def test_scorecard_summary_edge_cases():
    assert scorecard_summary({}) == []
    assert scorecard_summary({"instrument": "fund"}) == \
        ["fund — evaluate on mandate/holdings/cost, not stock ratios"]
    # low short interest not worth surfacing
    assert scorecard_summary({"instrument": "stock",
                              "ownership": {"short_pct_of_float": 2.0}}) == []
