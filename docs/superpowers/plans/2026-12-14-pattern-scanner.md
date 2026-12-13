# Pattern Scanner (phase 1) and Tag Sample Charts Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add example charts to the Tags page, and build the detectors, the frozen chart and the backtest command for flags, triangles and diagonal lines, ending with numbers and real examples for the owner to judge.

**Architecture:** Everything lives in `macd_divergence_screener_v5.py`, as the rest of the screener does. One pure function, `detect_patterns(df)`, is shared by the replay now and by the live scan in phase 2. The replay reuses `trade_result` and the fetch code of `run_backtest`. Tag samples are inline SVG drawn by the page's own script.

**Tech Stack:** Python 3, pandas, numpy, matplotlib (`Figure`, no pyplot), Flask, ccxt; page script is plain ES5-style JavaScript inside the Python file; tests are `unittest`, page logic tests run the page script under `node`.

**Spec:** `docs/superpowers/specs/2026-12-14-pattern-scanner-design.md` (read it first; the sketch it links shows every shape).

## Global Constraints

- One Python file. No new dependency.
- Only completed candles. The detector at bar i sees `df.iloc[:i + 1]` and nothing later.
- Every threshold is read from the `PATTERN` dict (Task 2). Never loosen a `PATTERN` value to make a test pass: fix the fixture and say so in the commit.
- Phase 1 adds nothing to the screener's page except the Tags page samples (Task 1). No Patterns tab, no scan changes.
- Pattern charts end on the capture candle: no "Now" view, no live price line.
- No Yes / No answer, no score, no grade for patterns.
- Two lines sloping the same way (a wedge) are never reported as a triangle.
- Commit messages: one plain sentence saying what changed, like the existing history. No `Co-Authored-By` line and no "Generated with" line, ever.
- Run all tests with `python -m unittest discover -s tests -v`. They must all pass at every commit.
- Work on branch `feature/pattern-scanner` (Task 0).

## Review Focus

Each line is pinned by a test in the task named.

1. A frame shorter than the look-back, or with too few swing points (a new listing), returns `[]` and does not raise. (Task 2)
2. ATR of zero or NaN on some bars (a dead or freshly listed coin) produces no detection and no division error. (Task 2)
3. A flat stretch where many candles share the same high (low tick-size coins) does not produce a zero-span or zero-slope "line" through tied points. (Task 3)
4. A line that broke more than 3 candles ago is dead: when price comes back to it, it is not reported `at the line` again. (Task 3)
5. A detection so close to the end of the history that its trade never resolves is left out of the statistics, not counted as a loss. (Task 7)
6. A ticker with non-ASCII characters does not crash the progress print or the sample file name on a Windows console. (Task 7)

## File Structure

- Modify `macd_divergence_screener_v5.py`:
  - constants near `MOVER_BUILD_POS` (line ~297): `PATTERN`
  - a new section `# ── Chart patterns ──` after `detect_wave_divergence` and before `px` (line ~567): `swing_points`, `line_at`, `fit_lines`, `detect_patterns` and its helpers
  - chart code after `render_chart` (line ~2351): `draw_candles`, `pattern_span`, `pattern_figure`, `render_pattern`
  - backtest code after `run_building_backtest` (line ~2706): `resolution`, `pattern_replay`, `baseline_replay`, `pattern_stats`, `run_pattern_backtest`
  - CLI block at the end: `--backtest-patterns`, `--samples`, `--skip`
  - page script near `TAG_GROUPS` (line ~4337) and CSS near `.rule` (line ~3801): tag samples
- Modify `tests/helpers.py`: add `zigzag_df` and the four fixtures.
- Create `tests/test_patterns.py`: detectors, chart, replay.
- Modify `tests/test_app.py`: Tags page sample tests (classes `Page`, `PageLogic`).
- Modify `.gitignore`: `pattern_samples/`.
- Modify `README.md`: the new command (Task 7).

---

### Task 0: Branch

- [ ] **Step 1:** `git checkout -b feature/pattern-scanner`
- [ ] **Step 2:** Commit the spec and this plan:

```bash
git add docs/superpowers/specs/2026-12-14-pattern-scanner-design.md docs/superpowers/plans/2026-12-14-pattern-scanner.md
git commit -m "Pattern scanner: design and phase 1 plan"
```

---

### Task 1: Sample charts on the Tags page

**Files:**
- Modify: `macd_divergence_screener_v5.py` (page script by `TAG_GROUPS` ~4337-4356, CSS by `.rule` ~3801-3827)
- Test: `tests/test_app.py` (classes `Page` and `PageLogic`)

**Interfaces (page script):**
- Produces: `var TAG_SAMPLES` (array of tag names that have a sample), `function tagSampleData(k)` (the made-up numbers a sample is drawn from, or `null`), `function tagSample(k)` (an `<svg ...>` string, or `''`).
- Consumes: `TH` (thresholds the page already has: `TH.build`, `TH.buildPos`, `TH.vol`, `TH.chg`, `TH.rng`, `TH.edge`), the page's CSS colour variables.

`TAG_SAMPLES` is exactly, in this order:
`['VOLUME SPIKE','RANGE EXPANSION','BIG MOVE','AT RANGE HIGH','ABOVE 7D HIGH','AT RANGE LOW','BELOW 7D LOW','BUILDING','BUILDING AT HIGHS','TRIPLE','W-PATTERN','ZERO-LINE CROSS','NEW LONGS','NEW SHORTS','SHORT COVERING','CAPITULATION']`

`tagSampleData(k)` returns, for mover tags, `{candles: [{o,h,l,c}, ...24 daily], vols: [24 numbers], facts: {...}}` where `facts` holds the measured value the tag is about, computed from those candles and volumes the same way `analyse_mover` computes it:
- `BUILDING`, `BUILDING AT HIGHS`: `vol3_mult` (mean of last 3 volumes / mean of last 20), `pos_in_20d` (last close in the high-low range of the last 20, 0 to 100)
- `VOLUME SPIKE`: `vol_mult` (last volume / mean of the 20 before it)
- `BIG MOVE`: `chg_pct` (last close vs the close before, absolute %)
- the other mover tags: whatever one number the tag's rule tests, named as `analyse_mover` names it
For divergence tags it returns `{price: [...], macd: [...], marks: [...]}` and for open-interest tags `{price: [7 numbers], oi: [7 numbers]}`.

