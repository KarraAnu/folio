"""Semantic analysis via Claude Code headless mode (`claude -p`).

Runs under the user's Claude subscription — no API key or per-token billing.
"""
import glob
import json
import os
import shutil

from .cancel import CancelToken, ScanAborted, run_proc
from .db import Item

EXTRACT_PROMPT = """You are an equity idea scout. Below is a numbered list of recent media items
(social posts, news headlines, press releases, earnings-call excerpts) — some include top comments
or article excerpts. Your job is to find NOVEL or NEWLY IN-DEMAND ideas, products, technologies,
or behavioral shifts that could translate into stock upside over the next 6-24 months — not just
companies people are already naming as stock picks.

For each idea you find:
- Map it to 1-3 publicly traded companies (US-listed preferred). Include non-obvious
  "picks and shovels" plays, not only the headline company.
- Score 1-10: novelty (how early/underappreciated), demand (strength of evidence in these items),
  upside (potential magnitude if the idea plays out).
- Cite the item numbers you drew on.

Rules:
- Only real, currently listed tickers. If unsure a company is public, skip it.
- Skip broad macro takes ("rates will fall") and meme-only ticker hype with no underlying idea.
- Prefer fewer, higher-conviction ideas over many weak ones. Up to 10 ideas.

Respond with ONLY a JSON object, no markdown fences, matching:
{"ideas": [{"theme": str, "thesis": str, "tickers": [{"ticker": str, "company": str, "role": str}],
"novelty": int, "demand": int, "upside": int, "evidence_items": [int]}]}

MEDIA ITEMS:
"""

MERGE_PROMPT = """You are an equity idea scout consolidating results from multiple analysis batches.
Below are candidate ideas extracted from different chunks of a media scan. Merge duplicates
(same theme or same core idea), keep the strongest thesis wording, union their tickers and
evidence URLs, and re-score merged ideas considering all evidence. Then rank by overall
attractiveness and keep at most {max_candidates} ticker-level candidates.

PREVIOUSLY FLAGGED THEMES from earlier scans are listed after the candidate ideas. Use them
to judge true novelty and label each theme's status:
- "new": not seen in prior scans -> novelty score can stay high
- "escalating": seen before AND the new evidence shows the idea accelerating (more/stronger
  signals than the prior scan) -> persistence is bullish; say what changed in the thesis
- "recurring": seen before with no meaningful new development -> lower novelty accordingly

evidence_urls values are short opaque ids (e0, e1, …) — union them per merged idea and
copy them verbatim into the output; never invent new ones.

Flatten to one entry per (ticker, theme) pair. composite = (novelty + demand + upside) / 3.
Also give each theme an "etf_keyword": ONE lowercase word likely to appear in the names of
thematic ETFs tracking it (e.g. "robotics", "uranium", "defense", "semiconductor",
"infrastructure"). Use "" if no sensible fund keyword exists.

Respond with ONLY a JSON object, no markdown fences, matching:
{{"candidates": [{{"ticker": str, "company": str, "theme": str, "thesis": str, "role": str,
"theme_status": "new"|"escalating"|"recurring", "etf_keyword": str,
"novelty": int, "demand": int, "upside": int, "composite": float, "evidence_urls": [str]}}]}}

CANDIDATE IDEAS:
"""


class ClaudeQuotaError(RuntimeError):
    """The subscription's session/usage limit is exhausted — retrying won't help.

    The error message carries the reset time when claude -p provides it
    (e.g. "You've hit your session limit · resets 5:40am").
    """


_QUOTA_MARKERS = ("session limit", "usage limit", "rate limit")


def claude_bin() -> str:
    """Resolve the claude CLI: $CLAUDE_BIN, then PATH, then the desktop-app bundle."""
    if os.environ.get("CLAUDE_BIN"):
        return os.environ["CLAUDE_BIN"]
    if found := shutil.which("claude"):
        return found
    local = os.path.expanduser("~/.local/bin/claude")
    if os.path.exists(local):
        return local
    bundled = sorted(glob.glob(
        os.path.expanduser(
            "~/Library/Application Support/Claude/claude-code/*/claude.app/Contents/MacOS/claude")
    ))
    if bundled:
        return bundled[-1]  # highest version
    raise RuntimeError(
        "claude CLI not found. Install it (https://claude.ai/install.sh) or set CLAUDE_BIN."
    )


def parse_claude_output(stdout: str) -> dict:
    """Extract the JSON payload from a `claude -p --output-format json` envelope.

    Raises RuntimeError on an error envelope, ValueError/JSONDecodeError on
    unparseable payloads.
    """
    envelope = json.loads(stdout)
    if envelope.get("is_error"):
        msg = str(envelope.get("result", "unknown"))
        if any(m in msg.lower() for m in _QUOTA_MARKERS):
            from .budget import record_quota_hit
            record_quota_hit(msg)  # downstream stages skip during the cooloff
            raise ClaudeQuotaError(msg)
        raise RuntimeError(f"claude -p error: {msg}")
    text = envelope.get("result", "").strip()
    # tolerate accidental markdown fences
    if text.startswith("```"):
        text = text.split("```")[1]
        text = text.removeprefix("json").strip()
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end == -1:
        raise ValueError(f"no JSON object in claude output: {text[:300]}")
    return json.loads(text[start:end + 1])


