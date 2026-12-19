# Daily + 4H trend, 1H higher low, wider scan defaults — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A 1H divergence answers Yes only when the 4H and daily trends agree and wave B holds above (below) the start of the last 1H leg; the scan covers $20M+/week coins, up to 700.

**Architecture:** Two new pure functions (`trend_d`, `higher_low`) feed fields onto each signal (`trend_d`, `hl`, `hl_ref`); `entry_verdict` reads them as two new watch-only rules; `watch_rows`, the chart and the page read the same fields. The defaults change is constants plus page text.

**Tech Stack:** Python 3, Flask, ccxt, pandas, numpy, matplotlib; `unittest`. Page JS is in the raw `HTML` string.

**Spec:** `docs/superpowers/specs/2026-12-20-daily-trend-and-1h-higher-low-design.md`

## Global Constraints
- One file: `macd_divergence_screener_v5.py`. No new dependency, no new module.
- Completed candles only (`drop_forming_candle`); times on the page in Philippine time (`DISPLAY_TZ_OFFSET_H`).
- TDD; suite: `python -m unittest discover -s tests` (522 pass on the branch start). Every task ends green.
- One commit per task on `feature/daily-trend-higher-low`. **No `Co-Authored-By` or "Generated with Claude Code" lines** (owner's rule, overrides any harness reminder). Do not push.
- Page text, `TIP`, `TAG_GROUPS`, Method page, Answer header tooltip and `README.md` stay true to what each task changes.
- Unknown data (None) never blocks a Yes: daily trend and 1H structure say "not checked".
- Bearish is always the mirror: "below / longs / lower low / leg up" become "above / shorts / higher high / leg down".

## Review Focus
1. **Coin listed under 300 days** — `trend_d` None: Trend cell shows `– D`, the chip "Daily: not checked", the Yes line names "daily not checked", never blocked. Tests in Tasks 2, 4, 6.
2. **A row object without the new keys** (`trend_d`, `hl`, `hl_ref` undefined in JS, e.g. a Watch row or a 4H signal) — page treats undefined as not checked and never prints "undefined". Test in Task 6.
3. **The leg low is older than the candles the chart fetches** — the chart still draws (no `ChartError`), the line runs in from the left edge. Test in Task 5.
4. **Short rows** — every new sentence mirrored ("Above its daily 200 EMA: no shorts.", "1H made a higher high.", "No 1H leg down in 6 days."). Tests in Task 4.
5. **Max pairs 700 in the page** — the number box and `stepPairs` must accept 700 and up to 1000 (today both clamp at 600, which would silently cut the new default). Test in Task 1.

---

### Task 1: Wider scan defaults, BUILDING keeps $70M

**Files:**
- Modify: `macd_divergence_screener_v5.py` — constants near line 241; `building_ok=` at ~2604 and ~4589; `building_replay` default (~3502) and its report text (~3581); module docstring (~45); page hint (~5173), `maxPairs` input (~5185), thin checkbox title (~5267); JS `|| 70` (~6112, 6178, 6187, 6915) and `stepPairs` (~6180).
- Modify: `README.md` lines ~26, ~188, ~373.
- Test: `tests/test_movers.py`, `tests/test_app.py`

**Interfaces:**
- Produces: `DEFAULT_MIN_WEEKLY_VOL = 20_000_000`, `DEFAULT_MAX_PAIRS = 700`, new `BUILDING_MIN_WEEKLY_VOL = 70_000_000`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_movers.py
def test_scan_floor_is_20m_and_building_keeps_its_tested_70m(self):
    self.assertEqual((m.DEFAULT_MIN_WEEKLY_VOL, m.DEFAULT_MAX_PAIRS, m.BUILDING_MIN_WEEKLY_VOL),
                     (20_000_000, 700, 70_000_000))
    self.assertEqual(inspect.signature(m.building_replay).parameters["min_weekly"].default, 70_000_000)

# tests/test_app.py (page)
def test_page_defaults_take_700_pairs_and_20m(self):
    page = <rendered index page, as the existing page tests get it>
    self.assertIn('id="maxPairs" value="700" min="10" max="1000"', page)
    self.assertIn("$20M/week is about $3M/day", page)
    self.assertNotIn("|| 70)", page)
    self.assertEqual(self.js_value("(document.getElementById('maxPairs').value = '975', stepPairs(25), stepPairs(25),"
                                   " document.getElementById('maxPairs').value)"), "1000")
```
(Use the file's existing page-fetch and `js_value` DOM stubs; if `js_value` has no `getElementById` stub for `maxPairs`, add one next to the existing stubs.)

- [ ] **Step 2: Run them, expect FAIL** — `python -m unittest tests.test_movers tests.test_app -k defaults -k building_keeps`

- [ ] **Step 3: Implement**
  - Constants as in Interfaces; comment `# ≈ $3M/day` on the floor, `# BUILDING was measured on $70M+ coins only` on the new one.
  - Both `building_ok=(... >= DEFAULT_MIN_WEEKLY_VOL)` and `building_replay(min_weekly=...)` and the report text use `BUILDING_MIN_WEEKLY_VOL`.
  - Hint: "Rolling 7-day traded value. $20M/week is about $3M/day."; `maxPairs` `max="1000"`; `stepPairs` clamps at 1000 with fallback `__DEFAULT_MAX_PAIRS__`; each `|| 70` becomes `|| __DEFAULT_VOL_M__`.
  - Thin checkbox title gains: "At a $20M floor or lower this adds nothing: every $20M+ coin is already in the main list."
  - Docstring and README: $20M/week ≈ $3M/day default, 700 max pairs; README ~188 says BUILDING keeps its own $70M gate.

- [ ] **Step 4: Full suite green** — `python -m unittest discover -s tests` → `OK`. Update any existing test that pinned 70M/400 as the default (not ones about BUILDING).

- [ ] **Step 5: Commit** — `git commit -am "Scan defaults: \$20M a week floor and 700 pairs; BUILDING keeps its tested \$70M gate"`

---

### Task 2: Daily trend on every signal

**Files:**
- Modify: `macd_divergence_screener_v5.py` — `HTF_BARS_1D` (337), `trend4h` (1361), `entry_context` (1387), `pair_context` (~2597), scan loop (~4336–4361)
- Test: `tests/test_context.py` (class `TrendAndM15`), `tests/test_movers.py`

**Interfaces:**
- Produces: `trend_d(d1: DataFrame | None, at_ms: int) -> int | None` (+1 / -1 / None, same rule as `trend4h` on 1-day candles, needs `MIN_HISTORY` completed candles and a non-NaN `ema200`); `entry_context(sig, df4, df15, at_ms, d1=None)` also sets `sig["trend_d"]`. `HTF_BARS_1D = 400`.

- [ ] **Step 1: Write the failing tests** (in `TrendAndM15`, reuse `f4`'s shape with `freq="1D"`)

```python
def test_daily_trend_reads_only_completed_daily_candles(self):
    d = <310 daily rows close 110, ema200 100>; d.iloc[-1, close] = 90.0
    at = d.index[-1] + pd.Timedelta(hours=1)          # last candle still forming
    self.assertEqual(m.trend_d(d, ms(at)), 1)
    d.iloc[-2, close] = 90.0
    self.assertEqual(m.trend_d(d, ms(at)), -1)

def test_daily_trend_is_none_under_min_history_or_without_a_frame(self):
    self.assertIsNone(m.trend_d(<100 daily rows>, far_future_ms))
    self.assertIsNone(m.trend_d(None, 0))

def test_entry_context_sets_trend_d(self):
    s = m.entry_context({"side": "bullish"}, None, None, at_ms, d1=<310 daily rows above>)
    self.assertEqual((s["trend4h"], s["trend_d"]), (None, 1))
    self.assertIsNone(m.entry_context({"side": "bullish"}, None, None, at_ms)["trend_d"])

# tests/test_movers.py
def test_a_deeper_daily_frame_gives_the_same_mover_and_flow(self):
    df = <400 completed daily candles>; tail = df.iloc[-200:]
    self.assertEqual(m.analyse_mover(df, price), m.analyse_mover(tail, price))
    self.assertEqual(m.flow_context(hist, df, price, fund, wk), m.flow_context(hist, tail, price, fund, wk))
    self.assertEqual(m.HTF_BARS_1D, 400)
```
If the mover/flow equality fails, pass `df.iloc[-200:]` to those two calls inside `pair_context` rather than changing them; the returned daily frame stays the full one.

- [ ] **Step 2: Run, expect FAIL** (`trend_d` not defined)

- [ ] **Step 3: Implement**
  - `trend4h` and `trend_d` share one private body `_trend(df, at_ms, hours)` (4 and 24).
  - `pair_context` fetches the daily with `fetch_df_deep(ex, limiter, sym, "1d", HTF_BARS_1D)` (some venues cap one request at 200–300).
  - Scan loop: `entry_context(s, df4, df15, now_ms, d1)` (d1 already has indicators there).

- [ ] **Step 4: Full suite green**

- [ ] **Step 5: Commit** — `"Daily trend: the last completed daily close against its 200 EMA on every signal, daily fetched 400 deep"`

---

### Task 3: The 1H higher-low check

**Files:**
- Modify: `macd_divergence_screener_v5.py` — new constants next to `STOP_SWING` (146); new function next to `recent_swing` (~1106); `_mk` (~1120) return dict
- Test: `tests/test_divergence.py` (new class `HigherLow`, uses `zigzag_df(points, "1h")`)

**Interfaces:**
- Produces: `HL_SWING = 5`, `HL_LOOKBACK = 150`; `higher_low(df, d) -> tuple[bool | None, dict | None]` reading `d["side"]`, `d["a_p"]`, `d["b_price"]`; returns `(hl, hl_ref)` with `hl_ref = {"price": px(L0), "ms": <bar open of L0, ms>}`. `_mk` adds `"hl"` and `"hl_ref"` to every signal: from `higher_low` when `cfg is TF_CFG["1h"]`, `(None, None)` for 4H.

The algorithm (bullish; bearish mirrors highs/lows, `>`/`<`, min/max):
```
if a_p < HL_LOOKBACK: return None, None
highs = [p for p in find_pivots(high, HL_SWING, HL_SWING)[0] if a_p - HL_LOOKBACK <= p < a_p]
for i from len(highs)-1 down to 1:
    if high[highs[i]] > high[highs[i-1]]:            # H = highs[i], a higher high
        j = argmin(low[highs[i-1] : highs[i]+1]) + highs[i-1]   # L0: lowest low between the two
        return b_price > low[j], {"price": px(low[j]), "ms": bar_ms(j)}
return False, None                                   # only lower highs in 150 candles
```
No confirmation filter is needed (the spec's "confirmed by the signal bar" test): every swing before A has its 5 closing candles before the signal bar, so the result never repaints.

- [ ] **Step 1: Write the failing tests**

```python
LEAD = [(0, 100), (150, 100)]                         # flat: no swings
def legs(b):  # prior high 104 at 155, L0 96 at 165, H 110 at 185, A 102 at 197, bump 106 at 203, B at 213
    return LEAD + [(155, 104), (165, 96), (185, 110), (197, 102), (203, 106), (213, b), (225, b + 3)]
def d_for(df, side="bullish", a_p=197, b=213):
    col = "low" if side == "bullish" else "high"
    return {"side": side, "a_p": a_p, "b_price": float(df[col].iloc[b])}

def test_b_above_the_leg_low_is_a_higher_low(self):
    df = zigzag_df(legs(99), "1h")
    hl, ref = m.higher_low(df, d_for(df))
    self.assertTrue(hl); self.assertEqual(ref["price"], m.px(95.8))     # 96 - wick 0.2
    self.assertEqual(ref["ms"], int(df.index[165].timestamp() * 1000))

def test_b_at_or_below_the_leg_low_is_a_lower_low(self):
    df = zigzag_df(legs(95), "1h")
    self.assertEqual(m.higher_low(df, d_for(df))[0], False)

def test_the_lowest_low_between_the_swings_is_the_leg_low(self):
    # swing lows at 160 (94.8) and 165 (95.8); the bounce at 162 is not a 5/5 swing high
    pts = LEAD + [(155, 104), (160, 95), (162, 96.5), (165, 96), (185, 110), (197, 102), (203, 106), (213, 99), (225, 102)]
    df = zigzag_df(pts, "1h")
    self.assertEqual(m.higher_low(df, d_for(df))[1]["price"], m.px(94.8))

def test_only_lower_highs_in_150_candles_is_a_lower_low_without_a_level(self):
    pts = LEAD + [(160, 110), (170, 100), (185, 106), (197, 102), (203, 104), (213, 99), (225, 102)]
    df = zigzag_df(pts, "1h")
    self.assertEqual(m.higher_low(df, d_for(df)), (False, None))

def test_too_few_candles_before_a_is_not_checked(self):
    df = zigzag_df(legs(99), "1h")
    self.assertEqual(m.higher_low(df, d_for(df, a_p=120)), (None, None))

def test_short_side_is_the_mirror(self):
    df = zigzag_df([(x, 200 - p) for x, p in legs(99)], "1h")
    hl, ref = m.higher_low(df, d_for(df, "bearish"))
    self.assertTrue(hl); self.assertEqual(ref["price"], m.px(104.2))

def test_mk_sets_hl_on_1h_only(self):   # reuse SwingStop.frame(False)'s divergence
    s1, s4 = m._mk(df, d, m.TF_CFG["1h"]), m._mk(df, d, m.TF_CFG["4h"])
    self.assertIn(s1["hl"], (True, False, None)); self.assertEqual((s4["hl"], s4["hl_ref"]), (None, None))
```

- [ ] **Step 2: Run, expect FAIL**

- [ ] **Step 3: Implement** as in Interfaces / algorithm.

- [ ] **Step 4: Full suite green** (`--backtest` paths call `_mk`; they only gain two keys.)

- [ ] **Step 5: Commit** — `"1H structure: wave B must hold above the low the last 1H leg up started from (mirror for shorts)"`

---

### Task 4: The answer reads the daily trend and the 1H structure

**Files:**
- Modify: `macd_divergence_screener_v5.py` — `entry_verdict` (1490–1592), its docstring
- Test: `tests/test_rows.py` (`SIG` gains `"trend_d": 1, "hl": True, "hl_ref": {"price": 96.0, "ms": 1767225600000}, "pivot2_price": 98.0`)

**Interfaces:**
- Consumes: `sig["trend_d"]` (Task 2), `sig["hl"]`, `sig["hl_ref"]`, `sig["pivot2_price"]` (Task 3).

Rule order: the existing "against the 4H trend" rule becomes "against the higher-timeframe trend" in the same place; the new structure rule follows it directly. Exact copy:

| Case (long) | `short` | `reason` |
|---|---|---|
| 4H only against | `Not yet. Below its 4H 200 EMA: no longs.` (unchanged) | unchanged |
| daily only against | `Not yet. Below its daily 200 EMA: no longs.` | `Not yet. Watch only: price is below its daily 200 EMA, so the daily says no longs.` |
| both against | `Not yet. Below its 4H and daily 200 EMAs: no longs.` | `Not yet. Watch only: price is below its 4H and daily 200 EMAs, so both say no longs.` |
| `hl` False, ref set | `Not yet. 1H made a lower low.` | `Not yet. Watch only: B ({B}) broke below the 1H low the last leg up started from ({L0} at {Mon DD, HH:MM AM} PHT), so the 1H uptrend structure is broken.` |
| `hl` False, no ref | `Not yet. No 1H leg up in 6 days.` | `Not yet. Watch only: no 1H leg up in the last 6 days, so the 1H structure is a downtrend.` |

Short: Above / shorts / higher high / "broke above the 1H high the last leg down started from" / "downtrend structure is broken" / "No 1H leg down in 6 days." / "is an uptrend". Prices through the same formatting the existing `level` text uses.

Yes lines: the unchecked list is built from `('4H', trend4h), ('daily', trend_d), ('1H structure', hl), ('15m', m15)` in that order, joined "A, B and C"; short `Yes. All checks pass, {list} not checked. Risk ...` (so `4H and 15m` stays as today). Confirmed reason: all checked → " The 4H and daily trends agree, the 1H low held and the 15m MACD is on your side."; otherwise one sentence per item as today, adding "The daily trend agrees." / "The daily trend could not be checked." and "The 1H low held." / "The 1H structure could not be checked.".

- [ ] **Step 1: Write the failing tests**

```python
def test_daily_against_blocks_even_with_the_4h_agreeing_and_the_reverse(self):
    v = m.entry_verdict(sig(trend_d=-1))
    self.assertEqual((v["verdict"], v["short"]), ("wait", "Not yet. Below its daily 200 EMA: no longs."))
    self.assertEqual(m.entry_verdict(sig(trend4h=-1))["short"], "Not yet. Below its 4H 200 EMA: no longs.")
    self.assertEqual(m.entry_verdict(sig(trend4h=-1, trend_d=-1))["short"], "Not yet. Below its 4H and daily 200 EMAs: no longs.")
    self.assertEqual(m.entry_verdict(sig(side="bearish", trend4h=-1, trend_d=1))["short"], "Not yet. Above its daily 200 EMA: no shorts.")

def test_a_lower_low_is_watch_only_and_names_the_leg_low(self):
    v = m.entry_verdict(sig(hl=False))
    self.assertEqual((v["verdict"], v["short"]), ("wait", "Not yet. 1H made a lower low."))
    self.assertIn("B (98) broke below the 1H low the last leg up started from (96 at", v["reason"])
    self.assertEqual(m.entry_verdict(sig(side="bearish", trend4h=-1, trend_d=-1, hl=False))["short"], "Not yet. 1H made a higher high.")

def test_no_leg_in_six_days_is_its_own_reason(self):
    self.assertEqual(m.entry_verdict(sig(hl=False, hl_ref=None))["short"], "Not yet. No 1H leg up in 6 days.")
    self.assertEqual(m.entry_verdict(sig(side="bearish", trend4h=-1, trend_d=-1, hl=False, hl_ref=None))["short"],
                     "Not yet. No 1H leg down in 6 days.")

def test_unknown_daily_and_structure_never_block_and_are_named(self):
    sh = lambda s: m.entry_verdict(s)["short"]
    self.assertEqual(sh(sig(trend_d=None)), "Yes. All checks pass, daily not checked. Risk 3.0% to")
    self.assertEqual(sh(sig(trend4h=None, trend_d=None, hl=None, m15=None)),
                     "Yes. All checks pass, 4H, daily, 1H structure and 15m not checked. Risk 3.0% to")

def test_rule_order_trend_before_structure_and_both_after_no(self):
    self.assertEqual(m.entry_verdict(sig(trend_d=-1, hl=False))["short"], "Not yet. Below its daily 200 EMA: no longs.")
    self.assertEqual(m.entry_verdict(sig(hl=False, status="invalidated"))["verdict"], "skip")
    self.assertEqual(m.entry_verdict(sig(hl=False, m15="against"))["short"], "Not yet. 1H made a lower low.")
```
Existing Yes-reason tests that assert " The 4H trend agrees and the 15m MACD is on your side." move to the new all-checked sentence.

- [ ] **Step 2: Run, expect FAIL**
- [ ] **Step 3: Implement** per the table; update the docstring's "wait" list.
- [ ] **Step 4: Full suite green**
- [ ] **Step 5: Commit** — `"Answer: a Yes needs the daily trend too, and a 1H lower low is watch only"`

---

### Task 5: Watch rows follow the daily; the chart shows the leg low

**Files:**
- Modify: `macd_divergence_screener_v5.py` — `watch_rows` (~2692), scan loop call (~4375), `place_signal` (~2838), `chart_span` (2865), `chart_figure` (~2894, the levels block ~2961)
- Test: `tests/test_rows.py` (watch rows), `tests/test_app.py` (chart)

**Interfaces:**
- Consumes: `trend_d` (Task 2), `hl` / `hl_ref` (Task 3).
- Produces: `watch_rows(pats, rows, trend, m15, common, trend_d=None)`; a Watch row carries `trend_d`. `place_signal` adds `d["l0"]`: the bar of `sig["hl_ref"]["ms"]` in `df`, `0` when that time is before the frame's first bar, `None` without `hl_ref`.

- [ ] **Step 1: Write the failing tests**

```python
# test_rows.py
def test_a_breakout_against_the_daily_gets_no_watch_row_and_unknown_daily_does_not_stop_it(self):
    self.assertEqual(m.watch_rows([pat()], [], 1, M15, COMMON, trend_d=-1), [])
    out = m.watch_rows([pat()], [], 1, M15, COMMON, trend_d=None)
    self.assertEqual(len(out), 1); self.assertIsNone(out[0]["trend_d"])
    self.assertEqual(m.watch_rows([pat()], [], 1, M15, COMMON, trend_d=1)[0]["trend_d"], 1)

def test_a_lower_low_row_does_not_hide_the_watch_row(self):
    r = row_with("1h", "bullish", "wait"); r["signals"]["1h"]["hl"] = False
    self.assertEqual(len(m.watch_rows([pat()], [r], 1, M15, COMMON)), 1)

# test_app.py (chart tests already build a 1H signal and frame; reuse them)
def test_the_chart_starts_five_bars_before_the_leg_low(self):
    d = dict(<placed signal>, l0=<a_start - 40>)
    self.assertEqual(m.chart_span(d, n, "signal", False)[0], d["l0"] - 5)
    self.assertEqual(m.chart_span(dict(d, l0=None), n, "signal", False)[0], d["a_start"] - 10)

def test_a_leg_low_older_than_the_candles_still_draws(self):
    sig = dict(<1h sig>, hl_ref={"price": <p>, "ms": <frame start ms - 3_600_000 * 50>})
    d = m.place_signal(frame, sig)
    self.assertEqual(d["l0"], 0)
    m.chart_png(frame, d, sig)          # or the wrapper the chart route uses; no ChartError
```

- [ ] **Step 2: Run, expect FAIL**
- [ ] **Step 3: Implement**
  - `watch_rows`: skip the side when `trend_d == -k`; the blocking check ignores a 1H row whose signal has `hl is False`; pass `trend_d` from the scan loop (computed once per coin with `trend_d(d1, now_ms)` after `pair_context`). The `cand` pre-check stays 4H-only. Watch reason "with the 4H trend" becomes "with the 4H and daily trend".
  - `chart_span`: `start = min(a_start - 10, l0 - 5)` when `d.get("l0") is not None`, never below 0.
  - `chart_figure`: when `d.get("l0") is not None`, a dashed horizontal line at `sig["hl_ref"]["price"]` from bar `l0` to the right edge, labelled `leg low` (`leg high` for bearish), in the muted ink the R lines use, so it does not compete with Entry / Stop.
- [ ] **Step 4: Full suite green**
- [ ] **Step 5: Commit** — `"Watch rows need the daily trend too; a lower-low row no longer hides one; the 1H chart draws the leg low"`

---

### Task 6: The page, the docs, the saved-state version

**Files:**
- Modify: `macd_divergence_screener_v5.py` — `STATE_VERSION` (336), module docstring (~40), JS `rowTrend` / `trendCell` / `trendChip` / `checks` (~5583–6345), table header (~5242) and row cell (~6719), brief rule line (~6810), Answer header tooltip (~5241), Tags page block (~5372–5376) and `TAG_GROUPS` (~5707), Method rule 02 (~5460), Patterns filter title (~5230)
- Modify: `README.md` (three-timeframe section, answer rules, Watch rows)
- Test: `tests/test_app.py` (`test_checks_follow_the_row` and the trend-cell tests; state version test)

**Interfaces:**
- Consumes: `trend_d`, `hl`, `hl_ref` on signals and Watch rows.
- Produces (JS): `rowTrendD(r)`, `rowHl(r)` (undefined → null); `trendCell(r)` → two marks, `'✓ 4H'`/`'× 4H'`/`'– 4H'` then `'✓ D'`/`'× D'`/`'– D'`; `trendDChip(r)` → `['', 'Daily: above 200 EMA']`, `['x', 'Daily: below 200 EMA']`, `['w', 'Daily: not checked']`; `hlChip(r)` (1H divergence rows only) → `['', '1H: higher low above ' + fmtPx(price)]` / `['x', '1H: lower low, broke ' + fmtPx(price)]` / `['x', '1H: no leg up in 6 days']` / `['w', '1H structure: not checked']`, mirrored for bearish ("lower high below", "higher high, broke", "no leg down"). `checks(r)` puts `trendDChip` right after `trendChip`, and `hlChip` after it for a 1H primary; Watch rows get `[trendChip, trendDChip, m15Chip]`.

- [ ] **Step 1: Write the failing tests**

```python
def test_trend_cell_shows_4h_and_daily(self):
    got = self.js_value("[[1, 1], [1, -1], [null, null], [1, undefined]].map(function(x){"
                        " return trendCell(row1h('T', 'enter', 'Yes.', {trend4h: x[0], trend_d: x[1]})); })")
    self.assertIn("\u2713 4H", got[0]); self.assertIn("\u2713 D", got[0])
    self.assertIn("\u00d7 D", got[1])
    self.assertIn("\u2013 4H", got[2]); self.assertIn("\u2013 D", got[2])
    self.assertIn("\u2013 D", got[3]); self.assertNotIn("undefined", "".join(got))

def test_checks_carry_the_daily_and_the_1h_structure(self):
    one = self.js_value("checks(row1h('H', 'wait', 'Not yet.', {trend4h: 1, trend_d: -1, hl: false, hl_ref: {price: 96, ms: 0}}))")
    self.assertIn(["x", "Daily: below 200 EMA"], one)
    self.assertIn(["x", "1H: lower low, broke 96"], one)
    self.assertEqual(self.js_value("checks(WATCH)"), [["", "4H: above 200 EMA"], ["w", "Daily: not checked"], ["", "15m: almost"]])

def test_state_from_version_6_is_ignored(self):   # rename/extend the version-5 test
    self.assertEqual(m.STATE_VERSION, 7)  # and a saved {"meta": {"v": 6}} loads as no scan
```
Update `test_checks_follow_the_row` expectations for the inserted chips.

- [ ] **Step 2: Run, expect FAIL**
- [ ] **Step 3: Implement**
  - Header `Trend`, tooltip: "The coin's last completed 4H and daily candles against their 200 EMA. ✓ agrees with the row's side, × against it (a divergence against either answers Not yet, watch only), – not checked (too little history: 300 candles)." Cell `data-l="Trend"`.
  - Brief rule line: `Rule: 4H + daily trend picks the side · 1H divergence is the setup · B holds above the last 1H leg · 15m MACD says enter now`.
  - Answer tooltip, Method rule 02, Tags page lines, the Watch pill/Patterns filter text, module docstring and README: the new rules in order (trend 4H + daily, the 1H lower low / no leg in 6 days watch-only rule, unknown never blocks).
  - `STATE_VERSION = 7` with the comment `7: trend_d / hl / hl_ref on signals`.
- [ ] **Step 4: Full suite green**
- [ ] **Step 5: Run the app once** — start it (`python macd_divergence_screener_v5.py`), run one scan with a 3-coin symbol override, open a 1H row: the Trend cell shows both marks, the chips include Daily and 1H, the chart has the leg-low line. Note anything off in the commit or a follow-up.
- [ ] **Step 6: Commit** — `"Page and docs: Trend column with 4H and daily, Daily and 1H structure chips, the new rule line; saved state v7"`
