"""Fixed-horizon return computation for flagged candidates.

Returns are EOD-close to EOD-close: base = first close on/after the flag date,
horizon = first close on/after flag date + N days. Filled once per candidate per
horizon (stored in the candidates table), so historical prices are fetched once.
SPY over the same windows is the benchmark.
"""
from datetime import date, datetime, timedelta

import httpx

from .sources.fmp import _get

HORIZONS = {"ret_2w": 14, "ret_1m": 30, "ret_3m": 91}


def _daily_closes(client: httpx.Client, ticker: str, start: date, end: date) -> dict[date, float]:
    """date -> close for [start, end], stable endpoint with v3 fallback."""
    params = {"symbol": ticker, "from": start.isoformat(), "to": end.isoformat()}
    data = _get(client, "/stable/historical-price-eod/light", quiet=True, **params)
    rows = data if isinstance(data, list) else None
    if rows is None:
        data = _get(client, f"/api/v3/historical-price-full/{ticker}",
                    quiet=True, **{"from": start.isoformat(), "to": end.isoformat()})
        rows = (data or {}).get("historical", []) if isinstance(data, dict) else None
    out: dict[date, float] = {}
    for r in rows or []:
        close = r.get("price") if r.get("price") is not None else r.get("close")
        if r.get("date") and close is not None:
            out[date.fromisoformat(r["date"][:10])] = float(close)
    return out


def _close_on_or_after(closes: dict[date, float], target: date, max_slip_days: int = 6) -> float | None:
    for i in range(max_slip_days + 1):
        if (d := target + timedelta(days=i)) in closes:
            return closes[d]
    return None


def update_returns(conn) -> int:
    """Fill in elapsed-but-missing horizon returns. Returns count of cells filled."""
    today = datetime.now().date()
    rows = conn.execute(
        """SELECT id, ticker, flag_date FROM candidates
           WHERE flag_date IS NOT NULL
             AND (ret_2w IS NULL OR ret_1m IS NULL OR ret_3m IS NULL)"""
    ).fetchall()

    # group by ticker so each ticker's history is fetched once
    by_ticker: dict[str, list] = {}
    for r in rows:
        flagged = date.fromisoformat(r["flag_date"][:10])
        # skip if even the shortest horizon hasn't elapsed
        if today < flagged + timedelta(days=min(HORIZONS.values())):
            continue
        by_ticker.setdefault(r["ticker"], []).append((r["id"], flagged))

    filled = 0
    with httpx.Client(timeout=20) as client:
        for ticker, cands in by_ticker.items():
            earliest = min(f for _, f in cands)
            closes = _daily_closes(client, ticker, earliest, today)
            if not closes:
                print(f"  backtest: no price history for {ticker}, skipping")
                continue
            for cand_id, flagged in cands:
                base = _close_on_or_after(closes, flagged)
                if base is None:
                    continue
                updates: dict[str, float] = {"base_close": base}
                for col, days in HORIZONS.items():
                    horizon_date = flagged + timedelta(days=days)
                    if today < horizon_date:
                        continue  # not elapsed yet
                    px = _close_on_or_after(closes, horizon_date)
                    if px is not None:
                        updates[col] = round((px / base - 1) * 100, 2)
                        filled += 1
                sets = ", ".join(f"{k}=?" for k in updates)
                conn.execute(f"UPDATE candidates SET {sets} WHERE id=?",
                             (*updates.values(), cand_id))
    conn.commit()
    return filled


def _spearman(pairs: list[tuple[float, float]]) -> float | None:
    """Rank correlation between two paired series (ties broken by order)."""
    n = len(pairs)
    if n < 4:
        return None

    def ranks(vals):
        order = sorted(range(n), key=lambda i: vals[i])
        r = [0] * n
        for rank, i in enumerate(order):
            r[i] = rank
        return r

    rx = ranks([p[0] for p in pairs])
    ry = ranks([p[1] for p in pairs])
    d2 = sum((rx[i] - ry[i]) ** 2 for i in range(n))
    return 1 - 6 * d2 / (n * (n * n - 1))


