# Stock Scanner

Channel-based stock discovery + tool-grounded judgment, using Claude Code
headless mode as the judgment engine (runs under your Claude subscription —
no API billing).

**Discovery (v6)** is evidence-first: five channels sweep the market daily —
earnings-surprise drift (PEAD), analyst estimate-revision momentum, a
momentum+quality factor screen, insider/congress buying, and media narrative —
into a pending pool. **Judgment** spends Claude quota deliberately on the
pool's best: deterministic scorecard battery, then an adversarial
bull/bear/judge with read-only MCP tools, provenance stamps, and a calibrated
P(beats SPY). Every pick carries its discovery channel so the backtest grades
each channel's real returns.

## One-time setup

1. `uv sync`
2. **Claude CLI login** (judgment engine): install the CLI if needed
   (`curl -fsSL https://claude.ai/install.sh | bash`), then run `claude` once
   interactively and log in. For unattended/scheduled runs, `claude setup-token`
   mints a long-lived token (set it as `CLAUDE_CODE_OAUTH_TOKEN`).
3. **FMP key** (universe, earnings calendar, fundamentals): `cp .env.example .env`
   and fill in `FMP_API_KEY`.
4. Optional: `GMAIL_ADDRESS` + `GMAIL_APP_PASSWORD` in `.env` for email digests.

## Usage

```sh
uv run scanner sweep           # daily discovery sweep -> pending pool (zero Claude quota)
uv run scanner pending         # list the pool
uv run scanner judge           # judge the pool's best (media extract + battery + bull/bear/judge)
uv run scanner scan            # sweep + judge in one go (legacy full pass)
uv run scanner app             # desktop app: Pending / Judged / Leaderboard / Insider / Holdings
uv run scanner insider         # insider channel's own deep scan + judged picks
uv run scanner holdings-eval   # hold/add/trim calls on your positions
uv run scanner performance     # backtest returns + verdict & channel cohorts
uv run scanner email           # (re)send the results digest to Gmail
uv run scanner dashboard       # static reports/dashboard.html (offline fallback)
```

Channels, thresholds, floor slots, and scoring knobs live in `config.toml`.
The sweep is deterministic and free — schedule it daily; judge when you want
to spend quota.

The judgment layer is documented in [VETTING.md](VETTING.md): judgment and
facts never share a layer, every cited number is tool-fetched fresh, verdicts
are logged not enforced, and the backtest decides what survives.

> Not investment advice. This is idea-sourcing plus a research assistant —
> verify everything.
