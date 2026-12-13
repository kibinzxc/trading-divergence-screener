# BUILDING Tags Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Tag quiet coins that carry the traits tomorrow's movers share (`BUILDING`, `BUILDING AT HIGHS`), list them under a new Movers filter, and ship a command that re-measures the odds.

**Architecture:** Two new numbers in `analyse_mover`, one new flag in `classify_mover`; the Movers scan keeps flagged non-movers as rows marked `building`. A replay function walks daily bars through those same two functions for the backtest command. The page gets one filter tab driven by a pure row-picking function.

**Tech Stack:** Python 3.13, Flask, ccxt, pandas, numpy; page is the raw `HTML` string with plain JS; tests are `unittest` (JS logic tested through `node`, see `PageLogic` in `tests/test_app.py`).

**Spec:** `docs/superpowers/specs/2026-12-14-building-tag-design.md` (read it first; it holds the measured numbers and the non-goals).

## Global Constraints

- Everything lives in `macd_divergence_screener_v5.py`. No new files except tests. No new dependencies.
- TDD: failing test first. Every task ends with `python -m unittest discover -s tests` fully green.
- Work on a new branch `feature/building-tags` cut from the current HEAD. One commit per task. Do not push.
- Never add `Co-Authored-By` or "Generated with Claude Code" lines to commits.
- Leave `docs/superpowers/plans/2026-11-20-v3-improvements.md` (untracked, unrelated) alone.
- Smallest change that does the task. `classify_mover` keeps returning `(qualifies, flags, score)` and `qualifies` keeps meaning "is a mover".
- Live scan and backtest must share `analyse_mover` and `classify_mover`.
- No entry signal, direction, stop or target for building coins anywhere. No wording that predicts a pump.
- Exact values: `MOVER_BUILD_MULT = 1.3`, `MOVER_BUILD_POS = 70`. Tag names exactly `BUILDING` and `BUILDING AT HIGHS`; a coin gets at most one of them.
- If a hand-derived number in a test below disagrees with the rule as the spec states it, the rule wins: fix the test data, never the rule.

## Review Focus

1. A `movers_state.json` saved before this change (rows without `building`, `vol3_mult`, `pos_in_20d`) must still load and render, with every old row treated as a mover. Test in Task 3 (`mvPick` with a bare row) and Task 1 (`classify_mover` with the keys missing).
2. A coin with zero traded volume in the window: `vol3_mult` is `None`, no tag, no crash. Test in Task 1.
3. A coin whose 20-day high equals its 20-day low: `pos_in_20d` is `50.0`, no division by zero. Test in Task 1.
4. "Include thin coins" on: a thin coin that is not a mover is never kept as a building row. Test in Task 1 (`thin=True`).
5. The Building tab with no building rows shows the existing "No pairs match this filter." text, and the All tab count never includes building rows. Test in Task 3.

---

### Task 1: The rule, and the scan keeps building rows

**Files:**
- Modify: `macd_divergence_screener_v5.py` (constants near line 294, `analyse_mover` ~1301, `classify_mover` ~1357, `scan_pair` / `persist` inside `movers_route` ~3180-3280)
- Test: `tests/test_movers.py`

**Interfaces:**
- Produces: `MOVER_BUILD_MULT`, `MOVER_BUILD_POS`; `analyse_mover(...)` result gains `vol3_mult: float | None` and `pos_in_20d: float` (both rounded to 2 and 1 decimals); `classify_mover` flags may end with `"BUILDING"` or `"BUILDING AT HIGHS"`; `is_building(flags) -> bool`; each `/movers` row gains `"building": bool`; scan meta gains `"building": int`.

- [ ] **Step 1: Branch and write the failing tests** (`git checkout -b feature/building-tags`). Add to `tests/test_movers.py`:

