"""Tests for the chart-pattern scanner: swing points, lines, patterns.

Run with:  python -m unittest tests.test_patterns -v
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import macd_divergence_screener_v5 as m  # noqa: E402
from tests.helpers import FLAG, FLAG_BREAK, RESIST, RESIST_BREAK, SUPPORT, TRIANGLE, flag_volume, zigzag_df  # noqa: E402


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
        # a one-bar spike above the line between touches 1 and 2; 32 stays a swing high
        pts = RESIST[:3] + [(25, 112), (26, 118), (27, 112)] + RESIST[3:]
        df = zigzag_df(pts)
        highs, _ = m.swing_points(df, 5)
        self.assertIn(32, highs)
        self.assertFalse([l for l in m.fit_lines(df, highs, upper=True, min_touches=3) if l["touches"][:1] == [10] and 54 in l["touches"]])

    def test_short_or_dead_frames_give_nothing(self):                 # Review Focus 1, 2
        self.assertEqual(m.swing_points(zigzag_df(RESIST).iloc[:8], 5), ([], []))
        df = zigzag_df(RESIST)
        df["atr"] = 0.0
        self.assertEqual(m.fit_lines(df, [10, 32, 54], upper=True, min_touches=3), [])
        df["atr"] = float("nan")
        self.assertEqual(m.fit_lines(df, [10, 32, 54], upper=True, min_touches=3), [])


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
                if p["stop_ref"] is None:                                       # a forming triangle has no stop
                    continue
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

    def test_a_dead_line_does_not_hide_a_live_one(self):
        # the old line (10, 32, 54) broke at 71 and ranks first on span; a newer falling
        # line through 80, 96, 112 is at price now (98.95 at bar 125)
        df = zigzag_df(RESIST_BREAK + [(80, 110), (88, 102), (96, 106), (104, 98), (112, 102), (118, 96), (125, 98.8)])
        p = one(df, "resistance")
        self.assertEqual((p["side"], p["state"], p["anchors"]), ("bearish", "at the line", (80, 96)))
        self.assertEqual([b for b, _ in p["touches"]], [80, 96, 112])

    def test_a_zero_atr_candle_is_not_a_break(self):
        # bar 68 closes 0.1 above the line (102.8); with ATR 0 there it must not count as a break
        df = zigzag_df(RESIST[:6] + [(63, 99.5), (68, 102.9), (70, 102.4)])
        df.iloc[68, df.columns.get_loc("atr")] = 0.0
        p = one(df, "resistance")
        self.assertEqual((p["side"], p["state"]), ("bearish", "at the line"))

    def test_tied_highs_make_no_line(self):                                # Review Focus 3
        df = zigzag_df([(0, 100), (80, 100)])                                   # dead flat: every high equal
        self.assertEqual(m.detect_patterns(df), [])

    def test_short_frame(self):                                            # Review Focus 1
        self.assertEqual(m.detect_patterns(zigzag_df(RESIST).iloc[:12]), [])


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
        wide = {**m.PATTERN, "tri_window": (0, 1)}                                       # its 27% progress is not what rules it out
        self.assertNotIn("triangle", [k for k, _, _ in kinds(zigzag_df(pts), rules=wide)])

    def test_too_early_and_too_late_are_not_reported(self):
        df = zigzag_df(TRIANGLE)
        self.assertNotIn("triangle", [k for k, _, _ in kinds(df.iloc[:41])])     # under half way: too few touches too
        late = zigzag_df(TRIANGLE[:-1] + [(62, 98.6), (70, 98.5)])               # still inside (98.3 to 98.7), past 90% of the way
        self.assertNotIn("triangle", [k for k, _, _ in kinds(late)])

    def test_under_half_way_is_not_reported_though_all_touches_are_in(self):
        # flat top 104.2 through 15, 35, 55 and lows 25, 45 rising 0.1 a candle: all 5 touches are
        # there, but the apex is at bar 169, so bar 61 is only 30% of the way
        df = zigzag_df([(0, 85), (15, 104), (25, 90), (35, 104), (45, 92), (55, 104), (61, 101)])
        self.assertNotIn("triangle", [k for k, _, _ in kinds(df)])
        wide = {**m.PATTERN, "tri_window": (0, 1)}                                       # the window is what rules it out
        self.assertIn("triangle", [k for k, _, _ in kinds(df, rules=wide)])

    def test_a_break_just_under_90_percent_stays_reported(self):
        # breaks the top at bar 66 (89.5% of the way to the apex at 72); two candles later the
        # last candle is 93% of the way, but the window is judged on the break candle
        p = one(zigzag_df(TRIANGLE[:-1] + [(65, 98.5), (66, 100.2), (68, 101)]), "triangle")
        self.assertEqual((p["side"], p["state"], p["captured_bar"]), ("bullish", "broke out", 68))


def flag_df(points, **kw):
    n = points[-1][0] + 1
    return zigzag_df(points, volume=flag_volume(n), **kw)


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
            "gives back more than half": flag_df(FLAG[:5] + [(45, 111), (50, 115), (55, 108), (60, 112), (65, 105), (68, 106.5)]),  # 13.4 of 18.4
            "pole too small": flag_df([(b, 100 + (p - 100) / 8) for b, p in FLAG], wick=0.025),     # 2.3 ATR; wicks shrunk too
            "too long": flag_df(FLAG[:-1] + [(70, 113.5), (75, 110)]),                              # 35 candles after the pole
        }
        for why, df in cases.items():
            self.assertNotIn("flag", [k for k, _, _ in kinds(df)], why)
        relaxed = {                                     # each case is a flag once only its named rule is relaxed
            "volume not lower than the pole": (flag_df(FLAG), {}),
            "gives back more than half": (cases["gives back more than half"], {"flag_retrace": 1.0}),
            "pole too small": (cases["pole too small"], {"pole_atr": 2.0}),
            "too long": (cases["too long"], {"flag_bars": (5, 35)}),
        }
        for why, (df, loose) in relaxed.items():
            self.assertIn("flag", [k for k, _, _ in kinds(df, rules={**m.PATTERN, **loose})], why)

    def test_a_break_on_the_30th_candle_stays_reported(self):
        # breaks the top (113.7 at bar 70) on the 30th candle after the pole; bar 72 is 32 candles after it
        p = one(flag_df(FLAG + [(69, 113.5), (70, 117), (72, 118)]), "flag")
        self.assertEqual((p["state"], p["captured_bar"]), ("broke out", 72))

    def test_a_breakout_on_heavy_volume_is_still_reported(self):
        df = flag_df(FLAG_BREAK)
        df.iloc[69:, df.columns.get_loc("volume")] = 50.0                      # the break candle and the one after
        self.assertEqual(one(df, "flag")["state"], "broke out")

    def test_down_or_flat_allows_flat_atr(self):
        def tilted(t):                                  # FLAG with the flag (from the pole high on) tilted up t a candle
            return flag_df([(b, p + t * max(0, b - 40)) for b, p in FLAG])
        p = one(tilted(0.18), "flag")                                           # both lines rise 0.03 a candle
        self.assertEqual((p["side"], p["state"]), ("bullish", "forming"))
        self.assertNotIn("flag", [k for k, _, _ in kinds(tilted(0.45))])        # both rise 0.3 a candle
        self.assertIn("flag", [k for k, _, _ in kinds(tilted(0.45), rules={**m.PATTERN, "flat_atr": 0.5})])

    def test_same_candles_same_answer_with_or_without_given_pivots(self):
        df = flag_df(FLAG_BREAK)
        hi, lo = m.swing_points(df, 5)
        fhi, flo = m.swing_points(df, 2)
        piv = {"hi": hi, "lo": lo, "fhi": fhi, "flo": flo}
        for i in range(44, len(df)):
            self.assertEqual(m.detect_patterns(df.iloc[:i + 1], pivots=piv), m.detect_patterns(df.iloc[:i + 1]), i)

    def test_fixtures_do_not_bleed_into_each_other(self):
        self.assertEqual({k for k, _, _ in kinds(flag_df(FLAG))}, {"flag"})
        self.assertEqual({k for k, _, _ in kinds(zigzag_df(TRIANGLE))}, {"triangle"})
        self.assertEqual({k for k, _, _ in kinds(zigzag_df(RESIST))}, {"resistance"})
        self.assertEqual({k for k, _, _ in kinds(zigzag_df(SUPPORT))}, {"support"})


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

    def test_phone_labels_name_the_levels_and_the_prices_go_under_the_axis(self):
        df = zigzag_df(RESIST)
        for c in ("open", "high", "low", "close", "atr"):
            df[c] *= 1.234567e-7                                              # a sub-cent coin: long prices
        p = one(df, "resistance")
        ax = m.pattern_figure(df, p, "TEST", "4h", narrow=True).axes[0]
        self.assertEqual(sorted(t.get_text() for t in ax.texts), ["Break", "Stop"])
        for lvl in (p["break_level"], p["stop_ref"]):
            self.assertIn(m._plain(m.px(lvl)), ax.get_xlabel())
        wide = m.pattern_figure(df, p, "TEST", "4h").axes[0]                  # the wide chart keeps them on the right
        self.assertIn("Break " + m._plain(m.px(p["break_level"])), [t.get_text() for t in wide.texts])

    def test_triangle_lines_stop_at_the_apex(self):
        # breaks the top at bar 71 just before the apex (about 71.9), captured at 73: past it
        df = zigzag_df(TRIANGLE[:-1] + [(70, 98.5), (71, 100.5), (73, 101)])
        p = [p for p in m.detect_patterns(df, rules={**m.PATTERN, "tri_window": (0.5, 1.0)}) if p["kind"] == "triangle"][0]
        self.assertEqual((p["state"], p["captured_bar"]), ("broke out", 73))
        ax = m.pattern_figure(df, p, "TEST", "4h").axes[0]
        ends = [l.get_xydata()[-1] for l in ax.lines if l.get_color() == m.CHART_HUES[2]]
        self.assertEqual(len(ends), 2)                                    # no dashed piece past the crossing
        self.assertLess(max(x for x, _ in ends), p["captured_bar"] - m.pattern_span(p)[0])
        self.assertAlmostEqual(ends[0][0], ends[1][0])                    # both stop where they meet
        self.assertAlmostEqual(ends[0][1], ends[1][1])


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

    def test_a_pattern_stop_closer_than_half_a_percent_is_moved_out(self):
        # RESIST_BREAK lifted to ~3000: the stop under the swing low (~2999.05) is 0.13% from the entry
        # (~3004.4); moved out to 0.5% (~2989.4), the dip to 2994.8 at bar 380 no longer stops it
        pts = [(b, p + 2900) for b, p in padded(RESIST_BREAK, 300) + [(380, 95), (390, 140), (433, 140)]]
        r = [r for r in m.pattern_replay(zigzag_df(pts), "4h") if r["state"] == "broke out" and r["bar"] == 371][0]
        self.assertGreater(r["pat"]["stop_ref"], 2994.8)                   # the original stop was reached
        self.assertGreater(r["r2"], 1.5)                                   # 2R less the fee, not -1R

    def test_a_baseline_stop_closer_than_half_a_percent_is_moved_out(self):
        # ATR 0.1 at price 100: the 1 ATR stop (99.9) is 0.15% away; the dip to 99.77 reaches it, not 99.55
        df = zigzag_df([(0, 100), (299, 100), (302, 99.9), (310, 103), (340, 103)])
        df["atr"] = 0.1
        r = [r for r in m.baseline_replay(df, "4h") if r["side"] == "bullish"][0]
        self.assertGreater(r["r2"], 1.5)

    def test_a_stop_already_half_a_percent_away_is_unchanged(self):
        self.assertEqual(m.min_risk_stop(100.0, 98.0, 1), 98.0)
        self.assertEqual(m.min_risk_stop(100.0, 102.0, -1), 102.0)
        self.assertAlmostEqual(m.min_risk_stop(100.0, 99.9, 1), 99.5)
        self.assertAlmostEqual(m.min_risk_stop(100.0, 100.1, -1), 100.5)

    def test_sample_file_name_is_ascii(self):                              # Review Focus 6
        name = m.sample_name({"kind": "flag", "state": "broke out"}, 3, "币安人生/USDT:USDT", "4h")
        self.assertTrue(name.isascii() and name.endswith("_4h.png") and " " not in name, name)


if __name__ == "__main__":
    unittest.main()
