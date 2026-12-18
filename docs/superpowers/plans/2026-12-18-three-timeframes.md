# Three timeframes Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The 4H trend picks the side, a 1H divergence is the setup (1H pattern breakouts listed as Watch rows), the 15m MACD decides "enter now", with two new table columns, one-line answers and a 1H divergence's stop at the most recent 1H swing.

**Architecture:** Everything stays in `macd_divergence_screener_v5.py`: new pure helpers next to their neighbours (`_mk`, `htf_agrees`, `entry_verdict`, `build_rows`), wiring in `scan_route`'s `scan_pair`, one new route beside `/chart_facts`, and the page's raw `HTML` string. Watch rows are ordinary result rows with `kind: "watch"` and no `signals`.

**Tech Stack:** Python 3, Flask, ccxt, pandas, numpy; `unittest`; page script tested in node (`PageLogic` in `tests/test_app.py`).

**Spec:** `docs/superpowers/specs/2026-12-18-three-timeframes-design.md` (read it; the mockup it links shows the table and the short wording).

## Global Constraints

- One file, `macd_divergence_screener_v5.py`; no new dependency; no new source files besides tests.
- Completed candles only (`drop_forming_candle`); Philippine time on the page.
- TDD: failing test first. Full suite green at the end of every task: `python -m unittest discover -s tests` (430 pass before this plan).
- One commit per task on branch `feature/three-timeframes`. Never add `Co-Authored-By` or "Generated with Claude Code" lines.
- `STATE_VERSION` 5 -> 6 (Task 4).
- Live scan and `--backtest` keep sharing `_mk` / `detect_wave_divergence` / `score_signal`.
- Constants: `STOP_SWING = 3`, `M15_ALMOST_BARS = 3`. `STOP_ATR` stays 0.25.
- Patterns stay context only: a Watch row never shows an entry, stop, target or grade, and never answers Yes.
- The pill stays the scan's answer; a fresher 15m reading is shown beside it, never replaces it.

## Review Focus

1. A scan saved by version 5 is loaded after the upgrade -> ignored, page shows no rows (Task 4 test).
2. A coin with a Watch row and a divergence on the other side -> BOTH SIDES text, sort by age and the opened row must not touch `signals` of the Watch row (Task 6 tests).
3. Patterns not loaded yet (or `/patterns` failed) when a Watch row is opened -> the row says the chart is unavailable, never "undefined" or a throw (Task 6 test).
4. A new listing with too little 15m or 4H history -> 15m / 4H read as unknown (`–`), the Yes is not blocked and the reason says "not checked" (Tasks 2-3 tests).
5. `/m15` asked for a coin or side not in the last scan -> 404, nothing fetched (Task 5 test).

---

### Task 1: A 1H divergence's stop at the most recent 1H swing

**Files:**
- Modify: `macd_divergence_screener_v5.py` (`_mk` ~916; new helper beside it; constant beside `STOP_ATR` ~144)
- Test: `tests/test_divergence.py`

**Interfaces:**
- Produces: `recent_swing(df, b, signal_bar, side, entry) -> int | None` and `STOP_SWING = 3`. `_mk(df, d, cfg, forming=False)` keeps its signature; for `cfg is TF_CFG["1h"]` its `stop_price` uses the swing.

