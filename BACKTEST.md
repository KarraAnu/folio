# Stage-by-stage backtest — 2019-07 to 2026-03

996 US names, daily prices + **real point-in-time market caps**, 37k insider filings,
942 analyst-grade histories. All signals computed point-in-time (no look-ahead).
118 monthly / 37 quarterly rebalances.

## Methodology and its limits (read first)

**Survivorship bias is the dominant threat and it is only partly fixed.**
The ticker list is drawn from today's large/mid caps, so names that went to zero are
invisible. Three mitigations were applied:

1. **Point-in-time universe** from real historical market caps (not price-scaled — that
   proxy failed badly: median error 21%, worst case +113,000% on reverse-mergers).
   This alone cut every result roughly in half.
2. **Benchmark = equal-weight of the same universe**, not SPY, so sample construction
   affects both sides.
3. **$10B+ mega/large-cap universe** as the clean-room test — big caps rarely delist.

Validation that (3) works: "buy the smallest names" scored **+1.92%/mo** in the $2B+
universe but **−0.02%/mo** at $10B+. Reality check: IWM (small caps) returned +86% while
SPY did +150% over the period. The $2B+ number was almost entirely bias; the $10B+ number
is honest.

**Therefore: absolute returns below are still optimistic. Relative rankings between
strategies, and the $10B+ figures, are the trustworthy output.**

Other limits: 2019–2026 contained only one real bear (2022, SPY −19.9%) and was an
exceptional period for mega-cap momentum; analyst-grade history starts 2021; the LLM
judgment layer cannot be backtested (the model knows what happened).

## Stage 1 — Discovery signals ($10B+ universe, top-20, monthly, vs equal-weight)

| Signal | vs EW %/mo | L/S %/mo | IR | Verdict |
|---|---|---|---|---|
| **momentum 12-1** | **+1.52** | +1.81 | 0.23 | the one strong signal |
| momentum 6m | +1.30 | +1.42 | 0.22 | nearly as good |
| momentum 3m | +0.51 | +0.30 | 0.09 | decays fast |
| high volatility | +0.45 | +1.08 | 0.06 | mostly bias; collapsed from +2.55 |
| PEAD (eps surprise) | +0.31 | +0.33 | 0.13 | weak |
| analyst grade level | +0.07 | +0.21 | 0.03 | ~nothing |
| size (small first) | −0.02 | −0.45 | −0.01 | bias control ✓ |
| low volatility | −0.63 | −1.08 | −0.22 | negative in this regime |
| analyst grade momentum | −0.01 | −0.29 | 0.00 | **worthless** |

## Stage 2 — Our own channel formulas

| Our channel | vs EW %/mo ($2B+) | Verdict |
|---|---|---|
| screen channel (6m mom + gates) | +0.90 | works — it's momentum |
| pead channel (eps ≥8%, rev confirm) | +0.44 | weak |
| **insider formula (0.8·role + $/250k)** | **−0.50** | **negative** |
| insider $ / market cap | +0.32 | best insider variant, still marginal |
| insider, any purchase (binary) | +0.15 | ~nothing |

At $10B+ **every** insider variant except the binary was negative. Our live-data reading
that insider was the best channel (+1.86%) was 22 observations of noise.

### CORRECTION — the insider test above was wrong

Three defects, all mine:

1. **Ranked by raw dollars.** In a mega-cap universe that just selects the biggest
   companies, where a $5M buy is noise. The signal must be **normalized by market cap**.
2. **Purchases only.** The literature's signal is **net** buying (buys − sells). We had
   144k sale filings available and I ignored them.
3. **Windows too short.** 30–90 day formation and quarterly holds; insider signals work
   over **6–12 months**.

Corrected (top-15, 6-month hold, quarterly rebalance, vs equal-weight):

| Signal | small/mid <$5B | all $300M+ | large $10B+ |
|---|---|---|---|
| **net (buy−sell) / mcap** | +1.99%/q | **+3.75%/q** | **+1.73%/q** (IR 0.30) |
| gross buys / mcap | +3.93 | +3.04 | −0.80 |
| opportunistic / mcap | +4.14 | +2.97 | −1.02 |
| **cluster (2+ insiders)** | −5.19 | **−1.73** | −3.53 |
| routine insiders | — | +1.20 | — |

**Insider buying is a real signal — as net-of-sales, market-cap-normalized, held 6+ months.**
It survives even in $10B+ names where survivorship bias is minimal (+1.73%/q ≈ 7%/yr).

