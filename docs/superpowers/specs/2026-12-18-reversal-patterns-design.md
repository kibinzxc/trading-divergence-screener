# Reversal patterns: double top / bottom, head and shoulders, wedges (design)

## Intent
The owner wants the screener to find more of the chart patterns they trade on 1H. Of the list
discussed on 2026-12-18 they picked the three pairs with a clear line to break and a clear stop:
double top / bottom, head and shoulders (and the inverse), rising / falling wedge. They were
expected in the three-timeframes build; the design there deferred them, which was not said
plainly in the conversation. This builds them now.

## Goals
- Detect the three pairs on 4H and 1H, from completed candles, in the same pass and the same
  `detect_patterns` the flags, triangles and diagonal lines use, so the live scan, the Patterns tab,
  Watch rows, `+ PATTERN`, the frozen pattern chart and `--backtest-patterns` all get them.
- Each is drawn on the pattern chart and has a sample on the Tags page, like the others.
- Before merge, the owner checks 10-20 real detections by eye (charts from recent coins).

## Non-goals
- No other pattern types (triple top / bottom, pennant, rectangle, channel, rounding, cup and handle,
  broadening, diamond).
- No change to the answer rules: patterns stay context only; a breakout with the 4H trend is a Watch
  row, never a Yes. No entry, stop or target shown.
- No change to the existing three detectors.

## Approaches
- **New detectors inside `detect_patterns`, sharing its swing points, ATR units, break rule and
  output shape (chosen).** Everything downstream already handles a detection dict.
- A separate pass with its own output: duplicates the break / state / chart plumbing for no gain.
- Rules from the 2026-12-18 test script as they were: they were rough (no "forming" state, no
  freshness, a 5-candle break window); kept as the starting point, tidied to the house rules below.

## Shared rules (from `PATTERN`, all distances in ATR at the last candle)
- Swing points: the 5/5 highs and lows `detect_patterns` already finds, last `lookback` (150) candles.
- Break: a close beyond the line by more than `touch_atr` (0.3) ATR, on one of the last
  `break_bars` (3) candles, with the last close still beyond it (as `_break_bar` and the diagonals).
- States: `forming` (complete shape, line not broken; price between the line and the extreme) and
  `broke out`. A pattern broken more than `break_bars` candles ago is dead and not reported.
- Side: the side of the expected break. Double top, head and shoulders, rising wedge: bearish.
  Double bottom, inverse head and shoulders, falling wedge: bullish. A wedge broken the other way
  is not reported.
- `stop_ref` as the existing detectors do (beyond the pattern, `stop_atr` 0.25 buffer, `min_risk_atr`).

## The patterns (bullish form; bearish is the mirror on highs)
- **Double bottom** (`kind: "double"`, sub `BOTTOM` / `TOP`): two swing lows, 10-100 candles apart,
  within 0.3 ATR of each other (equal lows; was 1.0, the owner found 1 ATR apart too loose on real charts), with no lower low between them or after the second; the neckline is
  the highest high between them and sits at least 2.5 ATR above the lower low. The line is the
  horizontal neckline from the first low to the last candle; the touches are the two lows.
  Stop: the lower low.
  Added after the owner's check: the break, or the last candle while forming, at most `dbl_recent` 30
  candles after the second low (forming doubles were on about a quarter of all candles).
- **Inverse head and shoulders** (`kind: "head_shoulders"`, sub `INVERSE` / None): three consecutive
  swing lows left shoulder, head, right shoulder within 120 candles; the head at least 1.0 ATR below
  both shoulders; the shoulders within 1.5 ATR of each other; the right-shoulder leg 0.4-2.5x the
  left-shoulder leg in candles; nothing lower than the head since the left shoulder. The neckline runs
  through the highest high between left shoulder and head and the highest high between head and right
  shoulder, extended to the last candle. Touches: the three lows and the two neckline highs.
  Stop: the right shoulder.
  Added after the owner's check (only 1 of 8 real examples looked right): the head must also show in
  the candle bodies (the body of the head candle or a neighbour beyond both shoulders' bodies by 1 ATR);
  each shoulder at least `hs_head_share` 0.55 of the head-to-neckline height from the head; the
  neckline's rise or fall between its two points at most `hs_neck_tilt` 0.4 of that height.
  Then, after the second check: any close since the right shoulder past that shoulder ends the pattern
  (it once broke out two weeks after being invalidated), and the break or last candle comes no more
  candles after the right shoulder than there are between the shoulders.
- **Falling wedge** (`kind: "wedge"`, sub `FALLING` / `RISING`): an upper and a lower line from the
  same fitted lines the triangle uses, both falling by more than `line_flat_atr` (1.0) over their
  length, converging, at least `tri_min_touches` (5) touches in all, overlapping in time, and the
  last (or break) candle 50-90% of the way from the first touch to the apex (`tri_window`). Breaks
  up through the upper line. Stop: the lower line at the last candle (forming) or the last swing low
  before the break (broke out). A rising wedge is the mirror and breaks down.
- When several qualify for one kind and side on one frame, keep one: most recent break, then most
  touches, then most recent last touch.

## Page and docs
- `pattern_name`: "Double bottom", "Double top", "Head and shoulders", "Inverse head and shoulders",
  "Falling wedge", "Rising wedge".
- Patterns tab: filters gain **Doubles**, **H&S** and **Wedges**; the order and Now column work as
  for the others. Watch rows and `+ PATTERN` need no change.
- Tags page: a "Chart patterns" entry per new kind (DOUBLE TOP / BOTTOM, HEAD AND SHOULDERS, WEDGE)
  with a drawn sample that meets the rules above, as the existing samples do.
- Pattern chart: the neckline or the two wedge lines, the touches ringed, as for the others.
- README: the Patterns paragraph lists the new kinds.

## Tests
- A synthetic frame per pattern and side is detected with the expected lines, touches, state and side
  (`tests/helpers.zigzag_df`).
- Near misses are not: lows 1.5 ATR apart, a lower low between the two, a head only 0.5 ATR below the
  shoulders, a wedge whose lines diverge, a rising wedge broken upward.
- No lookahead or repaint: the same slice gives the same result; a detection keeps its anchors as
  candles are added until it breaks.
- A breakout older than 3 candles is not reported.
- The Tags samples meet the detector rules.

## The owner's check before merge
Run the scan (or `--backtest-patterns --samples`) on recent Binance coins and put 10-20 detections of
the new kinds, both sides, on a page for the owner. Rules are tuned only if they say a drawing is wrong.

## Left to the builder
How the new detectors share the fitted lines and swing points; sample-chart numbers; label placement.