- [ ] **Step 1: Write the failing tests** (class `SwingStop`; build frames with `tests/helpers.zigzag_df(points, freq="1h")` plus `macd`/`signal`/`ema200` columns, or call `recent_swing` directly on a frame)
  - `test_recent_swing_high_after_b_and_above_entry_wins`: short; B high at bar 20 (110), a 3/3 swing high at bar 30 (106), signal bar 36, entry 103 -> `recent_swing(...) == 30`.
  - `test_swing_confirmed_after_the_signal_bar_is_ignored`: the only swing after B is at 34 (confirmed at bar 37), signal bar 36 -> `None`.
  - `test_swing_on_the_wrong_side_of_the_entry_is_ignored`: swing high 102 below entry 103 -> `None`.
  - `test_the_long_side_is_the_mirror`: swing lows, `side="bullish"`.
  - `test_mk_uses_the_swing_on_1h_and_b_on_4h`: one detection `d` from `detect_wave_divergence` on a `wave_df(W)` frame with a swing added after B; `_mk(df, d, TF_CFG["1h"])["stop_price"] == px(swing_price ± 0.25 * atr[swing])`, `_mk(df, d, TF_CFG["4h"])["stop_price"]` equals today's B stop.
  - `test_no_swing_keeps_b`: `_mk` on 1H with no swing after B equals today's stop.

- [ ] **Step 2: Run** `python -m unittest tests.test_divergence -v` -> the new tests FAIL (`recent_swing` missing).

- [ ] **Step 3: Implement.** `recent_swing`: swings from `find_pivots(high or low values, STOP_SWING, STOP_SWING)`; keep `p` with `b <= p` and `p + STOP_SWING <= signal_bar` and beyond `entry` (above for bearish, below for bullish); return the latest. In `_mk`, when `cfg is TF_CFG["1h"]` and a swing exists, stop = `px(ext[p] ∓ STOP_ATR * atr[p])` (ATR at the swing bar, fallback as `atrb` does); otherwise today's B stop. `signal_risk` and everything after use the new stop unchanged. Update the docstring and the `Stop` column tooltip text later (Task 7).

- [ ] **Step 4: Run** `python -m unittest discover -s tests` -> all PASS (fix any 1H fixture whose expected stop moved only if the new rule really applies there; say so in the commit).

- [ ] **Step 5: Commit**
```bash
git add macd_divergence_screener_v5.py tests/test_divergence.py
git commit -m "1H divergence stop: beyond the most recent 1H swing (3 candles each side) since B, confirmed by the signal bar and beyond the signal price; B when there is none; 4H keeps B"
```

### Task 2: 4H trend and the 15m MACD state

**Files:**
- Modify: `macd_divergence_screener_v5.py` (beside `htf_agrees` ~1139)
- Test: `tests/test_context.py`

**Interfaces:**
- Produces:
  - `trend4h(df4, at_ms) -> int | None`: +1 when the last 4H candle completed by `at_ms` (bars indexed by open time; complete when open + 240 min <= at) closed above its `ema200`, -1 below, `None` when `df4` is None, has fewer than `MIN_HISTORY` completed bars by then, or `ema200` is NaN.
  - `m15_state(df15, side) -> "on" | "almost" | "against" | None` on the frame's last three rows: `g = k * (macd - signal)`, k = 1 bullish / -1 bearish. `"on"`: g[-1] > 0. `"almost"`: g[-1] <= 0, g[-1] > g[-2] > g[-3], and `-g[-1] <= M15_ALMOST_BARS * (g[-1] - g[-2])`. Else `"against"`. `None` when `df15` is None or shorter than 3 rows.
  - `entry_context(sig, df4, df15, at_ms) -> sig`: sets `sig["trend4h"] = trend4h(df4, at_ms)` and `sig["m15"] = m15_state(df15, sig["side"])`.

- [ ] **Step 1: Write the failing tests** (class `TrendAndM15`)
  - `test_trend_reads_only_completed_4h_candles`: 300+ bars, last completed close above ema200, a later bar (not complete at `at_ms`) below -> `1`.
  - `test_trend_is_none_on_a_short_frame_or_no_frame`.
  - `test_m15_on_side_almost_and_against` (last three values of `macd - signal`, side bullish): `[-10, -8, -6]` -> `"almost"` (pace 2, exactly 3 candles); `[-10, -8.5, -7]` -> `"against"` (pace 1.5, 4.7 candles); `[-5, -4, 1]` -> `"on"`; `[-3, -4, -2]` -> `"against"` (grew on one candle only).
  - `test_m15_short_side_is_the_mirror`: the same gaps negated with `side="bearish"`.
  - `test_m15_is_none_without_a_frame`.
  - `test_entry_context_sets_both_keys`.