Three caveats that matter more than the headline:

- **It is a contrarian signal.** On a sample date, the heaviest net-buying names had
  averaged **+2.9%** over the prior 6 months versus **+22.0%** for the heaviest net-sellers.
  Insiders buy weakness.
- **Therefore it fights momentum.** Momentum alone +7.99%/q; momentum + insider blended
  **+3.73%** — the blend *halved* the edge. These belong in **separate sleeves**, never
  averaged into one score.
- **It is lumpy/regime-dependent**: strong 2020 (+5.1), 2023 (+2.9), 2024 (+4.9);
  negative 2019, 2022, 2025.
- **Our v4 cluster weighting is backwards** — "2+ insiders buying" was *negative* in every
  cap band tested.
- Routine-vs-opportunistic (Cohen–Malloy–Pomorski) was inconclusive here: only 4% of
  insider-persons had enough history to classify as routine.

## Stage 3 — Portfolio construction ($10B+, momentum 12-1)

| N | hold | vs EW %/mo | IR |
|---|---|---|---|
| 5 | 21d | +2.14 | 0.20 |
| 10 | 63d | +2.23 | 0.37 |
| 20 | 63d | +1.58 | 0.34 |
| 20 | 126d | +1.22 | **0.50** |
| 80 | 126d | +0.59 | **0.53** |

Concentration raises raw excess; **breadth and longer holds raise risk-adjusted return**.
Turnover falls 12x/yr → 2x/yr moving from monthly to semi-annual.

Costs (monthly top-20): +1.52%/mo gross → +1.38 at 10bps → **+0.82 at 50bps/side**.
Quarterly rebalancing keeps ~90% of the edge after costs.

## Stage 4 — Regime and risk (the part that matters)

| Strategy | all | bull | bear | 2022 |
|---|---|---|---|---|
| momentum 12-1 | +1.52 | +1.15 | **+2.81** | +0.85 |
| momentum 6m | +1.30 | +1.15 | +2.54 | +0.39 |
| PEAD | +0.31 | +0.40 | +0.01 | **−1.45** |
| mom + PEAD blend | +0.93 | +0.91 | +1.43 | −1.07 |

Momentum survived 2022; **PEAD broke in the bear market**.

**Drawdown is the real cost:** momentum top-20 max DD **−34.3%** vs SPY −21.5%
(top-10: −41.9%). Worst single month: **−26.4% while SPY fell 9.1%** (−18.5pp in one
month). Five separate months underperformed by >10pp.

A 200-day SPY trend filter **did not help**: same −41.9% drawdown, and total return fell
from +1062% to +220%. Quarterly rebalancing is too coarse for it, and the crashes
happened with SPY above its average.

## Stage 5 — Best configurations (quarterly, $10B+, net of 25bps/side)

| Config | net %/yr | IR | max DD |
|---|---|---|---|
| momentum 12-1, n=10 | +25.3 | 0.37 | −41.9% |
| momentum 12-1, n=20 | +17.5 | 0.34 | −34.0% |
| **mom + earnings-miss veto** | **+18.7** | **0.39** | −32.1% |
| **mom + volatility cap (<60%)** | +12.5 | 0.38 | **−19.2%** |
| PEAD only, n=20 | +2.7 | 0.18 | −39.1% |

Two filters both improve risk-adjusted return: **vetoing names with a big earnings miss**
(best IR, 0.39) and **capping volatility** (drawdown −19.2%, better than SPY's −22.5%,
while keeping +12.5%/yr).

## Implications for the scanner

1. **Momentum is the strongest signal.** Our `screen` channel is backed by this test.
2. **Fix the insider channel, don't kill it.** Our formula (raw dollars + cluster
   weighting + 30-day window) is measurably negative; the corrected form
   (**net buys−sells ÷ market cap, 6-month window, no cluster bonus**) earns ~7%/yr
   in large caps. Run it as its **own sleeve** — blending it into momentum halves both.
3. **Analyst-grade momentum ≈ 0**, which casts doubt on the `revisions` channel (grades
   are the closest backtestable proxy we have for it).
4. **PEAD is weak and regime-fragile** — keep at most as a small sleeve.
5. **The veto architecture is validated deterministically**: an earnings-miss veto raised
   IR from 0.34 → 0.39. This is the same shape as the LLM-as-veto finding from the live
   evaluation.
