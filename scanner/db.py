import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone

from .config import DB_PATH

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    item_count INTEGER DEFAULT 0,
    new_item_count INTEGER DEFAULT 0,
    shortlist_count INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS items (
    id INTEGER PRIMARY KEY,
    source TEXT NOT NULL,
    external_id TEXT NOT NULL,
    title TEXT NOT NULL,
    body TEXT DEFAULT '',
    url TEXT DEFAULT '',
    engagement REAL DEFAULT 0,
    published_at TEXT,
    first_seen_run INTEGER REFERENCES runs(id),
    UNIQUE(source, external_id)
);
CREATE TABLE IF NOT EXISTS candidates (
    id INTEGER PRIMARY KEY,
    run_id INTEGER NOT NULL REFERENCES runs(id),
    ticker TEXT NOT NULL,
    company TEXT DEFAULT '',
    theme TEXT NOT NULL,
    thesis TEXT NOT NULL,
    novelty REAL, demand REAL, upside REAL, composite REAL,
    evidence_urls TEXT DEFAULT '[]',
    enrichment TEXT DEFAULT '{}',
    flags TEXT DEFAULT '[]'
);
"""


@dataclass
class Item:
    source: str
    external_id: str
    title: str
    body: str
    url: str
    engagement: float
    published_at: str | None  # ISO 8601 UTC


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def start_run(conn) -> int:
    cur = conn.execute(
        "INSERT INTO runs (started_at) VALUES (?)",
        (datetime.now(timezone.utc).isoformat(),),
    )
    conn.commit()
    return cur.lastrowid


def finish_run(conn, run_id: int, item_count: int, new_item_count: int, shortlist_count: int):
    conn.execute(
        "UPDATE runs SET finished_at=?, item_count=?, new_item_count=?, shortlist_count=? WHERE id=?",
        (datetime.now(timezone.utc).isoformat(), item_count, new_item_count, shortlist_count, run_id),
    )
    conn.commit()


def upsert_items(conn, run_id: int, items: list[Item]) -> int:
    """Insert new items; return count of items not seen before."""
    new = 0
    for it in items:
        cur = conn.execute(
            """INSERT OR IGNORE INTO items
               (source, external_id, title, body, url, engagement, published_at, first_seen_run)
               VALUES (?,?,?,?,?,?,?,?)""",
            (it.source, it.external_id, it.title, it.body, it.url,
             it.engagement, it.published_at, run_id),
        )
        if cur.rowcount:
            new += 1
        else:
            # refresh engagement so re-scored posts reflect current traction
            conn.execute(
                "UPDATE items SET engagement=? WHERE source=? AND external_id=?",
                (it.engagement, it.source, it.external_id),
            )
    conn.commit()
    return new


def save_candidates(conn, run_id: int, candidates: list[dict]):
    for c in candidates:
        conn.execute(
            """INSERT INTO candidates
               (run_id, ticker, company, theme, thesis, novelty, demand, upside,
                composite, evidence_urls, enrichment, flags)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (run_id, c["ticker"], c.get("company", ""), c["theme"], c["thesis"],
             c.get("novelty"), c.get("demand"), c.get("upside"), c.get("composite"),
             json.dumps(c.get("evidence_urls", [])),
             json.dumps(c.get("enrichment", {})),
             json.dumps(c.get("flags", []))),
        )
    conn.commit()


def prior_tickers(conn, before_run: int) -> set[str]:
    rows = conn.execute(
        "SELECT DISTINCT ticker FROM candidates WHERE run_id < ?", (before_run,)
    ).fetchall()
    return {r["ticker"] for r in rows}


def candidates_for_run(conn, run_id: int) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM candidates WHERE run_id=? ORDER BY composite DESC", (run_id,)
    ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["evidence_urls"] = json.loads(d["evidence_urls"])
        d["enrichment"] = json.loads(d["enrichment"])
        d["flags"] = json.loads(d["flags"])
        out.append(d)
    return out


def latest_run_id(conn) -> int | None:
    row = conn.execute("SELECT MAX(id) AS id FROM runs WHERE finished_at IS NOT NULL").fetchone()
    return row["id"]