- [ ] **Step 2: Run** `python -m unittest tests.test_context -v` -> FAIL.
- [ ] **Step 3: Implement** the three functions and `M15_ALMOST_BARS = 3` beside `LTF15_WINDOW_H`.
- [ ] **Step 4: Run** the full suite -> PASS.
- [ ] **Step 5: Commit** `git commit -m "trend4h (close vs 4H 200 EMA on completed candles), m15_state (15m MACD on side / almost within 3 candles / against) and entry_context"`

### Task 3: The answer: 4H trend, 15m entry, 4H signals watch only, one-line text

**Files:**
- Modify: `macd_divergence_screener_v5.py` (`entry_verdict` ~1249, `build_rows` ~2368, `_VERDICT_RANK` ~2365)
- Test: `tests/test_rows.py`

**Interfaces:**
- Consumes: `sig["trend4h"]`, `sig["m15"]` from Task 2 (missing key = `None`).
- Produces: `entry_verdict(sig, blocker=None) -> {"verdict", "reason", "short", "level", "early"}`. `short` is one line (copy below); `reason` the full sentence; `early` True for "Yes (early)". `_VERDICT_RANK = {"enter": 0, "wait": 1, "watch": 2, "skip": 3}`. `build_rows` picks the primary as today but a tie goes to **1H**.

Rules, first match wins (k = +1 long / -1 short; "agrees" = `sig["trend4h"] == k`, "against" = `== -k`):

| # | Condition | verdict | short (exact) |
|---|---|---|---|
| 1 | stop hit | skip | `No. Stop hit.` |
| 2 | ran | skip | `No. Already ran {r:g}R.` |
| 3 | replaced | skip | `No. Replaced by the newer {long/short} on {TF}.` |
| 4 | grade C | skip | `No. Grade C ({score}).` |
| 5 | stale, moved | skip | `No. Too old: {bars_ago} of {lim} bars, price moved away.` |
| 6 | stale, at entry | wait | `Not yet. Watch only: {bars_ago} of {lim} bars, past the fresh window.` |
| 7 | `tf == "4h"` | wait | `Not yet. 4H sets the side only: watch.` |
| 8 | 4H against | wait | long `Not yet. Below its 4H 200 EMA: no longs.` short `Not yet. Above its 4H 200 EMA: no shorts.` |
| 9 | extended | wait | `Not yet. {pct:g}% past the signal; wait for` + level |
| 10 | blocker | wait | `Not yet. {title} in {h}.` / `Not yet. {title} printed {h} ago.` |
| 11 | forming, no trigger | wait | `Not yet. Signal bar still forming.` |
| 12 | m15 == "against" | wait | long `Not yet. 15m MACD still bearish.` short `Not yet. 15m MACD still bullish.` |
| 13 | forming + trigger | enter, early | `Yes (early). Lower timeframe triggered. Risk {risk}% to` + level |
| 14 | m15 == "almost" | enter, early | `Yes (early). 15m MACD about to cross. Risk {risk}% to` + level |
| 15 | else | enter | `Yes. All checks pass. Risk {risk}% to` + level; m15 None: `Yes. All checks pass, 15m not checked. Risk {risk}% to` + level |

Today's counter-trend rule ("needs grade A") is removed. Full `reason` for the new rules: 7 `Not yet. Watch only: 4H sets the direction here; a setup needs a 1H divergence.`; 8 `Not yet. Watch only: price is below (above) its 4H 200 EMA, so the 4H says no longs (shorts).`; 12 `Not yet. The 15m MACD is still bearish (bullish). Enter when it turns or is within 3 candles of crossing.`; 14 `Yes (early). The 15m MACD is about to cross your way. Risk {risk}% to the stop at`; 15 today's sentence plus ` The 4H trend agrees and the 15m MACD is on your side.` (or `The 15m could not be checked.`) before the risk clause. Unknown 4H trend never blocks; rule 15's reason then adds `The 4H trend could not be checked.`

