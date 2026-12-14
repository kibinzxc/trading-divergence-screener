# Pattern scanner: flags, triangles, diagonal lines (design)

## Intent and why
The screener already finds MACD divergences and draws them on a chart. The owner wants
the same for chart setups: a list of coins currently in a flag, a triangle, or at a
diagonal resistance / support line, each with a chart that has the lines drawn on it.

The BUILDING work (2026-12-14) found that coiled coins stay quiet and that trading a
range break earned about nothing. A triangle is a coiled coin, so nothing here is
assumed to work. The owner agreed: backtest each pattern first, then decide what gets
a row.

## Goals
- Detect four setups on 4H and 1H from completed candles: flag, triangle, diagonal
  resistance, diagonal support, each in its bullish and bearish (mirror) form.
- Draw each detection on a price chart exactly as it stood when it was captured.
- Measure what happens after each pattern, earlier 70% of the history next to the
  later 30%, before any of it appears on the page.
- Let the owner check the detections on real coins by eye.

## Non-goals
- No "Now" view, no live price line, no facts about what price did afterwards. The
  chart ends on the capture candle (owner's decision).
- No Yes / No answer, no quality score, no grade for patterns.
- No other patterns (head and shoulders, wedges, double tops, horizontal levels).
- No change to the divergence scan, its rows, scores or chart.
- No change to the Movers or Calendar tabs.

## Anti-goals
- A row that reads like an entry signal when the backtest did not support one.
- A line that moves, appears or disappears when the same candles are scanned again.
- Lines that a person would not draw: through candle bodies, or touching only twice.

## Constraints
- One Python file, `macd_divergence_screener_v5.py`; Flask, ccxt, pandas, numpy,
  matplotlib. No new dependency.
- Only completed candles. `drop_forming_candle` already does this.
- One detection function used by the live scan and by the replay, as
  `detect_wave_divergence` is today.
- The replay sees `df.iloc[:i + 1]` at bar i and nothing later.
- Tests are `unittest` files under `tests/`, with synthetic frames (`tests/helpers.py`).

## Approaches considered
- **A. Backtest first, then build the tab from what survives. Chosen.** Detectors, the
  frozen chart and a replay command come first. The owner sees the numbers and real
  examples, then decides which patterns get rows. It is how BUILDING was done, and that
  work is why it ended as two tags and not a signal.
- B. Build the tab with all four patterns now and backtest afterwards. Faster to a
  screen, but it puts rules on the page that the backtest may then reject.
- C. Add the patterns only as tags on divergence rows. Smallest, but a coin with a
  pattern and no divergence would never be listed, and there would be no drawing.

## Two phases
**Phase 1 (this plan): detect, draw, measure.** Ends with a results table and a page of
real examples. Nothing is added to the screener's page.

**Phase 2 (planned after the owner has seen phase 1): the Patterns tab.** Outlined at the
end so phase 1 builds what it will need. Which patterns it shows, and with what wording,
is decided from the phase 1 numbers.

## Phase 1 design

### Shared rules
The picture the owner checked: https://claude.ai/artifact/Ak9gvAtkpAnvUcGPzjkjbG
All numbers below are constants in one `PATTERN` dict, starting values not yet run on
real candles.

- **Swing points.** `find_pivots(high, 5, 5)` highs and `find_pivots(low, 5, 5)` lows.
  A pivot needs 5 closed candles after it, so it never moves.
- **Lines** go through wick extremes of swing points (highs for an upper line, lows for
  a lower line), defined by two of them.
- **Touch:** a swing point within `0.3 x ATR` of the line (ATR 14 at that bar).
- **Clean:** between the first and last touch no candle closes beyond the line by more
  than `0.3 x ATR`.
- **Look-back:** the last 150 candles.
- **States**, judged on the last completed candle:
  - `broke out`: a close beyond the line by more than `0.3 x ATR` within the last 3
    candles, and none before that since the last touch.
  - `at the line`: the last close is within `0.5 x ATR` of the line, not broken.
  - `near the line`: diagonals only, the last close farther than that but within
    `1.5 x ATR` (`watch_atr`) on the unbroken side; side and stop as for `at the line`.
  - `forming`: flags and triangles only, price inside the pattern.
- **Side:** bullish when the expected or actual break is upward, bearish when downward.

### The four patterns (bullish form; bearish is the mirror)
- **Diagonal resistance.** A falling line with at least 3 touching swing highs, first to
  last touch at least 30 candles apart, clean. Reported `at the line` (bearish: a
  rejection is expected) or `broke out` (bullish).
- **Diagonal support.** A rising line with at least 3 touching swing lows, same span and
  clean rule. `at the line` (bullish) or `broke out` downward (bearish).
  Falling (rising) means by more than `1 x ATR` (`line_flat_atr`) from the first touch to
  the last candle, judged over the whole line as for a triangle's flat side.
- **Triangle.** An upper line through at least 2 swing highs and a lower line through at
  least 2 swing lows, at least 5 touches in total. The upper line falls or is flat, the
  lower line rises or is flat, and they are not both flat, so they meet ahead of price
  (the apex). Two lines sloping the same way are a wedge and are not reported. Reported while the last candle is
  between 50% and 90% of the way from the first touch to the apex. `forming` has no side;
  `broke out` takes the side of the break. A line is flat when it moves at most `1 x ATR`
  from its first touch to the last candle (judged over the whole line, not per candle).
  Sub-tag: ASCENDING (upper line flat), DESCENDING (lower line flat), else SYMMETRICAL.
- **Bull flag.** Pole: a rise of at least `3 x ATR` in 10 candles or fewer, measured low
  to high. Flag: the 5 to 30 candles after the pole's high stay between two lines that
  slope down or flat, each touched at least twice, the two slopes within 25% of each
  other (parallel), and the lowest low gives back no more than 50% of the pole. Average
  volume in the flag below average volume in the pole. `forming` or `broke out` (close
  above the upper line), both bullish.
  My call: a flag is too short for 5/5 pivots, so flag touches use 2/2 pivots.

When several lines qualify for one pattern on one frame, keep one: most touches, then
longest span, then most recent last touch.

**What stays fixed (my call).** A line is identified by its anchor pair: its two earliest
touching swing points. Its two anchors never change; later swing points can only add
touches to it. "No repaint" means two things: the same candles always give the same
answer, and a line reported on one scan keeps its anchors on the next for as long as it
still qualifies. A line stops being reported when it breaks and the break is more than
3 candles old, or when its first anchor leaves the 150-candle look-back.
Superseded: lines with the same touches are one line, anchored on the pair farthest apart,
because the earliest pair can be too flat to reach a later touch; anchors may move, the
touch list of an unbroken line only grows.

### What a detection is
`detect_patterns(df, rules=PATTERN)` returns a list of dicts, one per pattern found on
the last candle of `df`:
`kind` (`flag` / `triangle` / `resistance` / `support`), `side`, `state`, `sub`
(triangle type or None), `lines` (each `(bar1, price1, bar2, price2)`), `touches`
(`(bar, price)`), `pole` (flag only, `(bar1, price1, bar2, price2)`), `break_level`
(the line's price on the last candle; two for a forming triangle), `stop_ref`, and
`captured_bar`.
- `stop_ref`: the far side of the pattern, `0.25 x ATR` beyond it (the buffer the
  divergence stop uses). Flag: the flag's lowest low. Triangle: the opposite line at
  the last candle. Broken diagonal: the last swing low before the break (high for
  bearish). `at the line`: `0.5 x ATR` beyond the line in total (no extra buffer).
- Minimum risk (my call): when the entry is closer than `0.5 x ATR` to `stop_ref`, the
  stop is moved out to `0.5 x ATR` from the entry, in the replay and on the chart.
  Without it a close sitting on the line would be stopped by ordinary noise.
- Bar positions are converted to millisecond timestamps when a detection is saved, as
  the divergence signal does (`place_signal` finds bars by time).

### The chart, frozen at capture
`pattern_figure(df, pat, narrow=False)` and a PNG wrapper, next to `chart_figure`.
- One price panel, no MACD panel. (Later: a same-timeframe divergence adds the MACD panel
  and its A-to-B line; see `2026-12-14-patterns-order-and-scan-chips-design.md`.) Candles drawn the way `chart_figure` draws them; pull
  that candle block into a small shared helper so there is one copy.
- Starts 15 candles before the first touch (before the pole's start for a flag), ends on
  the capture candle. Nothing after it is ever drawn.
- The pattern lines solid, extended dashed 8 candles past the capture candle (to the
  apex for a triangle), a ring on every touch, the flag's pole shaded, the break level
  and the stop reference as labelled horizontal lines.
- Same colours and Philippine time axis as the divergence chart. Title:
  `SOL 4H bull flag, forming, captured Dec 14, 4:00 PM PHT`.
- My call: candles are fetched when the chart is asked for (as today) and cut at the
  capture time. Saving candles with each scan was the alternative: more to store, and
  exchange history does not change.

### The replay: `--backtest-patterns`
A command beside `--backtest` and `--backtest-building`, taking the same `--exchange`,
`--pairs` (default 150) and `--symbols`.
- Fetch `BT_BARS` of 4H and 1H per pair, as `run_backtest` does. Replay from bar
  `MIN_HISTORY - 1` to `BT_TIME_EXIT[tf]` bars before the end.
- A detection is recorded once, the first bar it appears with a given
  `(kind, side, state, anchor pair)`. A later line of the same kind and side that shares
  a touch with one already recorded in that state is the same structure and is skipped,
  so one pattern is never counted or traded twice.
- **Trade test**, for every detection with a side (`broke out`, `at the line`, forming
  flags): enter at that bar's close with `BT_SLIP`, stop at `stop_ref`, and
  `trade_result` at 1R and 2R with the existing fees and time exit.
- **Resolution test**, for `forming` detections: within `BT_TIME_EXIT[tf]` bars, did it
  break in the expected direction, the other direction, or neither (a forming triangle
  has no expected direction: report up / down / neither).
- **Baseline:** the same trade test entered on every 20th replayed bar, long and short,
  with a `1 x ATR` stop. A pattern has to beat this, not zero.
- Printed per pattern, state, side and timeframe: n, win rate at 1R and 2R, average R at
  1R and 2R, earlier 70% next to later 30% (split by record time, as
  `run_building_backtest` does). Fewer than `BT_MIN_N` is "insufficient".
- `--samples N` also writes N randomly chosen detections per pattern as chart PNGs into
  a folder, for the owner's check. Seeded, so a rerun gives the same ones.
- Known gaps are printed, as the other backtests do: survivorship, no thin-coin filters.
- The detector is called once per replayed bar (about 450,000 times for 150 pairs), so
  it must work on the last 150 candles only and reuse pivots; a full run should finish
  in minutes, not hours.

### How phase 1 ends
1. Run `--backtest-patterns --pairs 150 --samples 6` on Binance and save the output
   under `docs/superpowers/backtests/`.
2. Rerun on the next 150 pairs by volume (coins the rules were not tuned on).
3. Publish a page for the owner: the results table in plain words and the sample charts.
4. The owner decides which patterns go to phase 2. If tuning is wanted, it is done on
   the earlier 70% only and the later 30% is read once.

### Tests
- A synthetic frame per pattern (the shapes on the sketch page) is detected, with the
  expected lines, touches and state.
- A frame with no pattern returns nothing; a line touched only twice is not a diagonal.
- No lookahead and no repaint: a line detected on `df.iloc[:i + 1]` has the same two
  anchors when later candles are appended, up to the candle that breaks it, and the
  same slice always returns the same detections.
- Two lines sloping the same way (a wedge) are not a triangle.
- The chart's last drawn candle is the capture candle.
- The replay records each detection once.

## Also: sample charts on the Tags page (small, independent, ships first)
The owner asked for a sample chart beside the tags, BUILDING and BUILDING AT HIGHS
first, to understand what each means. Both are already on the Tags page as text.
The two samples the owner was shown are on the sketch page linked above.
- A small example chart sits beside the meaning of every tag that describes a chart
  shape (my call on which): the nine mover tags, TRIPLE, W-PATTERN, ZERO-LINE CROSS, and
  NEW LONGS, NEW SHORTS, SHORT COVERING, CAPITULATION. Other tags stay text.
- Drawn in the page's own script as inline SVG from fixed made-up numbers; no request,
  no image file. Each is captioned as an example.
- Mover tags: daily candles over daily volume bars, with the thing the tag measures
  marked (the 20-day volume average and the 1.3x line, the 20-day or 7-day range, the
  band the close sits in). The numbers drawn must satisfy the tag's real threshold
  constants, which the page already receives (`TH`).
- Divergence tags: a price line over a MACD line with the troughs marked.
- Open-interest tags: a price line over an open-interest line, 7 days.
- The Tags page keeps its wording; only the layout of a rule row grows to hold the chart,
  stacking under the text on a phone.
- Test: every tag in the list above has a sample on the Tags page, and no other tag does.

## Phase 2 design: the Patterns tab (context only)
The owner saw the phase 1 numbers (no pattern beat same-side random entries dependably)
and chose a tab that shows the setups as context, to judge by eye. Plan:
`docs/superpowers/plans/2026-12-14-patterns-tab.md`.
- Before the tab: a triangle line counts as flat only when it moves at most
  `line_flat_atr` (1.0) x ATR over its whole drawn length, because the per-candle rule let
  wedges through as ascending / descending triangles. The backtest is rerun after it.
- A "Patterns" tab beside Movers and Calendar. The scan runs `detect_patterns` on the 4H
  and 1H frames it already fetches, for coins passing the $70M / week gate. All four
  patterns are shown.
- One row per detection: coin, TF, pattern, state, touches, captured time. Clicking a row
  opens the frozen chart (ends on the capture candle; the line's price is labelled).
- No entry, stop, target, verdict or odds anywhere on the tab or its chart (builder's
  call, from the numbers). The tab says so in one sentence.
- Each pattern name gets a Tags page entry with a sample chart, like the others.
- Not built: pattern names as tags on divergence rows; tracking a pattern across scans.

## Left to the builder
- The line search itself (which pivot pairs to try, how to keep it fast).
- Exact label placement on the chart, and file names of the sample PNGs.
- The layout of the printed table.
