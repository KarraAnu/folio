"""Vetting stage: a tool-using Claude pass that verifies each candidate's thesis
against live numbers from stock_assist's MCP server.

Unlike the deterministic scorecard attachment (scanner/numbers.py, which calls
the battery as a library), this stage lets Claude *interrogate* the numbers —
it launches the stock_assist MCP server for the duration of one `claude -p`
call, restricted to a read-only vetting toolset, and returns a per-candidate
verdict. See VETTING.md for the full process description.
"""
import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path

from .analyze import ClaudeQuotaError, claude_bin, parse_claude_output
from .cancel import CancelToken, ScanAborted, run_proc

# read-only analysis tools only — no journaling, no paper trading, no writes
VET_TOOLS = [
    "analyze_stocks",
    "get_estimates",
    "get_historical_valuation",
    "get_quality_scores",
    "reverse_dcf",
    "get_rpo",
    "get_ownership",
    "get_financials",
]

VET_PROMPT = """You are vetting stock candidates surfaced from media chatter, using the
bull/bear/judge pattern (the stock-eval project's canonical evaluation method): for each
candidate, first build the strongest BULL case the numbers allow, then the strongest BEAR
case the numbers allow, then JUDGE which side the evidence favors. Arguing both sides
before judging is the point — do not skip straight to a verdict.

For each candidate below you have the theme, the thesis, the media-side conviction score
(and its novelty/demand/upside split), and the theme's cross-scan status. Use the
stock-eval tools for every number.

Some candidates carry "ticker_signals" — cross-channel activity readings gathered this
scan (StockTwits/reddit attention, media-mention spikes, insider or congress buying, big
daily gains). Read them ASYMMETRICALLY: insider/congress BUYING is independent bull-side
corroboration; heavy social attention, mention spikes, or a gain already logged is
CROWDING — bear-side evidence the idea may already be priced in, to be verified against
valuation and momentum via the tools. Signals are context, never proof.

Each candidate carries "channel" — HOW it was discovered. Weigh the channel-appropriate
risk in the bear case:
- pead: a fresh earnings beat — verify it's real growth (not one-offs/cost cuts) and
  that the post-earnings move hasn't already consumed the typical drift
- revisions: rising consensus — partly priced by definition; check valuation vs the
  upgrade cycle's likely remaining runway
- screen: momentum entry — the classic failure is buying a top; the quality gates are
  yours to verify with tools
- insider: smart money bought — follow only if the numbers make the case standalone
- media: narrative-sourced — crowding is the main risk; the signals show it
- manual: the user asked for this name directly — there is NO discovery signal and no
  thesis to lean on; judge the standalone case from the battery alone, and be at least
  as skeptical as usual (the user may be anchored on the name)

Some candidates carry "prior_judgment" — YOUR OWN verdict on this ticker from an earlier
scan, with its key numbers AS OF THAT DATE. Use it for continuity, never as data:
- NEVER cite its numbers as current facts — the single analyze_stocks batch re-pulls
  everything fresh; trust only tool results for values.
- Focus drill-downs on what may have CHANGED since that judgment instead of
  re-investigating what it already settled.
- Treat the new score as a REVISION: if it moves more than ~1 point from the prior
  score, the note must name what changed to justify the move. Do not drift for free.

Some candidates carry "next_earnings" — a CONFIRMED upcoming report date. Treat it as
event risk to weigh explicitly, not a reason to abstain: say whether the thesis wants
the print (estimates too low, beat likely) or fears it (expectations already stretched),
and let that tilt the score and p_beat rather than hedging in prose.

The theme_status is a real signal the tools cannot see, so factor it into the judgment:
"escalating" means the idea has recurred across scans AND is accelerating (sustained,
building demand — a point in the bull's favor); "recurring" means it keeps reappearing
without new development (likely already widely known / priced in — a point for the bear);
"new" is a first sighting (neutral — novelty intact but unconfirmed by persistence).

Process (be efficient with tool calls):
1. Call analyze_stocks ONCE with all tickers (compact=true) to get the full batteries.
2. Drill down only where the judgment hinges on it: get_estimates for revision momentum /
   forward growth, get_rpo for early-stage contract-driven names, reverse_dcf or
   get_historical_valuation when "priced in" is the question, get_ownership when insider
   or short positioning matters.
3. Bull case: the numbers that genuinely support the thesis (confirming revisions,
   backlog, valuation room, quality). Bear case: the numbers that undercut it (growth
   already priced in, weak pillar, distress, crowded positioning). Both must cite values.
   Each candidate carries "scanner_cautions" — deterministic warnings already computed
   (e.g. a large recent run-up meaning the idea may be priced in, or microcap fragility).
   You MUST address every caution in the bear case: verify it with a tool (momentum /
   % off 52wk high / valuation-vs-own-history) and state whether it still holds. A big
   run-up that the fundamentals have NOT grown into is a genuine "priced in" strike
   against the thesis — do not wave it away because the story is compelling.
4. Judge: weigh the two cases and issue a verdict AND a final conviction score:
   - "supported": the bull case clearly outweighs — numbers independently corroborate
   - "mixed": both cases are real — name the decisive tension
   - "contradicted": the bear case wins — the numbers don't back the story today
   - score: 0-10, YOUR final risk-adjusted conviction after weighing bull vs bear vs the
     numbers vs the media signal. THIS IS THE RANKING NUMBER — it should reflect
     opportunity net of risk, not excitement. A compelling story the numbers contradict
     scores LOW even if the media conviction was high; a boring name the numbers strongly
     back can score high. Rough anchors: supported ≈ 7-10, mixed ≈ 4-7, contradicted ≈ 0-4.

Every number you cite must come from a tool result — never from memory.

Also emit p_beat_spy_3m per candidate: YOUR probability (0-1) that the stock outperforms
SPY over the next 3 months. This gets scored against realized returns — calibration beats
confidence. A coin-flip belief is 0.5; do not inflate to match an exciting story.

Also emit priced_in per candidate — commit to how much of the thesis the market has
ALREADY paid for. This is a separate dimension from the verdict (a thesis can be true
AND fully paid for). Anchor it in numbers, not vibes:
- "low": fundamentals/estimates grew FASTER than the price — the multiple compressed vs
  its own history, or the catalyst is not yet reflected
- "partial": some pre-payment but demonstrable runway left — say what carries the rest
- "high": the price ran ahead of the fundamentals — multiple at the top of its own
  range, or implied expectations (reverse_dcf) already assume the thesis plays out
A big run-up alone is NOT "high" if earnings grew into it (cite the multiple vs its own
history); a cheap-looking multiple at a cycle peak is NOT "low" (normalize first).
Your score should already reflect this — priced_in makes the discount visible instead
of a hedge buried in prose.

Respond with ONLY a JSON object, no markdown fences, matching:
{"vettings": [{"ticker": str,
"bull": str (1-2 sentences, the strongest numbers-backed case FOR),
"bear": str (1-2 sentences, the strongest numbers-backed case AGAINST),
"verdict": "supported"|"mixed"|"contradicted",
"score": number (0-10, the final ranking conviction),
"p_beat_spy_3m": number (0-1, calibrated probability of beating SPY over 3 months),
"priced_in": "low"|"partial"|"high" (how much the market already paid for the thesis),
"note": str (the judge's 1-2 sentence synthesis: what decided it),
"key_numbers": [str, ...] (2-4 short "metric: value" strings)}]}

CANDIDATES:
"""