- [ ] **Step 1: Write the failing tests** in `EntryVerdict` (extend `SIG` with `trend4h=1, m15="on", side="bullish"`):
  - `test_against_the_4h_trend_is_watch_only_even_at_grade_a`: `trend4h=-1, grade="A"` -> `("wait", "Not yet. Below its 4H 200 EMA: no longs.")`.
  - `test_a_4h_signal_never_answers_yes`: `tf="4h"` everything passing -> wait, short rule 7.
  - `test_15m_against_is_not_yet` / `test_15m_almost_is_yes_early` (`early` True) / `test_15m_unknown_does_not_block` (short contains `15m not checked`).
  - `test_unknown_4h_trend_does_not_block`.
  - `test_short_lines_for_every_rule`: one assert per row of the table above.
  - `test_rules_apply_in_order` (existing): add stop-hit beats 4H-against and 15m-against.
  - Replace `test_counter_trend_needs_grade_a` and `test_chop_keeps_the_normal_cutoff_for_a_reversal` with `test_regime_no_longer_changes_the_answer`.
  - `BuildRows`: `test_1h_is_primary_on_a_verdict_tie` replaces `test_4h_is_primary_on_a_verdict_tie`; update `test_same_side_on_both_timeframes_is_one_row_4h_first` (`tfs` still `["4h","1h"]`, primary now `"1h"`).
- [ ] **Step 2: Run** `python -m unittest tests.test_rows -v` -> FAIL.
- [ ] **Step 3: Implement** in `entry_verdict` (`out()` gains `short` and `early`) and `build_rows` (tie order 1H first; display order of `tfs` unchanged).
- [ ] **Step 4: Run** the full suite -> PASS (update other tests that asserted the removed counter-trend rule; nothing else).
- [ ] **Step 5: Commit** `git commit -m "Answer: 4H trend against = watch only, a 4H signal never answers Yes, 15m against = Not yet, 15m almost = Yes (early); every answer also has one short line; 1H gives the answer on a tie"`

### Task 4: The scan: entry context, Watch rows, + PATTERN

**Files:**
- Modify: `macd_divergence_screener_v5.py` (`scan_pair` in `scan_route` ~3870-3990, new helpers beside `build_rows`, `STATE_VERSION` ~326)
- Test: `tests/test_rows.py` (helpers), `tests/test_app.py` (`SavedState`)

**Interfaces:**
- Consumes: `entry_context` (Task 2), `entry_verdict` (Task 3), `pattern_row` dicts (existing: `pair, exchange, tf, kind, sub, side, state, name, n_touches, captured, now, geom`).
- Produces:
  - `watch_rows(pats, rows, trend, m15, common) -> list[dict]`: `pats` = this coin's `pattern_row` dicts; keeps `tf == "1h"`, `state == "broke out"`, side agreeing with `trend` (+1 bullish / -1 bearish; `None` -> none kept); one per side (the newest `captured`); skipped when `rows` has a same-side row whose `signals` has `"1h"` and whose `entry.verdict` is `enter` or `wait`. Each row: `common` (pair, base, exchange, current_price, weekly_volume, mover, flow, context_error, venue_tags) plus `kind: "watch"`, `side`, `tfs: ["1h"]`, `primary_tf: "1h"`, `signals: {}`, `score: 0`, `trend4h: trend`, `m15: m15[side]`, `pattern: {kind, name, state, captured, tf, sub, now}`, `entry: {"verdict": "watch", "short": "Watch. {name} broke {up/down}.", "reason": "Watch. 1H {name} broke {up/down} at {PHT time}, with the 4H trend. Context only: no entry, stop or target. 15m MACD: {on your side / about to cross / against you / not checked}.", "level": None, "early": False}`.
  - `mark_plus_pattern(rows, pats) -> None`: sets `row["plus_pattern"] = True` on a row with a 1H signal when `pats` has a same-side 1H `broke out` pattern (any trend); else `False`.
  - Divergence rows get `kind: "divergence"`. `STATE_VERSION = 6`.
