"""Target book construction.

Evidence-driven choices (see BACKTEST.md):
  * ~20-25 names — breadth beats concentration on risk-adjusted return
    (n=5 had the best raw excess and among the worst IR and drawdown)
  * quarterly rebalance, ~6-month effective hold — monthly was wrong for
    every signal tested and pays 12x the turnover cost
  * sector caps — the composite is sector-neutral by construction, but caps
    stop a single theme dominating the book anyway
  * the insider sleeve is SEPARATE: blending it into the composite halved both
    (it is contrarian; the core is momentum-tilted)
"""
from datetime import date

from . import factors

CORE_N = 20

# INSIDER_N = 0: the sleeve was measured inside this pipeline and DROPPED.
# 26 quarters, 6-month holds, vs a random control of the same size:
#     core only (20)              +7.76%/period   cum +3205%
#     core 20 + insider 5         +6.56%/period   cum +3024%
# Head-to-head the insider leg returned +7.57%/6mo against the core's +17.74%
# — a 10.2pp drag. Net insider buying does carry standalone signal (see
# BACKTEST.md), but it is far weaker than the composite, so allocating 20% of
# the book to it simply dilutes. Set >0 to re-enable and re-measure.
INSIDER_N = 0
MAX_PER_SECTOR = 4
MIN_MCAP = 2e9


def build_target(p, d, core_n=CORE_N, insider_n=INSIDER_N,
                 max_per_sector=MAX_PER_SECTOR, min_mcap=MIN_MCAP, weights=None):
    """Return ranked target rows for date d. No gating applied yet."""
    pool = p.universe(d, min_mcap=min_mcap)
    comp = factors.composite(p, pool, d, weights=weights)
    if not comp:
        return []
    ranked = sorted(comp, key=lambda t: -comp[t]["composite"])

    rows, per_sector = [], {}
    for t in ranked:
        sec = p.sector.get(t, "?")
        if per_sector.get(sec, 0) >= max_per_sector:
            continue
        per_sector[sec] = per_sector.get(sec, 0) + 1
        rows.append({"ticker": t, "sleeve": "core",
                     "composite": round(comp[t]["composite"], 4),
                     "z": comp[t]["z"], "sector": sec,
                     "price_at": p.price(t, d, "last")})
        if len(rows) >= core_n:
            break

    # insider sleeve — ranked independently, never blended into the composite.
    # NOTE: the limit is checked BEFORE appending. The previous order appended
    # first and broke on `count >= insider_n`, so insider_n=0 still injected one
    # name into every book — a "disabled" sleeve that wasn't.
    held = {r["ticker"] for r in rows}
    ins = factors.raw_factor(p, factors.insider_net, pool, d) if insider_n > 0 else {}
    if ins:
        iz = factors.sector_zscore(ins, p.sector)
        n_ins = 0
        for t in sorted(iz, key=lambda x: -iz[x]):
            if n_ins >= insider_n:
                break
            if t in held or iz[t] <= 0:
                continue
            rows.append({"ticker": t, "sleeve": "insider",
                         "composite": round(iz[t], 4), "z": {"insider": round(iz[t], 3)},
                         "sector": p.sector.get(t, "?"), "price_at": p.price(t, d, "last")})
            held.add(t)
            n_ins += 1

    for i, r in enumerate(rows, 1):
        r["rank"] = i
    _weight(rows)
    return rows


def _weight(rows):
    """Equal weight within sleeve; core gets 80% of the book, insider 20%."""
    core = [r for r in rows if r["sleeve"] == "core"]
    ins = [r for r in rows if r["sleeve"] == "insider"]
    for r in core:
        r["weight"] = round(0.80 / len(core), 4) if core else 0
    for r in ins:
        r["weight"] = round(0.20 / len(ins), 4) if ins else 0


def deltas(targets, holdings, prices: dict):
    """What to change: buys, sells, and holds vs the user's actual book.

    Advisory only — this system never places orders.
    """
    book_val = sum((h["qty"] or 0) * prices.get(h["ticker"], 0)
                   for h in holdings if h["ticker"] != "CASH")
    tgt = {r["ticker"]: r for r in targets if r.get("gate", "own") == "own"}
    cur = {h["ticker"]: h for h in holdings if h["ticker"] != "CASH"}
    out = []
    for t, r in tgt.items():
        have = cur.get(t)
        cur_w = ((have["qty"] or 0) * prices.get(t, 0) / book_val) if have and book_val else 0
        out.append({"ticker": t, "action": "hold" if have else "buy",
                    "target_w": r["weight"], "current_w": round(cur_w, 4),
                    "sleeve": r["sleeve"], "rank": r["rank"]})
    for t, h in cur.items():
        if t not in tgt:
            cur_w = ((h["qty"] or 0) * prices.get(t, 0) / book_val) if book_val else 0
            out.append({"ticker": t, "action": "exit", "target_w": 0.0,
                        "current_w": round(cur_w, 4), "sleeve": "-", "rank": None})
    order = {"buy": 0, "hold": 1, "exit": 2}
    out.sort(key=lambda r: (order[r["action"]], r["rank"] or 999))
    return out


def concentration(holdings, prices: dict, sectors: dict):
    """Single-name and sector concentration of the ACTUAL book."""
    vals = {h["ticker"]: (h["qty"] or 0) * prices.get(h["ticker"], 0)
            for h in holdings if h["ticker"] != "CASH"}
    total = sum(vals.values())
    if not total:
        return {"total": 0, "names": [], "sectors": [], "max_name": 0}
    names = sorted(((t, v / total) for t, v in vals.items()), key=lambda x: -x[1])
    by_sec = {}
    for t, v in vals.items():
        by_sec[sectors.get(t, "?")] = by_sec.get(sectors.get(t, "?"), 0) + v / total
    return {"total": total, "names": names,
            "sectors": sorted(by_sec.items(), key=lambda x: -x[1]),
            "max_name": names[0][1] if names else 0}
