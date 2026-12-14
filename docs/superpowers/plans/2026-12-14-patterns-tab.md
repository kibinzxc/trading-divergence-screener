# Patterns Tab Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A "Patterns" tab that lists the flags, triangles and diagonal lines the last scan found, each with its chart frozen at the capture candle, as context only.

**Architecture:** The main scan already holds each coin's completed 4H and 1H frames; it runs `detect_patterns` on them and stores one JSON-safe row per detection in the scan state. A row carries its geometry as candle times, so a chart can be redrawn later from freshly fetched candles (the way divergence charts already work) and still end on the capture candle. The page gets a new tab that lists the rows and opens that chart.

**Tech Stack:** Python 3, Flask, pandas, matplotlib; the page is the HTML string inside `macd_divergence_screener_v5.py`; tests are `unittest` in `tests/`.

**Spec:** `docs/superpowers/specs/2026-12-14-pattern-scanner-design.md` ("Phase 2 design").

## Global Constraints

- **Context only.** The tab, its rows and its chart show no entry, stop, target, verdict, score or odds. The backtest found no pattern that beat random entries.
- The chart ends on the capture candle. No "Now" view, no live price, no "since then" facts.
- Every time shown is Philippine time (PHT), as elsewhere on the page.
- A pattern failure never costs a coin its divergence rows, and never stops a scan.
- `detect_patterns`, `PATTERN` and the divergence rows, verdicts and charts do not change.
- Everything stays in `macd_divergence_screener_v5.py`; the page reuses the existing tokens, classes and chart viewer. No new dependency.
- Commits carry no Co-Authored-By or "Generated with" line. No `git stash`, `git checkout`, `git reset`, no push.
- A screener is running on port 5099. Leave it alone; use another port (5199) for any manual check.

## Review Focus

- A scan state file written before this change (no `patterns` key) loads with an empty list, not an error.
- A chart asked for after a newer scan replaced the rows answers "scan again", never another coin's chart.
- The capture candle has scrolled out of the freshly fetched candles: a clear error, not a wrong drawing.
- A phone 380px wide: the table and the chart are readable without sideways scrolling of the page.
- A scan with no patterns, and a page opened before any scan: a sentence, not an empty table.

---

### Task 1: The scan records patterns and serves their frozen chart

**Files:**
- Modify: `macd_divergence_screener_v5.py` (server state, chart-pattern section, `scan_route`, `save_state` / `load_state`, routes)
- Test: `tests/test_patterns.py`, `tests/test_app.py`

