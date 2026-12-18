# Three timeframes: 4H direction, 1H setup, 15m entry (design)

## Intent and why
The owner trades with one job per timeframe and wants the screener to work the same way,
so that a Yes means something closer to how they actually take a trade:

- **4H is for direction.** It says which side may be traded. It never gives an entry.
- **1H is for the setup.** A divergence or a chart pattern on 1H is the setup.
- **15m is for entry.** It answers "should I enter now or not": for a short the 15m MACD
  must already be bearish or almost bearish (a death cross about 1 to 3 candles away);
  for a long, the mirror.

The owner's stated goal is a higher win rate on the rows the screener answers Yes. The
owner judges every setup themselves; the screener's job is to put the right candidates in
front of them with these three checks already done.

Today 4H and 1H are equal setup timeframes, either can answer Yes, and the 4H only adds 10
score points to a 1H signal. 15m only matters while a signal bar is still forming.

## What the tests showed (2026-12-18)
Full output: `docs/superpowers/backtests/2026-12-18-three-timeframes-binance.txt`
(119 most liquid Binance perps, about 180 days to 2026-12-15, entries on 15m candles).

- **Direction.** Of three 4H rules, only the trend held up: the coin's last completed 4H
  close above its 4H 200 EMA (long) or below it (short). 1H divergences with the trend won
  56.1% at 1R (+0.14R at 2R after fees, n 560) against 47.6% (-0.13R) against it. MACD
  momentum (line rising / falling) and swing structure (higher highs and higher lows) did
  not separate winners from losers. The trend's gain is mostly in the later 30% of the
  period (from 2026-10-23); in the earlier 70% it was +0.07R, within luck.
