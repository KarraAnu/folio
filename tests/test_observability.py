"""channel_events history, llm_calls ledger, sweep abort responsiveness."""
import pytest

import scanner.db as sdb
from scanner import llmlog
from scanner.cancel import CancelToken, ScanAborted
from scanner.channels import revisions


def _conn(tmp_path, monkeypatch):
    monkeypatch.setattr(sdb, "DB_PATH", tmp_path / "t.db")
    return sdb.connect()


def test_channel_events_keep_history_across_refreshes(tmp_path, monkeypatch):
    conn = _conn(tmp_path, monkeypatch)
    sdb.upsert_pending(conn, [{"ticker": "AAA", "channel": "pead",
                               "det_score": 7.0, "why": "beat"}], run_id=1)
    sdb.upsert_pending(conn, [{"ticker": "AAA", "channel": "pead",
                               "det_score": 8.5, "why": "bigger beat"}], run_id=2)
    # pool keeps only latest state...
    rows = sdb.get_pending(conn)
    assert len(rows) == 1 and rows[0]["det_score"] == 8.5
    # ...the event log keeps both firings, oldest first
    ev = sdb.ticker_events(conn, "aaa")
    assert [(e["run_id"], e["det_score"]) for e in ev] == [(1, 7.0), (2, 8.5)]


def test_llmlog_records_calls(tmp_path, monkeypatch):
    _conn(tmp_path, monkeypatch)  # creates the table at DB_PATH
    llmlog.set_run(7)
    try:
        llmlog.record("extract chunk 1", "opus", "PROMPT", "ok",
                      output_tail="should be dropped", duration_s=12.34)
        llmlog.record("vet candidates batch 1/3", "opus", "PROMPT", "quota",
                      error="session limit · resets 5:40am", output_tail="raw tail")
    finally:
        llmlog.set_run(None)
    conn = sdb.connect()
    rows = conn.execute("SELECT * FROM llm_calls ORDER BY id").fetchall()
    assert len(rows) == 2
    ok, quota = rows
    assert ok["run_id"] == 7 and ok["status"] == "ok" and ok["duration_s"] == 12.3
    assert ok["output_tail"] == ""          # tails kept only on failure
    assert ok["prompt_sha"] and ok["prompt_chars"] == 6
    assert quota["status"] == "quota" and "session limit" in quota["error"]
    assert quota["output_tail"] == "raw tail"


def test_llmlog_never_raises(tmp_path, monkeypatch):
    monkeypatch.setattr(sdb, "DB_PATH", tmp_path / "missing" / "nope.db")
    llmlog.record("stage", "m", "p", "ok")  # bad path — swallowed, not raised


def test_revisions_rotation_honors_cancel(tmp_path, monkeypatch):
    conn = _conn(tmp_path, monkeypatch)
    sdb.replace_universe(conn, [{"ticker": t, "market_cap": 1e9}
                                for t in ("AA", "BB", "CC")])
    monkeypatch.setattr("scanner.channels.revisions.load_stock_assist",
                        lambda cfg: {"get_estimates": lambda t: {}})
    monkeypatch.setattr("scanner.sources.fmp.fetch_price_change",
                        lambda client, t: {})
    cancel = CancelToken()
    cancel.cancel()  # abort already requested when the rotation starts
    with pytest.raises(ScanAborted):
        revisions.sweep(conn, {"channels": {"revisions": {}}},
                        progress=lambda *_: None, cancel=cancel)


def test_inspection_views_exist(tmp_path, monkeypatch):
    conn = _conn(tmp_path, monkeypatch)
    assert conn.execute("SELECT * FROM v_pool").fetchall() == []
    assert conn.execute("SELECT * FROM v_judgments").fetchall() == []