def prompt_version(prompt: str) -> str:
    """Stable short hash — judgments from different prompt versions are
    different instruments; calibration must segment by this."""
    return hashlib.sha256(prompt.encode()).hexdigest()[:8]


def _mcp_config(sa_path: Path) -> dict:
    return {
        "mcpServers": {
            "stock-eval": {
                "command": sys.executable,
                "args": [str(sa_path / "server.py")],
                "env": {
                    "FMP_API_KEY": os.environ.get("FMP_API_KEY", ""),
                    "SEC_EDGAR_USER_AGENT": os.environ.get(
                        "SEC_EDGAR_USER_AGENT",
                        "media-stock-scanner (personal research)"),
                },
            }
        }
    }


def vet_candidates(candidates: list[dict], cfg: dict, progress=print,
                   cancel: CancelToken | None = None,
                   prior: dict[str, dict] | None = None) -> str:
    """Attach vet_verdict / vet_note / vet_numbers to candidates in place.

    Degrades gracefully: on any failure the candidates simply carry no verdict.
    Returns a status note ("ok: …" / "skipped: …" / "failed: …") that the
    pipeline persists on the run, so the UI can say WHY verdicts are missing.
    """
    vcfg = cfg.get("vet", {})
    if not vcfg.get("enabled", False):
        return "skipped: vet disabled in config"
    if not candidates:
        return "skipped: no candidates"
    sa_path = Path(cfg.get("stock_assist", {}).get("path", "~/stock_assist")).expanduser()
    if not (sa_path / "server.py").exists():
        progress(f"  vet: no server.py at {sa_path} — skipping vetting pass")
        return f"skipped: stock_assist server.py not found at {sa_path} — check [stock_assist].path"
    from .budget import quota_block
    block = quota_block(cfg)
    if block:
        progress(f"  vet: {block}")
        return f"skipped: {block}"

    prior = prior or {}
    brief = [
        {
            "ticker": c["ticker"],
            # discovery source — each channel has its own failure mode (see prompt)
            "channel": c.get("channel", "media"),
            "company": c.get("company", ""),
            "theme": c["theme"],
            "thesis": c["thesis"],
            "media_score": c.get("composite"),
            # media-layer conviction split (context no tool can supply)
            "media_novelty": c.get("novelty"),
            "media_demand": c.get("demand"),
            "media_upside": c.get("upside"),
            # cross-scan persistence — a tool can't know this. new = first sighting;
            # escalating = seen before and accelerating; recurring = old news
            "theme_status": c.get("theme_status", "new"),
            # scanner-computed cautions (deterministic) the judge must weigh —
            # e.g. "already ran up 101% in 3mo — idea may be priced in"
            "scanner_cautions": c.get("flags", []),
            # cross-channel activity: attention = crowding caution, insider/
            # congress buys = corroboration (see prompt guidance)
            "ticker_signals": c.get("signals", []),
            # confirmed upcoming report date (event risk — see prompt)
            **({"next_earnings": c["next_earnings"]}
               if c.get("next_earnings") else {}),
            # the judge's own latest verdict on this ticker (continuity, not data)
            **({"prior_judgment": prior[c["ticker"]]}
               if c["ticker"] in prior else {}),
        }
        for c in candidates
    ]
    vettings, note = _run_vet_batched(VET_PROMPT, brief, VET_TOOLS, cfg, sa_path,
                                      label="candidates", key="vettings",
                                      progress=progress, cancel=cancel)
    if not vettings:
        return f"failed: {note}" if note != "ok" else "failed: judge returned nothing"

    by_ticker = {}
    for v in vettings:
        t = str(v.get("ticker", "")).upper()
        if t and v.get("verdict") in ("supported", "mixed", "contradicted"):
            by_ticker[t] = v
    model = vcfg.get("model") or "default"
    pv = prompt_version(VET_PROMPT)
    hit = 0
    for c in candidates:
        v = by_ticker.get(c["ticker"])
        if not v:
            continue
        c["vet_verdict"] = v["verdict"]
        c["vet_note"] = v.get("note", "")
        c["vet_bull"] = v.get("bull", "")
        c["vet_bear"] = v.get("bear", "")
        c["vet_numbers"] = v.get("key_numbers", [])
        c["vet_model"] = model
        c["vet_prompt_ver"] = pv
        score = v.get("score")
        if isinstance(score, (int, float)):
            c["vet_score"] = round(max(0.0, min(10.0, float(score))), 1)
        p = v.get("p_beat_spy_3m")
        if isinstance(p, (int, float)) and 0 <= p <= 1:
            c["vet_p_beat"] = round(float(p), 2)
        if v.get("priced_in") in ("low", "partial", "high"):
            c["vet_priced_in"] = v["priced_in"]
        hit += 1
    progress(f"  vet: verdicts for {hit}/{len(candidates)} candidates")
    suffix = f" ({note})" if note != "ok" else ""
    return f"ok: verdicts for {hit}/{len(candidates)}{suffix}"


