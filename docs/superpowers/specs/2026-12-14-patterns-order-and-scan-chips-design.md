# Patterns tab: order by freshness, and pattern chips on Scan rows (design)

## Intent and why
The Scan tab and the Patterns tab come from the same scan but do not point at each other,
so a coin with both a divergence and a chart pattern has to be noticed by eye across two
tabs. And the Patterns list gives no way to tell its rows apart: "Captured" is the scan's
last candle, so every 1H row shows one time and every 4H row another.

The owner wants the two tabs to stay separate, a link from a Scan row to its pattern, and
a Patterns order that puts what just happened first.

## Goals
- A Scan row shows that its coin has a chart pattern in the same scan, and one click
  opens that pattern's chart.
- Each Patterns row shows one fact about how fresh it is, and the list is ordered by it.
- A Patterns row shows whether the scan found a divergence on the same coin, and one
  click opens that Scan row.
- When a coin has a pattern and a divergence on the same timeframe, each chart draws
  both: the Scan chart shows the pattern's lines, the pattern chart shows the divergence.

## Non-goals
- No merged table. Scan and Patterns stay two tabs.
- No grade, tier, score or backtest result per pattern (the owner turned this down).
- No filter or sort by divergence on the Patterns tab.
- No change to the detection rules, to which patterns are reported, or to
  `--backtest-patterns` output (its sample charts stay pattern-only).
- Nothing is drawn across timeframes: a 4H divergence is not drawn on a 1H pattern chart,
  nor the reverse. The chip and the column still name it.
- The divergence's entry, stop and R lines are not added to the pattern chart, and the
  pattern's Break / Stop lines are not added to the Scan chart.

## Anti-goals
- A chip that changes, or seems to change, a Scan row's answer, score or levels.
- Any wording on the tab or the chip that reads as an entry signal. "Stop" and "Entry"
  still never appear on the Patterns tab.

## Approaches considered
- **A. Keep two tabs; chip on the Scan row; Patterns ordered by freshness. Chosen.** The
  owner picked it: it removes the cross-referencing without putting context-only rows
  beside Yes / No rows.
- B. One combined table. Rejected: most pattern coins have no divergence, so most rows
  would have empty answer, score and level columns, and a pattern beside a "Yes" reads
  as a signal the backtest did not support.
- C. Order the Patterns tab by a grade (backtest tiers, or how clean the drawing is).
  Rejected by the owner.

## Design

### The "Now" fact
Each detection carries one more fact, by state. It is computed in `detect_patterns`'s
helpers, where the numbers already exist, and saved by `pattern_row` in a JSON-safe form.

| State | Fact | Already computed as |
|---|---|---|
| broke out (line, triangle, flag) | the break candle | `j` from `_break_bar` (flags: their break candle) |
| at the line / near the line | distance from the last close to the line, as % of price | `gap` and `close[last]` in `_diagonal` |
| forming triangle | share of the way from the first touch to the tip | `(last - t0) / (apex - t0)` in `_triangle` |
| forming flag | candles since the pole ended | `last - h` in `_flags` |

The break candle is saved as its close time in ms, as `captured` is, so the page can
show it in Philippine time and count candles back from `captured`.

### The Patterns table
The "Captured" column becomes "Now". The scan time is shown once above the table.

```
Patterns — chart setups in the last scan            Scanned Dec 14, 3:00 PM PHT

Coin  TF  Pattern               State          Now                      Touches
SOL   1H  Diagonal support      broke out      this candle, 3:00 PM     4
ARB   4H  Symmetrical triangle  broke out      2 candles ago, 8:00 AM   6
XRP   1H  Diagonal resistance   at the line    0.2% away                3
ETH   1H  Diagonal resistance   near the line  1.1% away                5
OP    1H  Ascending triangle    forming        85% to the tip           5
BNB   4H  Bear flag             forming        6 candles                4
```

Order (`ptPick`), filters unchanged:
1. State, as today: broke out, at the line, near the line, forming.
2. Within broke out: the latest break candle first.
3. Within at the line and within near the line: the smallest distance first.
4. Within forming: triangles, furthest along first; then flags, fewest candles first
   (my call on triangles before flags).
5. Ties: coin A to Z.

The "State" header's tooltip stays; "Now" gets one that says what each state shows.
`captured` stays in the row and in the chart's address; it is only no longer a column.

### The chip on a Scan row
- When the last scan's patterns include the row's coin (same pair and exchange), the
  collapsed Scan row shows one chip, visible without opening the row, with the pattern's
  name, state and timeframe: `Diagonal support broke out 1H`. With several patterns for
  the coin, the chip is the first in the Patterns order and a `+N` follows it.
- The opened row's Tags card lists every pattern chip for the coin.
- Clicking a chip goes to the Patterns tab with the filter on All, that row open and
  scrolled into view. It does not open or close the Scan row. The chip is a button, so
  the keyboard reaches it.
