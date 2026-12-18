# Reversal patterns Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Detect double top / bottom, head and shoulders (and inverse) and rising / falling wedges on 4H and 1H alongside the existing flags, triangles and diagonal lines, and show them everywhere those appear.

**Architecture:** Three new detectors inside `detect_patterns` (`macd_divergence_screener_v5.py` ~642), reusing its swing points, fitted lines, `_break_bar`, `_min_risk` and output dict, so the scan, Patterns tab, Watch rows, `+ PATTERN`, pattern chart and `--backtest-patterns` pick them up. Then the page's names, filters, Tags samples and README.

**Tech Stack:** Python 3, pandas, numpy, Flask, matplotlib; `unittest`; page script tested in node.

**Spec:** `docs/superpowers/specs/2026-12-18-reversal-patterns-design.md`

## Global Constraints
- One file `macd_divergence_screener_v5.py` plus `README.md` and tests; no new dependency.
- Completed candles only; no lookahead (`detect_patterns(df.iloc[:i+1])` sees only bar i and before); same slice -> same result.
- All distances in ATR at the last candle, from `PATTERN`; new numbers go into `PATTERN` with these names and values: `dbl_gap` (10, 100), `dbl_tol_atr` 1.0, `dbl_depth_atr` 2.5, `hs_span` 120, `hs_head_atr` 1.0, `hs_shoulder_atr` 1.5, `hs_symmetry` (0.4, 2.5).
- Output dict per detection exactly as today's detectors: `kind, side, state, sub, lines, anchors, touches, pole (None), break_level, stop_ref, captured_bar, now` (`now` = `{"break_bar": j}` when broke out; for forming double / H&S `{"gap_pct": distance of the last close to the neckline as % of price}`; forming wedge `{"progress": ...}` as triangles).
- States `forming` / `broke out` only; a break older than `break_bars` (3) candles is not reported; after a break the last close must still be beyond the line.
- Patterns stay context only: no change to answer rules, Watch rows or `+ PATTERN` code beyond what the new kinds need.
- No `Co-Authored-By` / "Generated with Claude Code" lines in commits.

## Review Focus
1. A wedge or double whose lines come from swing points still forming at the last candle -> must not appear (5/5 pivots confirmed only) — test in Task 1.
2. `--backtest-patterns` on a frame containing a forming double / H&S (one line, not two) -> `resolution` must not crash (Task 1 test).
3. A coin with both a double top and a double bottom on one frame -> both reported, each with its own side; the Watch row picks the one agreeing with the 4H trend (Task 1 test on `detect_patterns` output).
4. Pattern chart for a one-line pattern (neckline) -> draws without an apex / second line (Task 1 test on `pattern_figure`).
5. Patterns tab filter for a new kind with no rows -> the empty-state text, not a blank table (Task 2 test).

---

### Task 1: The three detectors

**Files:** Modify `macd_divergence_screener_v5.py` (`PATTERN` ~390, `detect_patterns` ~642 and new helpers beside `_triangle` / `_flags`, `pattern_name` ~2987, `resolution` ~3412, `pattern_label` ~3496, the forming tables in `run_pattern_backtest`, `pattern_figure` / `draw_pattern` / `apex_bar` if one line breaks them). Test: `tests/test_patterns.py` (new classes `Doubles`, `HeadShoulders`, `Wedges`; fixtures in `tests/helpers.py` built with `zigzag_df`).

**Interfaces — Produces:**
- `_doubles(df, hi, lo, rules) -> list[dict]` (at most one top, one bottom), `_head_shoulders(df, hi, lo, rules) -> list[dict]` (at most one per side), `_wedges(df, ups, downs, rules) -> list[dict]` (at most one per side), all called from `detect_patterns` with the swing points and fitted lines it already has.
- kinds `"double"` (sub `"TOP"` / `"BOTTOM"`), `"head_shoulders"` (sub `None` / `"INVERSE"`), `"wedge"` (sub `"RISING"` / `"FALLING"`).
- `pattern_name`: "Double top", "Double bottom", "Head and shoulders", "Inverse head and shoulders", "Rising wedge", "Falling wedge".
- `lines`: double and H&S one line (the neckline, from its first point to the last candle); wedge two lines, upper then lower (as `_two_lines`). `anchors`: the swing bars that define the shape (two lows / three lows + two neckline highs / the four line anchors).
- `resolution(df, i, pat, max_bars, rules)` for a one-line forming pattern: `"expected"`-direction close beyond the neckline by `touch_atr` -> that direction ("up"/"down"); a close beyond `stop_ref` -> the other direction; else "neither". The backtest prints new forming kinds in the flags-style "expected / other way / neither" table.