- [ ] **Step 1: Write the failing tests** in `tests/test_app.py`

In `PageLogic`:

```python
def test_every_chart_shaped_tag_has_a_sample_and_no_other(self):
    want = ['VOLUME SPIKE', 'RANGE EXPANSION', 'BIG MOVE', 'AT RANGE HIGH', 'ABOVE 7D HIGH', 'AT RANGE LOW',
            'BELOW 7D LOW', 'BUILDING', 'BUILDING AT HIGHS', 'TRIPLE', 'W-PATTERN', 'ZERO-LINE CROSS',
            'NEW LONGS', 'NEW SHORTS', 'SHORT COVERING', 'CAPITULATION']
    self.assertEqual(self.js_value("TAG_SAMPLES"), want)
    svgs = self.js_value("TAG_SAMPLES.map(tagSample)")
    for k, s in zip(want, svgs):
        self.assertTrue(s.startswith("<svg") and 'role="img"' in s and "aria-label=" in s, k)
    self.assertEqual(self.js_value("[tagSample('MACRO'), tagSample('ALSO ON'), tagSample('WITH TREND')]"), ["", "", ""])

def test_sample_numbers_meet_the_real_thresholds(self):
    f = self.js_value("{th: TH, b: tagSampleData('BUILDING').facts, bh: tagSampleData('BUILDING AT HIGHS').facts,"
                      " vs: tagSampleData('VOLUME SPIKE').facts, bm: tagSampleData('BIG MOVE').facts}")
    self.assertGreaterEqual(f["b"]["vol3_mult"], f["th"]["build"])
    self.assertLess(f["b"]["pos_in_20d"], f["th"]["buildPos"])
    self.assertGreaterEqual(f["bh"]["vol3_mult"], f["th"]["build"])
    self.assertGreaterEqual(f["bh"]["pos_in_20d"], f["th"]["buildPos"])
    self.assertGreaterEqual(f["vs"]["vol_mult"], f["th"]["vol"])
    self.assertGreaterEqual(f["bm"]["chg_pct"], f["th"]["chg"])
```

In `Page`:

```python
def test_tags_page_rows_hold_a_sample(self):
    for want in ("function tagSample(", "var TAG_SAMPLES", ".rule-s", "Example, made-up data"):
        self.assertIn(want, self.html, want)
```

- [ ] **Step 2: Run** `python -m unittest tests.test_app -v` . Expected: the three new tests FAIL (`TAG_SAMPLES is not defined`, missing strings).

- [ ] **Step 3: Implement.**
  - `tagSampleData`, `tagSample`, `TAG_SAMPLES` next to `TAG_GROUPS`. Fixed numbers, no randomness (a page reload must draw the same picture).
  - Mover sample: daily candles over daily volume bars, about 320 x 150, with what the tag measures marked and named in small text: the 20-day volume average line and the threshold line; the 20-day (BUILDING tags) or 7-day (range tags) high and low; the last 3 volume bars or the last candle highlighted. The owner approved this look for the two BUILDING tags on the sketch page linked from the spec (second section); match it.
  - Divergence sample: a price line over a MACD line, troughs ringed and joined (three troughs for TRIPLE, a tall middle bump for W-PATTERN, the MACD line crossing a zero line after the signal for ZERO-LINE CROSS).
  - Open-interest sample: a 7-point price line over a 7-point open-interest line, each labelled with its direction (NEW LONGS: price up, OI up; NEW SHORTS: price down, OI up; SHORT COVERING: price up, OI down; CAPITULATION: price down, OI down; these match `classify_flow`).
  - Colours from the page's CSS variables via `currentColor` / `var(--...)` so samples follow the theme. Each SVG has `role="img"` and an `aria-label` describing the picture.
  - In the Tags body builder (line ~4351), a rule row becomes key, text, then `<div class="rule-s">` + sample + `<div class="rule-cap">Example, made-up data</div></div>` when `tagSample(k)` is non-empty. Rows without a sample are unchanged.
  - CSS: `.rule-s` fixed width about 320px beside the text; under the existing phone breakpoint (~3826) it takes the full row below the text. Text of every tag stays as it is.

- [ ] **Step 4: Run** `python -m unittest tests.test_app -v` . Expected: PASS, including the existing `test_oi_column_and_tags_page` and `test_building_filter_and_tags`.

- [ ] **Step 5: Look at it.** Start the app (`python macd_divergence_screener_v5.py`, port 5099), open the Tags page at 1280px and at 380px wide, and check: no sample overlaps its text, no label is clipped, both themes readable. Fix what is off. Stop the app you started.

- [ ] **Step 6: Commit**

```bash
git add macd_divergence_screener_v5.py tests/test_app.py
git commit -m "Tags page: an example chart beside every tag that describes a chart shape, drawn from made-up numbers that meet the tag's real thresholds"
```

---

### Task 2: Pattern rules, swing points and line fitting

**Files:**
- Modify: `macd_divergence_screener_v5.py` (constants ~297; new section before `px` ~567)
- Modify: `tests/helpers.py`
- Create: `tests/test_patterns.py`

**Interfaces:**
- Produces:

```python
PATTERN = {
    "pivot": 5, "flag_pivot": 2,          # closed candles each side of a swing point
    "touch_atr": 0.3,                     # a swing point this close to a line touches it; also the break margin
    "near_atr": 0.5,                      # last close this close to a line = "at the line"
    "lookback": 150, "min_touches": 3, "min_span": 30, "break_bars": 3,
    "tri_min_touches": 5, "tri_window": (0.5, 0.9), "flat_atr": 0.05,
    "pole_atr": 3.0, "pole_bars": 10, "flag_bars": (5, 30), "flag_retrace": 0.5, "flag_parallel": 0.25,
    "stop_atr": 0.25, "min_risk_atr": 0.5,
}

def swing_points(df, lb) -> tuple[list[int], list[int]]:
    """(swing-high bars from df['high'], swing-low bars from df['low']), via find_pivots(vals, lb, lb)."""

def line_at(line, bar) -> float:
    """Price of a fitted line at a bar position (may be past the last bar)."""

def fit_lines(df, pivots, upper, min_touches, rules=PATTERN, first=0) -> list[dict]:
    """Every clean line through two of `pivots` (bar positions >= first) with at least
    min_touches touching pivots. upper=True: through highs, clean = no close above the
    line by more than touch_atr x ATR between first and last touch. upper=False: the
    mirror through lows. Each line: {"a": bar, "b": bar, "pa": price, "pb": price,
    "slope": price per bar, "touches": [bar, ...] ascending}. "a" and "b" are the two
    EARLIEST touches (the anchor pair); a pivot pair whose line has an earlier touching
    pivot is not returned separately. Sorted best first: most touches, longest span
    (last touch - first touch), most recent last touch."""
```