- Patterns are not streamed; they are loaded when the scan ends (`loadPatterns()` in the
  scan's finish). The Scan rows are drawn again then, so chips appear at the end of a scan.
- The chip uses the existing tag style and the existing Tags texts (FLAG, TRIANGLE,
  DIAGONAL RESISTANCE, DIAGONAL SUPPORT) for its tooltip. It takes no part in the score,
  the answer, the filters or the sort.

### The divergence on a Patterns row
The owner asked for the link in this direction too: does the coin with this pattern also
have a divergence?
- A "Divergence" column after "Now". It is filled from the Scan rows the page already
  holds (same pair and exchange), so the server sends nothing new.
- It shows each divergence the scan found on that coin: side, timeframe and the Scan
  row's own answer for that timeframe, worded as the Scan tab words it, for example
  `Bearish 1H · Yes`. A coin with none shows a dash.
- My call: the answer is shown, because a divergence the scan answered "No" to would
  otherwise look like support for the pattern. It is the divergence's answer, under the
  "Divergence" heading, not a verdict on the pattern.
- My call: every timeframe's divergence is listed, the pattern's own timeframe first,
  not only a divergence on the pattern's timeframe.
- Clicking it goes to the Scan tab with that coin's row open and scrolled into view,
  the filter moved to All if the row would otherwise be hidden (as `setTab('all')`
  already does when a hidden row is opened). It does not open the pattern's chart.
- The tab's "Context only, not entry signals" sentence stays.

```
Coin  TF  Pattern               State        Now                    Divergence        Touches
SOL   1H  Diagonal support      broke out    this candle, 3:00 PM   Bearish 1H · Yes  4
ARB   4H  Symmetrical triangle  broke out    2 candles ago, 8:00 AM —                 6
XRP   1H  Diagonal resistance   at the line  0.2% away              Bearish 4H · No   3
```

### Both on both charts (same coin, exchange and timeframe)
The owner asked for this: the pattern visible on the Scan chart and the divergence
visible on the pattern chart. Both charts are already drawn on freshly fetched candles
with the saved detection placed by time (`place_signal`, `place_pattern`); each route
now also looks up the other kind in the last scan and places it the same way.

**The pattern on the Scan chart (`chart_figure`).**
- Drawn on the price panel: the pattern's lines (solid to the capture candle, dashed 8
  candles on, a triangle's stopping at its tip) and a ring on each touch, as
  `pattern_figure` draws them; that drawing is pulled into one shared helper. A flag's
  pole is shaded as there.
- Only the part inside the chart's own window is drawn. The window, the price scale's
  room for the A / B labels and the level lines do not change because of the pattern.
- A colour that is not the A-to-B line's amber, so the two are told apart, and the
  pattern is named in the note under the axis (`Diagonal support, broke out`).
- My call: on the "Now" view only. The "signal" view shows the chart as it stood on the
  signal bar, and the pattern was captured later, from candles that view does not show.
- My call: when the timeframe has several patterns, the first in the Patterns order is
  drawn, the same one the chip names. A triangle and a diagonal usually share a line, so
  drawing all of them would mostly draw one line twice.

**The divergence on the pattern chart (`pattern_figure`).**
- The chart gains the MACD panel under the price panel (the 3 : 2 split `chart_figure`
  uses), with the MACD and signal lines, the zero line and the crossover dots, and the
  A-to-B line with its A and B labels on both panels, drawn by the code `chart_figure`
  uses (shared helper, one copy).
- The window starts early enough to show wave A (10 candles before its start, as the
  Scan chart does) when that is before the pattern's own start. It still ends on the
  capture candle and nothing after it is drawn.
- My call: on a chart that shows both, the A-to-B line is amber and the pattern's lines
  are violet, on the Scan chart and the pattern chart alike. A pattern chart with no
  divergence keeps today's amber lines.
- The title adds the divergence's side (`..., bearish divergence A to B`). No grade,
  score or answer on the image; the "Divergence" column has the answer.
- A coin can have a bullish and a bearish Scan row; each one with a signal on this
  timeframe is drawn.
- Without a same-timeframe divergence the chart is exactly today's one-panel chart.

**When the other one cannot be placed** (its candles are not in the fetched frame, or the
scan has been replaced): the chart is drawn without it, as today. The extra drawing never
turns a working chart into an error.

### Tests
- `chart_figure` on the Now view with a pattern draws its lines and rings inside the
  view and keeps the same x-limits and level lines as without it; the signal view is
  unchanged.
- `pattern_figure` with a divergence has two panels, starts at or before wave A's start,
  and its last candle is still the capture candle; without one it has one panel.
- A pattern or signal that cannot be placed leaves the chart as it is today.
- A Patterns row whose coin has a Scan row shows its side, timeframe and answer; one
  without shows a dash; its click opens that Scan row.
- Each state's detection carries its fact (synthetic frames in `tests/test_patterns.py`),
  and `pattern_row` keeps it through JSON.
- `ptPick` order for a mixed list: the cases in the order rules above.
- `ptRow` shows the right "Now" text per state, break times in Philippine time; still no
  "Stop" / "Entry".
- The table head is Coin, TF, Pattern, State, Now, Divergence, Touches.
- A Scan row whose coin has a pattern shows the chip; one without does not; a coin with
  two shows the first and `+1`; the chip's click selects that pattern on the Patterns tab.
- Existing tests that name "Captured" as a column or the old order are updated.

## Left to the builder
- Field names for the fact in the detection and the row.
- Where exactly the chip sits in the collapsed row, on desktop and on a phone.
- The pattern's colour on the Scan chart, and how the phone render fits the second panel.
- The wording of the "Now" tooltip and of "this candle" / "1 candle ago".
