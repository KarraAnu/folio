# How candidates get vetted

Every candidate in a report has passed through three layers, in order. Each layer
has a different owner: media judgment belongs to the LLM, numbers belong to
deterministic code, and the final verdict belongs to an LLM that is only allowed
(v6 note: discovery is now channel-based — PEAD earnings surprises, analyst-revision
momentum, factor screens, insider/congress buying, and media narrative each feed a
pending pool via the daily deterministic sweep; the judgment pass below runs on the
pool's best, and every verdict carries its channel so backtest cohorts grade each
discovery source. The three-layer discipline is unchanged.)
to cite numbers it fetched from tools.

```
┌ 1. DISCOVERY (LLM, no tools) ─────────────────────────────────────────────┐
│ ~500 media items/day (Reddit, HN, tech/business RSS, FMP news)            │
│ → statistical prefilter (engagement × recency × keyword velocity)         │
│ → claude -p extracts novel/in-demand ideas, maps to tickers,              │
│   scores novelty/demand/upside, judges themes vs prior-run memory         │
│   (new / escalating / recurring)                                          │
│ Output: ~15 candidates with theme, thesis, evidence links, media score    │
└───────────────────────────────────────────────────────────────────────────┘
┌ 2. DETERMINISTIC NUMBERS (no LLM anywhere) ───────────────────────────────┐
│ stock_assist's analyze_stocks battery runs on every candidate as a plain  │
│ Python call: valuation on canonical bases (vs 5-yr own history, vs peers, │
│ reverse-DCF implied growth), quality + sector-aware distress composite,   │
│ speculative scorecard for non-mature names, insider/short positioning,    │
│ ~25 deterministic gotcha checks per name. FMP ticker validation, price    │
│ performance, microcap / already-ran-up flags. ETF-holdings theme peers.   │
│ Output: "Numbers" facts + "Notes" checks per candidate — pure math,       │
│ zero hallucination surface. Scorecards archive to stock_assist snapshots. │
└───────────────────────────────────────────────────────────────────────────┘
┌ 3. VETTING (LLM **with** tools — bull/bear/judge) ────────────────────────┐
│ stock_assist's canonical evaluation method (see its HANDOFF.md:           │
│ "Claude ... runs bull/bear/judge" using the objective data the tools      │
│ return) — run headlessly: one claude -p call (Opus by default) gets the   │
│ candidates' theses and live access to stock_assist's MCP server,          │
│ restricted to a read-only toolset (analyze_stocks, get_estimates,         │
│ get_historical_valuation, get_quality_scores, reverse_dcf, get_rpo,       │
│ get_ownership, get_financials). Per candidate it must argue the strongest │
│ numbers-backed BULL case, then the strongest BEAR case, and only then     │
│ JUDGE. Every cited number must come from a tool result.                   │
│ Output: bull + bear + judge verdict + synthesis + key numbers.            │
└───────────────────────────────────────────────────────────────────────────┘
```

The judgment pattern in layer 3 is not this project's invention — it is
[stock_assist's HANDOFF.md](https://github.com/KarraAnu/stock_assist/blob/main/HANDOFF.md)
design ("the bull/bear/judge analysis pattern is NOT implemented as code; Claude
performs it natively ... using the objective data the tools return"). The scanner
runs that same pattern non-interactively and adds a machine-comparable verdict so
the backtest can score it.

## Judge verdict rubric (layer 3)

| Verdict | Meaning |
|---|---|
| ✅ **supported** | The bull case clearly outweighs: valuation reasonable for the implied growth, confirming revisions/backlog, sound quality. |
| 🟡 **mixed** | Both cases are real — the note names the decisive tension (rich valuation, one weak pillar, crowded positioning). |
| ❌ **contradicted** | The bear case wins: priced beyond the story, deteriorating fundamentals, or distress. (The idea may still be early — but buy the numbers, not the narrative.) |

## Where each layer shows up in the report

- **Thesis + Evidence** — layer 1 (media judgment; links are the actual sources)
- **Numbers** / **Notes (deterministic checks)** — layer 2 (pure math)
- **Bull / Bear / Judge (✅/🟡/❌)** — layer 3 (tool-grounded, both sides argued)
- **⚠️ flags** — scanner cautions (microcap, ran-up-N% — may be priced in)

## Design principles

1. **Judgment and facts never share a layer.** Layer 1 may not see numbers; layer 2
   may not judge; layer 3 may judge but only with numbers it just fetched.
2. **The vet pass is restricted to read-only tools** — no decision journaling, no
   tripwires, no paper trading. Those stay deliberate human/interactive actions
   in stock_assist itself.
3. **Verdicts are logged, not enforced.** A ❌ doesn't remove a candidate — it's
   recorded next to the media score, and `scanner performance` reports average
   1-month returns grouped by verdict once horizons elapse. That evidence, not
   intuition, decides whether verdicts should ever gate the report — and whether
   the vetting prompt itself needs iteration.
4. **Degradation over failure.** If the MCP server, a tool, or the vet call fails,
   the scan completes without verdicts and says so — a scan with numbers but no
   vetting beats no scan. The judgment runs in small parallel batches
   (`[vet].batch_size`), so one transient failure costs a few names, not the run,
   and the run records WHY verdicts are missing (`runs.vet_note`).
5. **Judgments carry provenance and a probability.** Every verdict is stamped with
   the model + a prompt hash (scores from different prompt versions are different
   instruments — calibration segments by stamp), and the judge also emits
   `p_beat_spy_3m`, a calibrated 0-1 probability that is Brier-scored against
   realized returns. Judgment memory feeds the judge its own prior verdict per
   repeat ticker — reasoning is reusable, its numbers never are.

## Knobs (`config.toml`)

```toml
[vet]
enabled = true          # turn the whole pass off
model = "opus"          # judgment quality for the vet call
timeout_seconds = 900
```

Cost: one additional Claude call per scan (with several internal tool round-trips),
on the subscription — no API billing. Adds a few minutes to a scan.
