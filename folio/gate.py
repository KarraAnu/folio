"""The gate: deterministic filters, then an LLM veto. No conviction scores.

Why this shape:
  * Live eval (219 judgments): the LLM's ONLY statistically real skill was
    rejection — contradicted names underperformed by 4.5pp beta-adjusted
    (permutation p=0.008), while "supported" names were +0.01%, a coin flip.
  * Backtest: a deterministic earnings-miss veto raised IR 0.34 -> 0.39, and a
    volatility cap cut max drawdown from -34% to -19%.

So the model is asked one question — "is there a disqualifying reason NOT to
own this?" — and never asked how much it likes something.
"""
import hashlib
import json
import subprocess
import time
from datetime import date

# deterministic rules, applied before any quota is spent.
#
# MAX_VOL is DISABLED by default. It was imported from a momentum-only, $10B+
# test where it cut drawdown from -34% to -19%. On this composite over the
# $2B+ universe it is purely destructive — measured, per-rule:
#
#   no gates                +9.98 vs control  IR 0.82  DD -30.5%
#   vol cap 60% only        +1.89 (p=0.185)   IR 0.44  DD -32.6%   <- kills it
#   vol cap 100%            +8.27             IR 0.63  DD -32.6%
#   earnings miss only      +9.61             IR 0.79  DD -30.0%
#   leverage/neg-equity     +8.91             IR 0.79  DD -30.5%
#   all except vol cap      +10.09            IR 0.76  DD -30.0%   <- best
#
# It removes exactly the high-momentum names the composite is built to find,
# and buys no drawdown protection here. Set a float to re-enable.
MAX_VOL = None            # disabled: destroyed the edge (see below)
BIG_MISS = None           # disabled: costs ~0.6pp and WORSENS drawdown
MAX_DEBT_TO_OCF = None    # disabled: costs ~1.7pp for no risk reduction

# Per-rule measurement on the full universe (vs random control, 26 quarters):
#
#   no gates at all      +9.98  IR 0.82  DD -23.9%   ann 30.1%
#   cash burn only       +9.75  IR 0.78  DD -23.9%   ann 29.6%   <- kept
#   debt service only    +8.33  IR 0.71  DD -23.9%   ann 28.7%
#   earnings miss only   +9.41  IR 0.74  DD -26.7%   ann 30.3%
#   all three            +7.14  IR 0.60  DD -26.7%   ann 28.4%
#
# Every screen costs return and NONE reduces drawdown. Only `cash_burn` is kept
# on, and deliberately so despite costing 0.23pp:
#
#   The backtest CANNOT price the risk this gate exists for. Companies that
#   actually went bankrupt are absent from the universe (survivorship), so the
#   sample structurally excludes the disasters a distress screen prevents. An
#   in-sample test will therefore always make distress screens look useless.
#   Refusing to own cash-burning companies is risk hygiene, not alpha.
#
# The other rules had no such defence: they screen for things the factors
# already price (accruals covers earnings quality), so they were switched off.

# NOTE on why book equity is NOT used as a distress test:
# negative shareholders' equity is usually buybacks/dividends exceeding retained
# earnings, not insolvency. The v8.0 rule would have vetoed MCD (+$8.7B net
# income, +$10.5B operating CF), PM (+$10.9B), SBUX, YUM and DELL — and pruned
# 40% of the first live book. Solvency is a CASH question, so the gate now asks
# whether the company generates cash and can service its debt.

VETO_PROMPT = """You are a risk gate for a systematic equity portfolio. The names below
were selected by a quantitative factor model (momentum + value + quality). Your job is
NOT to rank them or express enthusiasm — the model has already decided they rank well.

Your ONLY job: identify names with a DISQUALIFYING problem the factor model cannot see.

Disqualifying problems include: accounting irregularities or restatements; going-concern
or financing distress; a pending acquisition that caps upside; fraud allegations or
material litigation; a business model broken by a recent event; earnings quality that is
an artifact (one-off gains, tiny-denominator effects); or a value/quality score driven by
a distortion rather than the underlying business.

NOT disqualifying: the stock is expensive, the stock already ran up, you dislike the
sector, general market risk, or ordinary competitive pressure. The factor model has
already priced those.

For each ticker return one of:
  "own"   - no disqualifying problem found
  "watch" - a real concern that is not yet disqualifying; state it
  "avoid" - a disqualifying problem; state it

Be conservative: "avoid" should be uncommon. If you are unsure, use "watch".

Respond with ONLY a JSON object, no markdown fences:
{"gates": [{"ticker": str, "gate": "own"|"watch"|"avoid", "reason": str (<=25 words)}]}

CANDIDATES:
"""


def prompt_version() -> str:
    return hashlib.sha256(VETO_PROMPT.encode()).hexdigest()[:8]