- `tests/helpers.py` gains `zigzag_df(points, freq="4h", wick=0.2, volume=1.0)`: `points` is `[(bar, price), ...]` starting at bar 0; close is the straight line between points; `open` is the previous close; `high = close + wick`, `low = close - wick`; `atr` is 1.0 on every bar; `volume` is a number or an array; index `pd.date_range("2026-01-01", periods=n, freq=freq)`. And the fixtures (used by Tasks 3 to 7):

```python
RESIST = [(0, 114), (10, 120), (20, 108), (32, 113.4), (42, 103), (54, 106.8), (63, 99.5), (70, 101.9)]   # at the line; touches 10, 32, 54
RESIST_BREAK = RESIST + [(73, 105)]                                                                     # broke out
SUPPORT = [(0, 97), (8, 95), (18, 104), (30, 99.4), (40, 109), (52, 103.8), (62, 112.5), (71, 107.7)]     # at the line; touches 8, 30, 52
TRIANGLE = [(0, 90), (15, 104), (25, 94), (35, 102), (45, 96), (55, 100), (61, 98.4)]                     # forming, symmetrical
FLAG = [(0, 100), (10, 101), (20, 99.5), (30, 100), (40, 118), (45, 113), (50, 116.5), (55, 111.5), (60, 115), (65, 110), (68, 113)]  # forming
FLAG_BREAK = FLAG + [(71, 117)]
def flag_volume(n): ...   # 3.0 on bars 30..40 (the pole), 1.0 elsewhere
```

  The fixtures were worked out by hand against `PATTERN` and not run. If one misses a threshold by construction, adjust the fixture's numbers, never `PATTERN`.

- [ ] **Step 1: Write the failing tests** in `tests/test_patterns.py` (same import header as `tests/test_app.py`)

```python
class Lines(unittest.TestCase):
    def test_swing_points_of_a_zigzag(self):
        highs, lows = m.swing_points(zigzag_df(RESIST), 5)
        self.assertEqual(highs, [10, 32, 54])
        self.assertEqual(lows, [20, 42, 63])

    def test_falling_line_through_three_highs(self):
        df = zigzag_df(RESIST)
        best = m.fit_lines(df, [10, 32, 54], upper=True, min_touches=3)[0]
        self.assertEqual((best["a"], best["b"], best["touches"]), (10, 32, [10, 32, 54]))
        self.assertAlmostEqual(best["slope"], -0.3, places=2)
        self.assertAlmostEqual(m.line_at(best, 54), df["high"].iloc[54], delta=0.3)

    def test_two_touches_are_not_a_line(self):
        self.assertEqual(m.fit_lines(zigzag_df(RESIST), [10, 32], upper=True, min_touches=3), [])

    def test_a_close_through_the_line_between_touches_spoils_it(self):
        pts = RESIST[:3] + [(26, 118)] + RESIST[3:]          # a spike above the line between touches 1 and 2
        df = zigzag_df(pts)
        highs, _ = m.swing_points(df, 5)
        self.assertFalse([l for l in m.fit_lines(df, highs, upper=True, min_touches=3) if l["touches"][:1] == [10] and 54 in l["touches"]])

    def test_short_or_dead_frames_give_nothing(self):                 # Review Focus 1, 2
        self.assertEqual(m.swing_points(zigzag_df(RESIST).iloc[:8], 5), ([], []))
        df = zigzag_df(RESIST)
        df["atr"] = 0.0
        self.assertEqual(m.fit_lines(df, [10, 32, 54], upper=True, min_touches=3), [])
        df["atr"] = float("nan")
        self.assertEqual(m.fit_lines(df, [10, 32, 54], upper=True, min_touches=3), [])
```

- [ ] **Step 2: Run** `python -m unittest tests.test_patterns -v` . Expected: FAIL / ERROR (`zigzag_df`, `swing_points` not defined).

- [ ] **Step 3: Implement** `zigzag_df` and fixtures in `tests/helpers.py`; `PATTERN`, `swing_points`, `line_at`, `fit_lines` in the main file. A line through highs uses `df["high"]` at its anchors; through lows `df["low"]`. The ATR used for a touch or a clean check is the ATR at that bar; a bar whose ATR is not a positive finite number can neither touch nor qualify a line. Pairs of pivots are few (the look-back holds at most about 25), so trying every pair is fine.

- [ ] **Step 4: Run** `python -m unittest discover -s tests -v` . Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add macd_divergence_screener_v5.py tests/helpers.py tests/test_patterns.py
git commit -m "Chart patterns: swing points and clean straight lines through them, anchored on their two earliest touches"
```

---

### Task 3: Diagonal resistance and support

**Files:**
- Modify: `macd_divergence_screener_v5.py` (Chart patterns section)
- Test: `tests/test_patterns.py`

**Interfaces:**
- Consumes: `PATTERN`, `swing_points`, `fit_lines`, `line_at` (Task 2).
- Produces:

```python
def detect_patterns(df, rules=PATTERN, pivots=None) -> list[dict]:
    """Patterns standing on the last candle of df (completed candles, with an 'atr' column).
    Only the last rules['lookback'] candles are searched. `pivots` is an optional
    {"hi": [...], "lo": [...], "fhi": [...], "flo": [...]} of swing points already found on a
    LONGER frame that df is a prefix of (5/5 highs and lows, 2/2 highs and lows); only those
    confirmed by df's last candle are used, so the result is identical to pivots=None."""
