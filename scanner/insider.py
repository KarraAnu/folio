"""Insider channel (v4): stock recommendations sourced ONLY from insider /
political-official buying — no media input. Has its own scan (Insider tab
button / `scanner insider`), independent of the media pipeline.

Design notes (evidence-based weighting):
- Insider Form 4 purchases file within ~2 business days — fresh information.
  Officer buys (CEO/CFO) > director buys; clusters > single buyers.
- Congress trades disclose 30-45 days late by law (STOCK Act) — stale by
  design, so they rank below insider clusters and the disclosure lag is shown
  and passed to the judge.
- Activity alone is never a recommendation: the top names face the same
  bull/bear/judge vet with fresh tool-fetched numbers.
"""
import json
import re
import time
from datetime import datetime
from pathlib import Path

from . import db
from .cancel import CancelToken
from .sources import fmp
from .vet import VET_TOOLS, _run_vet, prompt_version

INSIDER_PROMPT = """You are evaluating stocks that surfaced for ONE reason: insiders or
members of Congress have recently been BUYING them. No media thesis exists. The question
per ticker: smart money bought — do the NUMBERS justify following them in?

Use the bull/bear/judge pattern: strongest numbers-backed BULL case, strongest BEAR case,
then judge. Every number you cite must come from a tool result — never from memory.

Per ticker you get: who bought (roles / chambers), total dollars, the transaction window,
and the source:
- "insider" (Form 4, ≤2-day filing lag): officer buys (CEO/CFO/President) carry more
  information than director buys; multi-buyer clusters more than single buyers. Insiders
  buying into distress is sometimes deep value and sometimes a falling knife — let the
  battery decide which.
- "congress": disclosure_lag_days tells you how STALE the information is (trades become
  public 30-45 days late by law). Check what the stock did SINCE the transaction window —
  if it already ran, the copyable edge is likely gone (bear side).

Process: call analyze_stocks ONCE with all tickers (compact=true), then drill down only
where the judgment hinges on it.

Verdict + score (same anchors as media vetting, so cohorts stay comparable):
- "supported": the numbers independently make the case — following makes sense
- "mixed": real case both ways — name the decisive tension
- "contradicted": the numbers say the buying doesn't make it a buy today
- score 0-10: risk-adjusted conviction (supported ≈ 7-10, mixed ≈ 4-7, contradicted ≈ 0-4)

Also emit p_beat_spy_3m per ticker: your calibrated probability (0-1) of beating SPY over
3 months — scored against realized returns, so calibration beats confidence.

Respond with ONLY a JSON object, no markdown fences, matching:
{"vettings": [{"ticker": str, "bull": str, "bear": str,
"verdict": "supported"|"mixed"|"contradicted", "score": number,
"p_beat_spy_3m": number (0-1),
"note": str (what decided it), "key_numbers": [str, ...]}]}

INSIDER CANDIDATES:
"""

_NUM_RE = re.compile(r"[\d,]+")


def _amount_mid(bracket: str) -> float:
    """Midpoint of a STOCK Act amount bracket like '$1,001 - $15,000'."""
    nums = [float(n.replace(",", "")) for n in _NUM_RE.findall(bracket or "")]
    if not nums:
        return 0.0
    return sum(nums) / len(nums)


def _role_weight(type_of_owner: str) -> float:
    t = (type_of_owner or "").lower()
    if any(k in t for k in ("ceo", "cfo", "chief", "president")):
        return 1.5
    if "officer" in t:
        return 1.3
    if "director" in t:
        return 1.0
    return 0.8  # 10% owners, trusts, misc


