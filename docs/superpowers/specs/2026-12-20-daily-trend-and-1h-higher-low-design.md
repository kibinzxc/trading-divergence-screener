# Daily + 4H trend, 1H higher low (design)

## Intent and why
The owner trades top-down and wants the screener's Yes to follow the same order:

1. **Higher-timeframe trend: 4H and daily.** Which side may be traded.
2. **1H divergence: the setup.** Required for a Yes, as today. A same-side 1H chart pattern
   is a plus (the existing `+ PATTERN` tag), never required.
3. **1H structure: the pullback must hold.** For a long, the divergence low (wave B) must be a
   higher low: above the low the last 1H leg up started from. Mirror for a short.
4. **15m MACD: the trigger.** Unchanged (on side / almost / against).

Today only the 4H 200 EMA sets the side, and nothing checks 1H structure. The owner judges
every setup themselves; the screener's job is to have these checks done before a row says Yes.

## What changes, in one line each
- The trend check reads the daily as well as the 4H. Both must agree for a Yes.
- A new 1H higher-low check on every 1H divergence. If it fails, the row cannot be a Yes.
- Everything else in the answer, the 15m trigger, `+ PATTERN`, the stop, scoring and grading
  stays as it is.

## Goals
- A 1H divergence answers Yes only when the 4H trend **and** the daily trend agree, wave B is
  a 1H higher low (lower high for a short), and the 15m MACD is on side or almost. Every
  other rule of today's answer stays.
- The owner can see each check on the row: 4H trend, daily trend, 1H structure, 15m.
- The level the higher low is measured against (L0) is shown, so the owner can check it on
  the chart by eye.

## Non-goals
- No change to divergence detection, scoring, grading, the stop, freshness, the macro window,
  the thin-coin filters, the cross-exchange merge or the BTC regime tag.
- No change to pattern detection, the Patterns tab, Movers or the calendar.
- No change to the backtest commands or their reports.
- No hidden divergences (the detector stays regular-only).
- No alerts.

## Anti-goals
- A Yes when the daily or the 4H trend is against the side, or when B broke below (above) L0.
- An unknown daily trend or unknown structure (missing data) silently blocking a Yes. Unknown
  says "not checked" and does not block, as an unknown 4H trend does today.
- An L0 that moves when the same candles are scanned again (repaint).

## Constraints
- One file, `macd_divergence_screener_v5.py`, page in its raw `HTML` string. Flask, ccxt,
  pandas, numpy, matplotlib; no new dependency.
- Completed candles only (`drop_forming_candle`), Philippine time on the page.
- TDD with `unittest` under `tests/`. One commit per task, no Claude attribution lines in
  commits or PRs.
- The page, tooltips (`TIP`), Tags page (`TAG_GROUPS`), Method page and README stay true to the
  new rules. The saved row shape changes, so `STATE_VERSION` goes 6 -> 7.

## Approaches considered
Trend (owner: "4h and daily"):
- **Both must agree (chosen, my proposal, not objected to).** For a long: the last completed
  4H close above its 4H 200 EMA and the last completed daily close above its daily 200 EMA.
- Daily only as a plus (a tag, not a block). Looser, but then "daily" does nothing to the Yes.

What "1H structure" means (owner picked A):
- **A. B is a higher low. Chosen.** The pullback that made the divergence held above the low the
  last 1H leg up started from.
- B. Structure broke after the divergence (a close above the last 1H swing high between A and
  B). More confirmation, later entries.
- C. B sits at an older 1H support level.

Which older low B is compared with (owner picked 1):
- **1. The low the last 1H leg up started from (L0). Chosen.** How a trader reads it by eye.
- 2. Not a new low of the last ~100 1H candles. Simpler, but lets a deep pullback through L0
  pass.

Why not against wave A: a regular bullish divergence has B below A by definition, so the
higher low has to be measured against an older low.

## The design

