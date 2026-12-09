# Strategy

## Goal

The score is `final BTC × (1 − worst drawdown)`, so the bot must do two
things at once: end with more BTC than it started with, and never let
its equity fall far below its peak. A strategy that chases every
15-minute wiggle pays the 0.3% fee on every round trip and fills a
candle late, which in practice destroys more than it earns. This bot
therefore trades rarely, on a slow trend, and only leaves a position
on a trailing stop.

## Rules

Per asset (ETH, SOL, RAY, each quoted in BTC) the bot keeps the log of
every close it has seen and two moving averages of it:

- **Fast average:** 18 closes (4.5 hours).
- **Slow average:** 48 closes (12 hours).

**Enter.** When the fast average is above the slow average the asset
is in a sustained uptrend against BTC, so the bot buys **33% of total
holdings**. Three assets at 33% is 99%, so all three can be held at
once without ever over-committing the BTC balance.

**Exit.** While holding, the bot remembers the highest log close since
the fill. It sells the whole position when the close falls **5% below
that peak** (trailing stop). There is deliberately no moving-average
exit: in the practice window the price oscillates around its averages,
and any average-based exit churns in and out, paying the fee for
nothing. After an exit the asset can be bought again as soon as the
trend condition is true again, so a shake-out does not strand the bot
in cash while the trend resumes.

**Bookkeeping.** The bot mirrors the replay's accounting for its own
trades — total holdings = BTC balance + positions at latest close,
buys spend `floor(E × 33 / 100)` and fill at the next candle's open
with the 0.3% fee, sells fill the same way, and an order only fills
when the asset's next line closes exactly one step after the line it
was decided on. So it never sends a buy the replay would reject for
insufficient BTC and never believes it holds an asset it does not.

## Why these numbers

Tested on the practice window (2026-12-01 to 2026-12-04, 288 steps)
with a local exact-integer replay of the ledger rules:

- Single-candle momentum (the kit's baseline): score **0.621 BTC**.
- This bot: score **1.062 BTC** (final 1.088 BTC, worst drawdown
  2.46%, 3 trades, 0 rejected orders).
- The same bot on the window's first half / second half separately:
  0.986 / 1.063 — no half collapses.
- On a time-reversed copy of the window (a falling market) it scores
  0.970 with a 2.20% drawdown, while plain buy-and-hold of the three
  assets scores 0.826 with a 9.99% drawdown: the trailing stop does
  its job when the trend turns down.
- A 5% stop is wide against the typical ~0.3–0.5% 15-minute move, so
  it fires on real reversals, not noise. Tighter stops (3–4%) and
  moving-average exits were all tried and all scored worse on the
  practice window; 18/48 entry was the most stable across the halves
  and the falling-market stress test.

## Revision 2026-12-09: fast average 12 → 18

The first version used a 12-candle (3 h) fast average. This revision
tested a full round of alternatives on the practice window (full,
first half, second half) plus four stress windows — time-reversed,
synthetic crash (alt/BTC ratios drifting −0.1% per step), synthetic
rally (+0.1% per step), and flat (per-asset linear log trend removed).
Scores are `final BTC × (1 − worst drawdown)` from the local
exact-integer replay; the kit baseline (momentum-python) is 0.621 on
the full window.

What was tried, full-window score first:

- **Entry averages.** 16/48: 1.0620, **18/48: 1.0616**, 20/48: 1.0622,
  22/48: 1.0627, 24/48: 1.0615 — the whole 16–22 range beats 12/48
  (1.0611), so the gain is a plateau, not a point optimum. 18 was
  picked as its middle: it beats 12/48 on six of seven windows
  (full +0.0005, first half +0.0005, second half +0.0056, reversed
  +0.0012, crash +0.0021, flat +0.0014; rally unchanged at 1.3555)
  and is worse on none. 24/48 wins the second half but loses the
  reversed (−0.0028) and crash (−0.0116) windows, so it was rejected.
  12/36 was worse on the reversed window (0.942).
- **Entry filters.** Requiring the fast average to clear the slow one
  by a margin (0.002–0.01 log points) or for 2–3 consecutive candles:
  full window 1.051–1.063, never better than 18/48 on the stress
  windows — rejected. Fresh-crossover-only entry: identical to the
  baseline on every window (a no-op here) — rejected as a change.
- **Sizing.** 25%: 1.0466, 40%: 1.0565 (only two assets fit, the third
  never buys), 50%: 1.0719 on the full window but 0.9564 reversed —
  concentration luck, rejected. 40% with the leftover cash going to
  the third asset (≥20% protocol floor): 1.0653 full but 0.9414 crash
  — rejected. 30%: 1.0557 — rejected.
- **Stop width.** 3%: 1.0012, 4%: 1.0464 (churns: RAY sold at 219,
  re-bought at 231), 7%/10%: 1.0611 full and 0.9761 reversed, but
  0.9408 on the crash window vs 0.9486 for the 5% stop — the wider
  stop wins only when dips recover and loses when they do not, so
  the 5% stop stays. A stop tracked from the candle high instead of
  the close: 1.0387 full — fires on noise, rejected.
- **Exits / extras.** Moving-average exit: 0.9944 (23 trades, churn)
  — rejected. Take-profit at +5%/+8%: 1.0523/1.0559 — sells winners
  early, rejected. A 48-candle cool-down after a stop-out: reversed
  0.9652 vs 0.9687 — blocks a re-entry that recovers, rejected.
  Portfolio equity brake at −3%: never fires on the practice window
  (identical scores) — rejected as dead weight. Staged entry (20%
  then +20% after 24 candles of trend): 1.0528 full, 1.2832 rally —
  the late second tranche costs too much in rising markets, and a
  13% second tranche is illegal anyway (protocol minimum is 20%) —
  rejected.

Net effect of the kept change (12 → 18): the bot still buys the same
three assets and holds them to the end of the practice window, but
the slower fast average demands the trend persist 4.5 h instead of
3 h before committing. In the practice window it skips ETH's early
step-59 crossover (a false start before a dip) and buys ETH at step
109 instead; RAY 51 (was 48), SOL 67 (was 71). The gain is small
(+0.0005 full window) and honestly reported as such — the value of
this revision is that the improvement holds across all four stress
windows instead of being a single-window fit.

## Risks

- The bot is long-only and trend-following: in a flat market it may
  make no trade at all for long stretches (it needs at least one
  filled trade to be prize-eligible, and it gets one as soon as any
  asset trends up). In a sharp crash it can lose up to ~5% per
  position before the stop fires, plus fees.
- The parameters were chosen on one 3-day practice window. They were
  picked for stability across halves and a reversed-market stress
  test, not for the best single number, but the final window is a
  different 3 days and may behave differently.