def _run_vet_batched(prompt: str, briefs: list[dict], tools: list[str], cfg: dict,
                     sa_path, label: str, key: str, progress=print,
                     cancel: CancelToken | None = None) -> tuple[list, str]:
    """Split the judgment across small parallel claude calls.

    The monolithic single call was the system's biggest single point of failure
    (one transient error wiped every verdict, three times). Batches of
    [vet].batch_size isolate failures to a few names and run in parallel, so
    total wall time stays flat. Returns (items, note)."""
    from concurrent.futures import ThreadPoolExecutor, as_completed

    vcfg = cfg.get("vet", {})
    bs = max(1, vcfg.get("batch_size", 5))
    batches = [briefs[i:i + bs] for i in range(0, len(briefs), bs)]
    if len(batches) == 1:
        result, note = _run_vet(prompt, briefs, tools, cfg, sa_path, label,
                                progress, cancel)
        return (result or {}).get(key, []), ("ok" if result is not None else note)

    progress(f"  vet: {len(briefs)} {label} in {len(batches)} batches of ≤{bs} "
             f"(parallel)")
    items: list = []
    fail_notes: list[str] = []
    done = 0
    with ThreadPoolExecutor(max_workers=min(3, len(batches))) as pool:
        futures = {pool.submit(_run_vet, prompt, b, tools, cfg, sa_path,
                               f"{label} batch {n}/{len(batches)}", progress,
                               cancel): n
                   for n, b in enumerate(batches, 1)}
        try:
            for fut in as_completed(futures):
                result, note = fut.result()  # ScanAborted propagates
                if result is None:
                    fail_notes.append(note)
                else:
                    items.extend(result.get(key, []))
                    done += 1
        except ScanAborted:
            for f in futures:
                f.cancel()
            raise
    if done == len(batches):
        return items, "ok"
    note = (f"{len(batches) - done}/{len(batches)} batches failed "
            f"({fail_notes[0] if fail_notes else '?'})")
    progress(f"  vet: {note}")
    return items, note