```python
import pandas as pd

def days(closes, vols):
    idx = pd.date_range("2026-01-01", periods=len(closes), freq="D")
    c = pd.Series(closes, index=idx, dtype=float)
    return pd.DataFrame({"open": c, "high": c + 1, "low": c - 1, "close": c,
                         "volume": pd.Series(vols, index=idx, dtype=float)})

class Building(unittest.TestCase):
    QUIET = {"chg_1d_pct": 0.0, "to_r_hi_pct": 10.0, "to_r_lo_pct": 10.0,
             "vol_mult": 1.5, "range_mult": 1.0}

    def flags(self, thin=False, **kw):
        return m.classify_mover(dict(self.QUIET, **kw), thin=thin)

    def test_analyse_measures_three_day_volume_and_place_in_the_20_day_range(self):
        a = m.analyse_mover(days([100] * 22 + [101, 102, 103], [100] * 22 + [200] * 3), 103.0)
        self.assertEqual((a["vol3_mult"], a["pos_in_20d"]), (1.76, 80.0))

    def test_volume_building_tags_a_quiet_coin(self):
        q, flags, _ = self.flags(vol3_mult=1.3, pos_in_20d=69.9)
        self.assertFalse(q)
        self.assertEqual(flags, ["BUILDING"])

    def test_near_the_20_day_high_it_is_the_stronger_tag_only(self):
        self.assertEqual(self.flags(vol3_mult=1.4, pos_in_20d=70.0)[1], ["BUILDING AT HIGHS"])

    def test_no_tag_below_the_volume_threshold_on_a_mover_on_a_thin_coin_or_without_the_numbers(self):
        self.assertEqual(self.flags(vol3_mult=1.29, pos_in_20d=90.0)[1], [])
        self.assertEqual(self.flags(vol3_mult=1.6, pos_in_20d=90.0, vol_mult=3.0)[1], ["VOLUME SPIKE"])
        self.assertEqual(self.flags(thin=True, vol3_mult=1.6, pos_in_20d=90.0)[1], [])
        self.assertEqual(self.flags()[1], [])                       # rows saved before this change
        self.assertEqual(self.flags(vol3_mult=None, pos_in_20d=None)[1], [])

    def test_zero_volume_and_a_flat_range_do_not_crash(self):
        a = m.analyse_mover(days([100] * 25, [0] * 25).assign(high=100.0, low=100.0), 100.0)
        self.assertEqual((a["vol3_mult"], a["pos_in_20d"]), (None, 50.0))

    def test_is_building(self):
        self.assertTrue(m.is_building(["AT RANGE HIGH", "BUILDING AT HIGHS"]))
        self.assertTrue(m.is_building(["BUILDING"]))
        self.assertFalse(m.is_building(["VOLUME SPIKE"]))
```

- [ ] **Step 2: Run** `python -m unittest tests.test_movers -v`. Expected: the six new tests fail (`KeyError: 'vol3_mult'`, `AttributeError: is_building`).

- [ ] **Step 3: Implement.**
  - Constants next to `MOVER_EDGE_PCT`: `MOVER_BUILD_MULT = 1.3`, `MOVER_BUILD_POS = 70`, with a one-line comment pointing at the spec for the measured odds.
  - `analyse_mover`: `vol3_mult` = mean of the last 3 `notional` values / mean of the last `MOVER_LOOKBACK_D` values (both windows END on the last bar, unlike `vol_mult` whose baseline excludes it), `None` when the 20-day mean is not > 0. `pos_in_20d` = (last close - 20-bar low) / (20-bar high - 20-bar low) x 100 over the last `MOVER_LOOKBACK_D` bars, `50.0` when the span is 0, clipped 0-100.
  - `classify_mover`: after `qualifies` is known, when `not thin and not qualifies and (m.get("vol3_mult") or 0) >= MOVER_BUILD_MULT`, append `"BUILDING AT HIGHS"` if `(m.get("pos_in_20d") or 0) >= MOVER_BUILD_POS` else `"BUILDING"`. Update the docstring.
  - `is_building(flags) -> bool`: any flag starting with `"BUILDING"`.
  - `scan_pair`: a non-qualifying pair returns as quiet only when `not is_building(flags)`; otherwise it falls through to the row, with `counter["building"] += 1`. Add `"building": is_building(flags)` to the `m.update({...})` dict and `"building": 0` to `counter`. `persist()` puts `"building": c["building"]` in `meta`.
  - The `done` event's `hits` (find where it is computed after the loop) must count movers only: rows where `not r["building"]`.

- [ ] **Step 4: Run** `python -m unittest discover -s tests`. Expected: all pass.

- [ ] **Step 5: Commit** `macd_divergence_screener_v5.py`, `tests/test_movers.py`, and the two new docs (`docs/superpowers/specs/2026-12-14-building-tag-design.md`, `docs/superpowers/plans/2026-12-14-building-tags.md`). Message: `BUILDING and BUILDING AT HIGHS: quiet coins with 3-day volume at 1.3x+ their 20-day average (and in the top 30% of the 20-day range) are kept by the movers scan`.

