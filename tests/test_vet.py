import json
from unittest.mock import patch

from scanner.vet import VET_TOOLS, _mcp_config, _run_vet, vet_candidates


def test_disabled_is_noop():
    cands = [{"ticker": "AAPL", "theme": "t", "thesis": "th"}]
    note = vet_candidates(cands, {"vet": {"enabled": False}})
    assert "vet_verdict" not in cands[0]
    assert note == "skipped: vet disabled in config"


def test_missing_server_degrades(capsys):
    cands = [{"ticker": "AAPL", "theme": "t", "thesis": "th"}]
    note = vet_candidates(cands, {"vet": {"enabled": True},
                                  "stock_assist": {"path": "/nonexistent"}})
    assert "vet_verdict" not in cands[0]
    assert note.startswith("skipped: stock_assist server.py not found")
    assert "skipping vetting" in capsys.readouterr().out


def test_mcp_config_shape(tmp_path):
    (tmp_path / "server.py").touch()
    conf = _mcp_config(tmp_path)
    server = conf["mcpServers"]["stock-eval"]
    assert server["args"] == [str(tmp_path / "server.py")]
    assert "FMP_API_KEY" in server["env"]


def test_quota_error_skips_retry(tmp_path):
    # session-limit exhaustion resets hours later — a 5s retry must NOT fire
    (tmp_path / "server.py").touch()
    envelope = json.dumps({"is_error": True,
                           "result": "You've hit your session limit · resets 5:40am"})
    lines = []
    with patch("scanner.vet.run_proc", return_value=(0, envelope, "")) as run:
        out, note = _run_vet("p", [{"ticker": "X"}], VET_TOOLS,
                             {"vet": {"enabled": True, "attempts": 2}}, tmp_path,
                             label="1 candidates", progress=lines.append)
    assert out is None
    assert note.startswith("failed: Claude limit exhausted")
    assert run.call_count == 1  # no second attempt
    assert any("limit exhausted" in ln for ln in lines)


def test_transient_error_still_retries(tmp_path):
    (tmp_path / "server.py").touch()
    envelope = json.dumps({"is_error": True, "result": "MCP server crashed"})
    with patch("scanner.vet.run_proc", return_value=(0, envelope, "")) as run, \
         patch("time.sleep"):
        out, note = _run_vet("p", [{"ticker": "X"}], VET_TOOLS,
                             {"vet": {"enabled": True, "attempts": 2}}, tmp_path,
                             label="1 candidates", progress=lambda *_: None)
    assert out is None
    assert note.startswith("failed after 2 attempts")
    assert run.call_count == 2


def test_abort_propagates_not_retried(tmp_path):
    # a user abort must bubble out of the vet immediately, never retry
    (tmp_path / "server.py").touch()
    import pytest

    from scanner.cancel import ScanAborted
    with patch("scanner.vet.run_proc", side_effect=ScanAborted) as run, \
         pytest.raises(ScanAborted):
        _run_vet("p", [{"ticker": "X"}], VET_TOOLS,
                 {"vet": {"enabled": True, "attempts": 2}}, tmp_path,
                 label="1 candidates", progress=lambda *_: None)
    assert run.call_count == 1


def test_vet_tools_are_read_only():
    # writes/journaling/trading must never be exposed to the vet pass
    forbidden = {"save_decision", "save_evaluation", "add_tripwire", "set_holdings",
                 "paper_place_order", "autopilot_run", "remove_tripwire"}
    assert not forbidden & set(VET_TOOLS)


def test_prior_judgment_reaches_brief(tmp_path, monkeypatch):
    # judgment memory: prior verdict rides the brief; absent for new tickers
    import scanner.vet as vet
    (tmp_path / "server.py").touch()
    captured = {}

    def fake_run_vet(prompt, brief, *a, **k):
        captured["brief"] = brief
        return {"vettings": []}, "ok"

    monkeypatch.setattr(vet, "_run_vet", fake_run_vet)
    cands = [{"ticker": "MU", "theme": "t", "thesis": "th"},
             {"ticker": "NEW", "theme": "t", "thesis": "th"}]
    prior = {"MU": {"date": "2026-07-06", "verdict": "supported", "score": 7.0,
                    "note": "n", "key_numbers_then": ["fwd P/E: 6.5"]}}
    vet.vet_candidates(cands, {"vet": {"enabled": True},
                               "stock_assist": {"path": str(tmp_path)}},
                       progress=lambda *_: None, prior=prior)
    by = {b["ticker"]: b for b in captured["brief"]}
    assert by["MU"]["prior_judgment"]["score"] == 7.0
    assert "prior_judgment" not in by["NEW"]


def test_prompt_guards_against_stale_numbers():
    # the continuity-not-data rule must stay in the prompt verbatim enough
    from scanner.vet import HOLDINGS_PROMPT, VET_PROMPT
    assert "NEVER cite its numbers as current" in VET_PROMPT
    assert "REVISION" in VET_PROMPT
    assert "prior_eval" in HOLDINGS_PROMPT
