"""Evaluation — the instrument that tells us whether any of this works.

Built FIRST-class, not bolted on, because the single biggest failure of v1-v7
was running for three weeks with no way to answer "would following this have
beaten SPY?".

Three series are tracked side by side:
  strategy — the gated target book, equal-weighted, rebalanced quarterly
  control  — the SAME number of names drawn at RANDOM from the eligible universe
  spy      — buy and hold

The control arm is the part that has been missing all along: without it you can
measure ranking-within-selected but never whether SELECTION beats chance.
"""
import random
import statistics as st
from datetime import date, timedelta

from . import db, factors, gate, portfolio


def _compound(rets, step=1):
    """Compound only NON-OVERLAPPING periods.

    Bug this fixes: with every=91 and hold=182 each record covers two quarters
    while the walk advances one, so compounding every record double-counts and
    roughly squares the growth (it reported +4093% where the truth is far
    lower). step = hold // every keeps one record per genuine holding window.
    """
    v = 1.0
    for r in rets[::max(1, step)]:
        v *= (1 + r / 100)
    return (v - 1) * 100


def quarter_dates(panel, start, end, every=91):
    out, d = [], date.fromisoformat(start)
    e = date.fromisoformat(end)
    cal = panel.calendar
    from bisect import bisect_left
    while d <= e:
        i = bisect_left(cal, d.isoformat())
        if i < len(cal):
            out.append(cal[i])
        d += timedelta(days=every)
    return sorted(set(out))