```

Each detection is a dict with exactly these keys:

| key | value |
|---|---|
| `kind` | `"resistance"`, `"support"`, `"triangle"`, `"flag"` |
| `side` | `"bullish"`, `"bearish"`, or `None` (forming triangle) |
| `state` | `"forming"`, `"at the line"`, `"broke out"` |
| `sub` | `"ASCENDING"` / `"DESCENDING"` / `"SYMMETRICAL"` for a triangle, else `None` |
| `lines` | list of `(bar1, price1, bar2, price2)`: from the first touch to the capture candle |
| `anchors` | tuple of the anchor bars of every line, e.g. `(10, 32)` or `(15, 35, 25, 45)` |
| `touches` | list of `(bar, price)` over all lines, ascending by bar |
| `pole` | `(bar1, price1, bar2, price2)` for a flag, else `None` |
| `break_level` | the line's price on the capture candle; a `(upper, lower)` tuple for a forming triangle |
| `stop_ref` | float (rules below) |
| `captured_bar` | `len(df) - 1` |

Diagonal rules (this task):
- Resistance: best `fit_lines(..., upper=True, min_touches=3)` line with negative slope and last touch minus first touch >= `min_span`. Support: the mirror, positive slope, through lows.
- `broke out`: a close beyond the line by more than `touch_atr x ATR` on one of the last `break_bars` candles, and no such close between the last touch and that candle. Resistance broken upward is `bullish`; support broken downward is `bearish`.
- `at the line`: not broken, and the last close within `near_atr x ATR` of the line. Resistance is `bearish`, support `bullish`.
- Otherwise the line is not reported. A line whose first break is older than `break_bars` candles is never reported again (Review Focus 4).
- `stop_ref`: `at the line`: `near_atr x ATR` beyond the line, on the far side from the trade. `broke out`: the last swing low before the break (swing high for bearish), `stop_atr x ATR` beyond it. Then the minimum risk: if `abs(last close - stop_ref) < min_risk_atr x ATR`, move `stop_ref` out to exactly that distance.
- At most one resistance and one support per frame.

- [ ] **Step 1: Write the failing tests**

```python
def kinds(df, **kw):
    return [(p["kind"], p["side"], p["state"]) for p in m.detect_patterns(df, **kw)]

def one(df, kind):
    got = [p for p in m.detect_patterns(df) if p["kind"] == kind]
    assert len(got) == 1, got
    return got[0]

class Diagonals(unittest.TestCase):
    def test_resistance_at_the_line(self):
        p = one(zigzag_df(RESIST), "resistance")
        self.assertEqual((p["side"], p["state"], p["anchors"]), ("bearish", "at the line", (10, 32)))
        self.assertEqual([b for b, _ in p["touches"]], [10, 32, 54])
        self.assertEqual(p["captured_bar"], 70)
        self.assertGreater(p["stop_ref"], p["break_level"])                     # a short's stop is above the line

    def test_resistance_broke_out(self):
        p = one(zigzag_df(RESIST_BREAK), "resistance")
        self.assertEqual((p["side"], p["state"], p["anchors"]), ("bullish", "broke out", (10, 32)))
        self.assertLess(p["stop_ref"], zigzag_df(RESIST_BREAK)["low"].iloc[63])  # under the last swing low

    def test_support_at_the_line(self):
        p = one(zigzag_df(SUPPORT), "support")
        self.assertEqual((p["side"], p["state"]), ("bullish", "at the line"))
        self.assertEqual([b for b, _ in p["touches"]], [8, 30, 52])

    def test_far_from_the_line_is_not_reported(self):
        self.assertNotIn("resistance", [k for k, _, _ in kinds(zigzag_df(RESIST[:-1]))])     # ends at the swing low, 63

    def test_stop_is_never_closer_than_half_an_atr(self):
        for pts in (RESIST, RESIST_BREAK, SUPPORT):
            df = zigzag_df(pts)
            for p in m.detect_patterns(df):
                self.assertGreaterEqual(abs(df["close"].iloc[-1] - p["stop_ref"]), 0.5 - 1e-9)

    def test_anchors_do_not_move_as_candles_arrive(self):                  # no repaint
        df = zigzag_df(RESIST_BREAK)
        seen = {p["anchors"] for i in range(60, len(df)) for p in m.detect_patterns(df.iloc[:i + 1]) if p["kind"] == "resistance"}
        self.assertEqual(seen, {(10, 32)})

    def test_same_candles_same_answer_with_or_without_given_pivots(self):
        df = zigzag_df(RESIST_BREAK)
        hi, lo = m.swing_points(df, 5)
        fhi, flo = m.swing_points(df, 2)
        piv = {"hi": hi, "lo": lo, "fhi": fhi, "flo": flo}
        for i in (40, 59, 60, 70, 73):
            self.assertEqual(m.detect_patterns(df.iloc[:i + 1], pivots=piv), m.detect_patterns(df.iloc[:i + 1]), i)

    def test_a_broken_line_is_dead(self):                                  # Review Focus 4
        df = zigzag_df(RESIST_BREAK + [(80, 108), (95, 95.0)])                  # breaks, runs, comes back to the old line (94.7 at bar 95)
        self.assertNotIn("resistance", [k for k, _, _ in kinds(df)])

    def test_tied_highs_make_no_line(self):                                # Review Focus 3
        df = zigzag_df([(0, 100), (80, 100)])                                   # dead flat: every high equal
        self.assertEqual(m.detect_patterns(df), [])

    def test_short_frame(self):                                            # Review Focus 1
        self.assertEqual(m.detect_patterns(zigzag_df(RESIST).iloc[:12]), [])
```

- [ ] **Step 2: Run** `python -m unittest tests.test_patterns -v` . Expected: the `Diagonals` tests FAIL (`detect_patterns` not defined).

- [ ] **Step 3: Implement** `detect_patterns` with the diagonal rules, built so Tasks 4 and 5 add their kinds to the same returned list. Bar positions in the result are positions in `df` as passed (not in the look-back slice).

- [ ] **Step 4: Run** `python -m unittest discover -s tests -v` . Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add macd_divergence_screener_v5.py tests/test_patterns.py
git commit -m "detect_patterns: diagonal resistance and support with three touches, reported at the line or on the break, and dead once the break is old"
```