- Wiring in `scan_pair`, in this order: patterns as today (keep the 1H `pattern_row`s in a local list too); `trend = trend4h(df4, now_ms)`; candidate Watch sides = 1H broke-out patterns agreeing with `trend`; return early only when there are no `sigs` and no candidates; `pair_context` and `oi_too_thin` run as today for both; fetch 15m when any fresh signal **or** a candidate; `grade_signals(...)`, then `entry_context(s, df4, df15, now_ms)` for every signal **before** `build_rows`; `rows = build_rows(...)`; `mark_plus_pattern(rows, pats1h)`; `confirm()` only for divergence rows; then `watch_rows(pats1h, rows, trend, {"bullish": m15_state(df15, "bullish"), "bearish": m15_state(df15, "bearish")}, common)` with `venue_tags` = `["NOT ON BINANCE"]` when merged and `v != PRIMARY_VENUE` (what `venue_tags(v, [])` gives); every row goes on the queue as `("result", row)`.

- [ ] **Step 1: Write the failing tests** (`WatchRows` in `tests/test_rows.py`; pattern dicts built by hand)
  - `test_only_1h_breakouts_with_the_trend_become_watch_rows`: 4H breakout, 1H `at the line`, 1H breakout against trend -> none; 1H bull breakout with `trend=1` -> one row, verdict `watch`, `signals == {}`.
  - `test_a_live_1h_divergence_row_takes_the_place_of_the_watch_row`: same-side row with 1H verdict `wait` -> no Watch row; with verdict `skip`, or a 4H-only row -> Watch row made.
  - `test_unknown_trend_makes_no_watch_rows`.
  - `test_watch_text_has_no_entry_stop_or_target_numbers`: `short == "Watch. Bull flag broke up."`; `level is None`.
  - `test_plus_pattern_marks_1h_rows_only`.
  - `SavedState.test_state_from_version_5_is_ignored`.
- [ ] **Step 2: Run** -> FAIL.
- [ ] **Step 3: Implement** the helpers, the wiring and `STATE_VERSION = 6`.
- [ ] **Step 4: Run** the full suite -> PASS. Then run the app once (`python macd_divergence_screener_v5.py`, scan with `symbols=BTC,ETH,SOL` or a small `max_pairs`) and check `/signals` holds rows with `trend4h`, `m15`, `kind`, and no errors in the log.
- [ ] **Step 5: Commit** `git commit -m "Scan: 4H trend and 15m state on every signal, 1H pattern breakouts with the 4H trend as Watch rows (not where a live 1H divergence row has the side), + PATTERN on 1H rows; state version 6"`

### Task 5: `/m15`, the 15m state now

**Files:**
- Modify: `macd_divergence_screener_v5.py` (`_fetch_frame` / `fresh_frame` ~2952; new route beside `chart_facts_route` ~3646)
- Test: `tests/test_app.py` (`ChartData`)

**Interfaces:**
- Consumes: `m15_state` (Task 2), `fresh_frame`.
- Produces: `GET /m15?pair=&side=&exchange=` -> `{"state": "on"|"almost"|"against"|null, "as_of": ms}`; 404 `{"error": ...}` when no row of the last scan has that pair, side and exchange; 502 on a `ChartError`. `fresh_frame(exid, pair, "15m")` works (`LTF_BARS_15M` bars, 15 minutes, label "15m"), same 60-second reuse; the forming candle is dropped before `m15_state`.