---

### Task 2: `--backtest-building`

**Files:**
- Modify: `macd_divergence_screener_v5.py` (new functions after `run_backtest` ~2593; argparse block at the end)
- Test: `tests/test_backtest.py`

**Interfaces:**
- Consumes: `analyse_mover`, `classify_mover`, `is_building` (Task 1); existing `make_exchange`, `usdt_perps`, `usd_volume`, `RateLimiter`, `SPEED`, `fetch_df_deep`, `drop_forming_candle`, `BT_IN_SAMPLE`, `BT_MIN_N`, `DEFAULT_MIN_WEEKLY_VOL`.
- Produces: `building_replay(df, min_weekly=DEFAULT_MIN_WEEKLY_VOL) -> list[dict]`, one record per replayed day `i` that passes the gate and is not a mover: `{"time": pd.Timestamp, "flag": None | "BUILDING" | "BUILDING AT HIGHS", "mover1": bool, "strong1": bool}`. `building_stats(records) -> dict`: `{"n", "mover1", "strong1"}` (percentages, 1 decimal) or `{"n": n}` below `BT_MIN_N`. `run_building_backtest(exid="binance", n_pairs=150, symbols=())`.

- [ ] **Step 1: Write the failing tests** in `tests/test_backtest.py`:

```python
def building_frame():
    """40 flat days at 100 on 1M coins a day; days 30-32 trade 1.8M (not a 2x spike);
    day 34 is a strong mover: closes 108 on 4M coins with a 99-109 bar."""
    idx = pd.date_range("2026-01-01", periods=40, freq="D")
    df = pd.DataFrame({"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0,
                       "volume": 1e6}, index=idx)
    df.iloc[30:33, df.columns.get_loc("volume")] = 1.8e6
    df.iloc[34] = [100.0, 109.0, 99.0, 108.0, 4e6]
    df.iloc[35:, df.columns.get_loc("close")] = 108.0
    df.iloc[35:, df.columns.get_loc("high")] = 109.0
    df.iloc[35:, df.columns.get_loc("low")] = 107.0
    return df

class BuildingReplay(unittest.TestCase):
    def test_flags_the_days_volume_builds_and_scores_the_next_day(self):
        recs = {r["time"].day - 1: r for r in m.building_replay(building_frame())}
        self.assertEqual([i for i in range(28, 34) if recs[i]["flag"]], [31, 32, 33])
        self.assertEqual((recs[33]["flag"], recs[33]["mover1"], recs[33]["strong1"]), ("BUILDING", True, True))
        self.assertEqual((recs[32]["mover1"], recs[32]["strong1"]), (False, False))
        self.assertNotIn(34, recs)                     # a mover day is not a quiet day
        self.assertNotIn(39, recs)                     # no next day to score

    def test_a_day_is_judged_without_the_days_after_it(self):
        df = building_frame()
        whole = {r["time"]: r for r in m.building_replay(df)}
        for r in m.building_replay(df.iloc[:35]):
            self.assertEqual(r, whole[r["time"]])

    def test_days_under_the_weekly_volume_gate_are_skipped(self):
        self.assertEqual(m.building_replay(building_frame(), min_weekly=1e12), [])

class BuildingStats(unittest.TestCase):
    def test_percentages_and_the_minimum_sample(self):
        recs = [{"mover1": i < 12, "strong1": i < 3} for i in range(30)]
        self.assertEqual(m.building_stats(recs), {"n": 30, "mover1": 40.0, "strong1": 10.0})
        self.assertEqual(m.building_stats(recs[:29]), {"n": 29})
```

- [ ] **Step 2: Run** `python -m unittest tests.test_backtest -v`. Expected: the new tests fail with `AttributeError: building_replay`.

