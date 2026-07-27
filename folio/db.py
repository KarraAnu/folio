"""folio storage — one SQLite file, point-in-time by construction.

Design rules learned the hard way in v1-v7:
  * fundamentals are keyed on the date they became KNOWABLE (filing date), never
    the period end — anything else is look-ahead bias
  * every model output carries a prompt/model stamp, because cohorts from
    different prompt versions are different instruments and cannot be pooled
  * the paper portfolio is written from day one; the system must be able to
    answer "would following this have beaten SPY?" without new instrumentation
"""
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent.parent / "folio.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS universe (
    ticker TEXT PRIMARY KEY,
    name TEXT DEFAULT '', sector TEXT DEFAULT '', industry TEXT DEFAULT '',
    exchange TEXT DEFAULT '', beta REAL,
    refreshed_at TEXT
);
CREATE TABLE IF NOT EXISTS prices (
    ticker TEXT NOT NULL, day TEXT NOT NULL, close REAL NOT NULL,
    PRIMARY KEY (ticker, day)
);
CREATE TABLE IF NOT EXISTS mcaps (
    ticker TEXT NOT NULL, day TEXT NOT NULL, mcap REAL NOT NULL,
    PRIMARY KEY (ticker, day)
);
CREATE TABLE IF NOT EXISTS fundamentals (
    ticker TEXT NOT NULL,
    period_end TEXT NOT NULL,
    known_at TEXT NOT NULL,          -- filing date: when a human could act on it
    revenue REAL, gross_profit REAL, operating_income REAL, net_income REAL,
    total_assets REAL, equity REAL, total_debt REAL,
    operating_cf REAL, free_cf REAL,
    PRIMARY KEY (ticker, period_end)
);
CREATE INDEX IF NOT EXISTS idx_fund_known ON fundamentals (ticker, known_at);
CREATE TABLE IF NOT EXISTS earnings (
    ticker TEXT NOT NULL, day TEXT NOT NULL,   -- announcement date
    eps_actual REAL, eps_est REAL, rev_actual REAL, rev_est REAL,
    PRIMARY KEY (ticker, day)
);
CREATE TABLE IF NOT EXISTS insider (
    id INTEGER PRIMARY KEY,
    ticker TEXT NOT NULL,
    filed TEXT NOT NULL,             -- filing date (observable), not txn date
    txn TEXT,
    side TEXT NOT NULL,              -- buy | sell
    shares REAL, price REAL,
    owner_type TEXT DEFAULT '', owner_cik TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_ins ON insider (ticker, filed);

-- ---- system state ----
CREATE TABLE IF NOT EXISTS rebalances (
    id INTEGER PRIMARY KEY,
    asof TEXT NOT NULL,              -- the date the book was constructed for
    created_at TEXT NOT NULL,
    kind TEXT DEFAULT 'live',        -- live | control | backfill
    note TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS targets (
    rebalance_id INTEGER NOT NULL REFERENCES rebalances(id),
    ticker TEXT NOT NULL,
    rank INTEGER,
    composite REAL,                  -- blended sector-neutral z
    z_json TEXT DEFAULT '{}',        -- per-factor z-scores, for attribution
    sleeve TEXT DEFAULT 'core',      -- core | insider
    weight REAL,
    price_at REAL,
    gate TEXT DEFAULT 'own',         -- own | watch | avoid
    gate_reason TEXT DEFAULT '',
    gate_source TEXT DEFAULT '',     -- deterministic:<rule> | llm
    gate_model TEXT DEFAULT '', gate_prompt_ver TEXT DEFAULT '',
    PRIMARY KEY (rebalance_id, ticker)
);
CREATE TABLE IF NOT EXISTS holdings (
    ticker TEXT PRIMARY KEY,
    qty REAL NOT NULL, cost_basis REAL,
    updated_at TEXT
);
-- paper portfolio: the system's own track record, marked daily
CREATE TABLE IF NOT EXISTS paper_positions (
    rebalance_id INTEGER NOT NULL REFERENCES rebalances(id),
    ticker TEXT NOT NULL, weight REAL NOT NULL, entry_price REAL NOT NULL,
    PRIMARY KEY (rebalance_id, ticker)
);
CREATE TABLE IF NOT EXISTS nav (
    day TEXT NOT NULL, series TEXT NOT NULL,   -- strategy | control | spy | ew
    value REAL NOT NULL,
    PRIMARY KEY (day, series)
);
CREATE TABLE IF NOT EXISTS llm_calls (
    id INTEGER PRIMARY KEY, rebalance_id INTEGER,
    stage TEXT, model TEXT DEFAULT '', prompt_sha TEXT,
    duration_s REAL, status TEXT, error TEXT DEFAULT '',
    called_at TEXT NOT NULL
);
"""


def connect(path=None) -> sqlite3.Connection:
    conn = sqlite3.connect(path or DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


# ---------- bulk upserts ----------
def put_universe(conn, rows: list[dict]):
    conn.executemany(
        """INSERT INTO universe (ticker,name,sector,industry,exchange,beta,refreshed_at)
           VALUES (?,?,?,?,?,?,?)
           ON CONFLICT(ticker) DO UPDATE SET name=excluded.name, sector=excluded.sector,
             industry=excluded.industry, exchange=excluded.exchange,
             beta=excluded.beta, refreshed_at=excluded.refreshed_at""",
        [(r["ticker"], r.get("name", ""), r.get("sector") or "", r.get("industry") or "",
          r.get("exchange") or "", r.get("beta"), now()) for r in rows])
    conn.commit()


def put_prices(conn, ticker: str, series: dict[str, float]):
    conn.executemany("INSERT OR REPLACE INTO prices (ticker,day,close) VALUES (?,?,?)",
                     [(ticker, d, v) for d, v in series.items() if v])
def put_mcaps(conn, ticker: str, series: dict[str, float]):
    conn.executemany("INSERT OR REPLACE INTO mcaps (ticker,day,mcap) VALUES (?,?,?)",
                     [(ticker, d, v) for d, v in series.items() if v])


def put_fundamentals(conn, ticker: str, rows: list[dict]):
    conn.executemany(
        """INSERT OR REPLACE INTO fundamentals
           (ticker,period_end,known_at,revenue,gross_profit,operating_income,net_income,
            total_assets,equity,total_debt,operating_cf,free_cf)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
        [(ticker, r["period_end"], r["known_at"], r.get("revenue"), r.get("gross_profit"),
          r.get("operating_income"), r.get("net_income"), r.get("total_assets"),
          r.get("equity"), r.get("total_debt"), r.get("operating_cf"), r.get("free_cf"))
         for r in rows])


def put_earnings(conn, ticker: str, rows: list[dict]):
    conn.executemany(
        """INSERT OR REPLACE INTO earnings (ticker,day,eps_actual,eps_est,rev_actual,rev_est)
           VALUES (?,?,?,?,?,?)""",
        [(ticker, r["day"], r.get("eps_actual"), r.get("eps_est"),
          r.get("rev_actual"), r.get("rev_est")) for r in rows])


def put_insider(conn, ticker: str, rows: list[dict]):
    conn.execute("DELETE FROM insider WHERE ticker=?", (ticker,))
    conn.executemany(
        """INSERT INTO insider (ticker,filed,txn,side,shares,price,owner_type,owner_cik)
           VALUES (?,?,?,?,?,?,?,?)""",
        [(ticker, r["filed"], r.get("txn"), r["side"], r.get("shares"), r.get("price"),
          r.get("owner_type", ""), r.get("owner_cik", "")) for r in rows])


# ---------- rebalance persistence ----------
def start_rebalance(conn, asof: str, kind: str = "live", note: str = "") -> int:
    cur = conn.execute(
        "INSERT INTO rebalances (asof,created_at,kind,note) VALUES (?,?,?,?)",
        (asof, now(), kind, note))
    conn.commit()
    return cur.lastrowid


def put_targets(conn, rid: int, rows: list[dict]):
    conn.executemany(
        """INSERT OR REPLACE INTO targets
           (rebalance_id,ticker,rank,composite,z_json,sleeve,weight,price_at,
            gate,gate_reason,gate_source,gate_model,gate_prompt_ver)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        [(rid, r["ticker"], r.get("rank"), r.get("composite"),
          json.dumps(r.get("z", {})), r.get("sleeve", "core"), r.get("weight"),
          r.get("price_at"), r.get("gate", "own"), r.get("gate_reason", ""),
          r.get("gate_source", ""), r.get("gate_model", ""), r.get("gate_prompt_ver", ""))
         for r in rows])
    conn.commit()


def get_targets(conn, rid: int) -> list[dict]:
    out = []
    for r in conn.execute(
            "SELECT * FROM targets WHERE rebalance_id=? ORDER BY rank", (rid,)):
        d = dict(r); d["z"] = json.loads(d.pop("z_json") or "{}")
        out.append(d)
    return out


def latest_rebalance(conn, kind: str = "live"):
    return conn.execute(
        "SELECT * FROM rebalances WHERE kind=? ORDER BY asof DESC, id DESC LIMIT 1",
        (kind,)).fetchone()


def get_holdings(conn) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT * FROM holdings ORDER BY ticker")]


def set_holding(conn, ticker: str, qty: float, cost: float | None):
    conn.execute(
        """INSERT INTO holdings (ticker,qty,cost_basis,updated_at) VALUES (?,?,?,?)
           ON CONFLICT(ticker) DO UPDATE SET qty=excluded.qty,
             cost_basis=excluded.cost_basis, updated_at=excluded.updated_at""",
        (ticker.upper(), qty, cost, now()))
    conn.commit()


def put_nav(conn, day: str, series: str, value: float):
    conn.execute("INSERT OR REPLACE INTO nav (day,series,value) VALUES (?,?,?)",
                 (day, series, value))


def nav_series(conn, series: str) -> list[tuple[str, float]]:
    return [(r["day"], r["value"]) for r in conn.execute(
        "SELECT day,value FROM nav WHERE series=? ORDER BY day", (series,))]