**Interfaces:**
- Consumes: `detect_patterns(df, rules=PATTERN, pivots=None)` (dicts with `kind, side, state, sub, lines, anchors, touches, pole, break_level, stop_ref, captured_bar`; bars are positions in `df`), `render_pattern(df, pat, base, tf, narrow=False)`, `fresh_frame(exid, pair, tf, refresh=False)`, `ChartError`, `place_signal` (the model for placing saved times on a fresh frame), `TF_CFG`.
- Produces:
  - `pattern_name(pat) -> str`: one of `Bull flag`, `Bear flag`, `Ascending triangle`, `Descending triangle`, `Symmetrical triangle`, `Diagonal resistance`, `Diagonal support`.
  - `pattern_row(df, pat, pair, exchange, tf) -> dict`, JSON-safe: `pair, exchange, tf, kind, sub, side, state, name, n_touches, captured` (ms, the capture candle's close) and `geom`: `lines` as `[[t0, p0, t1, p1], ...]`, `touches` as `[[t, price], ...]`, `pole` as `[t0, p0, t1, p1]` or `None`, `break_level` (a number, or `[up, down]`), `at` (the capture candle). Every `t` is that candle's time in the form the divergence signals already store bar times.
  - `place_pattern(df, row) -> dict` in `detect_patterns`' shape, bars as positions in `df`, `stop_ref` always `None`, `break_level` a tuple when the row holds two values. Raises `ChartError("This pattern's candles are no longer in the chart's range. Scan again.")` when any stored time is not in `df`.
  - `_state["patterns"]`: the list of rows of the last scan, each with `id` = its position in the list. Saved and restored with the scan state.
  - `GET /patterns` -> `{"rows": [row without "geom", ...], "ts": iso or null}`.
  - `GET /pattern_chart?id=<int>&pair=<pair>[&w=narrow]` -> PNG. Unknown id, or an id whose row is another pair: 404 `{"error": "This pattern is not in the last scan any more. Scan again."}`. Fetch or placing failures: the same JSON error replies `_chart_reply` gives.

- [ ] **Step 1: Write the failing tests** in `tests/test_patterns.py`, using the existing fixtures (`RESIST_BREAK`, `TRIANGLE`, `FLAG_BREAK`):
  - `test_pattern_row_survives_json`: for each fixture detection, `place_pattern(df, json.loads(json.dumps(pattern_row(df, pat, "X/USDT:USDT", "binance", "4h"))))` equals the detection on `kind, side, state, sub, lines, touches, pole, captured_bar`, has `stop_ref is None`, and for the forming triangle `break_level` is a tuple equal to the original.
  - `test_pattern_chart_is_frozen`: placing the row on the same frame with 20 later candles appended gives the same bars, and `render_pattern` of it is byte-identical to `render_pattern` of the original detection with `stop_ref` set to `None`.
  - `test_place_pattern_needs_its_candles`: on `df.iloc[60:]` of a frame whose pattern starts before bar 60, `place_pattern` raises `ChartError`.
  - `test_pattern_name`: the seven names above from `kind / side / sub`.
  In `tests/test_app.py`, following its existing client tests:
  - `/patterns` returns the rows of `_state["patterns"]` without `geom`.
  - `/pattern_chart?id=99&pair=X` and a right id with the wrong pair both return 404 with the error JSON.
  - `load_state` on a file with no `patterns` key leaves `_state["patterns"] == []`; a `save_state` / `load_state` round trip keeps the rows.
- [ ] **Step 2: Run them and see them fail** (`python -m unittest tests.test_patterns tests.test_app`).
- [ ] **Step 3: Implement** `pattern_name`, `pattern_row`, `place_pattern` beside the chart-pattern code; add `"patterns": []` to `_state`, to `save_state` and to `load_state` (missing key -> `[]`); add the two routes.
- [ ] **Step 4: Hook the scan.** In `scan_pair`, right after `counter["analysed"] += 1`, for each of the 4H and 1H frames that passed `hist_min`: `detect_patterns(frame)` and `q.put(("pattern", pattern_row(...)))` for each. Wrap that block in its own `try / except` that logs `[BASE] patterns skipped: <error>` through the queue. In the generator loop a `"pattern"` item gets its `id`, is appended to a `patterns` list and is not sent to the page; `persist()` stores the list in `_state["patterns"]`. If the test suite has a harness that runs a scan against a fake exchange, add one assertion that the scan stores pattern rows; if it has none, say so in the report.
- [ ] **Step 5: Run the whole suite** (`python -m unittest discover -s tests`, about 2 minutes). All pass.
- [ ] **Step 6: Commit** (message starts `Patterns:`).

### Task 2: The Patterns tab and the Tags page entries

**Files:**
- Modify: `macd_divergence_screener_v5.py` (the `HTML` string: nav, a new `#pg-patterns` page, script, CSS; the Tags page data), `README.md` (one short paragraph)
- Test: `tests/test_app.py`

**Interfaces:**
- Consumes: `GET /patterns`, `GET /pattern_chart?id=&pair=&w=narrow` from Task 1; the page's `showPg`, its chart viewer for divergence rows, its PHT time helpers, the Tags page's `TAG_SAMPLES` / `tagSampleData` / `tagSample`, the Movers table and filter-button styles.
- Produces: the tab. Nothing later depends on it.

- [ ] **Step 1: Write the failing tests** in `tests/test_app.py`, in the style of the existing page tests: the page has a `Patterns` nav button after `Movers` and a `#pg-patterns` page; the page text says the patterns are context only and not entry signals; the Tags page data has an entry with a sample for each of `FLAG`, `TRIANGLE`, `DIAGONAL RESISTANCE`, `DIAGONAL SUPPORT`; the words `Stop` and `Entry` do not appear inside `#pg-patterns`.
- [ ] **Step 2: Run them and see them fail.**
- [ ] **Step 3: Build the tab.**
  - Nav button `Patterns` between `Movers` and `Calendar`.
  - Heading `Patterns — chart setups in the last scan`; under it: `Context only, not entry signals. In the backtest no pattern beat random entries dependably. See Tags for what each pattern looks like.`
  - One row of filter buttons: `All`, `Flags`, `Triangles`, `Lines` (resistance and support).
  - Table columns: `Coin`, `TF`, `Pattern` (the row's `name`), `State`, `Touches`, `Captured` (PHT). Order: `broke out` first, then `at the line`, then `forming`; inside a state the latest capture first, then coin A to Z. Bullish and bearish use the page's up and down colours on the pattern name; nothing else is coloured.
  - Clicking a row opens its chart in the viewer the divergence rows use, showing only that image (`/pattern_chart`, `w=narrow` on a phone exactly as divergence charts decide it). No Now / Signal switch, no facts sentence. A chart error shows its message in the viewer.
  - The rows load when the tab is opened and again when a scan finishes. Before any scan: `No scan yet. Run a scan on the Scan tab; patterns are found in the same pass.` A scan with none: `No patterns in the last scan.`
  - At 380px the page does not scroll sideways (follow what the Movers table does on a phone).
- [ ] **Step 4: Tags page.** A `Chart patterns` group with `FLAG`, `TRIANGLE`, `DIAGONAL RESISTANCE`, `DIAGONAL SUPPORT`: one or two plain sentences each saying what the scanner requires (flag: a sharp move of 3 ATR within 10 candles, then 5 to 30 candles drifting against it between two near-parallel lines, giving back under half; triangle: two lines closing in, 5 touches between them, shown from halfway to nine tenths of the way to the point where they meet; diagonal: a sloping line through 3 swing highs or lows at least 30 candles apart end to end, with no close beyond it), the three states (`forming`, `at the line`, `broke out`) in one sentence, and that it is context only. Each gets a sample drawn like the other tag samples (inline SVG from fixed made-up numbers, captioned as an example): candles, the line or lines, rings on the touches, the flag's pole shaded.
- [ ] **Step 5: README:** one short paragraph on the Patterns tab (filled by the normal scan, context only, the chart is frozen at capture).
- [ ] **Step 6: Run the whole suite.** All pass.
- [ ] **Step 7: Look at it.** Start the app on port 5199, run a scan limited to a few symbols (the Scan tab's symbol box, e.g. `BTC, ETH, SOL, DOGE, XRP, SUI`), open the Patterns tab and one chart, and the Tags page's new group, at 1280px and 380px wide. Save the four screenshots where the report says. Stop only the process you started.
- [ ] **Step 8: Commit** (message starts `Patterns tab:`).
