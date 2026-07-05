# Media Stock Scanner

Scans media (Reddit, Hacker News, tech/business RSS, FMP news) for novel/in-demand
ideas and maps them to candidate stocks, using Claude Code headless mode as the
analysis engine (runs under your Claude subscription — no API billing).

## One-time setup

1. `uv sync`
2. **Claude CLI login** (analysis engine): install the CLI if needed
   (`curl -fsSL https://claude.ai/install.sh | bash`), then run `claude` once
   interactively and log in. For unattended/scheduled runs, `claude setup-token`
   mints a long-lived token (set it as `CLAUDE_CODE_OAUTH_TOKEN`).
3. **FMP key** (financial enrichment): `cp .env.example .env` and fill in `FMP_API_KEY`.

Without step 2 the scan fails at the analysis stage; without step 3 it still runs,
but skips FMP news, ticker validation, and fundamentals.

## Usage

```sh
uv run scanner scan --dry-run   # ingest + prefilter only (free, no Claude calls)
uv run scanner scan             # full pipeline -> reports/YYYY-MM-DD.md
uv run scanner app             # standalone desktop app (native window + Run Scan button)
uv run scanner report          # re-render latest report
uv run scanner history         # candidates across all runs
uv run scanner dashboard       # static reports/dashboard.html (offline fallback)
```

Sources, thresholds, and scoring knobs live in `config.toml`.

Candidates pass through a three-layer vetting pipeline (media judgment →
deterministic numbers via [stock_assist](https://github.com/KarraAnu/stock_assist)
→ tool-grounded verdicts) — see [VETTING.md](VETTING.md).

> Not investment advice. Output is idea-sourcing from media chatter — verify everything.