def _run_claude(prompt: str, timeout: int = 600, model: str = "",
                cancel: CancelToken | None = None, label: str = "analyze") -> dict:
    import time

    from . import llmlog
    cmd = [claude_bin(), "-p", "--output-format", "json"]
    if model:
        cmd += ["--model", model]
    t0, stdout = time.monotonic(), ""
    try:
        returncode, stdout, stderr = run_proc(cmd, prompt, timeout, cancel)
        if returncode != 0:
            raise RuntimeError(f"claude -p failed (exit {returncode}): {stderr[:500]}")
        result = parse_claude_output(stdout)
    except ScanAborted:
        llmlog.record(label, model, prompt, "aborted",
                      duration_s=time.monotonic() - t0)
        raise
    except ClaudeQuotaError as e:
        llmlog.record(label, model, prompt, "quota", error=str(e),
                      output_tail=stdout, duration_s=time.monotonic() - t0)
        raise
    except Exception as e:
        llmlog.record(label, model, prompt, "error", error=str(e),
                      output_tail=stdout, duration_s=time.monotonic() - t0)
        raise
    llmlog.record(label, model, prompt, "ok", duration_s=time.monotonic() - t0)
    return result


def _call_with_retry(prompt: str, model: str = "",
                     cancel: CancelToken | None = None, progress=print,
                     label: str = "analyze") -> dict:
    try:
        return _run_claude(prompt, model=model, cancel=cancel, label=label)
    except (ValueError, json.JSONDecodeError) as e:
        progress(f"  analyze: malformed output ({e}); retrying once")
        return _run_claude(prompt, model=model, cancel=cancel, label=label)


def _format_items(items: list[Item]) -> str:
    lines = []
    for i, it in enumerate(items):
        body = f" | {it.body[:600]}" if it.body else ""
        lines.append(f"{i}. [{it.source}] {it.title}{body} | eng={int(it.engagement)}")
    return "\n".join(lines)


def _flatten_ideas(ideas: list[dict]) -> list[dict]:
    """Fallback when the merge pass fails: local flatten, no dedup/status judgment."""
    out, seen = [], set()
    for idea in ideas:
        for t in idea.get("tickers", []):
            key = (str(t.get("ticker", "")).upper(), idea.get("theme", ""))
            if not key[0] or key in seen:
                continue
            seen.add(key)
            out.append({
                "ticker": key[0],
                "company": t.get("company", ""),
                "role": t.get("role", ""),
                "theme": idea.get("theme", ""),
                "thesis": idea.get("thesis", ""),
                "theme_status": "new",
                "novelty": idea.get("novelty"),
                "demand": idea.get("demand"),
                "upside": idea.get("upside"),
                "evidence_urls": idea.get("evidence_urls", []),
            })
    return out