def deterministic_gate(p, t, d):
    """Return (gate, reason, rule) — cheap checks that need no LLM."""
    if MAX_VOL is not None:
        v = p.vol(t, d, 180)
        if v is not None and v > MAX_VOL:
            return "avoid", f"realized vol {v:.0f}% > {MAX_VOL:.0f}% cap", "vol_cap"
    if BIG_MISS is not None:
        e = p.last_earnings(t, d, max_age=120)
        if e and e.get("eps_est") not in (None, 0) and e.get("eps_actual") is not None:
            surp = (e["eps_actual"] - e["eps_est"]) / abs(e["eps_est"]) * 100
            if surp < BIG_MISS:
                return "avoid", f"missed EPS by {surp:.0f}% on {e['day']}", "earnings_miss"
    ocf = p.ttm(t, d, "operating_cf")
    if ocf is not None and ocf <= 0:
        return "avoid", "burning cash (negative operating cash flow)", "cash_burn"
    if MAX_DEBT_TO_OCF is not None:
        td = p.latest(t, d, "total_debt")
        if td and ocf and td / ocf > MAX_DEBT_TO_OCF:
            return "avoid", f"debt is {td / ocf:.0f}x operating cash flow", "debt_service"
    return "own", "", ""


def apply_deterministic(p, rows, d):
    for r in rows:
        g, why, rule = deterministic_gate(p, r["ticker"], d)
        r["gate"], r["gate_reason"] = g, why
        r["gate_source"] = f"deterministic:{rule}" if rule else ""
    return rows


def _claude_bin():
    import glob
    import os
    import shutil
    if os.environ.get("CLAUDE_BIN"):
        return os.environ["CLAUDE_BIN"]
    if found := shutil.which("claude"):
        return found
    local = os.path.expanduser("~/.local/bin/claude")
    if os.path.exists(local):
        return local
    b = sorted(glob.glob(os.path.expanduser(
        "~/Library/Application Support/Claude/claude-code/*/claude.app/Contents/MacOS/claude")))
    if b:
        return b[-1]
    raise RuntimeError("claude CLI not found")


def llm_veto(rows, p, d, conn=None, rebalance_id=None, model="opus",
             timeout=600, progress=print):
    """Ask the model to veto. Only runs on names that passed deterministic gates."""
    live = [r for r in rows if r.get("gate") == "own"]
    if not live:
        return rows
    brief = []
    for r in live:
        t = r["ticker"]
        brief.append({"ticker": t, "sector": r.get("sector"),
                      "factor_z": r.get("z", {}),
                      "mcap_b": round((p.mcap(t, d) or 0) / 1e9, 1),
                      "ret_6m_pct": round(p.past_ret(t, d, 180) or 0, 1)})
    prompt = VETO_PROMPT + json.dumps(brief, indent=1)
    cmd = [_claude_bin(), "-p", "--output-format", "json"]
    if model:
        cmd += ["--model", model]
    progress(f"  gate: asking claude to veto {len(live)} names…")
    t0 = time.time()
    status, err = "ok", ""
    try:
        proc = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=timeout)
        if proc.returncode != 0:
            raise RuntimeError((proc.stderr or proc.stdout or "")[:300])
        env = json.loads(proc.stdout)
        if env.get("is_error"):
            raise RuntimeError(str(env.get("result"))[:300])
        text = (env.get("result") or "").strip()
        if text.startswith("```"):
            text = text.split("```")[1].removeprefix("json").strip()
        payload = json.loads(text[text.find("{"):text.rfind("}") + 1])
        by = {str(g.get("ticker", "")).upper(): g for g in payload.get("gates", [])}
        pv = prompt_version()
        n_av = n_wt = 0
        for r in live:
            g = by.get(r["ticker"])
            if not g or g.get("gate") not in ("own", "watch", "avoid"):
                continue
            r["gate"] = g["gate"]
            r["gate_reason"] = (g.get("reason") or "")[:200]
            r["gate_source"] = "llm"
            r["gate_model"], r["gate_prompt_ver"] = model, pv
            n_av += g["gate"] == "avoid"
            n_wt += g["gate"] == "watch"
        progress(f"  gate: {n_av} avoid, {n_wt} watch, {len(live) - n_av - n_wt} own")
    except Exception as e:  # noqa: BLE001
        status, err = "error", str(e)[:300]
        progress(f"  gate: LLM veto failed ({err}) — keeping deterministic gates only")
    finally:
        if conn is not None:
            conn.execute(
                """INSERT INTO llm_calls (rebalance_id,stage,model,prompt_sha,duration_s,
                   status,error,called_at) VALUES (?,?,?,?,?,?,?,datetime('now'))""",
                (rebalance_id, "veto", model, prompt_version(),
                 round(time.time() - t0, 1), status, err))
            conn.commit()
    return rows