---

### Task 4: Triangle

**Files:**
- Modify: `macd_divergence_screener_v5.py` (`detect_patterns`)
- Test: `tests/test_patterns.py`

**Interfaces:** Consumes Tasks 2 and 3. Produces `kind == "triangle"` detections in the shape of Task 3's table.

Rules:
- An upper line (`fit_lines(upper=True, min_touches=2)`) and a lower line (`upper=False, min_touches=2`) with at least `tri_min_touches` touches together.
- Slopes are compared in ATR per candle (slope / ATR at the capture candle). Upper slope <= `+flat_atr`, lower slope >= `-flat_atr`, and not both within `flat_atr` of zero. Anything else, including both lines rising or both falling, is not a triangle.
- The apex is where the two lines cross; it must be ahead of the capture candle. Progress = (capture bar - earliest touch) / (apex - earliest touch) must be within `tri_window`.
- `sub`: upper within `flat_atr` of zero: `ASCENDING`; lower within it: `DESCENDING`; else `SYMMETRICAL`.
- `forming`: last close between the lines; `side` is `None`; `break_level` is `(upper, lower)` at the capture candle; `stop_ref` is `None`.
- `broke out`: Task 3's break rule on either line; side is the direction of the break; `break_level` is the broken line's price; `stop_ref` is the opposite line at the capture candle, `stop_atr x ATR` beyond it, then the minimum-risk rule.
- `lines` are drawn from each line's first touch to the capture candle. At most one triangle per frame (most touches, then longest, then most recent).

- [ ] **Step 1: Write the failing tests**

```python
class Triangles(unittest.TestCase):
    def test_symmetrical_triangle_forming(self):
        p = one(zigzag_df(TRIANGLE), "triangle")
        self.assertEqual((p["side"], p["state"], p["sub"]), (None, "forming", "SYMMETRICAL"))
        self.assertEqual([b for b, _ in p["touches"]], [15, 25, 35, 45, 55])
        up, down = p["break_level"]
        self.assertGreater(up, down)
        self.assertIsNone(p["stop_ref"])

    def test_break_takes_the_side_of_the_break(self):
        p = one(zigzag_df(TRIANGLE + [(64, 102)]), "triangle")
        self.assertEqual((p["side"], p["state"]), ("bullish", "broke out"))
        self.assertLess(p["stop_ref"], p["break_level"])

    def test_flat_top_is_ascending(self):
        pts = [(0, 90), (15, 104), (25, 94), (35, 104), (45, 97), (55, 104), (61, 101.5)]
        self.assertEqual(one(zigzag_df(pts), "triangle")["sub"], "ASCENDING")

    def test_a_wedge_is_not_a_triangle(self):
        pts = [(0, 90), (15, 104), (25, 98), (35, 107), (45, 102), (55, 110), (61, 107.5)]    # both lines rising, converging
        self.assertNotIn("triangle", [k for k, _, _ in kinds(zigzag_df(pts))])

    def test_too_early_and_too_late_are_not_reported(self):
        df = zigzag_df(TRIANGLE)
        self.assertNotIn("triangle", [k for k, _, _ in kinds(df.iloc[:41])])     # under half way: too few touches too
        late = zigzag_df(TRIANGLE[:-1] + [(62, 98.6), (70, 98.9)])               # still inside, past 90% of the way
        self.assertNotIn("triangle", [k for k, _, _ in kinds(late)])
```

- [ ] **Step 2: Run** `python -m unittest tests.test_patterns -v` . Expected: `Triangles` FAIL.
- [ ] **Step 3: Implement** the triangle rules in `detect_patterns`.
- [ ] **Step 4: Run** `python -m unittest discover -s tests -v` . Expected: PASS (the `Diagonals` tests still pass: `one(...)` filters by kind).
- [ ] **Step 5: Commit**

```bash
git add macd_divergence_screener_v5.py tests/test_patterns.py
git commit -m "detect_patterns: triangles between a falling-or-flat top and a rising-or-flat bottom, shown from half way to 90% of the way to the apex; wedges are left out"
```

---

### Task 5: Flag

**Files:**
- Modify: `macd_divergence_screener_v5.py` (`detect_patterns`)
- Test: `tests/test_patterns.py`

**Interfaces:** Consumes Tasks 2 and 3. Produces `kind == "flag"` detections; `pole` is set.