- [ ] **Step 3: Implement.**
  - `building_replay`: classify every day `i` from `MOVER_LOOKBACK_D + 1` to `len(df) - 1` ONCE from `df.iloc[:i + 1]` only: `a = analyse_mover(view, close[i])`, `q, flags, _ = classify_mover(a)`, `strong = classify_mover(a, thin=True)[0]` (the thin test is exactly "volume spike and range expansion together"). Gate for day `i`: `(volume * close)` summed over the view's last 7 bars `>= min_weekly`. Emit a record for day `i` when it passes the gate, is not a mover, and day `i + 1` was classified; `mover1` / `strong1` are day `i + 1`'s `q` / `strong`.
  - Above the gate line, this comment: `# shortcut: candle volume is read as coins, true on Binance and Bybit only; scale by contractSize to add OKX`.
  - `run_building_backtest`: refuse `okx` with one printed sentence naming that limit. Pairs as in `run_backtest` (most liquid `n_pairs`, or `symbols`). Per pair: `drop_forming_candle(fetch_df_deep(ex, limiter, sym, "1d", 1000), 1440)`, skip under `MOVER_LOOKBACK_D + 3` bars, print the same `[n/N] SYM: k day(s)` progress line. Split all records at the `BT_IN_SAMPLE` quantile of their `time`. Print three rows (`All quiet days`, `BUILDING (either tag)`, `BUILDING AT HIGHS`) x (`n`, `mover next day %`, `strong mover next day %`) for earlier | later, `insufficient` under `BT_MIN_N`, then a short legend ending with the known gaps: only coins liquid today, the scan's thin-coin filters are not replayed, no direction is measured.
  - argparse: `--backtest-building` (`store_true`, help: "measure how often BUILDING coins become movers the next day"), dispatched before `--backtest`, with `args.pairs`, `args.exchange`, the parsed symbols. Change the `--pairs` help to "backtest the N most liquid pairs (the BUILDING numbers in the docs used 150)".

- [ ] **Step 4: Run** `python -m unittest discover -s tests`. Expected: all pass.

- [ ] **Step 5: Run it for real:** `python macd_divergence_screener_v5.py --backtest-building --pairs 150` (several minutes, public Binance data). Expected shape, from the spec: all quiet days about 29% / 22% mover and 3% / 3% strong; BUILDING about 36% / 36% and 9% / 7%; BUILDING AT HIGHS about 42% / 45% and 13% / 12%. **Gate:** both tag rows must beat `All quiet days` in both periods on both columns. If not, STOP and report the table; do not start Task 3. Keep the printed table for Task 3 and paste it in your report.

- [ ] **Step 6: Commit.** Message: `--backtest-building: replays the movers rules day by day and prints how often BUILDING coins are movers the next day, earlier 70% of dates next to the later 30%`.

---

### Task 3: The page, the tag text, the README

**Files:**
- Modify: `macd_divergence_screener_v5.py` (`index()` placeholders ~2654; Movers filter bar ~3844; Method rule ~4009; `TH` ~4171; `TIP` ~4182; `TAG_GROUPS` ~4217; `mMatches` / `renderMovers` / `moversAudit` / `loadMovers` / the `done` handler ~4241-4381; CSS near `.mv-sep`), `README.md` (Movers tab section ~157, CLI section)
- Test: `tests/test_app.py`

**Interfaces:**
- Consumes: row field `building`, `vol3_mult`, flags, meta `building` (Task 1); the measured table from Task 2 Step 5.
- Produces: JS `mvPick(rows, f) -> rows` (pure: filtered and sorted, core and thin together, no DOM); filter key `'build'`; `TH.build`, `TH.buildPos`.

- [ ] **Step 1: Write the failing tests.** In `Page`:

```python
    def test_building_filter_and_tags(self):
        for want in ('data-mf="build"', "function mvPick", "'BUILDING':", "'BUILDING AT HIGHS':"):
            self.assertIn(want, self.html, want)
        groups = re.search(r"var TAG_GROUPS = \[(.*?)\n\];", self.html, re.S).group(1)
        mover_line = [l for l in groups.splitlines() if "'mover'" in l][0]
        self.assertIn("'BUILDING','BUILDING AT HIGHS'", mover_line)
        tip = re.search(r"var TIP = \{(.*?)\n\};", self.html, re.S).group(1)
        for line in [l for l in tip.splitlines() if "'BUILDING" in l]:
            self.assertIn("not an entry signal", line)
```

In `PageLogic`:

