import threading
import time

import pytest

from scanner.cancel import CancelToken, ScanAborted, run_proc


def test_check_raises_after_cancel():
    tok = CancelToken()
    tok.check()  # no-op before cancel
    tok.cancel()
    assert tok.cancelled
    with pytest.raises(ScanAborted):
        tok.check()


def test_run_proc_killed_by_cancel():
    # a cancel from another thread must kill the live process well before its
    # natural runtime — this is the "stop burning tokens now" path
    tok = CancelToken()
    threading.Timer(0.3, tok.cancel).start()
    t0 = time.monotonic()
    with pytest.raises(ScanAborted):
        run_proc(["sleep", "10"], "", timeout=15, cancel=tok)
    assert time.monotonic() - t0 < 5


def test_run_proc_normal_completion():
    rc, out, err = run_proc(["echo", "hi"], "", timeout=10, cancel=CancelToken())
    assert rc == 0
    assert out.strip() == "hi"


def test_pipeline_marks_run_aborted(tmp_path, monkeypatch):
    import scanner.db as sdb
    from scanner import pipeline

    monkeypatch.setattr(sdb, "DB_PATH", tmp_path / "t.db")
    conn = sdb.connect()
    tok = CancelToken()
    tok.cancel()  # already aborted before the first stage
    out = pipeline.run_scan({"prefilter": {}}, conn, progress=lambda *_: None,
                            cancel=tok)
    assert out is None
    row = conn.execute("SELECT status FROM runs ORDER BY id DESC LIMIT 1").fetchone()
    assert row["status"] == "aborted"


def test_pipeline_marks_run_failed(tmp_path, monkeypatch):
    import scanner.db as sdb
    from scanner import pipeline

    monkeypatch.setattr(sdb, "DB_PATH", tmp_path / "t.db")
    conn = sdb.connect()

    def boom(cfg):
        raise RuntimeError("source exploded")

    # every source fails -> pipeline continues; make prefilter blow up instead
    monkeypatch.setattr(pipeline, "SOURCES", {"fake": boom})
    monkeypatch.setattr("scanner.prefilter.term_doc_counts",
                        lambda items: (_ for _ in ()).throw(RuntimeError("boom")))
    with pytest.raises(RuntimeError):
        pipeline.run_scan({"prefilter": {}}, conn, progress=lambda *_: None)
    row = conn.execute("SELECT status FROM runs ORDER BY id DESC LIMIT 1").fetchone()
    assert row["status"] == "failed"


def test_runs_status_migration_backfill(tmp_path, monkeypatch):
    import sqlite3

    import scanner.db as sdb

    # build a pre-v3 runs table (no status column), then connect() migrates it
    path = tmp_path / "old.db"
    raw = sqlite3.connect(path)
    raw.execute("CREATE TABLE runs (id INTEGER PRIMARY KEY, started_at TEXT NOT NULL, "
                "finished_at TEXT, item_count INTEGER DEFAULT 0, "
                "new_item_count INTEGER DEFAULT 0, shortlist_count INTEGER DEFAULT 0)")
    raw.execute("INSERT INTO runs (started_at, finished_at) VALUES ('t0', 't1')")
    raw.execute("INSERT INTO runs (started_at) VALUES ('t0')")
    raw.commit()
    raw.close()

    monkeypatch.setattr(sdb, "DB_PATH", path)
    conn = sdb.connect()
    rows = conn.execute("SELECT id, status FROM runs ORDER BY id").fetchall()
    assert rows[0]["status"] == "complete"   # finished -> complete
    assert rows[1]["status"] == "failed"     # died mid-flight -> failed
    conn2 = sdb.connect()                    # idempotent re-migration
    conn2.close()