def interim_read(conn, progress=print) -> dict:
    """Early, unmatured read: return since flag (live quote) vs SPY-since-flag.

    The fixed horizons stay the canonical scoreboard; this answers "how are the
    judge's calls going so far?" from day one. Picks of different ages are mixed
    together, so per-group avg age is reported — never compare channels here
    without checking it."""
    rows = conn.execute(
        """SELECT run_id, ticker, channel, vet_verdict, vet_score, flag_price,
                  date(flag_date) AS fd FROM candidates
           WHERE vet_verdict IS NOT NULL AND flag_price IS NOT NULL
             AND vet_score IS NOT NULL""").fetchall()
    if not rows:
        return {}
    today = datetime.now().date()
    earliest = min(date.fromisoformat(r["fd"]) for r in rows)
    tickers = sorted({r["ticker"] for r in rows})
    quotes: dict[str, float] = {}
    with httpx.Client(timeout=20) as client:
        spy_closes = _daily_closes(client, "SPY", earliest, today)
        for t in [*tickers, "SPY"]:
            data = _get(client, "/stable/quote", quiet=True, symbol=t)
            if isinstance(data, list) and data and data[0].get("price"):
                quotes[t] = float(data[0]["price"])
    if "SPY" not in quotes:
        progress("  interim: no SPY quote — skipping early read")
        return {}

    picks = []
    for r in rows:
        now = quotes.get(r["ticker"])
        spy_base = _close_on_or_after(spy_closes, date.fromisoformat(r["fd"]))
        if not now or not r["flag_price"] or not spy_base:
            continue
        ret = (now / r["flag_price"] - 1) * 100
        excess = ret - (quotes["SPY"] / spy_base - 1) * 100
        picks.append({
            "run_id": r["run_id"], "ticker": r["ticker"], "channel": r["channel"],
            "verdict": r["vet_verdict"], "score": r["vet_score"],
            "age_days": (today - date.fromisoformat(r["fd"])).days,
            "ret": round(ret, 1), "excess": round(excess, 1),
        })

    def agg(group):
        out = {}
        for key, xs in group.items():
            ex = [p["excess"] for p in xs]
            out[key] = {"n": len(ex), "avg": round(sum(ex) / len(ex), 1),
                        "win": round(100 * sum(1 for e in ex if e > 0) / len(ex)),
                        "avg_age": round(sum(p["age_days"] for p in xs) / len(xs))}
        return out

    by_verdict: dict[str, list] = {}
    by_channel: dict[str, list] = {}
    for p in picks:
        by_verdict.setdefault(p["verdict"], []).append(p)
        by_channel.setdefault(p["channel"], []).append(p)
    return {
        "picks": picks,
        "by_verdict": agg(by_verdict),
        "by_channel": agg(by_channel),
        "spearman": _spearman([(p["score"], p["excess"]) for p in picks]),
    }


def spy_returns(conn) -> dict[int, dict[str, float]]:
    """Benchmark: SPY return over each run's flag windows. Returns run_id -> {col: pct}."""
    rows = conn.execute(
        """SELECT DISTINCT run_id, flag_date FROM candidates
           WHERE flag_date IS NOT NULL"""
    ).fetchall()
    if not rows:
        return {}
    today = datetime.now().date()
    earliest = min(date.fromisoformat(r["flag_date"][:10]) for r in rows)
    with httpx.Client(timeout=20) as client:
        closes = _daily_closes(client, "SPY", earliest, today)
    out: dict[int, dict[str, float]] = {}
    for r in rows:
        flagged = date.fromisoformat(r["flag_date"][:10])
        base = _close_on_or_after(closes, flagged)
        if base is None:
            continue
        per_run: dict[str, float] = {}
        for col, days in HORIZONS.items():
            if today < flagged + timedelta(days=days):
                continue
            px = _close_on_or_after(closes, flagged + timedelta(days=days))
            if px is not None:
                per_run[col] = round((px / base - 1) * 100, 2)
        out[r["run_id"]] = per_run
    return out