def backtest(panel, start="2019-07-01", end="2026-04-01", every=91, hold=182,
             core_n=portfolio.CORE_N, min_mcap=portfolio.MIN_MCAP,
             use_gate=True, seed=7, progress=print):
    """Walk the composite forward. Deterministic gates only (the LLM cannot be
    backtested — it knows what happened)."""
    rng = random.Random(seed)
    rows = []
    for d in quarter_dates(panel, start, end, every):
        tgt = portfolio.build_target(panel, d, core_n=core_n, insider_n=0,
                                     min_mcap=min_mcap)
        if len(tgt) < max(5, core_n // 2):
            continue
        if use_gate:
            gate.apply_deterministic(panel, tgt, d)
            tgt = [r for r in tgt if r["gate"] == "own"]
            if len(tgt) < 5:
                continue
        picks = [r["ticker"] for r in tgt]
        prev = rows[-1]["picks"] if rows else []
        # true one-way turnover: fraction of the book replaced this period
        turnover = (len(set(picks) - set(prev)) / len(picks)) if picks else 0.0
        pool = panel.universe(d, min_mcap=min_mcap)
        ctrl = rng.sample(pool, min(len(picks), len(pool)))

        def avg(ts):
            rs = [panel.ret(t, d, hold) for t in ts]
            rs = [r for r in rs if r is not None]
            return st.mean(rs) if rs else None
        sr, cr = avg(picks), avg(ctrl)
        br = panel.ret("SPY", d, hold)
        if sr is None or br is None:
            continue
        rows.append({"date": d, "n": len(picks), "strategy": sr,
                     "control": cr, "spy": br,
                     "vs_spy": sr - br,
                     "vs_control": (sr - cr) if cr is not None else None,
                     "turnover": turnover, "picks": picks})
    return rows


def summarize(rows, label="strategy", step=2, bps=25.0):
    """step = hold // every; only non-overlapping periods are compounded.

    bps = one-way trading cost in basis points. Costs are charged on MEASURED
    turnover (names entering the book), both legs, so the headline number is
    net of trading rather than a gross fantasy.
    """
    if not rows:
        return {"periods": 0, "label": label}
    vs = [r["vs_spy"] for r in rows]
    vc = [r["vs_control"] for r in rows if r["vs_control"] is not None]
    sd = st.pstdev(vs) or 1e-9
    v, peak, mdd = 1.0, 1.0, 0.0
    for r in rows[::max(1, step)]:
        v *= (1 + r["strategy"] / 100)
        peak = max(peak, v)
        mdd = min(mdd, (v / peak - 1) * 100)
    years = max(1e-9, len(rows[::max(1, step)]) * 0.5)   # each kept period ~6 months
    cum = _compound([r["strategy"] for r in rows], step)
    cum_spy = _compound([r["spy"] for r in rows], step)
    # cost per kept period = turnover * 2 legs * bps
    turns = [r.get("turnover", 0) for r in rows[::max(1, step)]]
    cost_per = st.mean(turns) * 2 * bps / 100 if turns else 0.0
    net_rets = [r["strategy"] - (r.get("turnover", 0) * 2 * bps / 100) for r in rows]
    cum_net = _compound(net_rets, step)
    def ann(c):
        return ((1 + c / 100) ** (1 / years) - 1) * 100
    return {"label": label, "periods": len(rows), "step": step,
            "turnover": st.mean(turns) if turns else 0.0,
            "cost_per_period": cost_per, "bps": bps,
            "cum_net": cum_net, "ann_net": ann(cum_net),
            "avg_vs_spy_net": st.mean([r["vs_spy"] - (r.get("turnover", 0) * 2 * bps / 100)
                                       for r in rows]),
            "avg_vs_spy": st.mean(vs), "avg_vs_control": st.mean(vc) if vc else None,
            "win_vs_spy": 100 * sum(1 for x in vs if x > 0) / len(vs),
            "win_vs_control": (100 * sum(1 for x in vc if x > 0) / len(vc)) if vc else None,
            "ir": st.mean(vs) / sd,
            "cum_strategy": cum,
            "cum_control": _compound([r["control"] for r in rows if r["control"] is not None], step),
            "cum_spy": cum_spy,
            "ann_strategy": ann(cum), "ann_spy": ann(cum_spy), "years": years,
            "max_dd": mdd}


def curves(rows, step=2, bps=25.0):
    """Cumulative index (100 = start) for each series, non-overlapping periods
    only, plus the strategy's underwater/drawdown path. Feeds the UI charts."""
    kept = rows[::max(1, step)]
    if not kept:
        return []
    v = {"strategy": 100.0, "control": 100.0, "spy": 100.0}
    peak = 100.0
    out = [{"date": kept[0]["date"], **v, "dd": 0.0}]
    for r in kept:
        cost = r.get("turnover", 0) * 2 * bps / 100
        v["strategy"] *= (1 + (r["strategy"] - cost) / 100)
        if r.get("control") is not None:
            v["control"] *= (1 + r["control"] / 100)
        v["spy"] *= (1 + r["spy"] / 100)
        peak = max(peak, v["strategy"])
        out.append({"date": r["date"], **{k: round(x, 2) for k, x in v.items()},
                    "dd": round((v["strategy"] / peak - 1) * 100, 2)})
    return out


def permutation_p(rows, key="vs_control", n=20000, seed=11):
    """Is the edge distinguishable from noise? Sign-flip permutation test."""
    xs = [r[key] for r in rows if r.get(key) is not None]
    if len(xs) < 6:
        return None
    obs = st.mean(xs)
    rng = random.Random(seed)
    hits = 0
    for _ in range(n):
        if st.mean([x if rng.random() < .5 else -x for x in xs]) >= obs:
            hits += 1
    return hits / n


# ---------------- live paper portfolio ----------------
def record_paper(conn, rid: int, targets: list[dict]):
    """Freeze the gated book as a paper position set at entry prices."""
    own = [r for r in targets if r.get("gate", "own") == "own" and r.get("price_at")]
    if not own:
        return 0
    w = 1.0 / len(own)
    conn.executemany(
        """INSERT OR REPLACE INTO paper_positions (rebalance_id,ticker,weight,entry_price)
           VALUES (?,?,?,?)""",
        [(rid, r["ticker"], w, r["price_at"]) for r in own])
    conn.commit()
    return len(own)


def mark_paper(conn, panel, day=None):
    """Mark the live paper book to market and store NAV vs SPY."""
    day = day or panel.calendar[-1]
    row = db.latest_rebalance(conn, "live")
    if not row:
        return None
    pos = list(conn.execute(
        "SELECT * FROM paper_positions WHERE rebalance_id=?", (row["id"],)))
    if not pos:
        return None
    rets = []
    for pp in pos:
        now = panel.price(pp["ticker"], day, "last")
        if now and pp["entry_price"]:
            rets.append((now / pp["entry_price"] - 1) * 100 * pp["weight"])
    if not rets:
        return None
    strat = sum(rets)
    s0 = panel.price("SPY", row["asof"], "next")
    s1 = panel.price("SPY", day, "last")
    spy = (s1 / s0 - 1) * 100 if s0 and s1 else None
    db.put_nav(conn, day, "strategy", 100 * (1 + strat / 100))
    if spy is not None:
        db.put_nav(conn, day, "spy", 100 * (1 + spy / 100))
    conn.commit()
    return {"day": day, "since": row["asof"], "strategy": strat, "spy": spy,
            "excess": (strat - spy) if spy is not None else None, "n": len(pos)}