def analyze(items: list[Item], cfg: dict, prior_themes: list[dict] | None = None,
            spiking: list[tuple] | None = None, progress=print,
            cancel: CancelToken | None = None,
            signal_lines: list[str] | None = None) -> list[dict]:
    """Parallel chunked extraction + one merge pass. Degrades gracefully: failed
    chunks are skipped; a failed merge falls back to a local flatten. Aborts
    cleanly on cancel (live claude processes are killed). Returns ranked candidates."""
    from concurrent.futures import ThreadPoolExecutor, as_completed

    chunk_size = cfg["analyze"]["chunk_size"]
    chunks = [items[i:i + chunk_size] for i in range(0, len(items), chunk_size)]

    spike_block = ""
    if spiking:
        terms = ", ".join(f"{t} ({r}x baseline)" for t, _, r in spiking[:10])
        spike_block = (f"\nTERMS SPIKING vs recent scans (statistical early signal — "
                       f"weigh items mentioning them): {terms}\n")
    if signal_lines:
        spike_block += (
            "\nTICKERS WITH UNUSUAL CROSS-CHANNEL ACTIVITY this scan (social trending, "
            "mention spikes, insider & congress buying):\n"
            + "\n".join(f"- {ln}" for ln in signal_lines)
            + "\nUse these to connect media items to active tickers. A strong insider/"
            "congress BUYING signal may seed a candidate even without a media item — cite "
            "the signal as the evidence. Social trending / mention counts alone are NOT "
            "ideas (that is crowding, not novelty); never create a candidate from those alone.\n")

    from .budget import quota_block
    block = quota_block(cfg)
    if block:
        progress(f"  analyze: {block}")
        return []

    workers = min(max(1, cfg["analyze"].get("parallel_chunks", 3)), len(chunks)) or 1
    progress(f"@stage extract 0/{len(chunks)}")
    progress(f"  analyze: {len(chunks)} chunks -> claude -p ({workers} in parallel)")

    def run_chunk(n: int, chunk: list[Item]):
        if cancel:
            cancel.check()
        return _call_with_retry(EXTRACT_PROMPT + spike_block + _format_items(chunk),
                                model=cfg["analyze"].get("extract_model", ""),
                                cancel=cancel, progress=progress,
                                label=f"extract chunk {n}")

    all_ideas, done, quota_hit = [], 0, None
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(run_chunk, n, chunk): (n, chunk)
                   for n, chunk in enumerate(chunks, 1)}
        try:
            for fut in as_completed(futures):
                n, chunk = futures[fut]
                try:
                    result = fut.result()
                except ScanAborted:
                    raise  # handled below — cancels pending chunks
                except ClaudeQuotaError as e:
                    if quota_hit is None:  # first hit — stop queueing more calls
                        progress(f"  analyze: Claude limit exhausted ({e}) — "
                                 "cancelling remaining chunks; re-run after the limit resets")
                        for f in futures:
                            f.cancel()
                    quota_hit = e
                    continue
                except Exception as e:
                    progress(f"  analyze: chunk {n} failed ({e}); continuing without it")
                    continue
                done += 1
                progress(f"@stage extract {done}/{len(chunks)}")
                progress(f"  analyze: chunk {n} done ({len(result.get('ideas', []))} ideas)")
                for idea in result.get("ideas", []):
                    # resolve evidence item numbers to URLs while chunk indexing is in scope
                    urls = []
                    for idx in idea.get("evidence_items", []):
                        if isinstance(idx, int) and 0 <= idx < len(chunk):
                            urls.append(chunk[idx].url)
                    idea["evidence_urls"] = urls
                    idea.pop("evidence_items", None)
                    all_ideas.append(idea)
        except ScanAborted:
            for f in futures:
                f.cancel()
            raise
    if done < len(chunks):
        progress(f"  analyze: WARNING — {len(chunks) - done}/{len(chunks)} chunks failed; "
                 "results are from a partial scan")
    if not all_ideas:
        return []

    progress("@stage merge")
    progress(f"  analyze: merging {len(all_ideas)} raw ideas -> claude -p")

    # URLs are token-heavy and the merge only needs to union them — swap each
    # for a short id going in, map back coming out (input AND output savings)
    url_ids: dict[str, str] = {}
    slim_ideas = []
    for idea in all_ideas:
        ids = []
        for u in idea.get("evidence_urls", []):
            if u not in url_ids:
                url_ids[u] = f"e{len(url_ids)}"
            ids.append(url_ids[u])
        slim_ideas.append({**{k: v for k, v in idea.items() if k != "evidence_urls"},
                           "evidence_urls": ids})
    id_to_url = {v: k for k, v in url_ids.items()}
    prior_block = (
        "\n\nPREVIOUSLY FLAGGED THEMES:\n" + json.dumps(prior_themes, indent=1)
        if prior_themes else
        "\n\nPREVIOUSLY FLAGGED THEMES: none (first scan) — label all themes \"new\"."
    )
    if signal_lines:
        prior_block += (
            "\n\nTICKER ACTIVITY SIGNALS (cross-channel, this scan):\n"
            + "\n".join(f"- {ln}" for ln in signal_lines)
            + "\nUse as corroboration when re-scoring demand; social attention is "
            "crowding, not novelty.")
    try:
        merged = _call_with_retry(
            MERGE_PROMPT.format(max_candidates=cfg["analyze"]["max_candidates"])
            + json.dumps(slim_ideas, indent=1)
            + prior_block,
            model=cfg["analyze"].get("merge_model", ""),
            cancel=cancel, progress=progress, label="merge",
        )
        candidates = merged.get("candidates", [])
        for c in candidates:  # short ids back to real URLs (echoed real URLs pass through)
            c["evidence_urls"] = [id_to_url.get(u, u)
                                  for u in c.get("evidence_urls", []) or []]
    except ScanAborted:
        raise
    except Exception as e:
        progress(f"  analyze: merge failed ({e}); falling back to unmerged ideas")
        candidates = _flatten_ideas(all_ideas)

    # defensive: normalize + drop malformed entries
    clean = []
    for c in candidates:
        if not c.get("ticker") or not c.get("thesis"):
            continue
        c["ticker"] = str(c["ticker"]).upper().strip()
        if c.get("theme_status") not in ("new", "escalating", "recurring"):
            c["theme_status"] = "new"
        if not isinstance(c.get("etf_keyword"), str):
            c["etf_keyword"] = ""
        c.setdefault("composite",
                     round(((c.get("novelty") or 0) + (c.get("demand") or 0)
                            + (c.get("upside") or 0)) / 3, 1))
        clean.append(c)
    clean.sort(key=lambda c: c["composite"], reverse=True)
    return clean[: cfg["analyze"]["max_candidates"]]