Rules (bullish form; bearish is the mirror on highs — exact values from Global Constraints):
- Double bottom: the latest swing low L2 and an earlier swing low L1 with `dbl_gap` candles between, `|L1 - L2| <= dbl_tol_atr * ATR`, no low below `min(L1, L2)` from L1 to the last candle, neckline = highest high between L1 and L2, `neckline - min(L1, L2) >= dbl_depth_atr * ATR`. Forming: last close between the lows and the neckline. Broke out: `_break_bar` on the neckline (upper). Stop: `min(L1, L2)` minus `stop_atr`, through `_min_risk`.
- Inverse H&S: three consecutive swing lows LS, H, RS within `hs_span` candles; `H <= min(LS, RS) - hs_head_atr * ATR`; `|LS - RS| <= hs_shoulder_atr * ATR`; `(RS - H) / (H - LS)` in bars within `hs_symmetry`; nothing below H from LS on; neckline through the highest high between LS and H and the highest high between H and RS (sloped line). Forming / broke out as for the double. Stop: RS minus `stop_atr`.
- Falling wedge: from the fitted `ups` / `downs` (2+ touches each), both lines falling by more than `line_flat_atr` over first touch to last candle, the lower line falling faster than the upper (converging: `d.slope < u.slope`), touches overlapping in time, at least `tri_min_touches` touches in all, the last (or break) candle within `tri_window` of first touch -> apex. Broke out up through the upper line only. Stop: lower line at the last candle (forming) or the last swing low before the break (broke out), minus `stop_atr`, through `_min_risk`. Rising wedge: mirror, breaks down.
- Several qualifying: keep one per kind and side — most recent break, then most touches, then most recent last touch.

- [ ] **Step 1: Write the failing tests.** Per pattern and side (6 shapes): a `zigzag_df` fixture that is detected with the expected `kind, sub, side, state`, neckline / lines and touch bars; the same fixture one candle after a break is `broke out` with `now["break_bar"]`; four candles after the break it is gone. Near misses not detected: double lows 1.5 ATR apart; a lower low between the two; head only 0.5 ATR below the shoulders; wedge lines diverging; a falling wedge broken downward. No lookahead: a pattern detected on `df.iloc[:i+1]` keeps its anchors for `df.iloc[:i+2]`. A frame with a double top and a double bottom reports both. `resolution` on a forming double returns "up" / "down" / "neither" without error. `pattern_figure` renders a forming double and a broken wedge (PNG bytes start with the PNG header).
- [ ] **Step 2: Run** `python -m unittest tests.test_patterns -v` -> new tests FAIL.
- [ ] **Step 3: Implement** the three helpers, the `PATTERN` keys, `pattern_name`, `resolution`, `pattern_label` and the backtest table grouping.
- [ ] **Step 4: Run** the full suite `python -m unittest discover -s tests` (478 before) -> PASS. Then `python macd_divergence_screener_v5.py --backtest-patterns --pairs 20` finishes without error and its table lists the new kinds.
- [ ] **Step 5: Commit** `git commit -m "Patterns: double top / bottom, head and shoulders (and inverse), rising / falling wedge, detected with the flags, triangles and lines"`

### Task 2: Page, Tags samples, README

**Files:** Modify `macd_divergence_screener_v5.py` (Patterns tab filter buttons ~5097, `PT_TIP` ~6795, `ptPick` filter mapping ~6777, `TIP` / `TAG_GROUPS` 'Chart patterns' group ~5508, `SAMPLES` / `patSampleData` ~5583 / `patternSvg` ~5694), `README.md`. Test: `tests/test_app.py` (`Page`, `PageLogic`; the existing `test_pattern_samples_meet_the_scanner_rules` style).

**Interfaces — Consumes:** kinds and names from Task 1. **Produces:** filters `data-pf="double"`, `"head_shoulders"`, `"wedge"` labelled "Doubles", "H&S", "Wedges"; `PT_TIP` entries `double: 'DOUBLE TOP / BOTTOM'`, `head_shoulders: 'HEAD AND SHOULDERS'`, `wedge: 'WEDGE'`; the same three names in `TIP` and in the 'Chart patterns' `TAG_GROUPS` entry, each with a drawn sample.

- [ ] **Step 1: Write the failing tests:** the Patterns tab has the three new filters; `ptPick(rows, 'double')` etc. pick only their kind; an empty filter shows the tab's empty-state text; `TAG_GROUPS` 'Chart patterns' lists the seven names; every new sample's numbers, fed to the Python detector as a frame, are detected as that kind and side (as the existing sample test does).
- [ ] **Step 2: Run** -> FAIL.
- [ ] **Step 3: Implement**; README's Patterns paragraph and Tags sentence list the new kinds (context only, as today).
- [ ] **Step 4: Run** the full suite -> PASS.
- [ ] **Step 5: Commit** `git commit -m "Patterns tab filters, Tags samples and README for doubles, head and shoulders and wedges"`

### Task 3: Real examples for the owner's check

**Files:** none in the repo (output under the scratchpad).

- [ ] **Step 1:** Run `python macd_divergence_screener_v5.py --backtest-patterns --pairs 60 --samples 4 --exchange binance` (or the scan on recent coins) so that at least 10 and at most 20 sample PNGs of the new kinds, both sides, are written; keep them outside the repo.
- [ ] **Step 2:** Report the PNG paths with each one's coin, timeframe, kind, side, state and capture time. The controller puts them on a page for the owner.
