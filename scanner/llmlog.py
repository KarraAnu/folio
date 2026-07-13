"""Ledger of every `claude -p` call: stage, model, prompt hash, duration, outcome.

Quota/session limits are the tool's #1 operational failure — this table shows
which stage burned what and why a pick looks weird, without re-running anything.

Writes open a short-lived connection (calls happen in worker threads; the run's
main connection can't cross threads) and must NEVER break the run — a failed
log write is swallowed.
"""
import hashlib
import sqlite3
import threading
from datetime import datetime, timezone

from . import db

_run_id: int | None = None
_lock = threading.Lock()


def set_run(run_id: int | None):
    """Tag subsequent calls with the active run (None for run-less flows)."""
    global _run_id
    _run_id = run_id


def record(stage: str, model: str, prompt: str, status: str,
           error: str = "", output_tail: str = "", duration_s: float = 0.0):
    """status: ok | error | quota | aborted. output_tail only kept on failure."""
    try:
        with _lock, sqlite3.connect(db.DB_PATH, timeout=10) as conn:
            conn.execute(
                """INSERT INTO llm_calls (run_id, stage, model, prompt_sha,
                     prompt_chars, duration_s, status, error, output_tail, called_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (_run_id, stage, model or "",
                 hashlib.sha256(prompt.encode()).hexdigest()[:8], len(prompt),
                 round(duration_s, 1), status, error[:500],
                 "" if status == "ok" else output_tail[-1500:],
                 datetime.now(timezone.utc).isoformat()),
            )
    except Exception:
        pass  # the ledger must never take down the run