Rules (bull flag; the bear flag is the exact mirror):
- Pole: a low-to-high rise of at least `pole_atr x ATR` (ATR at the pole's high) within `pole_bars` candles or fewer. The pole's high is a 2/2 swing high.
- Flag: from the pole's high to the capture candle is `flag_bars[0]` to `flag_bars[1]` candles. Upper line through 2/2 swing highs from the pole's high on, lower line through 2/2 swing lows after it, each with at least 2 touches (`fit_lines(..., min_touches=2, first=pole high bar)`).
- Both slopes <= 0 (down or flat), and `abs(upper slope - lower slope) <= flag_parallel x max(abs(upper slope), abs(lower slope), flat_atr x ATR)`.
- The lowest low since the pole's high gives back no more than `flag_retrace` of the pole's height.
- Mean volume from the pole's high + 1 to the capture candle < mean volume over the pole's candles.
- `forming`: last close between the lines. `broke out`: Task 3's break rule on the upper line. Both `bullish`. A close below the lower line by more than `touch_atr x ATR` kills the flag.
- `break_level`: the upper line at the capture candle. `stop_ref`: the flag's lowest low, `stop_atr x ATR` below it, then the minimum-risk rule. `pole`: `(low bar, low price, high bar, high price)`. At most one bull flag and one bear flag per frame (the most recent pole).

- [ ] **Step 1: Write the failing tests**

```python
def flag_df(points):
    n = points[-1][0] + 1
    return zigzag_df(points, volume=flag_volume(n))

class Flags(unittest.TestCase):
    def test_bull_flag_forming(self):
        df = flag_df(FLAG)
        p = one(df, "flag")
        self.assertEqual((p["side"], p["state"]), ("bullish", "forming"))
        self.assertEqual((p["pole"][0], p["pole"][2]), (30, 40))
        self.assertEqual([b for b, _ in p["touches"]], [40, 45, 50, 55, 60, 65])
        self.assertLess(p["stop_ref"], df["low"].iloc[65])
        self.assertGreater(p["break_level"], df["close"].iloc[-1])

    def test_bull_flag_broke_out(self):
        self.assertEqual(one(flag_df(FLAG_BREAK), "flag")["state"], "broke out")

    def test_bear_flag_is_the_mirror(self):
        mirror = [(b, 200 - p) for b, p in FLAG]
        p = one(flag_df(mirror), "flag")
        self.assertEqual((p["side"], p["state"]), ("bearish", "forming"))

    def test_not_a_flag(self):
        cases = {
            "volume not lower than the pole": zigzag_df(FLAG),                                      # flat volume
            "gives back more than half": flag_df(FLAG[:5] + [(45, 113), (50, 116.5), (55, 108), (60, 111.5), (65, 106), (68, 108)]),
            "pole too small": flag_df([(b, 100 + (p - 100) / 8) for b, p in FLAG]),                 # 2.25 ATR
            "too long": flag_df(FLAG[:-1] + [(72, 109.5), (75, 107.6)]),                            # 35 candles after the pole
        }
        for why, df in cases.items():
            self.assertNotIn("flag", [k for k, _, _ in kinds(df)], why)

    def test_fixtures_do_not_bleed_into_each_other(self):
        self.assertEqual({k for k, _, _ in kinds(flag_df(FLAG))}, {"flag"})
        self.assertEqual({k for k, _, _ in kinds(zigzag_df(TRIANGLE))}, {"triangle"})
        self.assertEqual({k for k, _, _ in kinds(zigzag_df(RESIST))}, {"resistance"})
        self.assertEqual({k for k, _, _ in kinds(zigzag_df(SUPPORT))}, {"support"})
```

- [ ] **Step 2: Run** `python -m unittest tests.test_patterns -v` . Expected: `Flags` FAIL.
- [ ] **Step 3: Implement** the flag rules in `detect_patterns`. Rerun `test_same_candles_same_answer_with_or_without_given_pivots` mentally: flags must take 2/2 pivots from `pivots["fhi"]` / `pivots["flo"]` when given.
- [ ] **Step 4: Run** `python -m unittest discover -s tests -v` . Expected: PASS.
- [ ] **Step 5: Commit**

```bash
git add macd_divergence_screener_v5.py tests/test_patterns.py
git commit -m "detect_patterns: bull and bear flags, a 3-ATR pole followed by a short parallel drift on lower volume that gives back no more than half"
```

---

### Task 6: The chart, frozen at capture

**Files:**
- Modify: `macd_divergence_screener_v5.py` (`chart_figure` ~2284-2293; new functions after `render_chart` ~2351)
- Test: `tests/test_patterns.py`; the existing `Chart` and `ChartData` classes in `tests/test_app.py` guard the refactor

**Interfaces:**
- Consumes: a detection from `detect_patterns`.
- Produces:

```python
def draw_candles(ax, v, x, body, live=False):
    """Candles of frame v at x positions on ax; the last one faded when live. Moved out of
    chart_figure unchanged (the four-mask vlines loop), and called from it."""

def pattern_span(pat) -> tuple[int, int]:
    """(first bar, one past the last bar) the chart draws: 15 candles before the earliest
    touch (before the pole's low for a flag), ending on the capture candle."""

def pattern_figure(df, pat, base, tf, narrow=False) -> Figure
def render_pattern(df, pat, base, tf, narrow=False) -> bytes     # PNG
```

`pattern_figure` rules: one price panel (no MACD panel); candles only for `pattern_span`, so nothing after `pat["captured_bar"]` is drawn even when `df` is longer; pattern lines solid and extended dashed 8 candles past the capture candle (to the apex for a triangle, when nearer); a ring on every touch; the flag's pole shaded; `break_level` and `stop_ref` as labelled horizontal lines (`Break 113.5`, `Stop 109.0`; a forming triangle gets `Up` and `Down`, no stop); colours, fonts, figure sizes, `CHART_DPI`, `px` / `_plain` number formatting and the `pht_tick` time axis as in `chart_figure`; title `f"{base} {TF_CFG[tf]['label']} {name}, {state}, captured {when} PHT"` where `name` is e.g. `bull flag`, `bear flag`, `triangle (symmetrical)`, `diagonal resistance`, `diagonal support` and `when` is the capture candle's close time in `"%b %d, %I:%M %p"` shifted by `DISPLAY_TZ_OFFSET_H`. Right-hand labels go through `spread_labels` as in `chart_figure`.

- [ ] **Step 1: Write the failing tests**

```python
class PatternChart(unittest.TestCase):
    def test_span_ends_on_the_capture_candle(self):
        df = zigzag_df(RESIST)
        p = one(df, "resistance")
        self.assertEqual(m.pattern_span(p), (0, 71))                      # 10 - 15 clipped at 0; 70 + 1
        f = one(flag_df(FLAG), "flag")
        self.assertEqual(m.pattern_span(f), (15, 69))

    def test_nothing_after_capture_is_drawn(self):
        short = zigzag_df(RESIST)
        p = one(short, "resistance")
        longer = zigzag_df(RESIST_BREAK + [(90, 130)])                    # the same candles, then a rally
        fig = m.pattern_figure(longer, p, "TEST", "4h")
        self.assertEqual(len(fig.axes), 1)
        ax = fig.axes[0]
        self.assertLess(ax.get_ylim()[1], 125)                            # the rally to 130 is not in view
        self.assertIn("captured", ax.get_title() + (fig._suptitle.get_text() if fig._suptitle else ""))
        self.assertIn("diagonal resistance", ax.get_title() + (fig._suptitle.get_text() if fig._suptitle else ""))

    def test_png_for_every_kind_wide_and_narrow(self):
        for df, kind in ((zigzag_df(RESIST), "resistance"), (zigzag_df(SUPPORT), "support"),
                         (zigzag_df(TRIANGLE), "triangle"), (flag_df(FLAG), "flag")):
            for narrow in (False, True):
                png = m.render_pattern(df, one(df, kind), "TEST", "4h", narrow)
                self.assertEqual(png[:8], b"\x89PNG\r\n\x1a\n", kind)
```

- [ ] **Step 2: Run** `python -m unittest tests.test_patterns -v` . Expected: `PatternChart` FAIL.
- [ ] **Step 3: Implement.** Extract `draw_candles` first and run `python -m unittest tests.test_app -v` (the existing chart tests must still pass) before writing `pattern_figure`.
- [ ] **Step 4: Look at it.** Write the four fixture charts to the scratch folder with `render_pattern` and open them: lines sit on the wicks they touch, labels do not overlap candles or each other, the dashed extension is visible, the title fits. Fix what is off.
- [ ] **Step 5: Run** `python -m unittest discover -s tests -v` . Expected: PASS.
- [ ] **Step 6: Commit**

```bash
git add macd_divergence_screener_v5.py tests/test_patterns.py
git commit -m "Pattern chart: price candles with the pattern's lines, touches, break level and stop, ending on the capture candle; candle drawing shared with the divergence chart"
```

---

### Task 7: The replay and `--backtest-patterns`

**Files:**
- Modify: `macd_divergence_screener_v5.py` (after `run_building_backtest` ~2706; CLI block ~5561)
- Modify: `.gitignore`, `README.md`
- Test: `tests/test_patterns.py`

**Interfaces:**
- Consumes: `detect_patterns`, `swing_points`, `line_at`, `render_pattern`, and the existing `trade_result(df, i, side, entry, stop, target, max_bars)`, `BT_SLIP`, `BT_TIME_EXIT`, `BT_IN_SAMPLE`, `BT_MIN_N`, `BT_BARS`, `MIN_HISTORY`, `fetch_df_deep`, `drop_forming_candle`, `with_indicators`, `usdt_perps`, `usd_volume`, `make_exchange`, `RateLimiter`, `SPEED`.
- Produces:

```python
def resolution(df, i, pat, max_bars) -> str:
    """For a forming pattern captured at bar i: the first close within max_bars beyond a line
    (extended at its slope) by more than touch_atr x ATR. "up", "down" or "neither"."""

def pattern_replay(df, tf, rules=PATTERN) -> list[dict]:
    """Replay bar by bar from MIN_HISTORY - 1 to BT_TIME_EXIT[tf] bars before the end.
    One record per pattern, the first bar it appears in a state."""

def baseline_replay(df, tf, every=20) -> list[dict]:
    """The same trade test entered long and short on every 20th replayed bar with a 1 x ATR stop."""

def pattern_stats(records) -> dict:
    """{"n"} below BT_MIN_N resolved trades, else n, win1, win2 (% of trades above zero),
    exp1, exp2 (mean R), over records whose r2 is not None."""

def run_pattern_backtest(exid="binance", n_pairs=150, symbols=(), samples=0, skip=0, out_dir="pattern_samples")
```

A `pattern_replay` record: `{"kind", "side", "state", "sub", "tf", "bar": i, "time": df.index[i], "r1", "r2", "resolved", "pat"}`.
- `r1`, `r2`: for a detection with a side, `trade_result` at targets 1 and 2 with entry `close[i] * (1 + k * BT_SLIP)` and stop `pat["stop_ref"]`, `None` when unresolved; `None` for a forming triangle.
- `resolved`: `resolution(...)` for `forming` detections, else `None`.
- `pat`: the detection itself (for sample charts).
- Recorded once: skip a detection when a record with the same `(kind, side, state)` already has the same `anchors`, or shares any touch bar with it.
- Pivots are computed once on the whole frame and passed as `pivots=` (no lookahead: the detector only uses those confirmed by its last candle).
- `baseline_replay` records have `kind="baseline"`, `state="every 20th bar"`, `side`, `tf`, `time`, `r1`, `r2`.

`run_pattern_backtest`: pairs chosen as in `run_backtest`, but the most liquid `n_pairs` after skipping the first `skip`; 4H and 1H frames of `BT_BARS`; progress line per pair with the ticker ASCII-encoded as `run_building_backtest` does. The earlier / later split is the `BT_IN_SAMPLE` quantile of record times, per timeframe. Prints, per timeframe: one row for the baseline (long and short separately), then one row per `(kind, sub for triangles, state, side)`: `n  win1R  win2R  exp1R  exp2R` earlier | later; then for `forming` rows the share resolving up / down / neither, earlier | later. Then the notes: what a row is, entry / stop / fee / time-exit rules, that a pattern must beat the baseline and not zero, and the known gaps (only coins liquid today, the scan's thin-coin and volume filters are not replayed, rule numbers are untuned starting values).
With `samples > 0`: after the tables, `random.Random(7)` picks up to `samples` records per `(kind, state)` and writes `render_pattern(frame, rec["pat"], base, tf)` to `out_dir/<kind>_<state>_<n>_<BASE>_<tf>.png`, spaces as `-`, `BASE` ASCII-encoded with `?` replaced by `_`; the frames needed are kept while replaying only for the pairs sampled (pick after each pair, or keep frames: the builder's choice, memory permitting).

CLI: `--backtest-patterns` (store_true), `--samples` (int, default 0), `--skip` (int, default 0). `--pairs` keeps its default of 30; the documented run passes `--pairs 150`.

- [ ] **Step 1: Write the failing tests**

```python
def padded(points, pad):
    """The fixture after `pad` quiet bars, so the replay (which starts at MIN_HISTORY - 1) reaches it."""
    return [(0, points[0][1])] + [(b + pad, p) for b, p in points]

class PatternReplay(unittest.TestCase):
    def frame(self, points, tail, **kw):
        pts = padded(points, 300)
        return zigzag_df(pts + [(pts[-1][0] + 60, tail)], **kw)          # 60 more bars so trades resolve

    def test_each_pattern_state_is_recorded_once(self):
        recs = m.pattern_replay(self.frame(RESIST_BREAK, 125), "4h")
        got = [(r["kind"], r["side"], r["state"]) for r in recs]
        self.assertEqual(got.count(("resistance", "bullish", "broke out")), 1)
        self.assertLessEqual(got.count(("resistance", "bearish", "at the line")), 1)

    def test_breakout_that_runs_wins_2r(self):
        r = [r for r in m.pattern_replay(self.frame(RESIST_BREAK, 125), "4h") if r["state"] == "broke out"][0]
        self.assertGreater(r["r2"], 1.5)                                   # 2R less the fee
        self.assertEqual(r["bar"], 300 + 71)                               # first close beyond the line

    def test_breakout_that_fails_loses_1r(self):
        r = [r for r in m.pattern_replay(self.frame(RESIST_BREAK, 90), "4h") if r["state"] == "broke out"][0]
        self.assertLess(r["r2"], -1.0)                                     # -1R and the fee

    def test_forming_triangle_has_a_resolution_and_no_trade(self):
        r = [r for r in m.pattern_replay(self.frame(TRIANGLE, 110), "4h") if r["kind"] == "triangle" and r["state"] == "forming"][0]
        self.assertEqual((r["r1"], r["r2"], r["resolved"]), (None, None, "up"))

    def test_replay_sees_no_future(self):
        a = self.frame(RESIST_BREAK, 125)
        b = self.frame(RESIST_BREAK, 90)
        first = lambda df: [(r["kind"], r["state"], r["bar"]) for r in m.pattern_replay(df, "4h") if r["bar"] <= 373]
        self.assertEqual(first(a), first(b))                               # identical up to bar 373, different after

    def test_unresolved_trades_are_left_out_of_the_stats(self):            # Review Focus 5
        recs = [{"r1": 1.0, "r2": 2.0}] * 20 + [{"r1": -1.0, "r2": -1.0}] * 20 + [{"r1": None, "r2": None}] * 9
        s = m.pattern_stats(recs)
        self.assertEqual((s["n"], s["win2"], s["exp2"]), (40, 50.0, 0.5))
        self.assertEqual(m.pattern_stats(recs[:29]), {"n": 29})

    def test_baseline_enters_both_ways_every_20_bars(self):
        df = self.frame(RESIST_BREAK, 125)
        recs = m.baseline_replay(df, "4h")
        self.assertEqual({r["kind"] for r in recs}, {"baseline"})
        self.assertEqual(sum(r["side"] == "bullish" for r in recs), sum(r["side"] == "bearish" for r in recs))
```

And in `tests/test_app.py` beside the existing CLI / backtest tests, or in `tests/test_patterns.py`:

```python
def test_sample_file_name_is_ascii(self):                                  # Review Focus 6
    name = m.sample_name({"kind": "flag", "state": "broke out"}, 3, "币安人生/USDT:USDT", "4h")
    self.assertTrue(name.isascii() and name.endswith("_4h.png") and " " not in name, name)
```

(`sample_name(rec, n, pair, tf) -> str` is the small helper `run_pattern_backtest` uses for the file name; the base is the part of `pair` before `/`.)

- [ ] **Step 2: Run** `python -m unittest tests.test_patterns -v` . Expected: `PatternReplay` FAIL.
- [ ] **Step 3: Implement** the five functions, `sample_name`, and the CLI flags; add `pattern_samples/` to `.gitignore`.
- [ ] **Step 4: Run** `python -m unittest discover -s tests -v` . Expected: PASS.
- [ ] **Step 5: Smoke run on real candles:** `python macd_divergence_screener_v5.py --backtest-patterns --symbols BTC,ETH,SOL --samples 2`. Expected: three progress lines, the tables print (rows may say "insufficient"), PNGs appear in `pattern_samples/`, no traceback. Time it: three pairs should take well under a minute; if not, the detector is being called on more than the look-back or is recomputing pivots, fix that before going on. Open two of the PNGs and check the lines sit where a person would draw them.
- [ ] **Step 6: README:** under the section that documents `--backtest` and `--backtest-building`, add `--backtest-patterns` with `--pairs`, `--skip`, `--samples`, one sentence on what it prints, and that pattern rules are untuned until its results are in.
- [ ] **Step 7: Commit**

```bash
git add macd_divergence_screener_v5.py tests/test_patterns.py tests/test_app.py .gitignore README.md
git commit -m "--backtest-patterns: replays the pattern rules bar by bar and prints, per pattern and state, the win rate and average R next to a random-entry baseline, earlier 70% beside later 30%; --samples writes example charts"
```

---

### Task 8: Run it and report (done by the session lead, not a task implementer)

**Files:**
- Create: `docs/superpowers/backtests/2026-12-14-patterns-binance-top150.txt`
- Create: `docs/superpowers/backtests/2026-12-14-patterns-binance-next150.txt`

- [ ] **Step 1:** `python macd_divergence_screener_v5.py --backtest-patterns --pairs 150 --samples 6 > docs/superpowers/backtests/2026-12-14-patterns-binance-top150.txt` (run in the background; it fetches about 300 frames).
- [ ] **Step 2:** Move `pattern_samples/` aside, then `python macd_divergence_screener_v5.py --backtest-patterns --pairs 150 --skip 150 > docs/superpowers/backtests/2026-12-14-patterns-binance-next150.txt`.
- [ ] **Step 3:** Read both tables. For each pattern and state note: enough trades or not, average R at 1R and 2R against the baseline in both periods and on both coin sets, and how often forming patterns break the expected way.
- [ ] **Step 4:** Publish one page for the owner (update the sketch artifact or a new one): what each pattern did in plain words, the table, and the sample charts, with any pattern whose drawing looks wrong called out. No tuning before the owner has seen it.
- [ ] **Step 5:** Commit the two result files:

```bash
git add docs/superpowers/backtests/2026-12-14-patterns-binance-top150.txt docs/superpowers/backtests/2026-12-14-patterns-binance-next150.txt
git commit -m "Pattern backtest results: top 150 Binance perps and the next 150"
```

- [ ] **Step 6:** Stop. The owner decides which patterns go to phase 2 (the Patterns tab), which is a new plan.

---

## Not in this plan

- The Patterns tab, scanning for patterns during a live scan, saving detections with millisecond timestamps, and a `/pattern_chart` route: phase 2, planned after the owner has seen Task 8.
- Tags page entries for the pattern names: phase 2.
- Tuning any `PATTERN` value.