def rank_insider(purchases: list[dict], min_dollars: float) -> list[dict]:
    """Group Form 4 purchases per ticker → scored rows. Noise floor: single
    buyers below min_dollars are dropped; 2+ buyer clusters always kept."""
    by: dict[str, dict] = {}
    for p in purchases:
        sym = (p.get("symbol") or "").upper()
        price = p.get("price") or 0
        shares = p.get("securitiesTransacted") or 0
        if not sym or price <= 0 or shares <= 0:
            continue
        d = by.setdefault(sym, {"buyers": {}, "dollars": 0.0, "dates": []})
        name = p.get("reportingName") or "?"
        d["buyers"][name] = max(d["buyers"].get(name, 0), _role_weight(p.get("typeOfOwner")))
        d["dollars"] += price * shares
        if p.get("transactionDate"):
            d["dates"].append(p["transactionDate"])
    out = []
    for sym, d in by.items():
        if len(d["buyers"]) < 2 and d["dollars"] < min_dollars:
            continue
        weight = sum(d["buyers"].values())
        dates = sorted(d["dates"])
        window = f"{dates[0]}..{dates[-1]}" if dates else ""
        officers = sum(1 for w in d["buyers"].values() if w >= 1.3)
        # dollars matter as much as headcount: a $250k CEO buy must outrank
        # two token $4k director buys
        out.append({
            "ticker": sym, "source": "insider",
            "det_score": round(0.8 * weight + min(2.5, d["dollars"] / 250_000), 2),
            "buyers": sorted(d["buyers"]),
            "dollars": round(d["dollars"]),
            "tx_window": window,
            "disclosure_lag_days": None,
            "details": (f"{len(d['buyers'])} insider(s)"
                        + (f" incl. {officers} officer(s)" if officers else "")
                        + f", ~${d['dollars']:,.0f} ({window})"),
        })
    return out


def rank_congress(purchases: list[dict]) -> list[dict]:
    """Group congress purchases per ticker → scored rows (capped below insider
    clusters; disclosure lag computed and displayed)."""
    by: dict[str, dict] = {}
    for p in purchases:
        sym = (p.get("symbol") or "").upper()
        if not sym:
            continue
        d = by.setdefault(sym, {"members": set(), "chambers": set(),
                                "amount": 0.0, "dates": [], "lags": []})
        d["members"].add(f"{p.get('firstName', '')} {p.get('lastName', '')}".strip() or "?")
        d["chambers"].add(p.get("chamber", "?"))
        d["amount"] += _amount_mid(p.get("amount", ""))
        if p.get("transactionDate"):
            d["dates"].append(p["transactionDate"])
        try:
            lag = (datetime.fromisoformat(p["disclosureDate"])
                   - datetime.fromisoformat(p["transactionDate"])).days
            d["lags"].append(max(0, lag))
        except (KeyError, TypeError, ValueError):
            pass
    out = []
    for sym, d in by.items():
        dates = sorted(d["dates"])
        window = f"{dates[0]}..{dates[-1]}" if dates else ""
        lag = round(sum(d["lags"]) / len(d["lags"])) if d["lags"] else None
        # 0.8x cap keeps a same-size congress group below an insider cluster
        score = 0.8 * (0.7 * len(d["members"]) + min(1.5, d["amount"] / 150_000))
        out.append({
            "ticker": sym, "source": "congress",
            "det_score": round(score, 2),
            "buyers": sorted(d["members"]),
            "dollars": round(d["amount"]),
            "tx_window": window,
            "disclosure_lag_days": lag,
            "details": (f"{len(d['members'])} member(s) ({'/'.join(sorted(d['chambers']))}), "
                        f"~${d['amount']:,.0f} bracket-mid ({window}"
                        + (f", disclosed ~{lag}d late)" if lag is not None else ")")),
        })
    return out