def _run_vet(prompt: str, brief: list[dict], tools: list[str], cfg: dict,
             sa_path, label: str, progress=print,
             cancel: CancelToken | None = None) -> tuple[dict | None, str]:
    """Launch a claude -p vetting call with the stock-eval MCP server.

    A whole run's verdicts ride on this one call, so a transient claude -p / MCP
    failure would otherwise wipe every verdict — retry once with a short backoff.
    Returns (result, status_note); result is None only when all attempts failed,
    and the note says why (persisted on the run so the UI can explain).
    """
    import time

    from . import llmlog

    vcfg = cfg.get("vet", {})
    allowed = ",".join(f"mcp__stock-eval__{t}" for t in tools)
    attempts = vcfg.get("attempts", 2)
    last_err = None
    for attempt in range(1, attempts + 1):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump(_mcp_config(sa_path), f)
            mcp_path = f.name
        full_input = prompt + json.dumps(brief, indent=1)
        t0, stdout = time.monotonic(), ""
        try:
            cmd = [claude_bin(), "-p", "--output-format", "json",
                   "--mcp-config", mcp_path, "--strict-mcp-config",
                   "--allowedTools", allowed]
            if vcfg.get("model"):
                cmd += ["--model", vcfg["model"]]
            suffix = f" (attempt {attempt}/{attempts})" if attempt > 1 else ""
            progress(f"  vet: {label} -> claude -p + stock-eval tools "
                     f"(model={vcfg.get('model') or 'default'}){suffix}")
            returncode, stdout, stderr = run_proc(
                cmd, full_input,
                timeout=vcfg.get("timeout_seconds", 900), cancel=cancel)
            if returncode != 0:
                # stderr can be empty on nonzero exit — the envelope may be on stdout
                err = stderr.strip() or stdout.strip()[-300:] or "(no output)"
                raise RuntimeError(f"claude -p exit {returncode}: {err[:300]}")
            result = parse_claude_output(stdout)
            llmlog.record(f"vet {label}", vcfg.get("model", ""), full_input,
                          "ok", duration_s=time.monotonic() - t0)
            return result, "ok"
        except ScanAborted:
            llmlog.record(f"vet {label}", vcfg.get("model", ""), full_input,
                          "aborted", duration_s=time.monotonic() - t0)
            raise
        except ClaudeQuotaError as e:
            # a hard subscription limit — a 5s retry can't help (run 11's real cause)
            llmlog.record(f"vet {label}", vcfg.get("model", ""), full_input,
                          "quota", error=str(e), output_tail=stdout,
                          duration_s=time.monotonic() - t0)
            progress(f"  vet: Claude limit exhausted ({e}) — no verdicts this pass; "
                     "re-run after the limit resets")
            return None, f"failed: Claude limit exhausted ({e})"
        except Exception as e:
            last_err = e
            llmlog.record(f"vet {label}", vcfg.get("model", ""), full_input,
                          "error", error=str(e), output_tail=stdout,
                          duration_s=time.monotonic() - t0)
            progress(f"  vet: attempt {attempt} failed ({e})")
            if attempt < attempts:
                time.sleep(5)
        finally:
            os.unlink(mcp_path)
    progress(f"  vet: FAILED after {attempts} attempts ({last_err}) — "
             f"candidates ranked by media score this run; re-run to get verdicts")
    return None, f"failed after {attempts} attempts: {last_err}"


# --- holdings evaluation (Phase 2) ---

# read-only analysis tools + per-ticker news (holdings judge weighs current events)
HOLDINGS_TOOLS = VET_TOOLS + ["get_recent_news", "get_market_data", "get_indicators"]