### Daily trend
- `trend_d(d1, at_ms)`: the same rule as `trend4h` on the daily frame. +1 when the last daily
  candle completed by `at_ms` closed above its 200 EMA, -1 below, None when the frame is
  missing, shorter than `MIN_HISTORY` completed candles, or the EMA is NaN.
  (Builder's call: one function with a timeframe argument shared with `trend4h`, or two.)
- The scan already fetches daily candles in `pair_context` (`HTF_BARS_1D = 200`), after the
  per-pair gate. 200 is too few for a settled 200 EMA (`MIN_HISTORY = 300`), so the daily fetch
  goes deep enough to give at least `MIN_HISTORY` completed candles (for example 400, fetched with
  `fetch_df_deep` because some exchanges cap one request at 200 or 300 candles). The mover and
  OI-flow code that read this frame use only its last bars and must still give the same results
  (a test pins it).
- My call: a coin with less than `MIN_HISTORY` completed daily candles (listed about 10 months
  ago or less) gets daily None, "Daily not checked", and is not blocked.
- Stored on each signal as `trend_d`, next to `trend4h` (`entry_context`).

### 1H higher low (the structure check)
For a bullish 1H divergence, on the 1H frame the divergence was found on (`_mk`, `tf == "1h"`
only, so the live scan, `evaluate_status` and the replay all compute the same thing):

1. Swing points: `find_pivots(high, 5, 5)` and `find_pivots(low, 5, 5)`, the same 5/5 swings the
   patterns use. New constant `HL_SWING = 5`. A swing counts only when it is confirmed by the
   signal bar (its 5th candle after it is at or before the signal bar), so later scans never
   change it.
2. **H, the top of the last leg up:** walking back from A's price bar, the most recent swing
   high (before A) that is higher than the swing high before it (a higher high).
3. **L0, where that leg started:** the lowest low of the candles between that earlier swing
   high and H.
4. **Higher low:** B's price low > L0. Result `hl = True`; B at or below L0 gives `hl = False`.
5. No higher high among the swings in the 150 candles before A (`HL_LOOKBACK = 150`, the
   pattern look-back, about 6 days): `hl = False` with no `hl_ref` (owner's decision: six days
   of lower highs means the 1H is in a downtrend, so a long must not pass). The reason says
   "No 1H leg up in the last 6 days." Short line: "Not yet. No 1H leg up in 6 days."
   `hl = None` (not checked, does not block) only when the frame has fewer than
   `HL_LOOKBACK` candles before A.

Bearish is the mirror: L the bottom of the last leg down (a swing low lower than the swing low
before it), L0 the highest high between them, B's price high < L0.

Stored on the signal: `hl` (True / False / None) and `hl_ref` (L0's price and bar time in ms),
so the page and the chart can show it. 4H signals get `hl = None` (4H gives direction only).

```
            H  ← top of the last 1H leg up (a higher high)
           / \
          /   \    A
   L0    /     \  / \  B   ← Yes needs B above L0
    \   /       \/   \/
     \_/   ─ ─ ─ ─ ─ ─ ─ ─ L0 level
```

### The answer (`entry_verdict`)
Rule order stays as today. Changes in bold:
- **Not yet (watch only): against the higher-timeframe trend.** Replaces today's 4H-only rule.
  Fires when the 4H trend or the daily trend is against the side. Each case says which:
  "Price is below its 4H 200 EMA", "below its daily 200 EMA", or "below both", followed by
  "no longs". Short line, for example: "Not yet. Below its daily 200 EMA: no longs."
- **Not yet (watch only): 1H lower low.** Right after the trend rule. Reason: "B ({price}) broke
  below the 1H low the last leg up started from ({L0} at {time} PHT), so the 1H uptrend
  structure is broken." Short: "Not yet. 1H made a lower low." Mirror for shorts ("higher
  high"). It is watch-only because B never moves, so it can never turn into a Yes.
- Yes (confirmed): the checks line names each check. Anything that could not be checked is
  listed, as today ("Daily and 1H structure not checked").
- `hl = None` or `trend_d = None` never blocks.

### Watch rows (pattern breakouts)
- A Watch row's side must agree with the 4H **and** the daily trend (my call: the same trend rule
  as a Yes). Daily None does not block, as for divergences.
- The scan's cheap pre-check (`cand`) still uses only the 4H, because the daily frame is fetched
  after it. The daily filter is applied once `pair_context` has returned. (My call.)
- Watch rows have no divergence, so no higher-low check.
- A 1H divergence row answering "1H made a lower low" does **not** stop the Watch row for
  that coin and side (my call). It can never become a Yes, and the 12-18 design says a live
  breakout is never hidden behind a row that cannot be a Yes. `watch_rows` checks the reason
  behind a Not yet, not only the verdict. The "past the fresh window" Not yet is left as it is.
- A 1H row whose signal has `hl` False never hides a Watch row, whatever its Not yet reason
  (including past the fresh window); neither can become a Yes. (Controller ruling.)

### The page
- The **4H trend** column becomes **Trend** and shows both: `✓ 4H ✓ D`, `✓ 4H × D`, `– D` for
  unknown, and so on. (My call: one column, so the table stays ten columns wide.)
- The answer chips of an opened row get a **Daily trend** chip and a **1H structure** chip
  ("Higher low above {L0}" / "Lower low: broke {L0}" / "Not checked").
- The 1H divergence chart draws L0 as a dashed horizontal line labelled "leg low" ("leg high" for
  shorts), from its bar to the chart's right edge. The chart is placed by stored times, so it
  uses `hl_ref`. (My call: it is one line, and it is how the owner checks the rule by eye.)
  The chart widens to the left so L0's bar is on screen: it starts 5 bars before L0 when
  `hl_ref` is set, instead of 10 bars before wave A's start (`chart_span`). If the fetched
  candles do not reach that far back, the chart starts at the first candle it has and the
  dashed line runs in from the left edge. There is no error. (My call.)
- Sample of the whole flow, made for the owner: https://claude.ai/artifact/7NECypgGojn9Meo9GFfK3J
- The brief's one line names the rule: "4H + daily trend, 1H higher low, 15m trigger".
- Tags page, `TIP`, Method page, the Answer header tooltip and README describe the new rules in
  order.

## Tests (at least)
- `trend_d`: reads only daily candles completed by `at_ms`; None on a short frame.
- The daily fetch gives at least `MIN_HISTORY` completed candles; mover and OI-flow outputs are
  unchanged for the same last candles.
- Higher low: B above L0 is True; B at or below L0 is False; a bearish mirror; no higher high in
  the look-back is False with its own reason; under `HL_LOOKBACK` candles before A is None; a swing confirmed only after the signal bar is ignored; between-swing
  lowest low is L0 (not the swing low nearest H when a lower one sits between); 4H signal is None.
- Verdict: daily against blocks even when the 4H agrees, and the reverse; both against says
  "both"; a lower low is Not yet watch-only; `hl` None and `trend_d` None do not block; rule order
  is kept (a stop hit is still No first).
- Watch rows: a breakout against the daily trend gets no Watch row; daily None does not stop it.
- Saved state from version 6 is ignored.

## Left to the builder
- Where `trend_d` and the higher-low function live and what they are called.
- Exact chip text and chart label styling.
- Task split and order in the plan.

## Also in this work: wider scan defaults (small change, owner approved 2026-12-20)
The owner wants the scan to cover as many coins as possible.
- `DEFAULT_MIN_WEEKLY_VOL` 70M -> **20M** (about $3M a day); `DEFAULT_MAX_PAIRS` 400 -> **700**;
  the max-pairs box's upper limit 600 -> 1000.
- The BUILDING tag keeps its tested $70M gate as its own constant (`BUILDING_MIN_WEEKLY_VOL`),
  used by `classify_mover(building_ok=...)`, `building_replay` and its report text. (My call.)
- Movers keeps reading the Scan floor. At $20M its thin band (from `MOVER_THIN_MIN_WEEKLY_VOL`,
  also $20M, up to the floor) is empty, so the thin checkbox's hint says it adds nothing while
  the floor is at or below $20M. (My call.)
- Page hint ("$20M/week is about $3M/day"), the script's `|| 70` fallbacks, the module
  docstring and README change to match. The other thin-coin filters (spread, ATR %, $5M OI,
  history) stay.
- Approaches: only one sensible way (change the defaults); the choices were whether BUILDING
  and Movers follow the new floor, settled above.
