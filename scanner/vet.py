"""Vetting stage: a tool-using Claude pass that verifies each candidate's thesis
against live numbers from stock_assist's MCP server.

Unlike the deterministic scorecard attachment (scanner/numbers.py, which calls
the battery as a library), this stage lets Claude *interrogate* the numbers —
it launches the stock_assist MCP server for the duration of one `claude -p`
call, restricted to a read-only vetting toolset, and returns a per-candidate
verdict. See VETTING.md for the full process description.
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from .analyze import claude_bin, parse_claude_output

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

VET_PROMPT = """You are a skeptical buy-side analyst vetting stock candidates that were
surfaced from media chatter. For each candidate below you have the theme, the thesis, and
the media-side conviction score. Your job: verify whether THE NUMBERS actually support the
thesis, using the stock-eval tools available to you.

Process (be efficient with tool calls):
1. Call analyze_stocks ONCE with all tickers (compact=true) to get the full batteries.
2. Drill down only where the verdict hinges on it: get_estimates for revision momentum /
   forward growth, get_rpo for early-stage contract-driven names, reverse_dcf or
   get_historical_valuation when "priced in" is the question, get_ownership when insider
   or short positioning matters.
3. For each candidate, weigh: does the thesis require growth the price already implies?
   Is quality/solvency consistent with the story? Are analyst revisions confirming or
   contradicting the media narrative? Is the market already positioned for this?

Verdict rubric:
- "supported": the numbers independently corroborate the thesis (reasonable valuation for
  the implied growth, confirming revisions/backlog, sound quality)
- "mixed": real signal but a material catch (rich valuation, one weak pillar, positioning
  crowded) — say exactly what the catch is
- "contradicted": the numbers undercut the thesis (priced beyond the story, deteriorating
  fundamentals, distress) — the idea may still be early, but the numbers don't back it today

Every number you cite must come from a tool result — never from memory.

Respond with ONLY a JSON object, no markdown fences, matching:
{"vettings": [{"ticker": str, "verdict": "supported"|"mixed"|"contradicted",
"note": str (2-3 sentences, the decisive numbers with values),
"key_numbers": [str, ...] (2-4 short "metric: value" strings)}]}

CANDIDATES:
"""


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


def vet_candidates(candidates: list[dict], cfg: dict) -> None:
    """Attach vet_verdict / vet_note / vet_numbers to candidates in place.

    Degrades gracefully: on any failure the candidates simply carry no verdict.
    """
    vcfg = cfg.get("vet", {})
    if not vcfg.get("enabled", False) or not candidates:
        return
    sa_path = Path(cfg.get("stock_assist", {}).get("path", "~/stock_assist")).expanduser()
    if not (sa_path / "server.py").exists():
        print("  vet: stock_assist server.py not found — skipping vetting pass")
        return

    brief = [
        {
            "ticker": c["ticker"],
            "company": c.get("company", ""),
            "theme": c["theme"],
            "thesis": c["thesis"],
            "media_score": c.get("composite"),
        }
        for c in candidates
    ]
    allowed = ",".join(f"mcp__stock-eval__{t}" for t in VET_TOOLS)

    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump(_mcp_config(sa_path), f)
        mcp_path = f.name
    try:
        cmd = [
            claude_bin(), "-p",
            "--output-format", "json",
            "--mcp-config", mcp_path,
            "--strict-mcp-config",          # don't pull in unrelated user MCP servers
            "--allowedTools", allowed,
        ]
        if vcfg.get("model"):
            cmd += ["--model", vcfg["model"]]
        print(f"  vet: {len(brief)} candidates -> claude -p + stock-eval tools "
              f"(model={vcfg.get('model') or 'default'})")
        proc = subprocess.run(
            cmd,
            input=VET_PROMPT + json.dumps(brief, indent=1),
            capture_output=True, text=True,
            timeout=vcfg.get("timeout_seconds", 900),
        )
        if proc.returncode != 0:
            raise RuntimeError(f"claude -p exit {proc.returncode}: {proc.stderr[:300]}")
        result = parse_claude_output(proc.stdout)
    except Exception as e:
        print(f"  vet: failed ({e}) — continuing without verdicts")
        return
    finally:
        os.unlink(mcp_path)

    by_ticker = {}
    for v in result.get("vettings", []):
        t = str(v.get("ticker", "")).upper()
        if t and v.get("verdict") in ("supported", "mixed", "contradicted"):
            by_ticker[t] = v
    hit = 0
    for c in candidates:
        v = by_ticker.get(c["ticker"])
        if not v:
            continue
        c["vet_verdict"] = v["verdict"]
        c["vet_note"] = v.get("note", "")
        c["vet_numbers"] = v.get("key_numbers", [])
        hit += 1
    print(f"  vet: verdicts for {hit}/{len(candidates)} candidates")
