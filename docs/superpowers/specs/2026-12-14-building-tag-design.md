# BUILDING tags: coins that look like tomorrow's movers (short design)

## Intent and why
The Movers tab lists coins after their big day, which is late. The owner wants to see
coins likely to become movers before they do, built from what movers have in common the
day before. Backtests were run first; only what held up in both periods is built.

## What the backtests found (2026-12-14)
149 liquid Binance USDT perps, 4H candles resampled to daily, Feb 2024 to Dec 2026, coins
passing the $70M/week gate. Every rule judged on the first 70% of dates and re-checked on
the last 30% (written earlier / later below). "Mover" is the Movers tab definition;
"strong mover" is volume spike and range expansion on the same day.

**What tomorrow's movers have in common today**
- Volume is already up. Top fifth of 3-day volume vs 20-day average: 18% / 23% are strong
  movers next day; bottom fifth: 1% / 1%. Today's volume and the last 8 hours' volume
  show the same.
- Price is already near its highs. Top fifth of position in the 20-day range: 16% / 23%;
  bottom fifth: 3% / 3%. The same for 3-, 7- and 20-day gains.
- The daily range is widening, not tightening. Coiled coins (narrow bands, narrow 7-day
  range, shrinking range, NR7) stay quiet: at or below the base rate.
- They cluster in time. 44% of strong-mover coin-days fall on the busiest 10% of days.
- Newer listings move more often (a 5% day is about twice as common in the first 6 months
  as after 2 years).

**On coins that are not movers yet (55,701 quiet coin-days)**

| Flag on day D | Mover on D+1 | Strong mover on D+1 |
|---|---|---|
| Any quiet coin | 29% / 22% | 2.8% / 2.5% |
| Volume building (3-day volume >= 1.3x the 20-day average) | 36% / 36% | 8.6% / 7.1% |
| Volume building and in the top 30% of its 20-day range | 42% / 45% | 12.9% / 12.4% |

**What did not work**
- Direction. In every bucket a 5% up day is about as likely as a 5% down day, and the
  average next-day and 3-day returns sit near zero and change sign between periods.
- Trading the break of the 7-day range: any break -0.04R / -0.08R; the best coiled rule
  +0.13R earlier, +0.02R later (1-ATR stop, 1R target, fees and slippage in).
- A bounce signal (volume building after a 10% down week, go long). Tested on its own and
  rejected. Long at the next day's open, 1-ATR stop, 1R target, 3-day hold, by year:
  2024 +0.37R, 2025 +0.02R, 2026 -0.20R on the original coins; +0.27R, +0.04R, -0.15R on
  150 coins it had never seen. With one vote per day instead of per coin the average
  next-day gain is about zero: a few big rebound days carry the result.

**Check on unseen coins.** The two tags were re-measured on the next 150 Binance perps by
volume (26,897 quiet coin-days, none used to find the rule). Mover next day: any quiet
coin 33% / 33%, volume building 39% / 41%, building in the top 30% of the range
45% / 52%. Strong mover next day: 3.2% / 2.8%, 8.5% / 7.3%, 12.2% / 13.8%.

**Limits:** only coins liquid today (survivorship), Binance only, open interest and
funding not tested (no deep history).

## Goals
- Show, on the Movers tab, the quiet coins that carry the movers' shared traits.
- State the measured odds honestly wherever the tags are explained.
- Keep a command that re-runs the check, so the claim can be re-verified later and on
  another exchange.

## Non-goals
- No entry signal, no direction, no stop or targets for these coins.
- No squeeze / coiled tags. No intraday early detection. No bounce tag (the lead above).
- No change to the divergence scan's answers or scores.

## Anti-goal
A row that reads like "this will pump" or like a Yes. More than half the flagged coins
are not movers the next day, and the direction is unknown.

## Approaches considered
- A. Backtest first, build only what survives. **Chosen**: it is why this is two tags
  and not a signal.
- B. Build a coiled list with guessed rules and backtest after. Would have shipped rules
  the backtest then rejected.
- C. A trained model on many features. Overfits at this sample size and cannot explain a row.

## Design (my calls unless marked "owner")
- Owner: a BUILDING tag and filter on the Movers tab, each row showing its 7-day high
  and low, the measured odds in the tooltip, no entry signals. Owner also asked to use
  what movers have in common; the second tag below is that.
- `vol3_mult` = mean traded value of the last 3 completed days / mean of the last 20
  completed days (both windows end on the last completed day).
  `pos_in_20d` = where the last completed close sits in the high-low range of the last
  20 completed days, 0 to 100.
- A coin that does not qualify as a mover gets exactly one of:
  - `BUILDING AT HIGHS` when `vol3_mult >= MOVER_BUILD_MULT` (1.3) and
    `pos_in_20d >= MOVER_BUILD_POS` (70);
  - `BUILDING` when only the volume condition holds.
  Core tier only: thin coins were not in the backtest.
- `analyse_mover` returns both numbers; `classify_mover` adds the flag. Its `qualifies`
  result keeps its meaning (is a mover).
- Movers scan: a non-mover with either tag is kept as a row and no longer counts as
  "quiet". Scan meta gains a `building` count.
- Page: a new "Building" filter tab. All, Top 4 and the other tabs keep showing movers
  only, so today's ranking is unchanged. In the Building tab, BUILDING AT HIGHS rows come
  first, then by `vol3_mult`, highest first, under one notice line with the measured odds
  and "no direction, not an entry signal". The header count says "N movers, M building".
  The existing 7D column already shows the levels.
- The tags also appear as context tags on divergence rows (they come through
  `pair_context`), in the mover tag family. They never change an answer.
- Text kept truthful: `TIP`, `TAG_GROUPS`, the Method page movers rule, the audit line,
  README.
- Backtest command `--backtest-building`: prints, for all quiet days, BUILDING (either
  tag) and BUILDING AT HIGHS, the share followed next day by a mover day and by a strong
  mover day, earlier 70% next to later 30%. It replays the same `analyse_mover` /
  `classify_mover` the live scan uses, on completed daily bars with no lookahead.
  Binance and Bybit only (their candle volume is in coins; OKX's is in contracts).

## Left to the builder
Exact wording of the notice and tooltips, CSS for the notice line.
