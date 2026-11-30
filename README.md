# folio

A factor-ranked target book with an LLM risk gate, and — the part most of these
projects skip — an evaluation harness that can tell you when it isn't working.

The system picks ~20 US large/mid-caps once a quarter, scores them on factors
with published evidence behind them, and tracks its own record against two
benchmarks: SPY, and a **random control arm** drawn from the same universe.

## Why the control arm matters

Earlier versions of this project ran for weeks producing confident-sounding
stock opinions with no way to answer "would following this have beaten the
market?". A backtest against SPY alone can't answer it either, because the
universe is built from companies that exist *today* — the failures are already
missing, so every strategy measured against it looks good (survivorship bias).

The control arm holds the same number of names, drawn at random from the same
biased universe, so it carries the same inflation. The gap between strategy and
control is the part that survives.

```
6.5 years, 26 overlapping quarters, 6-month holds
  cumulative    strategy +443%    random control +84%    SPY +121%
  annualized    +29.7%/yr gross   +29.0%/yr net of costs    SPY +13.0%/yr
  vs CONTROL    +10.78%/period    win 77%    p=0.000    <- the honest test
  IR 0.77       max drawdown -26.3%
```

Treat the `+443%` as inflated and the `vs CONTROL` line as the result.

## How it picks

Four factors, each in its literature formulation rather than a convenient
approximation — 12-1 momentum, sales/book yield, Sloan accruals and Novy-Marx
gross profitability, and SUE for post-earnings drift (standardized by the
dispersion of past surprises, not raw surprise percent).

Scores are **z-scored within sector**. Without that, a value screen just buys
banks and energy: it looks like stock selection but it's a sector bet. Momentum's
information ratio fell 0.23 → 0.16 once neutralized, which is the size of the
illusion.

Then two gates. Deterministic rules first (cash-based solvency, earnings
quality). Then an LLM reads each survivor and asks only *"is there a reason a
human would refuse to own this?"* — it can veto, never promote. The numbers
rank; the model is a bouncer.

## Point-in-time discipline

Fundamentals are keyed on **filing date**, not period end, so the backtest never
sees a number before it was public. Where a filing date is missing, a
conservative 45-day lag applies. Market caps are historical, not current.

## What's measured, not assumed

Several ideas were cut after being implemented properly and tested:

| | outcome |
|---|---|
| insider net buying sleeve | real standalone signal, but a 10.2pp drag on the composite — removed |
| volatility cap | destroyed the edge — removed |
| negative-equity distress gate | would veto McDonald's, Philip Morris, Starbucks — replaced with a cash test |
| monthly rebalance | wrong for every signal tested, 12x the turnover cost — quarterly |

`BACKTEST.md` has the full study. Trading costs are charged on measured
turnover, so the headline return is net.

## Usage

```sh
uv sync
cp .env.example .env        # add FMP_API_KEY

uv run folio sync           # refresh universe, prices, fundamentals, insider
uv run folio rebalance      # build the target book (add --no-llm to skip the gate)
uv run folio book           # the book, and what to change vs your holdings
uv run folio evaluate       # walk it forward vs SPY and the random control
uv run folio app            # native desktop window
uv run folio serve          # same UI over HTTP
```

## Known limits

- **Survivorship bias is mitigated, not solved.** A clean fix needs a
  point-in-time universe with delistings (Sharadar, Norgate, CRSP).
- **No sector attribution yet.** The edge is reported as one blended number, so
  "works everywhere" and "works in healthcare only" are currently
  indistinguishable.
- **No always-on monitor.** It knows things only when you run it.
- 26 overlapping quarters is a short sample, and most of it was a bull market.

## `scanner/`

The previous generation — news channels, dossiers, themes, a leaderboard. Kept
for its holdings importer (`folio import-holdings`) and nothing else. It
produced opinions that went stale and couldn't be compared to each other, which
is what prompted the rewrite.

## Disclaimer

A personal research tool, not investment advice. It places no orders and never
will. Nothing here is a recommendation to buy or sell any security; the author
is not a licensed investment adviser. Backtested results are not evidence of
future returns, and the known limits above are known for a reason.
