# Patterns order and Scan / Patterns links Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Order the Patterns tab by how fresh each pattern is, link Scan rows and Patterns rows to each other, and draw a same-timeframe pattern and divergence on each other's chart.

**Architecture:** Each detection gains one `now` fact that the detector already computes; the page sorts and words it. The page joins the two lists it already holds (`pendR`, `_prows`) by pair and exchange for the chip and the Divergence column. Each chart route looks up the other kind in the last scan, places it by time and passes it to the figure function as an optional argument; with nothing to pass, both charts are exactly today's.

**Tech Stack:** Python 3, Flask, pandas, numpy, matplotlib; the page's inline JavaScript; `unittest` (page logic is run through node by `PageLogic.js_value` in `tests/test_app.py`).

**Spec:** `docs/superpowers/specs/2026-12-14-patterns-order-and-scan-chips-design.md`. Mockup: https://claude.ai/artifact/FacSpWgnAtXDdciDofGbX5

## Global Constraints

- One Python file, `macd_divergence_screener_v5.py`. No new dependency.
- Work on a branch `feature/patterns-order-and-links` cut from `main` (create it before Task 1).
- Commit messages: plain, no `Co-Authored-By` and no "Generated with" line (owner's rule).
- No grade, tier, score or backtest result per pattern. "Stop" and "Entry" never appear in the Patterns tab's HTML or in a pattern row's HTML (existing tests assert this; keep them passing).
- The chip and the Divergence column take no part in a Scan row's answer, score, filters or sort.
- No change to `detect_patterns`' rules, to which patterns it returns, or to `--backtest-patterns` output. The new `now` key is additive.
- Nothing is drawn across timeframes. The divergence's Entry / Stop / R lines are not drawn on the pattern chart; the pattern's Break / Stop lines are not drawn on the Scan chart.
- Times shown are Philippine time through the existing `phtWhen` / `pht_tick`.
- Run all tests with `python -m unittest discover -s tests -v`; every task ends with the whole suite green.

## Review Focus

1. A pattern row saved by an older scan has no `now` (the state file is not versioned for this): the row must still render (Now shows a dash) and sort last within its state. Test in Task 2.
2. A coin with both a bullish and a bearish Scan row: the chip appears on both rows, and the Divergence cell lists both. Test in Task 3.
3. A divergence whose signal bar is the still-open candle (`forming`) or is otherwise after the pattern's capture candle: it is not drawn on the pattern chart (the chart ends on the capture candle). Test in Task 5.
4. The other kind cannot be placed on the fetched candles (`ChartError` from `place_pattern` / `place_signal`), or the `pat` id in the chart address is stale: the chart is drawn without it, status 200. Tests in Tasks 4 and 5.
5. A pattern whose first touch is left of the Scan chart's window: only the part in view is drawn and the chart's x and y limits are the same as without the pattern. Test in Task 4.

---

### Task 1: The `now` fact on a detection and its saved row

**Files:**
- Modify: `macd_divergence_screener_v5.py` (`_diagonal`, `_triangle`, `_flags`, `pattern_row`)
- Test: `tests/test_patterns.py`

**Interfaces:**
- Produces: every dict from `detect_patterns` has `"now"`, a dict with exactly one key:
  - `{"break_bar": int}` when `state == "broke out"` (the break candle's bar position; `j` in `_diagonal` / `_triangle`, `at` in `_flags`)
  - `{"gap_pct": float}` for `at the line` / `near the line`: `abs(level - close[last]) / close[last] * 100`
  - `{"progress": float}` for a forming triangle: `(last - t0) / (apex - t0)`
  - `{"bars": int}` for a forming flag: `last - h` (candles since the pole ended)
- Produces: `pattern_row(...)["now"]`, the same dict JSON-safe, with `break_bar` replaced by `"break_ms"`: the break candle's close time in ms (`ms(break_bar) + TF_CFG[tf]["minutes"] * 60_000`, as `captured` is computed).

- [ ] **Step 1: Write the failing tests** in `tests/test_patterns.py`, using the frames the existing classes already build (`RESIST_BREAK` and the fixtures used by `Diagonals`, `Triangles`, `Flags`; helper `one(df, kind)`):

```python
class NowFact(unittest.TestCase):
    def test_broke_out_names_its_break_candle(self):
        pat = one(zigzag_df(RESIST_BREAK), "resistance")
        self.assertEqual(pat["state"], "broke out")
        j = pat["now"]["break_bar"]
        self.assertEqual(list(pat["now"]), ["break_bar"])
        self.assertTrue(pat["captured_bar"] - 3 < j <= pat["captured_bar"])

    def test_at_and_near_the_line_give_the_distance_in_percent(self):
        # use the existing "at the line" and "near the line" diagonal fixtures of Diagonals
        for df, state in ((AT_LINE_DF, "at the line"), (NEAR_LINE_DF, "near the line")):
            pat = one(df, "resistance")
            close = float(df["close"].iloc[-1])
            self.assertEqual(pat["state"], state)
            self.assertAlmostEqual(pat["now"]["gap_pct"], abs(pat["break_level"] - close) / close * 100)

    def test_forming_triangle_gives_its_progress(self):
        pat = one(FORMING_TRIANGLE_DF, "triangle")
        self.assertTrue(0.5 <= pat["now"]["progress"] <= 0.9)

    def test_forming_flag_counts_candles_since_the_pole(self):
        pat = one(FORMING_FLAG_DF, "flag")
        self.assertEqual(pat["now"]["bars"], pat["captured_bar"] - pat["pole"][2])

    def test_row_keeps_the_fact_through_json(self):
        df = zigzag_df(RESIST_BREAK)
        pat = one(df, "resistance")
        row = json.loads(json.dumps(m.pattern_row(df, pat, "ENS/USDT:USDT", "binance", "4h")))
        close_ms = int(df.index[pat["now"]["break_bar"]].timestamp() * 1000) + 240 * 60_000
        self.assertEqual(row["now"], {"break_ms": close_ms})
```

`AT_LINE_DF`, `NEAR_LINE_DF`, `FORMING_TRIANGLE_DF`, `FORMING_FLAG_DF` stand for the frames the existing `Diagonals`, `Triangles` and `Flags` tests already build for those states; reuse those builders, do not write new shapes.

- [ ] **Step 2: Run** `python -m unittest tests.test_patterns.NowFact -v`. Expected: FAIL with `KeyError: 'now'`.
- [ ] **Step 3: Add `"now"` to the dicts returned by `_diagonal`, `_triangle` and `_flags`, and to `pattern_row`**, with the values in Interfaces. In `_triangle`, carry `j` (or the progress) through `best`. Update the three docstrings by one clause each.
- [ ] **Step 4: Run** `python -m unittest tests.test_patterns tests.test_backtest -v`. Expected: PASS (the replay and its dedupe do not read `now`).
- [ ] **Step 5: Commit** `Patterns: each detection carries its "now" fact (break candle, distance to the line, progress to the tip, flag length)`.

---

### Task 2: Patterns tab: the Now column, the order, the scan time

**Files:**
- Modify: `macd_divergence_screener_v5.py` (the `#pg-patterns` HTML near line 4782; `PT_RANK`, `ptPick`, `ptRow`, `ptDetail`, `renderPatterns` near line 6388)
- Modify: `README.md` where it describes the Patterns tab's columns or order, if it does
- Test: `tests/test_app.py` (`Page.test_patterns_tab_is_context_only`, `PageLogic` pattern tests near line 1017)

**Interfaces:**
- Consumes: `row.now` from Task 1 (`break_ms` | `gap_pct` | `progress` | `bars`; may be missing on rows from an older scan).
- Produces: `ptNow(r) -> string` (plain text, no HTML): 
  - `break_ms`: `n = Math.round((r.captured - r.now.break_ms) / (TFM[r.tf].minutes * 60000))`; `'this candle'` / `'1 candle ago'` / `n + ' candles ago'`, then `', '` and `phtWhen(r.now.break_ms)` without its `' PHT'`
  - `gap_pct`: `r.now.gap_pct.toFixed(1) + '% away'`
  - `progress`: `Math.round(r.now.progress * 100) + '% to the tip'`
  - `bars`: `'1 candle'` / `n + ' candles'`
  - no `now`: `'—'`
- Produces: `ptPick(rows, f)` with the new order; the element `#ptWhen`.

- [ ] **Step 1: Change the tests.** In `test_patterns_tab_is_context_only`: the head is `["Coin", "TF", "Pattern", "State", "Now", "Touches"]` (Task 3 adds "Divergence"), the page contains `id="ptWhen"`, and the sub-line is exactly `Context only, not entry signals. Ordered by what happened most recently. In the backtest the short setups beat random shorts on 1H but not on 4H, on about 60 days of 1H history: a lead, not a rule. See Tags for what each pattern looks like.` Add `now` to the rows of `PATS` and replace the order tests:

```python
    ORDER = ("[{id:0, pair:'B/USDT:USDT', tf:'1h', kind:'flag', state:'forming', captured:9, now:{bars:9}},"
             " {id:1, pair:'A/USDT:USDT', tf:'1h', kind:'flag', state:'forming', captured:9, now:{bars:6}},"
             " {id:2, pair:'C/USDT:USDT', tf:'1h', kind:'triangle', state:'forming', captured:9, now:{progress:0.6}},"
             " {id:3, pair:'D/USDT:USDT', tf:'1h', kind:'triangle', state:'forming', captured:9, now:{progress:0.85}},"
             " {id:4, pair:'E/USDT:USDT', tf:'1h', kind:'resistance', state:'near the line', captured:9, now:{gap_pct:1.1}},"
             " {id:5, pair:'F/USDT:USDT', tf:'1h', kind:'support', state:'at the line', captured:9, now:{gap_pct:0.4}},"
             " {id:6, pair:'G/USDT:USDT', tf:'1h', kind:'support', state:'at the line', captured:9, now:{gap_pct:0.2}},"
             " {id:7, pair:'H/USDT:USDT', tf:'4h', kind:'triangle', state:'broke out', captured:9, now:{break_ms:1000}},"
             " {id:8, pair:'I/USDT:USDT', tf:'1h', kind:'support', state:'broke out', captured:9, now:{break_ms:5000}},"
             " {id:9, pair:'J/USDT:USDT', tf:'1h', kind:'support', state:'broke out', captured:9},"
             " {id:10, pair:'A/USDT:USDT', tf:'1h', kind:'support', state:'at the line', captured:9, now:{gap_pct:0.2}}]")

    def test_pattern_rows_are_ordered_by_freshness(self):
        pick = lambda f: self.js_value("ptPick(" + self.ORDER + ", '" + f + "').map(function(r){ return r.id; })")
        # broke out: latest break first, a row without the fact last; lines: closest first, ties coin A to Z;
        # forming: triangles furthest along first, then flags, fewest candles first
        self.assertEqual(pick("all"), [8, 7, 9, 10, 6, 5, 4, 3, 2, 1, 0])
        self.assertEqual(pick("flag"), [1, 0])
        self.assertEqual(pick("line"), [8, 9, 10, 6, 5, 4])

    def test_now_says_one_fact_per_state(self):
        H = 3600000
        say = lambda row: self.js_value("ptNow(" + row + ")", tz="America/New_York")
        cap = "Date.UTC(2026, 11, 14, 7, 0)"
        self.assertEqual(say("{tf:'1h', captured:" + cap + ", now:{break_ms:" + cap + "}}"), "this candle, Dec 14, 3:00 PM")
        self.assertEqual(say("{tf:'1h', captured:" + cap + ", now:{break_ms:" + cap + " - %d}}" % H), "1 candle ago, Dec 14, 2:00 PM")
        self.assertEqual(say("{tf:'4h', captured:" + cap + ", now:{break_ms:" + cap + " - %d}}" % (8 * H)), "2 candles ago, Dec 14, 7:00 AM")
        self.assertEqual(say("{tf:'1h', captured:1, now:{gap_pct:0.234}}"), "0.2% away")
        self.assertEqual(say("{tf:'1h', captured:1, now:{progress:0.849}}"), "85% to the tip")
        self.assertEqual(say("{tf:'1h', captured:1, now:{bars:1}}"), "1 candle")
        self.assertEqual(say("{tf:'1h', captured:1, now:{bars:6}}"), "6 candles")
        self.assertEqual(say("{tf:'1h', captured:1}"), "—")
```

In `test_pattern_row_colours_only_the_name_and_shows_pht`, the PHT assertion moves to a row with `now:{break_ms: ...}` and checks the Now cell (`data-l="Now"`). Add a `renderPatterns` assertion that `els.ptWhen.textContent` is `"Scanned Dec 14, 3:00 PM PHT"` for `_pts = '2026-12-14T07:00:00+00:00'` and empty for `_pts = null` (follow how `test_pattern_chart_address_and_empty_states` reads `els.ptEmpty`).

- [ ] **Step 2: Run** `python -m unittest tests.test_app -v`. Expected: the changed tests FAIL (`ptNow is not defined`, old order, old head).
- [ ] **Step 3: Implement.** HTML: replace the `Captured` `<th>` with `<th title="...">Now</th>` (the tooltip says what each state shows), add `<div class="sig-sub" id="ptWhen"></div>` in the header's right side, new sub-line text. JS: add `ptNow`; `ptPick` sorts by `PT_RANK`, then the per-state key (a missing `now` sorts last in its state), then coin A to Z; `ptRow`'s last cell becomes `<td class="num" data-l="Now">` with `calEsc(ptNow(r))`; `renderPatterns` fills `#ptWhen`. Update the phone-layout CSS label if it names "Captured" (near line 4500).
- [ ] **Step 4: Run** `python -m unittest tests.test_app -v`. Expected: PASS.
- [ ] **Step 5: Commit** `Patterns tab: a Now column in place of Captured, rows ordered by freshness, the scan time once above the table`.

---

### Task 3: The chip on a Scan row and the Divergence column

**Files:**
- Modify: `macd_divergence_screener_v5.py` (`buildRow`, `tagsCard`, `detailRow` line 6091, the `#resB` click handler, the `#picks` click handler, `ptRow`, `ptDetail` colspan, the `#ptB` click handling, `loadPatterns`, the `done` handler, the page-start load of `/signals`; `#pg-patterns` table head; CSS for the chip)
- Modify: `README.md`, one or two sentences where the Scan and Patterns tabs are described
- Test: `tests/test_app.py` (`PageLogic` / `OpenedRow`, which load `real_rows()`)

**Interfaces:**
- Consumes: `ptPick`, `ptNow`, `_prows`, `pendR`, `rowKey`, `primaryTf`, `ANS`, `tfLabel`, `setTab`, `matches`, `verdict`, `showPg`.
- Produces (JS):
  - `ptFor(r, tf) -> rows`: the patterns in `_prows` with `r.pair` and `r.exchange` (and `tf` when given), in `ptPick(_, 'all')` order. Task 4 uses it.
  - `patChips(r) -> html`: `''` when none; else one `<button type="button" class="tag pchip" data-pid="ID" title="TIP text">NAME STATE TF</button>` for the first of `ptFor(r)` and, when there are more, `<span class="tag">+N</span>`. Text is `r.name + ' ' + r.state + ' ' + tfLabel(r.tf)`, e.g. `Diagonal support broke out 1H`. The tooltip is the existing `TIP` entry: `FLAG`, `TRIANGLE`, `DIAGONAL RESISTANCE` or `DIAGONAL SUPPORT`.
  - `ansWord(own, s) -> string`: the expression now inline at line 6091 (`own.verdict === 'enter' && s.forming ? 'Yes (early)' : ANS[own.verdict]`), extracted.
  - `ptDivs(p) -> [{k, side, tf, ans}]`: for every Scan row with `p.pair` and `p.exchange`, one entry per timeframe in its `signals`; `k = rowKey(row)`, `ans = ansWord(row.verdicts[tf], row.signals[tf])`; entries on `p.tf` first.
  - `openScanRow(k)`: the body of the `#picks` click handler from `openKey = ...` on, extracted, preceded by `showPg('scan')`.
  - `openPattern(id)`: `showPg('patterns')`, filter to All (`_pf = 'all'` and the active button), `_popen = id`, `renderPatterns()`, scroll that row into view.

- [ ] **Step 1: Write the failing tests** in `PageLogic` (set `pendR` and `_prows` inside the evaluated expression, as existing tests set `_prows`). Build `R` as two Scan rows of one coin from `real_rows()` shapes: pair `'AAA/USDT:USDT'`, exchange `'binance'`, one `bullish` with `signals` on `1h`, one `bearish` with `signals` on `4h`, each with `verdicts`; and `P` as three patterns: AAA 1h support `broke out`, AAA 4h triangle `forming`, BBB 1h flag.

```python
    def test_scan_row_shows_its_coins_first_pattern_and_the_count(self):
        h = self.js_value("(pendR = " + R + ", _prows = " + P + ", [patChips(pendR[0]), patChips(pendR[1]), patChips({pair:'ZZZ/USDT:USDT', exchange:'binance'})])")
        for chip in h[:2]:                                   # both sides of the coin carry it
            self.assertIn('class="tag pchip" data-pid="0"', chip)
            self.assertIn(">Diagonal support broke out 1H</button>", chip)
            self.assertIn('<span class="tag">+1</span>', chip)
        self.assertEqual(h[2], "")

    def test_a_pattern_on_another_exchange_is_not_this_rows(self):
        self.assertEqual(self.js_value("(_prows = " + P + ", patChips({pair:'AAA/USDT:USDT', exchange:'okx'}))"), "")

    def test_collapsed_row_and_tags_card_carry_the_chips(self):
        row, card = self.js_value("(pendR = " + R + ", _prows = " + P + ", [buildRow(pendR[0]), tagsCard(pendR[0])])")
        self.assertIn('data-pid="0"', row)
        self.assertIn('data-pid="0"', card)
        self.assertIn('data-pid="1"', card)                  # the opened row lists every pattern

    def test_divergence_cell_lists_the_coins_divergences_own_timeframe_first(self):
        d = self.js_value("(pendR = " + R + ", _prows = " + P + ", [ptDivs(_prows[0]), ptDivs(_prows[1]), ptDivs(_prows[2])])")
        self.assertEqual([(x["side"], x["tf"]) for x in d[0]], [("bullish", "1h"), ("bearish", "4h")])
        self.assertEqual([(x["side"], x["tf"]) for x in d[1]], [("bearish", "4h"), ("bullish", "1h")])
        self.assertEqual(d[2], [])
        row = self.js_value("(pendR = " + R + ", _prows = " + P + ", [ptRow(_prows[0]), ptRow(_prows[2])])")
        self.assertIn('class="pdiv"', row[0])
        self.assertIn("Bullish 1H · ", row[0])
        self.assertIn('<td data-l="Divergence">—</td>', row[1])
        for h in row:
            for word in ("Stop", "Entry", "stop", "entry"):
                self.assertNotIn(word, h)

    def test_the_links_open_the_other_tab_on_that_row(self):
        got = self.js_value("(pendR = " + R + ", _prows = " + P + ", _pts = 'x', hasScanned = true, af = 'bull',"
                            " openPattern(1), [_popen, _pf, document.getElementById('pg-patterns').classList.contains('active')])")
        self.assertEqual(got, [1, "all", True])
        got = self.js_value("(pendR = " + R + ", _prows = " + P + ", hasScanned = true, openScanRow(rowKey(pendR[1])),"
                            " [openKey === rowKey(pendR[1]), document.getElementById('pg-scan').classList.contains('active')])")
        self.assertEqual(got, [True, True])
```

Also change `test_patterns_tab_is_context_only`'s head to `["Coin", "TF", "Pattern", "State", "Now", "Divergence", "Touches"]`. If `js_value`'s DOM stub lacks something these need (`classList` on `pg-*`, `scrollIntoView`), extend the stub in `PageLogic.setUpClass` the way it already stubs `els`.

- [ ] **Step 2: Run** `python -m unittest tests.test_app -v`. Expected: the new tests FAIL (`patChips is not defined`).
- [ ] **Step 3: Implement the functions in Interfaces and wire them:**
  - `buildRow`: `patChips(r)` goes first inside the Coin cell's `.sub`, before the two tags.
  - `tagsCard`: after the tags, one line per pattern of `ptFor(r)`: its chip and the first sentence of its `TIP` text, as the tags are listed.
  - `#resB` click handler: first branch, `e.target.closest('.pchip')` calls `openPattern(+dataset.pid)` and returns, so the row does not toggle.
  - `ptRow`: a `<td data-l="Divergence">` after Now: for each of `ptDivs(r)` a `<button type="button" class="pdiv" data-k="K">Side TF &middot; Answer</button>` (`Bullish` / `Bearish`), or `—` when none. `ptDetail`'s colspan becomes 7. The `#ptB` click handling: a `.pdiv` click calls `openScanRow(dataset.k)` and does not toggle the pattern row.
  - Head: `<th title="...">Divergence</th>` after Now.
  - Both lists must be on the page for either link: `loadPatterns` re-renders the Scan table when `hasScanned`, and is also called where the page loads saved `/signals` at start; the Scan table's render path re-renders the Patterns table when that tab has rows. Keep the existing "an older reply is dropped" behaviour.
  - CSS: `.pchip` and `.pdiv` look like tags, are buttons with no default border, cursor pointer; `.pchip` uses the violet tokens (`--violet`, `--violet-bg`).
- [ ] **Step 4: Run** `python -m unittest tests.test_app -v`. Expected: PASS.
- [ ] **Step 5: Start the app** (`python macd_divergence_screener_v5.py`), run a scan, and check by hand: a chip on a Scan row opens that pattern's chart; a Divergence button opens that Scan row; a Scan row still opens and closes on a click elsewhere in the row.
- [ ] **Step 6: Commit** `Scan rows carry a chip for the coin's chart pattern and Patterns rows a Divergence column; each opens the other tab on that row`.

---

### Task 4: The pattern on the Scan chart

**Files:**
- Modify: `macd_divergence_screener_v5.py` (`pattern_figure`, new `draw_pattern`, `chart_figure`, `render_chart`, `chart_route`, the JS function that builds the `/chart?` address)
- Test: `tests/test_app.py` (`Chart` class, `Routes`), `tests/test_patterns.py` (`PatternChart` stays green)

**Interfaces:**
- Consumes: `ptFor(r, tf)` (Task 3), `place_pattern(df, row)`.
- Produces:
  - `CHART_PAT = "#B3A6D6"` beside `CHART_HUES`.
  - `draw_pattern(ax, pat, start, color, ring) -> float`: the block of `pattern_figure` that draws the lines (solid to the capture candle, dashed 8 on, stopped at a triangle's apex), the pole shade and the touch rings, with x positions `bar - start`; `ring` is the rings' edge colour; returns the right-most bar drawn. `pattern_figure` calls it with amber and `fg`, so its output is unchanged.
  - `chart_figure(df, d, sig, narrow=False, view="signal", forming=False, pat=None)` and `render_chart(..., pat=None)`.
  - `/chart` accepts optional `pat` (pattern id) and `pcap` (its `captured`).

- [ ] **Step 1: Write the failing tests.** In `Chart` (reuse how its tests build `df`, `d`, `sig`; build `pat` with `detect_patterns` on a frame that has both, or place a hand-made detection dict with one line and three touches whose first touch is before `d["a_start"] - 10`):

```python
    def test_now_view_draws_the_pattern_without_moving_the_chart(self):
        plain = m.chart_figure(df, d, sig, view="now")
        both = m.chart_figure(df, d, sig, view="now", pat=pat)
        ax0, ax1 = plain.axes[0], both.axes[0]
        self.assertEqual(ax1.get_xlim(), ax0.get_xlim())
        self.assertEqual(ax1.get_ylim(), ax0.get_ylim())
        violet = [l for l in ax1.lines if l.get_color() == m.CHART_PAT]
        self.assertGreaterEqual(len(violet), 2)              # the line and its rings
        self.assertEqual(len(both.axes[1].lines), len(plain.axes[1].lines))   # nothing on the MACD panel
        self.assertIn("diagonal support, broke out", both.axes[1].get_xlabel().lower())
        self.assertEqual([t.get_text() for t in ax1.texts], [t.get_text() for t in ax0.texts])   # no Break / Stop labels added

    def test_signal_view_ignores_the_pattern(self):
        a = m.chart_figure(df, d, sig, view="signal", pat=pat)
        self.assertFalse([l for l in a.axes[0].lines if l.get_color() == m.CHART_PAT])
```

In `Routes` (follow `test_pattern_chart_is_drawn_on_fresh_candles` for stubbing `_fetch_frame`, and the existing `/chart` route test for a results row): with a results row and a pattern row of the same pair, exchange and tf in `_state`, `/chart?...&view=now&pat=0&pcap=<captured>` is 200 PNG; the same with `pat=99`, with a wrong `pcap`, and with fresh candles that no longer reach the pattern's first touch (but still hold the signal) is also 200 PNG.

- [ ] **Step 2: Run** `python -m unittest tests.test_app.Chart tests.test_app.Routes -v`. Expected: FAIL (`unexpected keyword argument 'pat'`).
- [ ] **Step 3: Implement.** Extract `draw_pattern`. In `chart_figure`, when `pat` is given and `view == "now"`: after the level labels are placed and the limits are final, remember `ax.get_xlim()` / `ax.get_ylim()`, call `draw_pattern(ax, pat, lo, CHART_PAT, CHART_PAT)`, restore both limits (the axes clip what is outside), and add `"violet: <name>, <state>"` to the notes under the axis (name as `pattern_figure`'s title words it). In `chart_route`: when `pat` and `pcap` are given, take `_state["patterns"][int(pat)]` under the lock if it matches the row's `pair`, `exchange`, `tf` and `captured`, `place_pattern` it inside `try/except ChartError`, and pass the result or `None`. JS: the `/chart?` address adds `&pat=ID&pcap=CAPTURED` for `ptFor(r, tf)[0]` when there is one.
- [ ] **Step 4: Run** `python -m unittest discover -s tests -v`. Expected: PASS, `PatternChart` included.
- [ ] **Step 5: Commit** `Scan chart: the Now view draws the coin's same-timeframe pattern (lines and touches, violet) without changing the chart's window or levels`.

---

### Task 5: The divergence on the pattern chart

**Files:**
- Modify: `macd_divergence_screener_v5.py` (`chart_figure`'s nested `ab` becomes module-level `draw_ab`; `pattern_span`, `pattern_figure`, `render_pattern`, `pattern_chart_route`)
- Modify: `docs/superpowers/specs/2026-12-14-pattern-scanner-design.md`: one line under "The chart, frozen at capture" pointing to this change (it says "no MACD panel")
- Test: `tests/test_patterns.py` (`PatternChart`), `tests/test_app.py` (`Routes`)

**Interfaces:**
- Consumes: `draw_pattern`, `CHART_PAT` (Task 4), `place_signal(df, sig)`.
- Produces:
  - `draw_ab(a, ia, ib, ya, yb, lbl, lo, bull, narrow)`: `ab` moved out of `chart_figure` unchanged in what it draws; both figures call it.
  - `pattern_figure(df, pat, base, tf, narrow=False, divs=())` and `render_pattern(..., divs=())`; `divs` is a sequence of `(d, sig)` as `place_signal` and the saved signal give them.
  - `pattern_span(pat, divs=())`: the first bar becomes `min(today's first bar, min(d["a_start"] - 10 for each div))`, not below 0; the end is unchanged.

- [ ] **Step 1: Write the failing tests** in `PatternChart` (`d`, `sig` from a divergence fixture placed on the same frame as `pat`, with `d["signal_bar"] <= pat["captured_bar"]`):

```python
    def test_a_divergence_adds_the_macd_panel(self):
        fig = m.pattern_figure(df, pat, "ENS", "4h", divs=[(d, sig)])
        self.assertEqual(len(fig.axes), 2)
        ax, am = fig.axes
        start, end = m.pattern_span(pat, [(d, sig)])
        self.assertLessEqual(start, max(0, d["a_start"] - 10))
        self.assertEqual(end, pat["captured_bar"] + 1)                     # still ends on the capture candle
        self.assertTrue([l for l in ax.lines if l.get_color() == m.CHART_PAT])      # the pattern is violet here
        amber = m.CHART_HUES[2]
        self.assertTrue([l for l in ax.lines if l.get_color() == amber])            # A to B on price
        self.assertTrue([l for l in am.lines if l.get_color() == amber])            # and on MACD
        self.assertIn("bearish divergence A to B", ax.get_title())                  # side as the fixture's
        labels = [t.get_text() for t in ax.texts]
        self.assertFalse([t for t in labels if t.startswith(("Entry", "1R", "2R", "3R"))])

    def test_without_a_divergence_it_is_todays_chart(self):
        fig = m.pattern_figure(df, pat, "ENS", "4h")
        self.assertEqual(len(fig.axes), 1)
        self.assertFalse([l for l in fig.axes[0].lines if l.get_color() == m.CHART_PAT])

    def test_a_divergence_after_the_capture_candle_is_left_out(self):
        late = dict(d, signal_bar=pat["captured_bar"] + 1)
        self.assertEqual(len(m.pattern_figure(df, pat, "ENS", "4h", divs=[(late, sig)]).axes), 1)
```

In `Routes`: with a pattern row and a results row of the same pair, exchange and tf, `/pattern_chart` is 200 PNG; it is also 200 PNG when the results row's signal cannot be placed on the fetched candles, when the results row is on another exchange, and when the coin has both a bullish and a bearish row with a signal on that tf.

- [ ] **Step 2: Run** `python -m unittest tests.test_patterns.PatternChart tests.test_app.Routes -v`. Expected: FAIL (`unexpected keyword argument 'divs'`).
- [ ] **Step 3: Implement.** Move `ab` out as `draw_ab`. In `pattern_figure`: drop any div whose `d["signal_bar"] > pat["captured_bar"]`; with none left, today's code path exactly. With some: `fig.subplots(2, 1, sharex=True, gridspec_kw={"height_ratios": [3, 2]})`, both panels styled as `chart_figure` styles its two; the pattern through `draw_pattern` in `CHART_PAT`; for each div `draw_ab` on the price panel and on the MACD panel, plus the MACD and signal lines, the zero line and the crossover dots as `chart_figure` draws them (bars offset by the new `start`); the title gains `, <side> divergence A to B`; the x label and ticks go on the lower panel and name the MACD lines. No level from `sig` is drawn. In `pattern_chart_route`: under the lock collect `row["signals"][tf]` for every results row with this pattern's `pair` and `exchange`; `place_signal` each inside `try/except ChartError`, keeping the ones that place; pass them as `divs`.
- [ ] **Step 4: Run** `python -m unittest discover -s tests -v`. Expected: PASS.
- [ ] **Step 5: Start the app, scan, and open** a pattern whose Divergence column names its own timeframe: two panels, violet pattern, amber A to B, the last candle is the capture candle. Open one with a dash: one panel, amber lines, as before. Check the phone width too (the `narrow` render).
- [ ] **Step 6: Commit** `Pattern chart: a same-timeframe divergence adds the MACD panel and the A-to-B line (amber), the pattern turning violet; without one the chart is unchanged`.
