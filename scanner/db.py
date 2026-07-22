import json
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

from .config import DB_PATH

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    item_count INTEGER DEFAULT 0,
    new_item_count INTEGER DEFAULT 0,
    shortlist_count INTEGER DEFAULT 0,
    status TEXT,                       -- running | complete | aborted | failed
    stage TEXT,                        -- current pipeline stage while running
    vet_note TEXT,                     -- vet status: "ok: …" | "skipped: …" | "failed: …"
    kind TEXT DEFAULT 'scan'           -- scan (legacy) | sweep (daily, no LLM) | judgment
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
CREATE TABLE IF NOT EXISTS themes (
    id INTEGER PRIMARY KEY,
    run_id INTEGER NOT NULL REFERENCES runs(id),
    name TEXT NOT NULL,
    thesis TEXT NOT NULL,
    novelty REAL, demand REAL, upside REAL,
    status TEXT DEFAULT 'new',         -- new | escalating | recurring (model-judged)
    etf_peers TEXT DEFAULT '[]'        -- ETF-holdings expansion (stock_assist)
);
CREATE TABLE IF NOT EXISTS candidates (
    id INTEGER PRIMARY KEY,
    run_id INTEGER NOT NULL REFERENCES runs(id),
    theme_id INTEGER NOT NULL REFERENCES themes(id),
    ticker TEXT NOT NULL,
    company TEXT DEFAULT '',
    role TEXT DEFAULT '',
    composite REAL,
    evidence_urls TEXT DEFAULT '[]',
    enrichment TEXT DEFAULT '{}',
    flags TEXT DEFAULT '[]',
    flag_price REAL,                   -- price when flagged (outcome tracking)
    flag_date TEXT,
    base_close REAL,                   -- first EOD close on/after flag date
    ret_2w REAL, ret_1m REAL, ret_3m REAL,  -- pct returns, filled once horizon elapses
    vet_verdict TEXT,                  -- supported | mixed | contradicted (bull/bear/judge)
    vet_score REAL,                    -- judge's final conviction 0-10 (THE ranking number)
    vet_note TEXT,                     -- the judge's synthesis
    vet_bull TEXT,                     -- strongest numbers-backed case for
    vet_bear TEXT,                     -- strongest numbers-backed case against
    vet_numbers TEXT DEFAULT '[]',
    vet_model TEXT,                    -- which model judged (scores aren't comparable across)
    vet_prompt_ver TEXT,               -- prompt hash — calibration must segment by this
    vet_p_beat REAL,                   -- judge's P(beats SPY over 3m), 0-1; Brier-scored later
    vet_priced_in TEXT                 -- low | partial | high: how much the market pre-paid
);
CREATE TABLE IF NOT EXISTS term_stats (
    run_id INTEGER NOT NULL REFERENCES runs(id),
    term TEXT NOT NULL,
    doc_count INTEGER NOT NULL,
    PRIMARY KEY (run_id, term)
);
CREATE TABLE IF NOT EXISTS holdings (
    ticker TEXT PRIMARY KEY,
    qty REAL NOT NULL,             -- shares; for CASH this is a dollar amount
    cost_basis REAL,              -- total $ paid (null/0 for CASH)
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS symbols (
    ticker TEXT PRIMARY KEY,
    name TEXT DEFAULT '',
    refreshed_at TEXT                  -- symbol-universe cache (validation only)
);
CREATE TABLE IF NOT EXISTS ticker_signals (
    run_id INTEGER NOT NULL REFERENCES runs(id),
    ticker TEXT NOT NULL,
    source TEXT NOT NULL,              -- stocktwits | apewisdom | insider | congress | gainers | media
    signal TEXT NOT NULL,              -- human-readable one-liner
    strength REAL DEFAULT 0,           -- crude 0-1 for ranking hint lines
    PRIMARY KEY (run_id, ticker, source)
);
CREATE TABLE IF NOT EXISTS ticker_mentions (
    run_id INTEGER NOT NULL REFERENCES runs(id),
    ticker TEXT NOT NULL,
    doc_count INTEGER NOT NULL,        -- items mentioning the ticker this run
    PRIMARY KEY (run_id, ticker)
);
CREATE TABLE IF NOT EXISTS universe (
    ticker TEXT PRIMARY KEY,
    name TEXT DEFAULT '',
    sector TEXT DEFAULT '',
    industry TEXT DEFAULT '',
    market_cap REAL, price REAL, volume REAL, beta REAL,
    exchange TEXT DEFAULT '',
    refreshed_at TEXT                  -- weekly refresh via FMP company-screener
);
CREATE TABLE IF NOT EXISTS pending_candidates (
    id INTEGER PRIMARY KEY,
    ticker TEXT NOT NULL,
    channel TEXT NOT NULL,             -- pead | revisions | screen | insider | media
    det_score REAL,                    -- deterministic score (comparable WITHIN a channel)
    why TEXT DEFAULT '',               -- one line: why it surfaced
    payload TEXT DEFAULT '{}',         -- channel-specific detail json
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    status TEXT DEFAULT 'pending',     -- pending | judged | expired
    judged_run_id INTEGER,
    UNIQUE(ticker, channel)
);
CREATE TABLE IF NOT EXISTS estimate_cache (
    ticker TEXT PRIMARY KEY,
    checked_at TEXT,
    payload TEXT DEFAULT '{}'          -- estimates/momentum snapshot from the daily rotation
);
CREATE TABLE IF NOT EXISTS insider_candidates (
    id INTEGER PRIMARY KEY,
    batch_id INTEGER NOT NULL,         -- one insider scan
    fetched_at TEXT NOT NULL,
    ticker TEXT NOT NULL,
    source TEXT NOT NULL,              -- insider | congress
    det_score REAL,                    -- deterministic activity score
    buyers TEXT DEFAULT '[]',
    dollars REAL,
    tx_window TEXT,                    -- first..last transaction date
    disclosure_lag_days REAL,          -- congress only (STOCK Act lag)
    details TEXT,
    flag_price REAL, flag_date TEXT,   -- outcome tracking (backtest joins later)
    vet_verdict TEXT, vet_score REAL, vet_note TEXT,
    vet_bull TEXT, vet_bear TEXT, vet_numbers TEXT DEFAULT '[]',
    vet_model TEXT, vet_prompt_ver TEXT, vet_p_beat REAL
);
CREATE TABLE IF NOT EXISTS holding_evals (
    id INTEGER PRIMARY KEY,
    ticker TEXT NOT NULL,
    evaluated_at TEXT NOT NULL,
    action TEXT,                  -- hold | add | trim
    score REAL,                   -- conviction 0-10
    bull TEXT, bear TEXT, note TEXT,
    numbers TEXT DEFAULT '[]',
    catalysts TEXT DEFAULT '[]',
    model TEXT, prompt_ver TEXT   -- judgment provenance
);
CREATE TABLE IF NOT EXISTS earnings_dates (
    ticker TEXT PRIMARY KEY,           -- next scheduled report (absolute date;
    report_date TEXT NOT NULL,         --  UIs compute "in Nd" at view time)
    fetched_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS holdings_watch (
    ticker TEXT PRIMARY KEY,           -- deterministic early-warning flags,
    flags TEXT DEFAULT '[]',           --  replaced wholesale each sweep
    checked_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS price_snapshot (
    ticker TEXT PRIMARY KEY,            -- latest spot price for judged names,
    price REAL,                        --  refreshed on sweep / on demand (free,
    checked_at TEXT NOT NULL           --  no quota) so stale scores show drift
);
CREATE TABLE IF NOT EXISTS spy_close (
    day TEXT PRIMARY KEY,               -- SPY EOD closes, to benchmark each
    close REAL                         --  name's drift over ITS judged window
);
CREATE TABLE IF NOT EXISTS theme_catalog (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,          -- durable investable theme (v7)
    description TEXT DEFAULT '',        -- the thesis / what the theme is
    keywords TEXT DEFAULT '',           -- comma-sep hints for the member-finder
    source TEXT DEFAULT 'user',         -- user | seed | scanner
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS theme_members (
    theme_id INTEGER NOT NULL REFERENCES theme_catalog(id) ON DELETE CASCADE,
    ticker TEXT NOT NULL,
    source TEXT DEFAULT 'user',          -- user | seed | scanner
    added_at TEXT NOT NULL,
    UNIQUE(theme_id, ticker)
);
CREATE TABLE IF NOT EXISTS channel_events (
    id INTEGER PRIMARY KEY,       -- append-only: every channel firing, even refreshes
    run_id INTEGER,               -- the sweep/judgment that logged it
    ticker TEXT NOT NULL,
    channel TEXT NOT NULL,
    det_score REAL,
    why TEXT DEFAULT '',
    fired_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_channel_events_ticker
    ON channel_events (ticker, channel);
CREATE TABLE IF NOT EXISTS llm_calls (
    id INTEGER PRIMARY KEY,       -- one row per claude -p invocation
    run_id INTEGER,               -- NULL for insider/holdings flows without a run
    stage TEXT NOT NULL,          -- e.g. 'extract chunk 2', 'merge', 'candidates batch 1/3'
    model TEXT DEFAULT '',
    prompt_sha TEXT,              -- sha256[:8] of the exact prompt sent
    prompt_chars INTEGER,
    duration_s REAL,
    status TEXT NOT NULL,         -- ok | error | quota | aborted
    error TEXT DEFAULT '',
    output_tail TEXT DEFAULT '',  -- raw stdout tail, kept only on failure
    called_at TEXT NOT NULL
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


def _migrate_v1_candidates(conn: sqlite3.Connection):
    """v1 stored theme/thesis denormalized on candidates; move them to themes."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(candidates)")}
    if not cols or "theme_id" in cols:
        return
    rows = conn.execute("SELECT * FROM candidates ORDER BY id").fetchall()
    conn.execute("ALTER TABLE candidates RENAME TO candidates_v1")
    conn.executescript(SCHEMA)  # recreate candidates (and themes) in v2 shape
    theme_ids: dict[tuple, int] = {}
    for r in rows:
        key = (r["run_id"], r["theme"])
        if key not in theme_ids:
            cur = conn.execute(
                "INSERT INTO themes (run_id, name, thesis, novelty, demand, upside) "
                "VALUES (?,?,?,?,?,?)",
                (r["run_id"], r["theme"], r["thesis"], r["novelty"], r["demand"], r["upside"]),
            )
            theme_ids[key] = cur.lastrowid
        enrichment = json.loads(r["enrichment"] or "{}")
        run_date = conn.execute(
            "SELECT started_at FROM runs WHERE id=?", (r["run_id"],)
        ).fetchone()
        conn.execute(
            """INSERT INTO candidates
               (run_id, theme_id, ticker, company, composite, evidence_urls,
                enrichment, flags, flag_price, flag_date)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (r["run_id"], theme_ids[key], r["ticker"], r["company"], r["composite"],
             r["evidence_urls"], r["enrichment"], r["flags"],
             enrichment.get("price"), run_date["started_at"] if run_date else None),
        )
    conn.execute("DROP TABLE candidates_v1")
    conn.commit()


def _migrate_add_columns(conn: sqlite3.Connection):
    cols = {r[1] for r in conn.execute("PRAGMA table_info(candidates)")}
    for col in ("base_close", "ret_2w", "ret_1m", "ret_3m", "vet_score"):
        if col not in cols:
            conn.execute(f"ALTER TABLE candidates ADD COLUMN {col} REAL")
    for col, default in (("vet_verdict", None), ("vet_note", None),
                         ("vet_bull", None), ("vet_bear", None),
                         ("vet_numbers", "'[]'")):
        if col not in cols:
            conn.execute(f"ALTER TABLE candidates ADD COLUMN {col} TEXT"
                         + (f" DEFAULT {default}" if default else ""))
    tcols = {r[1] for r in conn.execute("PRAGMA table_info(themes)")}
    if tcols and "etf_peers" not in tcols:
        conn.execute("ALTER TABLE themes ADD COLUMN etf_peers TEXT DEFAULT '[]'")
    rcols = {r[1] for r in conn.execute("PRAGMA table_info(runs)")}
    if "status" not in rcols:
        conn.execute("ALTER TABLE runs ADD COLUMN status TEXT")
        conn.execute("ALTER TABLE runs ADD COLUMN stage TEXT")
        # pre-v3 rows: a missing finished_at meant the run died mid-flight
        conn.execute("UPDATE runs SET status = CASE WHEN finished_at IS NULL "
                     "THEN 'failed' ELSE 'complete' END")
    if "vet_note" not in rcols:
        conn.execute("ALTER TABLE runs ADD COLUMN vet_note TEXT")
    # v5: judgment provenance + calibrated probability
    if "vet_model" not in cols:
        conn.execute("ALTER TABLE candidates ADD COLUMN vet_model TEXT")
        conn.execute("ALTER TABLE candidates ADD COLUMN vet_prompt_ver TEXT")
        conn.execute("ALTER TABLE candidates ADD COLUMN vet_p_beat REAL")
    # v6.1: judge commits to how much the market already paid for the thesis
    if "vet_priced_in" not in cols:
        conn.execute("ALTER TABLE candidates ADD COLUMN vet_priced_in TEXT")
    # v6.2: per-candidate thesis — theme rows are shared per NAME, so channel
    # candidates were all showing the first one's why-line on re-read
    if "thesis" not in cols:
        conn.execute("ALTER TABLE candidates ADD COLUMN thesis TEXT")
    icols = {r[1] for r in conn.execute("PRAGMA table_info(insider_candidates)")}
    if icols and "vet_model" not in icols:
        conn.execute("ALTER TABLE insider_candidates ADD COLUMN vet_model TEXT")
        conn.execute("ALTER TABLE insider_candidates ADD COLUMN vet_prompt_ver TEXT")
        conn.execute("ALTER TABLE insider_candidates ADD COLUMN vet_p_beat REAL")
    hcols = {r[1] for r in conn.execute("PRAGMA table_info(holding_evals)")}
    if hcols and "model" not in hcols:
        conn.execute("ALTER TABLE holding_evals ADD COLUMN model TEXT")
        conn.execute("ALTER TABLE holding_evals ADD COLUMN prompt_ver TEXT")
    # v6: channel-based discovery
    if "channel" not in cols:
        conn.execute("ALTER TABLE candidates ADD COLUMN channel TEXT DEFAULT 'media'")
    if "kind" not in rcols:
        conn.execute("ALTER TABLE runs ADD COLUMN kind TEXT DEFAULT 'scan'")
    conn.commit()


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    _migrate_v1_candidates(conn)
    _migrate_add_columns(conn)
    # ad-hoc inspection views (dropped + recreated so definitions stay current);
    # code never reads them — sqlite3/DB browser convenience only
    conn.executescript("""
        DROP VIEW IF EXISTS v_judgments;
        CREATE VIEW v_judgments AS
        SELECT r.id AS run_id, date(r.started_at) AS run_date, r.kind,
               c.ticker, c.channel, c.vet_score, c.vet_verdict, c.vet_p_beat,
               c.vet_priced_in, c.flag_price, c.ret_2w, c.ret_1m, c.ret_3m,
               c.vet_model, c.vet_prompt_ver
        FROM candidates c JOIN runs r ON r.id = c.run_id
        WHERE c.vet_verdict IS NOT NULL;
        DROP VIEW IF EXISTS v_pool;
        CREATE VIEW v_pool AS
        SELECT ticker, channel, det_score, status, why,
               round(julianday('now') - julianday(first_seen), 1) AS age_days,
               judged_run_id
        FROM pending_candidates;
    """)
    return conn


def start_run(conn, kind: str = "scan") -> int:
    cur = conn.execute(
        "INSERT INTO runs (started_at, status, kind) VALUES (?, 'running', ?)",
        (datetime.now(timezone.utc).isoformat(), kind),
    )
    conn.commit()
    return cur.lastrowid


def finish_run(conn, run_id: int, item_count: int, new_item_count: int, shortlist_count: int):
    conn.execute(
        "UPDATE runs SET finished_at=?, item_count=?, new_item_count=?, shortlist_count=?, "
        "status='complete', stage=NULL WHERE id=?",
        (datetime.now(timezone.utc).isoformat(), item_count, new_item_count, shortlist_count, run_id),
    )
    conn.commit()


def set_run_status(conn, run_id: int, status: str | None = None,
                   stage: str | None = None, vet_note: str | None = None):
    """Update the live status/stage/vet-note of a run."""
    if status is not None:
        conn.execute("UPDATE runs SET status=? WHERE id=?", (status, run_id))
    if stage is not None:
        conn.execute("UPDATE runs SET stage=? WHERE id=?", (stage, run_id))
    if vet_note is not None:
        conn.execute("UPDATE runs SET vet_note=? WHERE id=?", (vet_note, run_id))
    conn.commit()


def upsert_items(conn, run_id: int | None, items: list[Item]) -> int:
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


def save_results(conn, run_id: int, candidates: list[dict]):
    """Persist candidates grouped into themes. Each candidate dict carries its
    theme fields (theme, thesis, novelty, demand, upside, theme_status)."""
    now = datetime.now(timezone.utc).isoformat()
    theme_ids: dict[str, int] = {}
    for c in candidates:
        name = c["theme"]
        if name not in theme_ids:
            cur = conn.execute(
                "INSERT INTO themes (run_id, name, thesis, novelty, demand, upside, status, etf_peers) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (run_id, name, c["thesis"], c.get("novelty"), c.get("demand"),
                 c.get("upside"), c.get("theme_status", "new"),
                 json.dumps(c.get("etf_peers", []))),
            )
            theme_ids[name] = cur.lastrowid
        conn.execute(
            """INSERT INTO candidates
               (run_id, theme_id, ticker, company, role, composite, evidence_urls,
                enrichment, flags, flag_price, flag_date,
                vet_verdict, vet_score, vet_note, vet_bull, vet_bear, vet_numbers,
                vet_model, vet_prompt_ver, vet_p_beat, vet_priced_in, channel,
                thesis)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (run_id, theme_ids[name], c["ticker"], c.get("company", ""),
             c.get("role", ""), c.get("composite"),
             json.dumps(c.get("evidence_urls", [])),
             json.dumps(c.get("enrichment", {})),
             json.dumps(c.get("flags", [])),
             c.get("enrichment", {}).get("price"), now,
             c.get("vet_verdict"), c.get("vet_score"), c.get("vet_note"),
             c.get("vet_bull"), c.get("vet_bear"),
             json.dumps(c.get("vet_numbers", [])),
             c.get("vet_model"), c.get("vet_prompt_ver"), c.get("vet_p_beat"),
             c.get("vet_priced_in"), c.get("channel", "media"),
             c.get("thesis")),
        )
    conn.commit()


def candidates_for_run(conn, run_id: int) -> list[dict]:
    """Candidates joined with their theme, in report shape."""
    rows = conn.execute(
        """SELECT c.*, t.name AS theme,
                  COALESCE(c.thesis, t.thesis) AS thesis,
                  t.novelty, t.demand, t.upside,
                  t.status AS theme_status, t.etf_peers
           FROM candidates c JOIN themes t ON t.id = c.theme_id
           WHERE c.run_id=? ORDER BY c.composite DESC""",
        (run_id,),
    ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["evidence_urls"] = json.loads(d["evidence_urls"])
        d["enrichment"] = json.loads(d["enrichment"])
        d["flags"] = json.loads(d["flags"])
        d["etf_peers"] = json.loads(d["etf_peers"] or "[]")
        d["vet_numbers"] = json.loads(d["vet_numbers"] or "[]")
        out.append(d)
    return out


def prior_tickers(conn, before_run: int) -> set[str]:
    rows = conn.execute(
        "SELECT DISTINCT ticker FROM candidates WHERE run_id < ?", (before_run,)
    ).fetchall()
    return {r["ticker"] for r in rows}


def prior_judgments(conn, tickers: list[str], before_run: int) -> dict[str, dict]:
    """Latest prior judge verdict per ticker — long-term judgment memory.

    Returns reasoning the judge may reuse for continuity; the key numbers are
    AS OF THAT DATE and must never be cited as current facts."""
    if not tickers:
        return {}
    ph = ",".join("?" * len(tickers))
    rows = conn.execute(
        f"""SELECT c.ticker, c.run_id, c.vet_verdict, c.vet_score, c.vet_note,
                   c.vet_numbers, r.started_at
            FROM candidates c JOIN runs r ON r.id = c.run_id
            WHERE c.run_id < ? AND c.vet_verdict IS NOT NULL AND c.ticker IN ({ph})
            ORDER BY c.run_id""",
        [before_run, *tickers],
    ).fetchall()
    out = {}
    for r in rows:  # ascending run order — the last write per ticker is the latest
        out[r["ticker"]] = {
            "date": (r["started_at"] or "")[:10],
            "verdict": r["vet_verdict"],
            "score": r["vet_score"],
            "note": r["vet_note"],
            "key_numbers_then": json.loads(r["vet_numbers"] or "[]"),
        }
    return out


def prior_theme_summaries(conn, before_run: int, limit: int = 40) -> list[dict]:
    """Recent themes for the novelty-memory prompt: name, last seen, best scores."""
    rows = conn.execute(
        """SELECT name, MAX(run_id) AS last_run, COUNT(DISTINCT run_id) AS runs_seen,
                  MAX(novelty) AS novelty, MAX(demand) AS demand, MAX(upside) AS upside
           FROM themes WHERE run_id < ?
           GROUP BY name ORDER BY last_run DESC LIMIT ?""",
        (before_run, limit),
    ).fetchall()
    return [dict(r) for r in rows]


def save_term_stats(conn, run_id: int, counts: dict[str, int]):
    conn.executemany(
        "INSERT OR REPLACE INTO term_stats (run_id, term, doc_count) VALUES (?,?,?)",
        [(run_id, t, c) for t, c in counts.items()],
    )
    conn.commit()


def baseline_term_counts(conn, before_run: int, window: int = 5) -> dict[str, float]:
    """Average doc_count per term over the last `window` scan runs."""
    run_ids = [r["id"] for r in conn.execute(
        "SELECT DISTINCT run_id AS id FROM term_stats WHERE run_id < ? ORDER BY run_id DESC LIMIT ?",
        (before_run, window),
    )]
    if not run_ids:
        return {}
    ph = ",".join("?" * len(run_ids))
    rows = conn.execute(
        f"SELECT term, SUM(doc_count) AS total FROM term_stats WHERE run_id IN ({ph}) GROUP BY term",
        run_ids,
    ).fetchall()
    return {r["term"]: r["total"] / len(run_ids) for r in rows}


def latest_run_id(conn) -> int | None:
    row = conn.execute("SELECT MAX(id) AS id FROM runs WHERE finished_at IS NOT NULL").fetchone()
    return row["id"]


# --- ticker signals (v3) ---

def replace_symbols(conn, rows: list[tuple[str, str]]):
    """Replace the symbol-universe cache (ticker, name)."""
    now = datetime.now(timezone.utc).isoformat()
    conn.execute("DELETE FROM symbols")
    conn.executemany("INSERT OR REPLACE INTO symbols (ticker, name, refreshed_at) VALUES (?,?,?)",
                     [(t, n, now) for t, n in rows])
    conn.commit()


def symbols_age_days(conn) -> float | None:
    """Days since the symbol cache was refreshed; None if empty."""
    row = conn.execute("SELECT MAX(refreshed_at) AS ts FROM symbols").fetchone()
    if not row["ts"]:
        return None
    delta = datetime.now(timezone.utc) - datetime.fromisoformat(row["ts"])
    return delta.total_seconds() / 86400


def all_symbols(conn) -> set[str]:
    return {r["ticker"] for r in conn.execute("SELECT ticker FROM symbols")}


def save_ticker_signals(conn, run_id: int, signals: list[dict]):
    conn.executemany(
        "INSERT OR REPLACE INTO ticker_signals (run_id, ticker, source, signal, strength) "
        "VALUES (?,?,?,?,?)",
        [(run_id, s["ticker"], s["source"], s["signal"], s.get("strength", 0))
         for s in signals],
    )
    conn.commit()


def save_ticker_mentions(conn, run_id: int, counts: dict[str, int]):
    conn.executemany(
        "INSERT OR REPLACE INTO ticker_mentions (run_id, ticker, doc_count) VALUES (?,?,?)",
        [(run_id, t, c) for t, c in counts.items()],
    )
    conn.commit()


def baseline_ticker_mentions(conn, before_run: int, window: int = 5) -> dict[str, float]:
    """Average mention doc_count per ticker over the last `window` runs."""
    run_ids = [r["id"] for r in conn.execute(
        "SELECT DISTINCT run_id AS id FROM ticker_mentions WHERE run_id < ? "
        "ORDER BY run_id DESC LIMIT ?", (before_run, window))]
    if not run_ids:
        return {}
    ph = ",".join("?" * len(run_ids))
    rows = conn.execute(
        f"SELECT ticker, SUM(doc_count) AS total FROM ticker_mentions "
        f"WHERE run_id IN ({ph}) GROUP BY ticker", run_ids).fetchall()
    return {r["ticker"]: r["total"] / len(run_ids) for r in rows}


def conviction_watchlist(conn, window_days: int = 14) -> list[dict]:
    """Tickers the judge called "supported" in 2+ runs within the last
    window_days — persistence within a tight window is the strongest signal
    (a supported verdict from months ago doesn't count)."""
    rows = conn.execute(
        """SELECT c.ticker, COUNT(DISTINCT c.run_id) AS times,
                  MAX(r.started_at) AS last_seen, MAX(c.vet_score) AS best_score,
                  (SELECT t2.name FROM candidates c2 JOIN themes t2 ON t2.id = c2.theme_id
                   WHERE c2.ticker = c.ticker AND c2.vet_verdict = 'supported'
                   ORDER BY c2.run_id DESC LIMIT 1) AS latest_theme
           FROM candidates c JOIN runs r ON r.id = c.run_id
           WHERE c.vet_verdict = 'supported' AND r.started_at >= datetime('now', ?)
           GROUP BY c.ticker HAVING times >= 2
           ORDER BY best_score DESC""",
        (f"-{window_days} days",),
    ).fetchall()
    return [dict(r) for r in rows]


def leaderboard(conn) -> list[dict]:
    """One row per ticker EVER flagged: judgment trajectory + discovery returns.

    Returns (2w/1m/3m) are measured from the FIRST flag — "what happened after
    we first discovered it" — and fill in as backtest horizons mature."""
    rows = conn.execute(
        """SELECT c.ticker, c.run_id, c.vet_score, c.vet_verdict, c.composite,
                  c.vet_priced_in, c.vet_p_beat, c.flag_price,
                  c.flag_date, c.ret_2w, c.ret_1m, c.ret_3m, c.channel,
                  t.name AS theme, r.started_at
           FROM candidates c JOIN themes t ON t.id = c.theme_id
           JOIN runs r ON r.id = c.run_id ORDER BY c.run_id""").fetchall()
    snap = price_snapshot(conn)
    spy_hist = spy_closes(conn)
    spy_now = (snap.get("SPY") or {}).get("price")
    by: dict[str, dict] = {}
    for r in rows:
        d = by.get(r["ticker"])
        if d is None:
            d = by[r["ticker"]] = {
                "ticker": r["ticker"],
                "first_seen": (r["flag_date"] or r["started_at"] or "")[:10],
                "ret_2w": r["ret_2w"], "ret_1m": r["ret_1m"], "ret_3m": r["ret_3m"],
                "run_ids": set(), "trajectory": [], "best_score": None,
                "channels": [],
            }
        d["run_ids"].add(r["run_id"])
        ch = r["channel"] or "media"
        if ch not in d["channels"]:
            d["channels"].append(ch)
        if r["vet_score"] is not None:
            d["trajectory"].append(r["vet_score"])
            d["best_score"] = max(d["best_score"] or 0, r["vet_score"])
            # judged facts stick to the LATEST JUDGED row (an unjudged later
            # appearance must not blank out the standing verdict)
            d["latest_score"] = r["vet_score"]
            d["latest_verdict"] = r["vet_verdict"]
            d["latest_priced_in"] = r["vet_priced_in"]
            d["latest_p_beat"] = r["vet_p_beat"]
            d["last_judged"] = (r["started_at"] or "")[:10]
            d["judged_price"] = r["flag_price"]  # spot when it got this score
        d.setdefault("latest_score", None)
        d.setdefault("latest_verdict", None)
        d.setdefault("latest_priced_in", None)
        d.setdefault("latest_p_beat", None)
        d.setdefault("last_judged", None)
        d.setdefault("judged_price", None)
        d["latest_composite"] = r["composite"]
        d["latest_theme"] = r["theme"]
        d["latest_date"] = (r["started_at"] or "")[:10]
        d["latest_channel"] = ch
    out = []
    for d in by.values():
        d["times_seen"] = len(d.pop("run_ids"))
        # market reality since the score was set (free — spot vs judged price)
        s = snap.get(d["ticker"])
        if s and d.get("judged_price"):
            d["price_now"] = s["price"]
            d["priced_at"] = s["checked_at"]
            move = (s["price"] / d["judged_price"] - 1) * 100
            d["move_since_judged"] = round(move, 1)
            # benchmark the drift to SPY over the SAME window — a name down 4%
            # while the market fell 4% has not underperformed
            spy_then = _spy_on(spy_hist, d.get("last_judged"))
            if spy_now and spy_then:
                spy_move = (spy_now / spy_then - 1) * 100
                d["move_vs_spy"] = round(move - spy_move, 1)
            else:
                d["move_vs_spy"] = None
        else:
            d["price_now"] = d["move_since_judged"] = d["move_vs_spy"] = None
        out.append(d)
    out.sort(key=lambda d: (d["latest_score"] is None,
                            -(d["latest_score"] or 0), -d["times_seen"]))
    return out


# --- channel discovery (v6) ---

def replace_universe(conn, rows: list[dict]):
    """Replace the liquid-universe cache (weekly screener snapshot)."""
    now = datetime.now(timezone.utc).isoformat()
    conn.execute("DELETE FROM universe")
    conn.executemany(
        """INSERT OR REPLACE INTO universe
           (ticker, name, sector, industry, market_cap, price, volume, beta,
            exchange, refreshed_at) VALUES (?,?,?,?,?,?,?,?,?,?)""",
        [(r["ticker"], r.get("name", ""), r.get("sector", ""), r.get("industry", ""),
          r.get("market_cap"), r.get("price"), r.get("volume"), r.get("beta"),
          r.get("exchange", ""), now) for r in rows],
    )
    conn.commit()


def universe_age_days(conn) -> float | None:
    row = conn.execute("SELECT MAX(refreshed_at) AS ts FROM universe").fetchone()
    if not row["ts"]:
        return None
    return (datetime.now(timezone.utc)
            - datetime.fromisoformat(row["ts"])).total_seconds() / 86400


def universe_tickers(conn) -> set[str]:
    return {r["ticker"] for r in conn.execute("SELECT ticker FROM universe")}


def upsert_pending(conn, rows: list[dict], run_id: int | None = None) -> int:
    """Add/refresh pool rows. A (ticker, channel) already judged is NOT
    re-pended by the same signal; a still-pending row gets its score/why/
    last_seen refreshed. Returns count of new rows.

    Every firing also lands in append-only channel_events — the pool row keeps
    only the latest state, the event log keeps the history ("fired 3x with
    rising scores before judgment" is signal the backtest can use)."""
    now = datetime.now(timezone.utc).isoformat()
    new = 0
    for r in rows:
        conn.execute(
            """INSERT INTO channel_events (run_id, ticker, channel, det_score,
                 why, fired_at) VALUES (?,?,?,?,?,?)""",
            (run_id, r["ticker"].upper(), r["channel"], r.get("det_score"),
             r.get("why", ""), now),
        )
        args = (r["ticker"].upper(), r["channel"], r.get("det_score"),
                r.get("why", ""), json.dumps(r.get("payload", {})))
        conn.execute(
            """INSERT INTO pending_candidates
               (ticker, channel, det_score, why, payload, first_seen, last_seen)
               VALUES (?,?,?,?,?,?,?)
               ON CONFLICT(ticker, channel) DO UPDATE SET
                 det_score=excluded.det_score, why=excluded.why,
                 payload=excluded.payload, last_seen=excluded.last_seen
               WHERE pending_candidates.status = 'pending'""",
            (*args, now, now),
        )
        # a judged/expired row blocks the UNIQUE slot — a fresh firing of the
        # same channel weeks later is a NEW event and re-enters the pool
        conn.execute(
            """UPDATE pending_candidates SET status='pending', det_score=?,
                 why=?, payload=?, first_seen=?, last_seen=?, judged_run_id=NULL
               WHERE ticker=? AND channel=? AND status IN ('judged', 'expired')
                 AND last_seen < datetime('now', '-21 days')""",
            (r.get("det_score"), r.get("why", ""),
             json.dumps(r.get("payload", {})), now, now,
             r["ticker"].upper(), r["channel"]),
        )
        row = conn.execute(
            "SELECT first_seen FROM pending_candidates WHERE ticker=? AND channel=?",
            (r["ticker"].upper(), r["channel"])).fetchone()
        if row and row["first_seen"] == now:
            new += 1
    conn.commit()
    return new


def expire_pending(conn, ttl_days: int = 14) -> int:
    """A signal that sat unjudged past its shelf life stops competing."""
    cur = conn.execute(
        "UPDATE pending_candidates SET status='expired' WHERE status='pending' "
        "AND last_seen < datetime('now', ?)", (f"-{ttl_days} days",))
    conn.commit()
    return cur.rowcount


def get_pending(conn) -> list[dict]:
    rows = conn.execute(
        """SELECT * FROM pending_candidates WHERE status='pending'
           ORDER BY det_score DESC""").fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["payload"] = json.loads(d["payload"] or "{}")
        out.append(d)
    return out


def mark_pending_judged(conn, ids: list[int], run_id: int,
                        tickers: list[str] = ()):
    """Mark pool rows judged — by selected row id and/or by ticker (manual
    judgments carry no pending id but still settle the name)."""
    tickers = [t.upper() for t in tickers]
    if ids:
        ph = ",".join("?" * len(ids))
        tickers += [r["ticker"] for r in conn.execute(
            f"SELECT DISTINCT ticker FROM pending_candidates WHERE id IN ({ph})",
            ids)]
    if not tickers:
        return
    # a judged ticker is judged in EVERY channel: sibling pending rows for the
    # same name must not re-trigger a duplicate judgment before the re-open
    # window (they'd double-spend quota and double-count channel cohorts)
    tph = ",".join("?" * len(tickers))
    conn.execute(
        f"UPDATE pending_candidates SET status='judged', judged_run_id=? "
        f"WHERE status='pending' AND ticker IN ({tph})", [run_id, *tickers])
    conn.commit()


def save_earnings_dates(conn, dates: dict[str, str]):
    now = datetime.now(timezone.utc).isoformat()
    conn.executemany(
        "INSERT OR REPLACE INTO earnings_dates (ticker, report_date, fetched_at) "
        "VALUES (?,?,?)",
        [(t.upper(), d, now) for t, d in dates.items()])
    conn.commit()


def earnings_dates(conn) -> dict[str, str]:
    """ticker -> next scheduled report date (past dates dropped)."""
    return {r["ticker"]: r["report_date"] for r in conn.execute(
        "SELECT ticker, report_date FROM earnings_dates "
        "WHERE report_date >= date('now')")}


def save_price_snapshot(conn, prices: dict[str, float]):
    now = datetime.now(timezone.utc).isoformat()
    conn.executemany(
        "INSERT OR REPLACE INTO price_snapshot (ticker, price, checked_at) "
        "VALUES (?,?,?)", [(t.upper(), p, now) for t, p in prices.items() if p])
    conn.commit()


def price_snapshot(conn) -> dict[str, dict]:
    return {r["ticker"]: {"price": r["price"], "checked_at": r["checked_at"]}
            for r in conn.execute("SELECT * FROM price_snapshot")}


def save_spy_closes(conn, closes: dict[str, float]):
    conn.executemany("INSERT OR REPLACE INTO spy_close (day, close) VALUES (?,?)",
                     [(d[:10], c) for d, c in closes.items() if c])
    conn.commit()


def spy_closes(conn) -> dict[str, float]:
    return {r["day"]: r["close"] for r in conn.execute("SELECT * FROM spy_close")}


def _spy_on(spy_hist: dict[str, float], day: str | None):
    """First SPY close on/after `day` (up to 6 days' slip for weekends)."""
    if not day:
        return None
    base = date.fromisoformat(day[:10])
    for i in range(7):
        c = spy_hist.get((base + timedelta(days=i)).isoformat())
        if c:
            return c
    return None


def holdings_performance(conn) -> dict[str, dict]:
    """Per-position P/L on cost + vs-SPY-since-added, from the free price snapshot
    (no quota). vs_spy uses the tool-entry date as the market reference."""
    snap = price_snapshot(conn)
    spy_hist = spy_closes(conn)
    spy_now = (snap.get("SPY") or {}).get("price")
    out: dict[str, dict] = {}
    for h in get_holdings(conn):
        t = h["ticker"]
        s = snap.get(t)
        if t == "CASH" or not s or not h.get("qty") or not h.get("cost_basis"):
            continue
        cost_ps = h["cost_basis"] / h["qty"]
        now = s["price"]
        pl = (now / cost_ps - 1) * 100
        d = {"price_now": now, "pl_pct": round(pl, 1),
             "value": round(h["qty"] * now, 2),
             "pl_dollars": round(h["qty"] * now - h["cost_basis"], 2)}
        spy_then = _spy_on(spy_hist, h.get("updated_at"))
        d["vs_spy"] = round(pl - (spy_now / spy_then - 1) * 100, 1) \
            if spy_now and spy_then else None
        out[t] = d
    return out


def save_holdings_watch(conn, rows: list[dict]):
    """Replace the early-warning state (it's a snapshot, not a history)."""
    now = datetime.now(timezone.utc).isoformat()
    conn.execute("DELETE FROM holdings_watch")
    conn.executemany(
        "INSERT INTO holdings_watch (ticker, flags, checked_at) VALUES (?,?,?)",
        [(r["ticker"].upper(), json.dumps(r["flags"]), now) for r in rows])
    conn.commit()


def holdings_watch(conn) -> list[dict]:
    return [{"ticker": r["ticker"], "flags": json.loads(r["flags"] or "[]"),
             "checked_at": r["checked_at"]}
            for r in conn.execute(
                "SELECT * FROM holdings_watch ORDER BY ticker")]


# --- theme catalog (v7): durable investable sets over the judgment engine ---

def create_theme(conn, name: str, description: str = "", keywords: str = "",
                 source: str = "user") -> int:
    now = datetime.now(timezone.utc).isoformat()
    cur = conn.execute(
        """INSERT INTO theme_catalog (name, description, keywords, source, created_at)
           VALUES (?,?,?,?,?)
           ON CONFLICT(name) DO UPDATE SET
             description=CASE WHEN excluded.description!='' THEN excluded.description
                              ELSE theme_catalog.description END,
             keywords=CASE WHEN excluded.keywords!='' THEN excluded.keywords
                           ELSE theme_catalog.keywords END""",
        (name.strip(), description, keywords, source, now))
    conn.commit()
    row = conn.execute("SELECT id FROM theme_catalog WHERE name=?",
                       (name.strip(),)).fetchone()
    return row["id"]


def delete_theme(conn, theme_id: int):
    conn.execute("DELETE FROM theme_members WHERE theme_id=?", (theme_id,))
    conn.execute("DELETE FROM theme_catalog WHERE id=?", (theme_id,))
    conn.commit()


def add_theme_member(conn, theme_id: int, ticker: str, source: str = "user"):
    conn.execute(
        """INSERT OR IGNORE INTO theme_members (theme_id, ticker, source, added_at)
           VALUES (?,?,?,?)""",
        (theme_id, ticker.strip().upper(), source,
         datetime.now(timezone.utc).isoformat()))
    conn.commit()


def remove_theme_member(conn, theme_id: int, ticker: str):
    conn.execute("DELETE FROM theme_members WHERE theme_id=? AND ticker=?",
                 (theme_id, ticker.strip().upper()))
    conn.commit()


def theme_member_tickers(conn, theme_id: int) -> list[str]:
    return [r["ticker"] for r in conn.execute(
        "SELECT ticker FROM theme_members WHERE theme_id=? ORDER BY ticker",
        (theme_id,))]


def themes_with_members(conn) -> list[dict]:
    """Every theme with its members enriched by latest verdict + live drift.

    Members reuse the leaderboard row (verdict/priced_in/p_beat/move_vs_spy) so
    a theme card is a same-lens comparison of names within the set. Members
    never judged show as unjudged."""
    lb = {d["ticker"]: d for d in leaderboard(conn)}
    themes = []
    for t in conn.execute("SELECT * FROM theme_catalog ORDER BY name"):
        members = []
        for m in conn.execute(
                "SELECT ticker, source FROM theme_members WHERE theme_id=? ORDER BY ticker",
                (t["id"],)):
            d = lb.get(m["ticker"], {})
            members.append({
                "ticker": m["ticker"], "member_source": m["source"],
                "latest_score": d.get("latest_score"),
                "latest_verdict": d.get("latest_verdict"),
                "latest_priced_in": d.get("latest_priced_in"),
                "latest_p_beat": d.get("latest_p_beat"),
                "last_judged": d.get("last_judged"),
                "move_since_judged": d.get("move_since_judged"),
                "move_vs_spy": d.get("move_vs_spy"),
                "latest_theme": d.get("latest_theme"),
            })
        # best fresh judged name = the theme's live tip
        judged = [m for m in members if m["latest_score"] is not None]
        judged.sort(key=lambda m: m["latest_score"], reverse=True)
        themes.append({
            "id": t["id"], "name": t["name"], "description": t["description"],
            "keywords": t["keywords"], "source": t["source"],
            "members": members, "n_members": len(members),
            "n_judged": len(judged),
            "top": judged[0] if judged else None,
        })
    return themes


def ticker_events(conn, ticker: str) -> list[dict]:
    """Full firing history for one ticker, oldest first."""
    return [dict(r) for r in conn.execute(
        """SELECT run_id, channel, det_score, why, fired_at FROM channel_events
           WHERE ticker=? ORDER BY fired_at""", (ticker.upper(),))]


def stale_cache_tickers(conn, limit: int, max_age_days: int = 7) -> list[str]:
    """Universe tickers most overdue for a rotation check (never-checked first)."""
    rows = conn.execute(
        """SELECT u.ticker FROM universe u
           LEFT JOIN estimate_cache e ON e.ticker = u.ticker
           WHERE e.checked_at IS NULL OR e.checked_at < datetime('now', ?)
           ORDER BY e.checked_at IS NOT NULL, e.checked_at, u.market_cap DESC
           LIMIT ?""", (f"-{max_age_days} days", limit)).fetchall()
    return [r["ticker"] for r in rows]


def save_estimate_cache(conn, ticker: str, payload: dict):
    conn.execute(
        "INSERT OR REPLACE INTO estimate_cache (ticker, checked_at, payload) "
        "VALUES (?,?,?)",
        (ticker.upper(), datetime.now(timezone.utc).isoformat(), json.dumps(payload)))
    conn.commit()


def all_estimate_cache(conn, max_age_days: int = 14) -> dict[str, dict]:
    rows = conn.execute(
        "SELECT ticker, payload FROM estimate_cache WHERE checked_at >= "
        "datetime('now', ?)", (f"-{max_age_days} days",)).fetchall()
    return {r["ticker"]: json.loads(r["payload"] or "{}") for r in rows}


def items_since(conn, after_run: int | None) -> list[Item]:
    """Items first seen after a given run — the judgment pass extracts media
    themes from what accumulated since the last judgment."""
    q = "SELECT * FROM items"
    args: list = []
    if after_run is not None:
        q += " WHERE first_seen_run > ?"
        args.append(after_run)
    q += " ORDER BY id"
    return [Item(r["source"], r["external_id"], r["title"], r["body"], r["url"],
                 r["engagement"], r["published_at"])
            for r in conn.execute(q, args)]


def last_run_of_kind(conn, kind: str) -> int | None:
    row = conn.execute(
        "SELECT MAX(id) AS id FROM runs WHERE kind=? AND finished_at IS NOT NULL",
        (kind,)).fetchone()
    return row["id"]


def channel_performance(conn) -> list[dict]:
    """Per-channel return cohorts — the scoreboard that decides which
    discovery sources earn their slots."""
    rows = conn.execute(
        """SELECT channel, COUNT(*) AS picks,
                  AVG(ret_2w) AS avg_2w, AVG(ret_1m) AS avg_1m, AVG(ret_3m) AS avg_3m,
                  SUM(CASE WHEN ret_1m > 0 THEN 1 ELSE 0 END) AS wins_1m,
                  SUM(CASE WHEN ret_1m IS NOT NULL THEN 1 ELSE 0 END) AS n_1m
           FROM candidates WHERE channel IS NOT NULL
           GROUP BY channel ORDER BY avg_1m DESC""").fetchall()
    return [dict(r) for r in rows]


# --- insider channel (v4) ---

def save_insider_batch(conn, batch_id: int, rows: list[dict]):
    now = datetime.now(timezone.utc).isoformat()
    conn.executemany(
        """INSERT INTO insider_candidates
           (batch_id, fetched_at, ticker, source, det_score, buyers, dollars,
            tx_window, disclosure_lag_days, details, flag_date)
           VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
        [(batch_id, now, r["ticker"], r["source"], r.get("det_score"),
          json.dumps(r.get("buyers", [])), r.get("dollars"), r.get("tx_window"),
          r.get("disclosure_lag_days"), r.get("details"), now)
         for r in rows],
    )
    conn.commit()


def update_insider_vet(conn, batch_id: int, ticker: str, fields: dict):
    sets = ", ".join(f"{k}=?" for k in fields)
    conn.execute(
        f"UPDATE insider_candidates SET {sets} WHERE batch_id=? AND ticker=?",
        [*fields.values(), batch_id, ticker],
    )
    conn.commit()


def latest_insider_batch(conn) -> list[dict]:
    """Rows from the most recent insider scan, judged first then by activity."""
    rows = conn.execute(
        """SELECT * FROM insider_candidates
           WHERE batch_id = (SELECT MAX(batch_id) FROM insider_candidates)
           ORDER BY (vet_score IS NULL), vet_score DESC, det_score DESC"""
    ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["buyers"] = json.loads(d["buyers"] or "[]")
        d["vet_numbers"] = json.loads(d["vet_numbers"] or "[]")
        out.append(d)
    return out


# --- holdings (Phase 2) ---

def set_holding(conn, ticker: str, qty: float, cost_basis: float | None):
    conn.execute(
        "INSERT INTO holdings (ticker, qty, cost_basis, updated_at) VALUES (?,?,?,?) "
        "ON CONFLICT(ticker) DO UPDATE SET qty=excluded.qty, cost_basis=excluded.cost_basis, "
        "updated_at=excluded.updated_at",
        (ticker.upper().strip(), qty, cost_basis,
         datetime.now(timezone.utc).isoformat()),
    )
    conn.commit()


def delete_holding(conn, ticker: str):
    conn.execute("DELETE FROM holdings WHERE ticker=?", (ticker.upper().strip(),))
    conn.commit()


def get_holdings(conn) -> list[dict]:
    rows = conn.execute("SELECT * FROM holdings ORDER BY ticker").fetchall()
    return [dict(r) for r in rows]


def save_holding_eval(conn, e: dict):
    conn.execute(
        """INSERT INTO holding_evals
           (ticker, evaluated_at, action, score, bull, bear, note, numbers, catalysts,
            model, prompt_ver)
           VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
        (e["ticker"], datetime.now(timezone.utc).isoformat(), e.get("action"),
         e.get("score"), e.get("bull"), e.get("bear"), e.get("note"),
         json.dumps(e.get("numbers", [])), json.dumps(e.get("catalysts", [])),
         e.get("model"), e.get("prompt_ver")),
    )
    conn.commit()


def latest_holding_evals(conn) -> dict[str, dict]:
    """Most recent eval per ticker."""
    rows = conn.execute(
        """SELECT h.* FROM holding_evals h
           JOIN (SELECT ticker, MAX(id) AS mid FROM holding_evals GROUP BY ticker) x
             ON h.id = x.mid"""
    ).fetchall()
    out = {}
    for r in rows:
        d = dict(r)
        d["numbers"] = json.loads(d["numbers"] or "[]")
        d["catalysts"] = json.loads(d["catalysts"] or "[]")
        out[d["ticker"]] = d
    return out