def scan_insider(conn, cfg: dict, progress=print,
                 cancel: CancelToken | None = None) -> int:
    """Fetch → rank → vet top N → persist. Returns number of rows kept."""
    icfg = cfg.get("insider", {})

    progress("@stage fetch")
    progress("insider: fetching Form 4 purchases + congress disclosures…")
    ins_raw = fmp.fetch_insider_purchases(icfg.get("lookback_days", 30))
    cong_raw = fmp.fetch_congress_purchases()
    progress(f"insider: {len(ins_raw)} insider purchase filings, "
             f"{len(cong_raw)} congress purchase disclosures")
    if cancel:
        cancel.check()

    progress("@stage rank")
    ins_rows = sorted(rank_insider(ins_raw, icfg.get("min_dollars", 50_000)),
                      key=lambda r: r["det_score"], reverse=True)
    cong_rows = sorted(rank_congress(cong_raw),
                       key=lambda r: r["det_score"], reverse=True)
    # congress gets reserved slots — dollar-heavy insider clusters would
    # otherwise crowd it out entirely (its brackets cap near $250k)
    keep = icfg.get("keep_top", 25)
    slots = min(icfg.get("congress_slots", 5), len(cong_rows))
    rows = ins_rows[: keep - slots] + cong_rows[:slots]
    rows.sort(key=lambda r: r["det_score"], reverse=True)
    if not rows:
        progress("insider: nothing above the noise floor this window")
        return 0
    batch_id = int(time.time())
    db.save_insider_batch(conn, batch_id, rows)
    progress(f"insider: kept top {len(rows)} "
             f"({sum(1 for r in rows if r['source'] == 'insider')} insider, "
             f"{sum(1 for r in rows if r['source'] == 'congress')} congress)")

    progress("@stage vet")
    vetted = _vet_top(conn, batch_id, rows, cfg, progress, cancel)
    progress(f"done — {len(rows)} candidates, {vetted} judged")

    from .digest import maybe_email_insider
    maybe_email_insider(conn, cfg, progress)
    return len(rows)


def _vet_top(conn, batch_id: int, rows: list[dict], cfg: dict,
             progress, cancel) -> int:
    """Bull/bear/judge the top N against fresh numbers; stamp flag prices so
    these picks join the backtest."""
    vcfg = cfg.get("vet", {})
    if not vcfg.get("enabled", False):
        progress("insider: vet disabled — deterministic ranking only")
        return 0
    sa_path = Path(cfg.get("stock_assist", {}).get("path", "~/stock_assist")).expanduser()
    if not (sa_path / "server.py").exists():
        progress(f"insider: no server.py at {sa_path} — deterministic ranking only")
        return 0
    from .budget import quota_block
    block = quota_block(cfg)
    if block:
        progress(f"insider: {block} — deterministic ranking only")
        return 0

    top = rows[: cfg.get("insider", {}).get("vet_top", 5)]
    brief = [{k: r[k] for k in ("ticker", "source", "buyers", "dollars",
                                "tx_window", "disclosure_lag_days", "details")}
             for r in top]
    result, _note = _run_vet(INSIDER_PROMPT, brief, VET_TOOLS, cfg, sa_path,
                             label=f"{len(brief)} insider picks",
                             progress=progress, cancel=cancel)
    if result is None:
        return 0

    import httpx
    model = vcfg.get("model") or "default"
    pv = prompt_version(INSIDER_PROMPT)
    hit = 0
    with httpx.Client(timeout=20) as client:
        for v in result.get("vettings", []):
            t = str(v.get("ticker", "")).upper()
            if t not in {r["ticker"] for r in top} or \
                    v.get("verdict") not in ("supported", "mixed", "contradicted"):
                continue
            score = v.get("score")
            p = v.get("p_beat_spy_3m")
            info = fmp.enrich_ticker(client, t) or {}
            db.update_insider_vet(conn, batch_id, t, {
                "vet_verdict": v["verdict"],
                "vet_score": round(max(0.0, min(10.0, float(score))), 1)
                             if isinstance(score, (int, float)) else None,
                "vet_note": v.get("note", ""),
                "vet_bull": v.get("bull", ""),
                "vet_bear": v.get("bear", ""),
                "vet_numbers": json.dumps(v.get("key_numbers", [])),
                "vet_model": model,
                "vet_prompt_ver": pv,
                "vet_p_beat": round(float(p), 2)
                              if isinstance(p, (int, float)) and 0 <= p <= 1 else None,
                "flag_price": info.get("price"),
            })
            hit += 1
    return hit