HOLDINGS_PROMPT = """You are advising on positions the user ALREADY OWNS, using the
bull/bear/judge pattern. For each holding you get the ticker, share quantity, cost basis,
and a "recent_catalysts" list (fresh headlines pulled just now). Book context (concentration,
distress, earnings soon) and available cash are given once at the top.

For each holding: build the strongest numbers-backed BULL case (keep / add), then the
strongest BEAR case (trim / exit), weighing BOTH the current fundamentals (via the tools)
AND the fresh recent_catalysts — a holding is judged against what is happening NOW, not just
its balance sheet. Then decide an ACTION for a holder (not a new buyer):
- "hold": thesis intact, no compelling reason to change size
- "add": numbers + catalysts justify increasing the position (cash is available; only
  recommend add when conviction is genuinely high)
- "trim": the thesis or numbers have deteriorated, or a recent catalyst is a real negative
  — reduce/exit even at a loss vs cost basis if the forward case is broken

Holdings may carry "prior_eval" — YOUR OWN previous call on this position. Use it for
continuity, never as data: never cite its numbers as current (re-pull via tools); focus
on what CHANGED since; if the action or score moves meaningfully from the prior call,
the note must say what changed.

Holdings may carry "scanner_warnings" — deterministic early-warning flags computed by
the daily sweep (consensus EPS cuts, sharp drawdowns, large insider selling). You MUST
address each one in the bear case: verify it with a tool and say whether it changes the
call or is benign (e.g. founder selling on a plan after a big run may be noise; an
estimate cut into a report is not).

Holdings may carry "next_earnings" — a CONFIRMED upcoming report date. Weigh it in the
action: recommending "add" days before a print is a bet on the print — say so explicitly
if you make it, or say whether waiting for the report is the better entry.

Judge on the FORWARD case, not the paper gain/loss — being up doesn't mean add, being down
doesn't mean trim. Every number you cite must come from a tool result.

Respond with ONLY a JSON object, no markdown fences, matching:
{"evals": [{"ticker": str,
"action": "hold"|"add"|"trim",
"score": number (0-10, conviction to KEEP/increase — low = lean trim, high = lean add),
"bull": str (1-2 sentences, case to keep/add),
"bear": str (1-2 sentences, case to trim/exit),
"note": str (the decision synthesis: what decided hold vs add vs trim),
"key_numbers": [str, ...] (2-4 short "metric: value" strings)}]}

BOOK CONTEXT:
"""


def vet_holdings(briefs: list[dict], cash: float, book: dict, cfg: dict,
                 progress=print, cancel: CancelToken | None = None) -> list[dict]:
    """Position-aware bull/bear/judge → hold/add/trim per holding. [] on failure."""
    vcfg = cfg.get("vet", {})
    if not vcfg.get("enabled", False) or not briefs:
        return []
    sa_path = Path(cfg.get("stock_assist", {}).get("path", "~/stock_assist")).expanduser()
    if not (sa_path / "server.py").exists():
        progress("  holdings: stock_assist server.py not found — cannot evaluate")
        return []
    from .budget import quota_block
    block = quota_block(cfg)
    if block:
        progress(f"  holdings: {block}")
        return []

    header = {"cash_available_usd": round(cash, 2),
              "book": {k: book.get(k) for k in
                       ("concentration", "sector_weights", "distress_census",
                        "earnings_within_14d") if k in book}}
    prompt = HOLDINGS_PROMPT + json.dumps(header, indent=1) + "\n\nHOLDINGS:\n"
    evals, _note = _run_vet_batched(prompt, briefs, HOLDINGS_TOOLS, cfg, sa_path,
                                    label="holdings", key="evals",
                                    progress=progress, cancel=cancel)
    if not evals:
        return []

    by_ticker = {b["ticker"]: b for b in briefs}
    model = vcfg.get("model") or "default"
    pv = prompt_version(HOLDINGS_PROMPT)
    out = []
    for e in evals:
        t = str(e.get("ticker", "")).upper()
        if t not in by_ticker or e.get("action") not in ("hold", "add", "trim"):
            continue
        score = e.get("score")
        out.append({
            "ticker": t,
            "action": e["action"],
            "score": round(max(0.0, min(10.0, float(score))), 1)
                     if isinstance(score, (int, float)) else None,
            "bull": e.get("bull", ""),
            "bear": e.get("bear", ""),
            "note": e.get("note", ""),
            "numbers": e.get("key_numbers", []),
            "catalysts": by_ticker[t].get("recent_catalysts", []),
            "model": model,
            "prompt_ver": pv,
        })
    progress(f"  holdings: {len(out)}/{len(briefs)} evaluated")
    return out
