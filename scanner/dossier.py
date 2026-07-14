"""Ticker dossier: everything the system knows about one ticker, assembled
entity-centrically from the existing tables (no dual writes — the run-scoped
tables stay the source of truth; this is the cross-run view of them).
"""
import json

from . import db


def build_dossier(conn, ticker: str) -> dict:
    t = (ticker or "").upper().strip()

    appearances = []
    for r in conn.execute(
        """SELECT c.run_id, r.started_at, c.company, c.composite, c.vet_score,
                  c.vet_verdict, c.vet_note, c.vet_bull, c.vet_bear, c.vet_p_beat,
                  c.vet_priced_in, c.vet_model, c.vet_prompt_ver, c.flag_price,
                  c.channel, c.ret_2w, c.ret_1m, c.ret_3m, t.name AS theme
           FROM candidates c JOIN themes t ON t.id = c.theme_id
           JOIN runs r ON r.id = c.run_id
           WHERE c.ticker = ? ORDER BY c.run_id DESC""", (t,)):
        appearances.append({
            "run_id": r["run_id"],
            "date": (r["started_at"] or "")[:10],
            "channel": r["channel"] or "media",
            "theme": r["theme"],
            "composite": r["composite"],
            "vet_score": r["vet_score"],
            "vet_verdict": r["vet_verdict"],
            "vet_note": r["vet_note"],
            "vet_p_beat": r["vet_p_beat"],
            "vet_priced_in": r["vet_priced_in"],
            "judged_by": (f"{r['vet_model']}/{r['vet_prompt_ver']}"
                          if r["vet_model"] else None),
            "flag_price": r["flag_price"],
            "ret_2w": r["ret_2w"], "ret_1m": r["ret_1m"], "ret_3m": r["ret_3m"],
        })

    signals = [dict(r) for r in conn.execute(
        """SELECT run_id, source, signal FROM ticker_signals
           WHERE ticker = ? ORDER BY run_id DESC LIMIT 20""", (t,))]

    mentions = [dict(r) for r in conn.execute(
        """SELECT run_id, doc_count FROM ticker_mentions
           WHERE ticker = ? ORDER BY run_id DESC LIMIT 10""", (t,))]

    insider = []
    for r in conn.execute(
        """SELECT fetched_at, source, details, det_score, vet_score, vet_verdict,
                  vet_note FROM insider_candidates
           WHERE ticker = ? ORDER BY batch_id DESC LIMIT 10""", (t,)):
        insider.append({**dict(r), "fetched_at": (r["fetched_at"] or "")[:10]})

    holding = None
    hrow = conn.execute("SELECT * FROM holdings WHERE ticker = ?", (t,)).fetchone()
    if hrow:
        holding = dict(hrow)
        ev = conn.execute(
            """SELECT evaluated_at, action, score, note FROM holding_evals
               WHERE ticker = ? ORDER BY id DESC LIMIT 1""", (t,)).fetchone()
        if ev:
            holding["latest_eval"] = {**dict(ev),
                                      "evaluated_at": (ev["evaluated_at"] or "")[:10]}

    company = conn.execute(
        "SELECT company FROM candidates WHERE ticker = ? AND company != '' "
        "ORDER BY run_id DESC LIMIT 1", (t,)).fetchone()

    scores = [a["vet_score"] for a in reversed(appearances)
              if a["vet_score"] is not None]
    return {
        "ticker": t,
        "company": company["company"] if company else None,
        "times_seen": len({a["run_id"] for a in appearances}),
        "trajectory": scores,
        "best_score": max(scores) if scores else None,
        "watchlisted": any(w["ticker"] == t for w in db.conviction_watchlist(conn)),
        "appearances": appearances,
        "events": db.ticker_events(conn, t)[-12:],  # channel firing history
        "signals": signals,
        "mentions": mentions,
        "insider": insider,
        "holding": holding,
    }