- [ ] **Step 1: Write the failing tests**: `test_m15_route_reads_completed_15m_candles` (patch `_fetch_frame` to return a frame whose last completed candles make "almost" and whose forming candle would make "on" -> `"almost"`), `test_m15_route_refuses_a_row_not_in_the_last_scan` (404, `_fetch_frame` not called), `test_m15_route_answers_for_a_watch_row`.
- [ ] **Step 2: Run** -> FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the full suite -> PASS.
- [ ] **Step 5: Commit** `git commit -m "/m15: the 15m MACD state now for a row of the last scan, from completed 15m candles"`

### Task 6: The Scan tab

**Files:**
- Modify: `macd_divergence_screener_v5.py` (`HTML`: table header ~4852, filters ~4843, `ANS`/`EV_RANK`/`matches`/`shortWhy`/`ansPill`/`evCell` ~5156, `buildRow`/`renderAll`/`ageMin`/`detailRow`/`verdictStrip`/`checks`/`whatToDo`/`levelsStrip`/`bothSides`/`renderBrief`/`briefState` ~5900-6390)
- Test: `tests/test_app.py` (`Page`, `PageLogic`; add a `WATCH` row to `ROWS`)

**Interfaces:**
- Consumes: row fields from Task 4 (`kind`, `trend4h`, `m15`, `plus_pattern`, `pattern`, `entry.short`, `entry.early`), `/m15` (Task 5), `_prows` / `ptSrc` (existing Patterns code).
- Produces (page script): `ANS.watch = 'Watch'`; `EV_RANK = {enter:0, wait:1, watch:2, skip:3}`; `isWatch(r)`; `trendCell(r) -> html` (`✓ Up`/`✓ Down` agree, `× Up`/`× Down` against, `–`); `m15Cell(r) -> html` (`✓ On side`, `… Almost`, `× Against`, `–`); `shortWhy(r)` returns `entry.short` without its leading `Yes…/Not yet/No/Watch.` (falls back to today's first-sentence rule when `short` is missing); filter `pat` (Watch rows only); `live`/`bull`/`bear`/`all` include Watch rows, `both`/`h4`/`h1` exclude them; sort: within an answer group `plus_pattern` rows first, then score; `ageMin` for a Watch row from `pattern.now.break_ms` (or `captured`).

Changes:
- Table: 10 columns, `4H trend` and `15m MACD` after Answer (header tooltips say what each mark means); every `colspan="8"` -> `10`; on a phone they stack with `data-l` labels like Entry / Stop.
- Answer cell: pill + `shortWhy`; the pill's `title` is the full `reason`. "Yes (early)" when `entry.early` or the signal bar is forming.
- Watch rows: violet pill (`--violet` on `--violet-bg`), Grade / Entry / Stop cells `–`, 7d OI as divergence rows. Coin cell gets the pattern chip as today.
- `+ PATTERN` tag (violet family) first among the row's tags when `plus_pattern`.
- Opened divergence row: `verdictStrip` shows the pill and the short line (full reason in `title`), chips gain `4H: above/below 200 EMA` and `15m: on side / almost / against / not checked`; the old regime chip goes; the `plain(whatToDo(r))` line is removed; a "15m now" line (`id="m15Now"`) filled from `/m15` after render (sequence-guarded like `loadChart`), saying `Same as the scan` or `Changed since the scan: …`; levels strip drops its hint lines (kept as each cell's `title`).
- Opened Watch row: answer strip (Watch pill, full reason, 4H and 15m chips, "15m now"), then the pattern's image from `ptSrc` when `_prows` has it (match `pair`, `exchange`, `tf`, `kind`, `captured`), else `Chart unavailable until the patterns load. Open the Patterns tab.`; no levels, context cards or score.
- `bothSides(r)` and BOTH SIDES tag work when either side is a Watch row (no `primary()` on it).
- Brief: heading `N Yes · M Not yet · K Watch` (only the non-zero parts; none -> `Nothing passes right now.`); one line with the BTC 4H state pill, the next USD print and `4H trend picks the side · 1H divergence is the setup · 15m MACD says enter now`; cards as today, never a Watch row.

- [ ] **Step 1: Write the failing tests** (`PageLogic` unless noted)
  - `test_ten_columns` (`Page`): header texts `["Coin","Side and TF","Signal","Grade","Answer","4H trend","15m MACD","Entry","Stop","7d OI"]`; replaces `test_eight_columns`; `test_oi_column_and_tags_page` wants `colspan="10"`.
  - `test_trend_and_15m_cells`: `trendCell`/`m15Cell` text for agree, against, unknown, on, almost, against, unknown.
  - `test_answer_cell_shows_the_short_line_and_the_full_reason_on_hover`.
  - `test_watch_rows_filters_and_order`: `matches(WATCH, f)` for every filter; `renderAll([NO, WATCH, WAIT, YES])` row order YES, WAIT, WATCH, NO; `plus_pattern` YES sorts above another YES with a higher score.
  - `test_watch_row_has_no_levels_and_never_prints_undefined`: `buildRow(WATCH)` and `detailRow(WATCH)` with `_prows = []` contain no `undefined`, contain `Chart unavailable`, and Entry/Stop/Grade cells are `–`.
  - `test_both_sides_and_age_sort_with_a_watch_row`: `pendR = [WATCH, short divergence same coin]`; `bothSides`, `rowTags`, `renderAll` with `sortKey = 'age'` do not throw.
  - `test_brief_counts_watch_but_never_shows_it`: heading `1 Yes · 1 Watch`; picks contain no Watch row.
  - `test_opened_row_has_the_15m_now_line_and_no_plain_words_line`.
  - Update the existing brief, `shortWhy`, `ansPill`, `checks` tests to the new text; keep their intent.
- [ ] **Step 2: Run** `python -m unittest tests.test_app -v` -> FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the full suite -> PASS. Start the app, scan a few coins, open a Yes, a Not yet and a Watch row at desktop and phone width (Playwright via the `webapp-testing` skill or by hand) and compare with the mockup.
- [ ] **Step 5: Commit** `git commit -m "Scan tab: 4H trend and 15m MACD columns, one-line answers with the full reason on hover, Watch rows and the Patterns filter, + PATTERN first, the 15m now line in the opened row, a one-line brief"`

### Task 7: Words: tooltips, Tags page, Method page, README

**Files:**
- Modify: `macd_divergence_screener_v5.py` (`TIP`, `TAG_GROUPS`, the Answer / Stop / Grade header tooltips, Method page rules ~5071), `README.md`
- Test: `tests/test_app.py` (`Page`)

- [ ] **Step 1: Write the failing tests** (`Page`): `TIP` has `'+ PATTERN'` and `TAG_GROUPS` lists it; the Tags page explains the Watch pill, the 4H trend marks and the 15m marks; the Answer header tooltip names the 4H trend rule, the 15m rule and Watch; the Stop header tooltip says "most recent 1H swing"; the Method page has no "counter trend" + "needs grade A" sentence; README mentions `/m15`, Watch rows and `docs/superpowers/backtests/2026-12-18-three-timeframes-binance.txt`.
- [ ] **Step 2: Run** -> FAIL.
- [ ] **Step 3: Write the texts.** README: a "Three timeframes" paragraph (4H trend, 1H setup, 15m entry), the new answer rules in order, Watch rows and the Patterns filter, the 1H swing stop, `/m15`, and two lines of the test numbers with the file name (1H divergences with the 4H trend 56.1% at 1R vs 47.6% against; the 15m rule and the swing stop did not change the win rate beyond luck).
- [ ] **Step 4: Run** the full suite -> PASS; `grep -n "needs grade A" macd_divergence_screener_v5.py README.md` finds nothing.
- [ ] **Step 5: Commit** `git commit -m "Tooltips, Tags page, Method page and README describe the three timeframes, Watch rows, the 15m line and the 1H swing stop"`