- **Setup.** With the 4H trend: 1H divergence 56.1% (22 a week across 119 coins), 1H
  pattern break 51.9% (+0.04R, about 540 a week counting three rough new pattern types, about
  240 a week for the screener's existing three), a divergence and a pattern together 55.1%. No
  single pattern type stood out (51% to 54%, all within luck). Requiring both did not beat a
  divergence alone.
- **15m entry.** At the moment a 1H divergence appears the 15m MACD is already on its side
  in 538 of 560 cases, so the rule rarely changes anything there. Looked at 2h, 4h or 8h
  later with the setup still live, trades with the 15m already on side won 53.7%, against
  54.9% with it still against: no difference beyond luck. "Almost" (gap shrinking two
  candles running and crossing within 3 at that pace) really crossed within 4 candles 70%
  of the time (76% for "within 2").
  So the 15m check is kept for what the owner wants it for, timing the click, not because
  it was shown to raise the win rate.

## Goals
- A 1H divergence answers Yes only when the 4H trend agrees and the 15m MACD is on its side
  or almost; every other rule of today's answer stays.
- 1H chart-pattern breakouts that agree with the 4H trend are listed on the Scan tab as
  **Watch** rows with the same 4H and 15m checks shown, for the owner to judge by eye.
  They never answer Yes.
- A 1H divergence with a same-side 1H pattern is marked and listed first among its answer.
- The 15m state is shown both as the scan saw it and, when a row is opened, as it is now.

## Non-goals
- No new pattern types. Head and shoulders, double top / bottom and wedges come after this,
  as their own piece of work, after the owner has checked real examples (the test used rough
  rules written only for it).
- No change to pattern detection, the Patterns tab, the Movers tab or the calendar.
- No change to the backtest commands or their reports.
- No change to divergence detection, scoring or grading, or to freshness, the macro window,
  the thin-coin filters, the cross-exchange merge or the BTC regime tag itself.
- No alerts.

## Anti-goals
- A Yes that ignores the 4H trend or the 15m state.
- Pattern rows that push divergence rows down or out of sight (about 5 per scan expected,
  never above the divergences).
- A pattern row that shows an entry, stop or target: patterns stay context only, as the
  Patterns tab already says.
- A 15m state on the opened row that silently overrides the scan's answer. The pill stays
  the scan's, as it does today for the Now view; the row says when the 15m has changed.

## Constraints
- One file, `macd_divergence_screener_v5.py`, page in its raw `HTML` string. Flask, ccxt,
  pandas, numpy, matplotlib; no new dependency.
- Completed candles only (`drop_forming_candle`), Philippine time on the page.
- TDD with `unittest` under `tests/` (430 pass today). One commit per task, no Claude
  attribution lines in commits or PRs.
- The page, tooltips (`TIP`), the Tags page (`TAG_GROUPS`), the Method page and README must
  stay true to the new rules. Saved row shape changes, so `STATE_VERSION` goes 5 -> 6.

## Approaches considered
Direction (4H), chosen from the test: **trend by the 200 EMA**. Momentum and structure were
the other two; neither helped.

Setup (1H), the owner chose between:
1. **Divergence can answer Yes; patterns are Watch rows. Chosen.** Keeps a Yes to about 3
   a day and still lists the patterns, which the owner wants to judge themselves.
2. Either can answer Yes. Closest to "either", but about 77 pattern rows a day at a 51.9%
   win rate would bury the divergences.
3. Divergence only, patterns stay in their tab. Cleanest list, but drops the "either" the
   owner asked for.
(Requiring both was the owner's first pick; they withdrew it: "I don't want it that strict".)

15m (entry): the screener's existing trigger (MACD cross plus a close beyond the last swing)
was tested first and was worse than entering at the 1H close. The owner's rule is a state,
not an event: already on side, or almost. Chosen.

## The design

### 4H direction
- `trend4h(df4, at)`: +1 when the last 4H candle completed by `at` closed above its 200 EMA,
  -1 below, None when the 4H frame is missing or too short for a settled 200 EMA
  (`MIN_HISTORY`). Agrees = sign matches the side.
- Read at scan time on the last completed 4H candle (the scan already fetches 4H).
- Builder's call where it lives; it is one comparison on columns `with_indicators` already makes.

### 15m entry state
- `m15_state(df15, side)` on completed 15m candles, gap `g = k * (macd - signal)` (k = 1
  long, -1 short):
  - **on side**: g > 0 on the last candle.
  - **almost**: g <= 0, the gap grew on each of the last two candles, and at the last
    candle's pace it closes within 3 candles (`-g <= 3 * (g[-1] - g[-2])`).
  - **against**: otherwise. None when there is no usable 15m frame.
  Constants: `M15_ALMOST_BARS = 3`.
- The scan already fetches 15m for any pair with a fresh signal (`LTF_BARS_15M`); pattern
  Watch rows need it too, so the 15m fetch also runs for a pair with a with-trend 1H pattern
  breakout. A failed fetch leaves the state None.

### The answer for a divergence row (`entry_verdict`)
First matching rule wins. Unchanged rules keep their wording; new or changed ones in bold.
- No: stop hit; ran 1R; replaced by a newer opposite signal; grade C; past the fresh window
  with price moved away.
- Not yet: past the fresh window, price still at the signal (watch only).
- **Not yet (watch only): a 4H signal.** "4H sets the direction here; a setup needs a 1H
  divergence." A 4H divergence never answers Yes. It replaces nothing else on its row: a row
  with 1H and 4H takes its answer from 1H as today's "better answer wins" already does.
- **Not yet (watch only): against the 4H trend.** "Price is below (above) its 4H 200 EMA,
  so the 4H says no longs (shorts)." Replaces today's "counter trend needs grade A" rule. Unknown
  4H trend does not block; the reason and the check chip say it was not checked.
- Not yet: price more than 2% past the signal; a USD blocker in its window; a forming signal
  bar with no lower-timeframe trigger.
- **Not yet: 15m against.** "The 15m MACD is still bullish (bearish). Enter when it turns
  or is within 3 candles of crossing."
- Yes (early): a forming signal bar with the lower-timeframe trigger (today's rule);
  **or the 15m is almost on side**: "Yes (early). The 15m MACD is about to cross ..."
- Yes (confirmed): everything passes and the 15m is on side, or the 15m could not be checked
  (said in the reason; not a block).
The answer chips get a 4H trend chip and a 15m chip.

### Pattern Watch rows
- Source: the 1H detections the scan already makes (`detect_patterns` on the 1H frame), in
  state `broke out` with a side, whose side agrees with the 4H trend. 4H patterns, and 1H
  patterns in other states or against the trend, stay on the Patterns tab only.
- Verdict `watch`, pill **Watch**, reason: "Watch. 1H {pattern name} broke {up / down} at
  {break time}, with the 4H trend. Context only: no entry, stop or target." plus the 15m state
  in plain words. No grade, entry, stop, 7d OI cells show a dash. Never a Yes.
- One Watch row per coin and side. When that coin and side also has a **1H divergence row
  answering Yes or Not yet**, no Watch row is made: that row carries the pattern (next
  section). A 4H-only divergence row or a 1H row answering No does not stop the Watch row,
  so a live breakout is never hidden behind a row that cannot be a Yes or is folded away.
  (My call.)
- A coin whose only finding is a Watch row goes through the same per-coin filters as a
  divergence coin: `pair_context` and `oi_too_thin` run for it (one daily OI fetch, for
  about 5 coins a scan), so a coin too thin for a divergence row is too thin for a Watch row.
  The other-exchange confirmation (`confirm()` / `venue_tags`) is for divergences and is not
  run for Watch rows; `NOT ON BINANCE` still applies. (My call.)
- Clicking a Watch row opens it in place on the Scan tab like any other row: the answer strip
  (Watch, the 4H trend chip, the 15m chip), the pattern's chart from `/pattern_chart`, and
  "15m now" (next sections). It does not switch to the Patterns tab; the row's pattern chip
  still does. `openKey` / the opened-row code must handle a row with no `signals`. (My call.)
- Order: Yes, Not yet, Watch, No. Filters: All / Live / Bullish / Bearish include Watch
  rows; 4H+1H, 4H only and 1H only are divergence filters and do not; a new **Patterns**
  filter lists only Watch rows. The brief cards never show a Watch row.

### Divergence and pattern together
- A row with a 1H divergence (whatever its answer) whose coin has a same-side 1H pattern
  breakout (any trend) from the same scan gets the tag `+ PATTERN` beside today's pattern
  chip, and sorts first within its answer group. It does not change the answer. A 4H-only
  row does not get it (4H is direction only).

### When a row is opened
- The opened row, divergence or Watch, fetches 15m candles from the row's exchange
  (completed candles, the same 60-second reuse as the chart) and shows "15m now: on side /
  almost / against", next to what the scan saw. When they differ the row says so in one line;
  the pill stays the scan's.
- It is its own small route taking pair, exchange and side (`/chart_facts` needs a divergence
  signal, which a Watch row does not have). (My call.)

### The Scan table and the short text (added after the mockup)
The owner saw the mockup (https://claude.ai/artifact/QBTToNthGZkX3oeuu75RWG) and asked for
both of these, to "remove the unnecessary sentences so we can maximize and use full info".
- Two new columns after Answer: **4H trend** (`✓ Up` / `✓ Down` when it agrees, `× Up` /
  `× Down` when it is against the row, `–` unknown) and **15m MACD** (`✓ On side`,
  `… Almost`, `× Against`, `–` unknown or a 4H-only row). On a phone they stack with the
  others, as the row does today. The table's existing columns stay.
- Every answer reason becomes one short line; the full sentence moves into the pill's tooltip,
  so nothing is lost. Each case's wording is on the mockup's second board, for example
  "No. Already ran 1.2R.", "Not yet. CPI m/m in 3h.", "Not yet. 15m MACD still bearish.",
  "Yes. All checks pass. Risk 1.8% to 183.90.". The row shows the short line under the pill;
  the opened row shows it next to the pill.
- The opened row's "In plain words" line under the answer chips is removed (the chips say it);
  the levels strip loses its small hint lines ("get out here if wrong", ...), which move into
  the tooltips. The context cards, setup steps, score card, tags and glossary stay.
- The brief keeps its cards and becomes one heading ("3 Yes · 3 Not yet · 2 Watch") and one
  line (BTC 4H state, the next USD print, the three-timeframe rule).
- `entry_verdict` returns both: `short` (the one line) and `reason` (the full sentence as
  today, adapted to the new rules), so today's callers and tests of `reason` keep working.

### The stop of a 1H divergence (added after the mockup)
The owner: "don't make the stop too far, put it where the recent 1H [swing] is, for
invalidation". No cap on the stop's distance (the owner declined one).
- For a 1H divergence the stop sits beyond the **most recent 1H swing high** (short) or
  **swing low** (long) that is: at or after B's price bar, a swing by 3 candles on each side
  (`find_pivots(.., 3, 3)`, as `ltf_trigger` uses), confirmed by the signal bar (its third
  candle after the swing is at or before the signal bar, so later scans never move it), and
  beyond the signal price. Buffer as today: `STOP_ATR` (0.25) x ATR at that swing bar.
  No such swing: B, exactly as today. New constant `STOP_SWING = 3`.
- In `_mk` for `tf == "1h"` only, so the live scan, `evaluate_status`, the levels, the chart
  and `--backtest` all use the same stop. 4H rows keep B (they never give an entry).
- Measured (section 6 of the test file): it moves the stop on about 1 trade in 6, median
  distance 3.9% -> 3.8% of price, win rate at 1R 56.1% -> 55.2% (within luck). In a short
  divergence the latest higher high is usually B itself, which is why it moves so rarely.
- Tests: a swing after B and beyond the entry wins over B; a swing confirmed only after the
  signal bar is ignored; a swing on the wrong side of the entry is ignored; none -> B; a 4H
  signal keeps B.

### Page and docs
- Tags page: `+ PATTERN`; the Watch pill; the 4H trend and 15m chips explained.
- Method page and the Answer header tooltip: the new rules in order.
- README: the three timeframes, the new answer rules, Watch rows, the Patterns filter, and the
  test numbers above in two lines with the file name.

## Tests (at least)
- `trend4h` reads only 4H candles completed by `at`; None on a short frame.
- `m15_state`: on side, almost (exactly 3 candles at pace passes, 4 does not, one growing
  candle does not), against, mirrored for shorts, None without a frame.
- Verdict: against the 4H trend is Not yet watch-only even at grade A; a 4H-only row is
  Not yet; 15m against is Not yet; 15m almost is Yes (early); 15m None does not block; rule
  order is kept (a stop hit is still No before any of these).
- Watch rows: made only for 1H with-trend breakouts, never for a coin and side that has a
  divergence row, sorted after Not yet, shown by the Patterns filter and not by 4H only.
- `+ PATTERN` tag and its ordering.
- Saved state from version 5 is ignored.

## Left to the builder
- Where `trend4h` and `m15_state` live, and the opened row's 15m route.
- Exact reason wording beyond the sentences above, chip text, the Watch pill's colour.
- Task split and order in the plan.