```python
    def test_building_rows_have_their_own_tab(self):
        rows = ("[{base:'MOV', score:80, flags:['VOLUME SPIKE']},"            # saved before this change
                " {base:'B1', score:10, building:true, vol3_mult:1.9, flags:['BUILDING']},"
                " {base:'B2', score:30, building:true, vol3_mult:1.4, flags:['BUILDING AT HIGHS']},"
                " {base:'B3', score:20, building:true, vol3_mult:1.5, flags:['AT RANGE HIGH','BUILDING']}]")
        pick = lambda f: self.js_value("mvPick(" + rows + ", '" + f + "').map(function(r){ return r.base; })")
        self.assertEqual(pick("all"), ["MOV"])
        self.assertEqual(pick("top"), ["MOV"])
        self.assertEqual(pick("hi"), [])                     # B3 is at the range high but is not a mover
        self.assertEqual(pick("build"), ["B2", "B1", "B3"])  # at highs first, then 3-day volume
        self.assertEqual(self.js_value("mvPick([{base:'MOV', score:80, flags:[]}], 'build')"), [])
        self.assertEqual(self.js_value("tag('BUILDING AT HIGHS')").count('t-mover'), 1)
```

- [ ] **Step 2: Run** `python -m unittest tests.test_app -v`. Expected: the two new tests fail.

- [ ] **Step 3: Implement.**
  - `index()`: placeholders `__MOVER_BUILD__` and `__MOVER_BUILD_POS__`; `TH` gains `build:__MOVER_BUILD__, buildPos:__MOVER_BUILD_POS__`.
  - Filter bar: `<button class="sig-ftab" data-mf="build" onclick="setMF(this)">Building</button>` after "At range low", with a `title` saying these coins have not moved yet.
  - `mMatches(r, f)`: `'build'` matches `!!r.building`; every other filter rejects building rows first.
  - `mvPick(rows, f)`: filter with `mMatches`, sort by score descending, except under `'build'`: rows flagged `BUILDING AT HIGHS` first, then `vol3_mult` descending. It does NOT apply the Top-4 slice (that stays in `renderMovers`, core tier only). `renderMovers` uses it and, under `'build'` with rows to show, inserts one full-width notice row above them (reuse the `.mv-sep` row pattern with its own class, no warning sign).
  - Notice copy (use the Task 2 table's numbers, rounded to whole percents; if they are within 5 points of these, use these): `NOT MOVED YET · 3-day volume at {TH.build}x+ the 20-day average. In the backtest about 36% were movers the next day (any quiet coin: 22-29%); at highs (top 30% of the 20-day range) about 43%. No direction. Not an entry signal. The 7D column gives the levels to watch.`
  - `TIP` entries for both tags: what it measures, the odds as above, and the exact words `no direction, not an entry signal`. `TAG_GROUPS` mover line: append `'BUILDING','BUILDING AT HIGHS'` and change its heading to `Daily movers (the last completed day) and coins building toward one`.
  - Counts: `loadMovers` and the `done` handler say `N movers, M building on EXCHANGE ...` (M from the rows, omitted when 0). `moversAudit`: add `(m.building || 0) + ' building (not movers yet)'` after the unremarkable count when `m.building`.
  - Method page rule 02: one added sentence: BUILDING and BUILDING AT HIGHS mark coins that have not moved yet but share what tomorrow's movers usually have (volume already rising; price near its 20-day high); a little over a third and a little under half were movers the next day in the backtest; no direction; never an entry signal.
  - `README.md`: the Movers tab section gets the two tags, the rule, the measured table from the spec (or Task 2's run if it differs by more than 5 points), the limits, and `python macd_divergence_screener_v5.py --backtest-building --pairs 150` in the CLI section.

- [ ] **Step 4: Run** `python -m unittest discover -s tests`. Expected: all pass (including `test_no_unfilled_template_placeholders` and the Tags-page check that every listed tag has a `TIP`).

- [ ] **Step 5: See it work.** Start the app (`python macd_divergence_screener_v5.py`, port 5099), run a Movers scan on Binance, open the Building tab. Check: building rows appear only there, AT HIGHS rows are first, the All count is unchanged from the audit line's arithmetic (`measured = movers + building + unremarkable`), and a divergence row for a building coin (if any) shows the tag. Report what you saw; stop the app you started.

- [ ] **Step 6: Commit.** Message: `Movers: a Building tab lists quiet coins tagged BUILDING / BUILDING AT HIGHS with the backtested odds; tags, Method page and README say what they do and do not mean`.
