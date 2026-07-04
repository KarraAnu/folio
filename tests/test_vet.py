from scanner.vet import VET_TOOLS, _mcp_config, vet_candidates


def test_disabled_is_noop():
    cands = [{"ticker": "AAPL", "theme": "t", "thesis": "th"}]
    vet_candidates(cands, {"vet": {"enabled": False}})
    assert "vet_verdict" not in cands[0]


def test_missing_server_degrades(capsys):
    cands = [{"ticker": "AAPL", "theme": "t", "thesis": "th"}]
    vet_candidates(cands, {"vet": {"enabled": True},
                           "stock_assist": {"path": "/nonexistent"}})
    assert "vet_verdict" not in cands[0]
    assert "skipping vetting" in capsys.readouterr().out


def test_mcp_config_shape(tmp_path):
    (tmp_path / "server.py").touch()
    conf = _mcp_config(tmp_path)
    server = conf["mcpServers"]["stock-eval"]
    assert server["args"] == [str(tmp_path / "server.py")]
    assert "FMP_API_KEY" in server["env"]


def test_vet_tools_are_read_only():
    # writes/journaling/trading must never be exposed to the vet pass
    forbidden = {"save_decision", "save_evaluation", "add_tripwire", "set_holdings",
                 "paper_place_order", "autopilot_run", "remove_tripwire"}
    assert not forbidden & set(VET_TOOLS)