6. **Rebalance quarterly, hold 20+ names, cap volatility.** Monthly top-5 looks best on
   raw return and is the worst decision after costs and drawdown.
7. Expect **−30% drawdowns**. Any momentum tilt has to be sized for that.

---

# ROUND 2 — factors rebuilt to literature spec (not to the scanner's spec)

The round-1 pass tested **our implementations** and blamed the **ideas** when they failed.
The insider case disproved that reasoning, so every factor was rebuilt properly:
filing-date lag, TTM aggregation, cross-sectional winsorized z-scores, **sector
neutralization**, correct formulations, and correct evaluation metrics.

## What changed when done properly

| Factor | round 1 (scanner-style) | round 2 (proper) | verdict |
|---|---|---|---|
| **PEAD** | raw surprise %, ≈0 | **SUE** + 1-60d drift window, sector-neutral, **L/S IR 0.31** @126d | **works** — round 1 was wrong |
| **Value** | *never tested* | sector-neutral sales yield **L/S IR 0.59** @252d; book yield 0.26 | **works** — major omission |
| **Quality** | *never tested* | **accruals** (Sloan) L/S IR **0.37** @126d | **works** — but ROE/margins are *negative* |
| **Momentum** | +1.52%/mo, "the only signal" | sector-neutral IR falls **0.23 → 0.16** | **partly a sector (tech) bet** |
| **Low vol** | judged on raw excess | judged on Sharpe: 0.24 vs EW 0.84 | genuinely bad *this period* |
| **Insider** | raw $, ≈0 | net/mcap, **needs 126d holds** (IR 0.12) | works, slow |

**Sector neutralization reordered the entire table.** Value went from worst (earnings
yield L/S IR −0.40) to best-in-class once sector effects were removed — because naive
value loads on cheap sectors (energy, financials) that lagged, masking a real
within-sector signal. Momentum went the other way.

## Holding period matters as much as the signal

Sector-neutral L/S IR by holding period:

| Factor | 21d | 63d | 126d | 252d | best |
|---|---|---|---|---|---|
| MOM 12-1 | +0.21 | +0.16 | +0.07 | **+0.34** | 252d |
| MOM 6-1 | +0.20 | **+0.22** | +0.16 | +0.21 | 63d |
| PEAD SUE | −0.06 | +0.20 | **+0.31** | +0.19 | 126d |
| VALUE sales yield | +0.08 | +0.26 | +0.44 | **+0.59** | 252d |
| QUAL accruals | +0.14 | +0.25 | **+0.37** | +0.23 | 126d |
| INSIDER net/mcap | +0.01 | +0.09 | **+0.12** | −0.22 | 126d |

Our scanner's monthly-ish cadence is **wrong for almost every signal**. Value and
momentum want annual holds; PEAD, quality and insider want ~6 months.

## The answer: a composite, not a single signal

Sector-neutral, 6-month hold, quarterly rebalance, top-20:

| Strategy | vs EW %/q | IR | L/S IR | max DD | cum |
|---|---|---|---|---|---|
| **MOM + VALUE + QUALITY** | +7.04 | **0.59** | **0.58** | **−20.5%** | +4994% |
| MOM 6-1 alone | +8.11 | 0.53 | 0.38 | **−40.1%** | +7503% |
| VALUE + QUALITY | +4.71 | 0.50 | 0.36 | −22.1% | +2636% |
| MOM + VAL + QUAL + PEAD | +3.07 | 0.41 | 0.40 | −19.4% | +882% |
| VALUE alone | +3.12 | 0.37 | 0.16 | −40.0% | +1545% |

**The three-factor composite halves momentum's drawdown (−20.5% vs −40.1%) while
improving risk-adjusted return.** That is the single most useful result in this study.

## Revised implications

1. **Build a composite** of momentum + value + quality (accruals), sector-neutral.
2. **Sector-neutralize everything.** Without it you are making sector bets and calling
   them factors.
3. **Hold 6-12 months, rebalance quarterly.** Not monthly.
4. **PEAD needs SUE**, not raw surprise %. Our channel formula is the broken version.
5. **Quality = accruals/leverage, not profitability.** ROE and operating margin were
   *negative* factors in this period.
6. Insider works but is slow and contrarian — separate sleeve, 6-month hold.

## Overfitting warning

~40 strategy variants were evaluated on **one** 7-year window containing **one** bear
market. The best-looking configurations are partly luck. Expect live performance
materially worse than any number above, and treat the *ordering* of factors as the
finding — not the magnitudes.
