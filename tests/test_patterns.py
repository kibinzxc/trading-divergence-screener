"""Tests for the chart-pattern scanner: swing points, lines, patterns.

Run with:  python -m unittest tests.test_patterns -v
"""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import macd_divergence_screener_v5 as m  # noqa: E402
from tests.helpers import (CLUSTER, DOUBLE_BOTTOM, DOUBLE_BOTTOM_BREAK, DOUBLE_BOTTOM_GONE, FLAG,  # noqa: E402
                           FLAG_BREAK, INV_HS, INV_HS_BREAK, INV_HS_GONE, LATE_ANCHOR, RESIST, RESIST_BREAK,
                           SUPPORT, TRIANGLE, WEDGE, WEDGE_BREAK, WEDGE_GONE, flag_volume, mirror, zigzag_df)


class Lines(unittest.TestCase):
    def test_swing_points_of_a_zigzag(self):
        highs, lows = m.swing_points(zigzag_df(RESIST), 5)
        self.assertEqual(highs, [10, 32, 54])
        self.assertEqual(lows, [20, 42, 63])

    def test_falling_line_through_three_highs(self):
        df = zigzag_df(RESIST)
        best = m.fit_lines(df, [10, 32, 54], upper=True, min_touches=3)[0]
        self.assertEqual((best["a"], best["b"], best["touches"]), (10, 54, [10, 32, 54]))   # the pair farthest apart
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
        self.assertEqual((p["side"], p["state"], p["anchors"]), ("bearish", "at the line", (10, 54)))
        self.assertEqual([b for b, _ in p["touches"]], [10, 32, 54])
        self.assertEqual(p["captured_bar"], 70)
        self.assertGreater(p["stop_ref"], p["break_level"])                     # a short's stop is above the line

    def test_resistance_broke_out(self):
        p = one(zigzag_df(RESIST_BREAK), "resistance")
        self.assertEqual((p["side"], p["state"], p["anchors"]), ("bullish", "broke out", (10, 54)))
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

    def test_touches_only_grow_as_candles_arrive(self):                    # no repaint; anchors may move
        # LATE_ANCHOR: 15, 25, 60 (anchors 15, 60) from bar 65, then 15, 25, 60, 95 (anchors 25, 95) from bar 103
        for pts in (RESIST_BREAK, LATE_ANCHOR):
            df = zigzag_df(pts)
            seen = [[b for b, _ in p["touches"]] for i in range(60, len(df))
                    for p in m.detect_patterns(df.iloc[:i + 1]) if p["kind"] == "resistance"]
            self.assertTrue(seen, pts[-1])
            for old, new in zip(seen, seen[1:]):
                self.assertEqual(new[:len(old)], old, pts[-1])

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
        self.assertEqual((p["side"], p["state"], p["anchors"]), ("bearish", "at the line", (80, 112)))
        self.assertEqual([b for b, _ in p["touches"]], [80, 96, 112])

    def test_a_zero_atr_candle_is_not_a_break(self):
        # bar 68 closes 0.1 above the line (102.8); with ATR 0 there it must not count as a break
        df = zigzag_df(RESIST[:6] + [(63, 99.5), (68, 102.9), (70, 102.4)])
        df.iloc[68, df.columns.get_loc("atr")] = 0.0
        p = one(df, "resistance")
        self.assertEqual((p["side"], p["state"]), ("bearish", "at the line"))

    def test_a_nearly_flat_top_is_not_a_diagonal(self):
        # highs 110.0 / 109.9 / 109.8 at 10, 32, 54: 0.27 ATR from bar 10 to 70, under line_flat_atr (1.0)
        df = zigzag_df([(0, 104), (10, 109.8), (20, 104), (32, 109.7), (42, 104), (54, 109.6), (63, 105), (70, 109.4)])
        self.assertNotIn("resistance", [k for k, _, _ in kinds(df)])
        self.assertIn("resistance", [k for k, _, _ in kinds(df, rules={**m.PATTERN, "line_flat_atr": 0.0})])   # the slope rule is why

    def test_a_break_that_falls_back_inside_is_not_reported(self):
        # breaks the line (101.9 at 71) at 71, then closes back under it: 101.0 under 101.6, 99.0 under 101.3
        for pts in (RESIST + [(71, 103), (73, 99)], [(b, 200 - p) for b, p in RESIST + [(71, 103), (73, 99)]]):
            df = zigzag_df(pts)
            lines = lambda df: [s for k, _, s in kinds(df) if k in ("resistance", "support")]   # RESIST is a wedge too
            self.assertEqual(lines(df.iloc[:72]), ["broke out"])
            for i in (72, 73):
                self.assertEqual(lines(df.iloc[:i + 1]), [], i)                 # not broke out, not at the line

    def test_a_break_that_holds_two_candles_is_still_reported(self):
        for pts in (RESIST + [(71, 103), (73, 103.5)], [(b, 200 - p) for b, p in RESIST + [(71, 103), (73, 103.5)]]):
            self.assertEqual([s for k, _, s in kinds(zigzag_df(pts)) if k in ("resistance", "support")], ["broke out"])

    def drawn_from_first_touch(self, df, p):
        a, b = p["anchors"]
        high = df["high"].values
        t0 = p["touches"][0][0]
        self.assertEqual(p["lines"][0][0], t0)
        self.assertAlmostEqual(p["lines"][0][1], high[a] + (high[b] - high[a]) / (b - a) * (t0 - a))

    def test_a_line_starting_in_a_cluster_of_highs_is_found(self):
        df = zigzag_df(CLUSTER)
        p = one(df, "resistance")
        self.assertEqual((p["side"], p["state"]), ("bearish", "at the line"))
        self.assertEqual([b for b, _ in p["touches"]], [15, 25, 95])
        self.drawn_from_first_touch(df, p)

    def test_a_line_anchored_after_its_first_touch_is_drawn_from_the_first_touch(self):
        df = zigzag_df(LATE_ANCHOR)
        p = one(df, "resistance")
        self.assertEqual(([b for b, _ in p["touches"]], p["anchors"]), ([15, 25, 60, 95], (25, 95)))
        self.drawn_from_first_touch(df, p)
        self.assertAlmostEqual(p["lines"][0][1], 120.4)                         # not the anchor's high, 119.6

    def test_slope_is_judged_over_the_whole_line(self):
        # highs at 10, 40, 70 falling t a candle; the frame ends at 90, 0.2 under the line
        def frame(t):
            h = lambda b: 120 - t * (b - 10)
            return zigzag_df([(0, 115), (10, h(10) - 0.2), (25, 114), (40, h(40) - 0.2), (55, 113), (70, h(70) - 0.2),
                              (80, 112), (90, h(90) - 0.4)])
        self.assertIn(("resistance", "bearish", "at the line"), kinds(frame(0.04)))     # 3.2 ATR over 80 candles
        self.assertNotIn("resistance", [k for k, _, _ in kinds(frame(0.01))])          # 0.8 ATR: a level
        self.assertIn("resistance", [k for k, _, _ in kinds(frame(0.01), rules={**m.PATTERN, "line_flat_atr": 0.5})])

    def test_near_the_line(self):
        # RESIST's line is at 102.2 on bar 70; the close there 0.3, 1.0 and 2.0 under it (over, for the mirror)
        for under, want in ((0.3, "at the line"), (1.0, "near the line"), (2.0, None)):
            for mirror in (False, True):
                pts = RESIST[:-1] + [(70, 102.2 - under)]
                pts = [(b, 200 - q) for b, q in pts] if mirror else pts
                kind, side = ("support", "bullish") if mirror else ("resistance", "bearish")
                got = [p for p in m.detect_patterns(zigzag_df(pts)) if p["kind"] == kind]
                if want is None:
                    self.assertEqual(got, [], under)
                    continue
                self.assertEqual([(p["side"], p["state"]) for p in got], [(side, want)], (under, mirror))
                p = got[0]
                self.assertAlmostEqual(p["stop_ref"], p["break_level"] + (-0.5 if mirror else 0.5))   # as for at the line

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

    def test_a_slowly_rising_top_over_a_long_line_is_a_wedge(self):
        # highs 15, 35, 55 rise 0.045 a candle (under flat_atr) but 2.1 ATR from bar 15 to 61
        wedge = [(0, 98), (15, 104), (25, 94), (35, 104.9), (45, 98), (55, 105.8), (61, 103)]
        self.assertNotIn("triangle", [k for k, _, _ in kinds(zigzag_df(wedge))])

    def test_a_slowly_rising_bottom_over_a_long_line_is_not_flat(self):
        # lows 15, 35, 55 rise 0.045 a candle under a falling top: the bottom rises 2.1 ATR, not flat
        pts = [(0, 100), (15, 94), (25, 106), (35, 94.9), (45, 103), (55, 95.8), (61, 98)]
        self.assertEqual(one(zigzag_df(pts), "triangle")["sub"], "SYMMETRICAL")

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

    def test_a_break_that_falls_back_inside_is_not_reported(self):
        # breaks the top at 66, then closes 98.0 at 68, under the top line (98.9)
        df = zigzag_df(TRIANGLE[:-1] + [(65, 98.5), (66, 100.2), (68, 98.0)])
        self.assertIn(("triangle", "bullish", "broke out"), kinds(df.iloc[:67]))
        self.assertNotIn("triangle", [k for k, _, _ in kinds(df)])

    def test_lines_that_do_not_overlap_in_time_are_not_a_triangle(self):
        # a falling top touched at 15, 25, 35 only, a rising bottom touched at 45, 55 only
        df = zigzag_df([(0, 100), (15, 110), (20, 105), (25, 109), (30, 103), (35, 108), (45, 100), (50, 104),
                        (55, 101), (61, 103)])
        self.assertNotIn("triangle", [k for k, _, _ in kinds(df)])

    def test_any_break_bars_keeps_a_forming_triangle(self):
        # the second frame ends at 66, 89.5% of the way to the apex (72)
        for pts in (TRIANGLE, TRIANGLE[:-1] + [(66, 98.5)]):
            for bb in (0, 6):
                got = kinds(zigzag_df(pts), rules={**m.PATTERN, "break_bars": bb})
                self.assertIn(("triangle", None, "forming"), got, (pts[-1], bb))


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

    def test_a_break_that_falls_back_inside_is_not_reported(self):
        # breaks the top at 69, then closes 113.0 at 71, under the top line (113.55)
        df = flag_df(FLAG + [(70, 117), (71, 113)])
        self.assertEqual(kinds(df.iloc[:71]), [("flag", "bullish", "broke out")])
        self.assertNotIn("flag", [k for k, _, _ in kinds(df)])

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
        # the triangle's top line (3 touches, 40 candles) is also a falling resistance, 1.2 ATR over the close
        self.assertEqual(set(kinds(zigzag_df(TRIANGLE))), {("triangle", None, "forming"), ("resistance", "bearish", "near the line")})
        self.assertEqual({k for k, _, _ in kinds(zigzag_df(RESIST))}, {"resistance", "wedge"})     # its lows fall slower: a falling wedge
        self.assertEqual({k for k, _, _ in kinds(zigzag_df(SUPPORT))}, {"support"})


class Reversal:
    """Shared checks for a reversal fixture and its mirror: FORMING / BREAK / GONE point lists,
    KIND, SUBS (bullish form, mirror), the bars of the touches."""

    def frames(self):
        for flip, sub, side in ((False, self.SUBS[0], "bullish"), (True, self.SUBS[1], "bearish")):
            f = mirror if flip else (lambda pts: pts)
            yield f, sub, side

    def test_forming(self):
        for f, sub, side in self.frames():
            df = zigzag_df(f(self.FORMING))
            p = one(df, self.KIND)
            self.assertEqual((p["sub"], p["side"], p["state"]), (sub, side, "forming"), sub)
            self.assertEqual([b for b, _ in p["touches"]], self.TOUCHES, sub)
            self.assertEqual(len(p["lines"]), self.N_LINES)
            self.assertEqual(p["lines"][0][2], len(df) - 1)                      # drawn to the last candle
            self.assertEqual((p["captured_bar"], p["pole"]), (len(df) - 1, None))
            close = df["close"].iloc[-1]
            self.assertGreater((1 if side == "bullish" else -1) * (close - p["stop_ref"]), 0.5 - 1e-9)

    def test_broke_out(self):
        for f, sub, side in self.frames():
            df = zigzag_df(f(self.BREAK))
            p = one(df, self.KIND)
            self.assertEqual((p["sub"], p["side"], p["state"], p["now"]), (sub, side, "broke out", {"break_bar": len(df) - 1}), sub)
            s = 1 if side == "bullish" else -1
            self.assertGreater(s * (df["close"].iloc[-1] - p["break_level"]), 0)
            self.assertLess(s * (p["stop_ref"] - p["break_level"]), 0)

    def test_gone_three_candles_after_the_break(self):
        for f, sub, _ in self.frames():
            self.assertNotIn(self.KIND, [k for k, _, _ in kinds(zigzag_df(f(self.GONE)))], sub)

    def test_no_repaint_as_candles_arrive(self):
        # touches only grow; a double's or head and shoulders' anchors never move (a wedge's fitted
        # lines re-anchor on a new touch, as a diagonal's do)
        for f, sub, _ in self.frames():
            df = zigzag_df(f(self.GONE))
            got = {i: [p for p in m.detect_patterns(df.iloc[:i + 1]) if p["kind"] == self.KIND] for i in range(40, len(df))}
            self.assertTrue(any(got.values()), sub)
            for i in range(40, len(df) - 1):
                if got[i] and got[i + 1]:
                    old, new = ([b for b, _ in g[0]["touches"]] for g in (got[i], got[i + 1]))
                    self.assertEqual(new[:len(old)], old, (sub, i))
                    if self.KIND != "wedge":
                        self.assertEqual(got[i][0]["anchors"], got[i + 1][0]["anchors"], (sub, i))

    def test_same_candles_same_answer_with_or_without_given_pivots(self):
        df = zigzag_df(self.GONE)
        hi, lo = m.swing_points(df, 5)
        fhi, flo = m.swing_points(df, 2)
        piv = {"hi": hi, "lo": lo, "fhi": fhi, "flo": flo}
        for i in range(40, len(df)):
            self.assertEqual(m.detect_patterns(df.iloc[:i + 1], pivots=piv), m.detect_patterns(df.iloc[:i + 1]), i)

    def test_not_before_the_last_swing_point_is_confirmed(self):     # Review Focus 1
        last = self.TOUCHES[-1]
        bars = lambda df: [[b for b, _ in p["touches"]] for p in m.detect_patterns(df) if p["kind"] == self.KIND]
        for f, sub, _ in self.frames():
            df = zigzag_df(f(self.FORMING))
            self.assertFalse([t for t in bars(df.iloc[:last + 5]) if last in t], sub)      # 4 candles after it
            self.assertEqual([last in t for t in bars(df.iloc[:last + 6])], [True], sub)


class Doubles(Reversal, unittest.TestCase):
    KIND, SUBS, N_LINES, TOUCHES = "double", ("BOTTOM", "TOP"), 1, [15, 45]
    FORMING, BREAK, GONE = DOUBLE_BOTTOM, DOUBLE_BOTTOM_BREAK, DOUBLE_BOTTOM_GONE

    def test_neckline_and_stop(self):
        df = zigzag_df(DOUBLE_BOTTOM)
        p = one(df, "double")
        self.assertEqual(p["lines"], [(15, 106.2, 55, 106.2)])
        self.assertEqual(p["anchors"], (15, 45))
        self.assertAlmostEqual(p["break_level"], 106.2)
        self.assertAlmostEqual(p["stop_ref"], 99.8 - 0.25)
        self.assertAlmostEqual(p["now"]["gap_pct"], (106.2 - 104) / 104 * 100)

    def test_a_higher_low_before_the_break_keeps_the_double(self):
        # rally, a higher low at 58 (confirmed at 63), then a break at 64. Neither 103 nor 101 is level
        # with the second low (equal lows are within 0.3 ATR), so the pair (15, 45) holds through its break
        # 100.4 makes a level higher low (100.2 against 100.1): a pair (45, 58) of its own, but the older pair keeps its place
        for low in (103, 101, 100.4):
            for f, sub in ((lambda x: x, "BOTTOM"), (mirror, "TOP")):
                df = zigzag_df(f(DOUBLE_BOTTOM[:-1] + [(52, 105.5), (58, low), (64, 107)]))
                ours = lambda i: [p for p in m.detect_patterns(df.iloc[:i + 1]) if p["kind"] == "double" and p["sub"] == sub]
                for i in range(50, 64):
                    self.assertEqual([p["anchors"] for p in ours(i)], [(15, 45)], (low, sub, i))
                self.assertEqual([(p["state"], p["anchors"], p["now"]) for p in ours(64)], [("broke out", (15, 45), {"break_bar": 64})])

    def test_a_break_more_than_30_candles_after_the_second_low_does_not_count(self):
        pts = DOUBLE_BOTTOM[:-1] + [(55, 104), (70, 103), (80, 104), (84, 107)]     # breaks at 84, 39 after the second low
        for f in (lambda x: x, mirror):
            self.assertNotIn("double", [k for k, _, _ in kinds(zigzag_df(f(pts)))])

    def test_a_double_must_break_within_30_candles_of_its_second_low(self):
        # level lows at 15 and 45, then price drifts under the neckline until candle 85 (40 after the second low)
        pts = DOUBLE_BOTTOM[:-1] + [(55, 104), (70, 103), (85, 104)]
        for f in (lambda x: x, mirror):
            df = zigzag_df(f(pts))
            self.assertIn("double", [p["kind"] for p in m.detect_patterns(df.iloc[:71])])     # 25 candles after: still listed
            self.assertNotIn("double", [k for k, _, _ in kinds(df)])

    def test_near_misses(self):
        cases = {"lows 1.5 ATR apart": [(0, 110), (15, 100), (30, 106), (45, 101.5), (55, 104)],
                 "lows 0.5 ATR apart (equal lows means within 0.3 ATR)": [(0, 110), (15, 100), (30, 106), (45, 100.5), (55, 104)],
                 "a lower low between": [(0, 110), (15, 100), (22, 104), (27, 98), (33, 106), (45, 100.3), (55, 104)]}
        for why, pts in cases.items():
            for f in (lambda x: x, mirror):
                self.assertNotIn("double", [k for k, _, _ in kinds(zigzag_df(f(pts)))], why)

    def test_a_top_and_a_bottom_on_one_frame_are_both_reported(self):      # Review Focus 3
        df = zigzag_df([(0, 100), (15, 110), (30, 100), (45, 110.3), (60, 100.3), (70, 105)])
        got = sorted((p["sub"], p["side"], p["state"]) for p in m.detect_patterns(df) if p["kind"] == "double")
        self.assertEqual(got, [("BOTTOM", "bullish", "forming"), ("TOP", "bearish", "forming")])

    def test_resolution_of_a_forming_double(self):                         # Review Focus 2
        p = one(zigzag_df(DOUBLE_BOTTOM), "double")
        for tail, want in (([(60, 109), (90, 109)], "up"), ([(60, 98), (90, 98)], "down"), ([(90, 104)], "neither")):
            self.assertEqual(m.resolution(zigzag_df(DOUBLE_BOTTOM + tail), 55, p, 30), want, tail)
        pm = one(zigzag_df(mirror(DOUBLE_BOTTOM)), "double")
        self.assertEqual(m.resolution(zigzag_df(mirror(DOUBLE_BOTTOM + [(60, 98), (90, 98)])), 55, pm, 30), "up")


class HeadShoulders(Reversal, unittest.TestCase):
    KIND, SUBS, N_LINES, TOUCHES = "head_shoulders", ("INVERSE", None), 1, [15, 25, 35, 45, 55]
    FORMING, BREAK, GONE = INV_HS, INV_HS_BREAK, INV_HS_GONE

    def test_sloped_neckline_and_stop(self):
        df = zigzag_df(INV_HS)
        p = one(df, "head_shoulders")
        (a, pa, b, pb), = p["lines"]
        self.assertEqual((a, b), (25, 65))
        self.assertAlmostEqual(pa, 105.2)
        self.assertAlmostEqual(pb, 105.7 + 0.025 * 20)
        self.assertEqual(p["anchors"], (15, 25, 35, 45, 55))
        self.assertAlmostEqual(p["stop_ref"], 101.1 - 0.25)

    def test_a_close_beyond_the_right_shoulder_is_not_forming(self):
        pts = INV_HS + [(70, 100.5)]                    # under the right shoulder (101.3), over the head (98)
        for f in (lambda x: x, mirror):
            self.assertNotIn("head_shoulders", [k for k, _, _ in kinds(zigzag_df(f(pts)))])

    def test_a_head_that_is_only_a_wick_is_not_one(self):
        # the candles' bodies stay level with the shoulders; one long wick makes the head
        pts = [(0, 110), (15, 101), (25, 105), (35, 100.8), (45, 105.5), (55, 101.3), (65, 103.5)]
        for f, col in ((lambda x: x, "low"), (mirror, "high")):
            df = zigzag_df(f(pts))
            df.loc[df.index[35], col] = df[col].iloc[35] + (-5 if col == "low" else 5)
            self.assertNotIn("head_shoulders", [k for k, _, _ in kinds(df)])

    def test_the_head_must_stand_out_from_the_shoulders(self):
        # head 1.5 under the shoulders but the neckline 6 over it: the shoulders sit near the head, not the neckline
        pts = [(0, 110), (15, 101), (25, 105), (35, 99.5), (45, 105.5), (55, 101.3), (65, 103.5)]
        for f in (lambda x: x, mirror):
            self.assertNotIn("head_shoulders", [k for k, _, _ in kinds(zigzag_df(f(pts)))])

    def test_a_close_past_the_right_shoulder_ends_it_even_if_price_comes_back(self):
        # after the right shoulder (101.3 at 55) price rallies, closes under the shoulder at 70, then comes back inside
        pts = INV_HS[:-1] + [(62, 104), (70, 100.5), (78, 103.5)]
        for f in (lambda x: x, mirror):
            self.assertNotIn("head_shoulders", [k for k, _, _ in kinds(zigzag_df(f(pts)))])

    def test_it_must_break_within_its_own_width(self):
        # shoulders 40 candles apart (15 to 55); price drifts under the neckline for 50 more candles
        pts = INV_HS[:-1] + [(65, 103.5), (85, 102.5), (105, 103.5)]
        for f in (lambda x: x, mirror):
            self.assertNotIn("head_shoulders", [k for k, _, _ in kinds(zigzag_df(f(pts)))])

    def test_a_steep_neckline_is_not_one(self):
        pts = [(0, 110), (15, 101), (25, 105), (35, 94), (45, 111), (55, 101.3), (65, 103.5)]   # neckline 105 -> 111
        for f in (lambda x: x, mirror):
            self.assertNotIn("head_shoulders", [k for k, _, _ in kinds(zigzag_df(f(pts)))])

    def test_a_shallow_head_is_not_one(self):
        pts = [(0, 110), (15, 101), (25, 105), (35, 100.5), (45, 105.5), (55, 101.3), (65, 103.5)]   # 0.5 ATR under
        for f in (lambda x: x, mirror):
            self.assertNotIn("head_shoulders", [k for k, _, _ in kinds(zigzag_df(f(pts)))])

    # ── relaxed shapes: it need not be perfect ──
    def hs(self, df, **rules):
        return [p for p in m.detect_patterns(df, dict(m.PATTERN, **rules)) if p["kind"] == "head_shoulders"]

    def test_a_modest_head_on_a_flat_neckline_is_one(self):
        # lows 101.3 / 99.0 / 101.4, neckline 105.2 -> 105.4: the head is 37% of the 6.3 height, the neckline moves 3% of it
        pts = [(0, 110), (15, 101.5), (25, 105), (35, 99.2), (45, 105.2), (55, 101.6), (65, 103.5)]
        steep = pts[:4] + [(45, 107)] + pts[5:]         # neckline 105.2 -> 107.2: 28% of the height, head 32%
        for f, sub, side in self.frames():
            p, = self.hs(zigzag_df(f(pts)))
            self.assertEqual((p["sub"], p["side"], p["state"], p["anchors"]), (sub, side, "forming", (15, 25, 35, 45, 55)))
            self.assertEqual(self.hs(zigzag_df(f(steep))), [], sub)

    CHOPPY = [(0, 110), (12, 101.0), (18, 102.2), (24, 101.6), (32, 105), (42, 98.5), (52, 105.2),      # left: 12, then a small dip at 24
              (60, 102.0), (66, 103.0), (72, 101.2), (80, 103.5)]                                       # right: a small dip at 60, then 72

    def test_choppy_shoulders_take_the_outer_swing_not_the_small_dip(self):
        for f, sub, _ in self.frames():
            df = zigzag_df(f(self.CHOPPY))
            anchors = lambda i: [p["anchors"] for p in self.hs(df.iloc[:i + 1])]
            self.assertEqual(anchors(66), [(12, 32, 42, 52, 60)], sub)      # only the early dip is confirmed yet
            self.assertEqual(anchors(72), [], sub)                          # a close 0.6 ATR past it ends that one
            self.assertEqual(anchors(80), [(12, 32, 42, 52, 72)], sub)      # the later, deeper swing is the shoulder
            self.assertEqual(self.hs(df)[0]["state"], "forming")

    def test_a_full_swing_that_failed_is_not_a_choppy_shoulder(self):
        # as CHOPPY, but the dip at 60 bounces 3.2 ATR (over half its 4.4 to the neckline) before failing: not minor
        pts = self.CHOPPY[:8] + [(66, 104.8)] + self.CHOPPY[9:]
        for f in (lambda x: x, mirror):
            self.assertEqual(self.hs(zigzag_df(f(pts))), [])

    def test_the_head_needs_half_an_atr_in_the_bodies_and_one_in_the_wicks(self):
        # the head's wick reaches 99.3 (1.5 ATR under the shoulders); its body is 0.7 ATR under theirs, or only 0.3
        for close, found in ((100.3, True), (100.7, False)):
            pts = [(0, 110), (15, 101), (25, 103.3), (35, close), (45, 103.5), (55, 101.3), (65, 102.5)]
            for f, col, wick in ((lambda x: x, "low", 99.3), (mirror, "high", 200 - 99.3)):
                df = zigzag_df(f(pts))
                df.loc[df.index[35], col] = wick
                self.assertEqual(len(self.hs(df)), found, (close, col))

    def test_a_close_half_an_atr_past_the_right_shoulder_is_tolerated_and_the_stop_moves_under_it(self):
        # right shoulder low 101.1; bar 64 closes 0.3 ATR under it (low 100.6), or 0.7 ATR under it
        for f, sub, side in self.frames():
            p, = self.hs(zigzag_df(f(INV_HS[:-1] + [(60, 103), (64, 100.8), (68, 103)])))
            self.assertEqual((p["state"], p["anchors"]), ("forming", (15, 25, 35, 45, 55)), sub)
            self.assertAlmostEqual(p["stop_ref"], 100.6 - 0.25 if side == "bullish" else 200 - 100.6 + 0.25)
            self.assertEqual(self.hs(zigzag_df(f(INV_HS[:-1] + [(60, 103), (64, 100.4), (68, 103)]))), [], sub)

    def test_a_head_under_3_atr_from_its_neckline_is_not_one(self):
        pts = [(0, 110), (15, 101), (25, 101.8), (35, 99.5), (45, 101.9), (55, 101.3), (65, 101.5)]   # 2.75 ATR high
        for f in (lambda x: x, mirror):
            df = zigzag_df(f(pts))
            self.assertEqual(self.hs(df), [])
            self.assertEqual(len(self.hs(df, hs_height_atr=2.0)), 1)        # only the height rule rejects it

    # ── neckline retest: broke at 68, ran to 110 (3.8 ATR past the neckline) ──
    RUN = INV_HS_BREAK + [(72, 110)]

    def test_retest_of_the_broken_neckline(self):
        for f, sub, side in self.frames():
            df = zigzag_df(f(self.RUN + [(78, 107.2)]))            # low 107.0, 0.5 ATR over the neckline (106.5)
            p, = self.hs(df)
            self.assertEqual((p["sub"], p["side"], p["state"], p["now"]), (sub, side, "retest", {"break_bar": 68}))
            self.assertEqual(p["anchors"], (15, 25, 35, 45, 55))
            self.assertAlmostEqual(p["stop_ref"], 101.1 - 0.25 if side == "bullish" else 200 - 101.1 + 0.25)
            self.assertEqual(m.pattern_title(p), m.pattern_name(p).lower() + ", retest")
            self.assertEqual([s for k, _, s in kinds(df) if k == "double"], [])     # nothing else learned the state
            self.assertEqual([p["state"] for p in self.hs(df.iloc[:75])], [], sub)  # still 2 ATR away: not back yet

    def test_no_retest_without_a_run_after_a_failed_one_or_past_its_width(self):
        cases = {"never ran 2 ATR past the neckline": INV_HS_BREAK + [(78, 107.2)],
                 "a close 0.6 ATR back through the neckline": self.RUN + [(76, 105.9), (80, 107.2)],
                 "42 candles after the break, shoulders 40 apart": self.RUN + [(105, 110), (110, 108)]}
        for why, pts in cases.items():
            for f in (lambda x: x, mirror):
                self.assertEqual(self.hs(zigzag_df(f(pts))), [], why)
        for f in (lambda x: x, mirror):                                     # 40 candles after: the last one listed
            self.assertEqual([p["state"] for p in self.hs(zigzag_df(f(self.RUN + [(103, 110), (108, 108)])))], ["retest"])

    def test_a_retest_is_replayed_once_and_earns_no_early_points(self):
        df = zigzag_df(self.RUN + [(78, 107.2), (79, 107.4), (140, 120)])
        with mock.patch.object(m, "MIN_HISTORY", 60):
            got = [r for r in m.pattern_replay(df, "4h") if r["state"] == "retest"]
        self.assertEqual([(r["kind"], r["side"], r["resolved"]) for r in got], [("head_shoulders", "bullish", None)])
        self.assertEqual(m.pattern_label(got[0]), "inverse head and shoulders, retest")
        row = {"name": "Inverse head and shoulders", "state": "retest", "tf": "4h", "side": "bullish", "sub": "INVERSE"}
        self.assertEqual(m.early_setup([], [row]), (0.0, []))
        self.assertEqual(m.early_setup([], [dict(row, state="forming")])[0], 15.0)


class Wedges(Reversal, unittest.TestCase):
    KIND, SUBS, N_LINES, TOUCHES = "wedge", ("FALLING", "RISING"), 2, [10, 20, 30, 40, 50, 60]
    FORMING, BREAK, GONE = WEDGE, WEDGE_BREAK, WEDGE_GONE

    def test_lines_and_progress(self):
        p = one(zigzag_df(WEDGE), "wedge")
        (a1, p1, b1, q1), (a2, p2, b2, q2) = p["lines"]
        self.assertEqual((a1, b1, a2, b2), (10, 70, 20, 70))
        self.assertAlmostEqual(q1, 102.0)
        self.assertAlmostEqual(q2, 98.4)
        self.assertAlmostEqual(p["break_level"], 102.0)                  # the line a falling wedge breaks up through
        self.assertTrue(0.5 <= p["now"]["progress"] <= 0.9)

    def test_diverging_lines_are_not_a_wedge(self):
        pts = [(0, 112), (10, 119.8), (20, 105.2), (30, 116.6), (40, 99.2), (50, 113.4), (60, 93.2), (70, 100)]
        for f in (lambda x: x, mirror):
            self.assertNotIn("wedge", [k for k, _, _ in kinds(zigzag_df(f(pts)))])

    def test_broken_the_wrong_way_is_not_reported(self):
        for f in (lambda x: x, mirror):
            self.assertNotIn("wedge", [k for k, _, _ in kinds(zigzag_df(f(WEDGE + [(72, 97.5)])))])

    def test_broke_out_stop_sits_beyond_the_last_swing_point_before_the_break(self):
        # a higher low at 67, off the lower line (last touch 60), confirmed on the break candle, 72
        for f, bull in ((lambda x: x, True), (mirror, False)):
            df = zigzag_df(f(WEDGE[:-1] + [(63, 101.6), (67, 100.6), (73, 102.5)]))
            p = one(df, "wedge")
            self.assertEqual((p["state"], p["now"]), ("broke out", {"break_bar": 72}))
            self.assertNotIn(67, [b for b, _ in p["touches"]])
            self.assertAlmostEqual(p["stop_ref"], df["low"].iloc[67] - 0.25 if bull else df["high"].iloc[67] + 0.25)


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

    def test_png_for_a_forming_double_and_a_broken_wedge(self):           # Review Focus 4
        for pts, kind, title in ((DOUBLE_BOTTOM, "double", "double bottom, forming"),
                                 (WEDGE_BREAK, "wedge", "falling wedge, broke out")):
            df = zigzag_df(pts)
            p = one(df, kind)
            self.assertIn(title, m.pattern_figure(df, p, "TEST", "4h").axes[0].get_title())
            for narrow in (False, True):
                self.assertEqual(m.render_pattern(df, p, "TEST", "4h", narrow)[:8], b"\x89PNG\r\n\x1a\n", kind)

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

    def test_a_broke_out_triangle_title_says_which_way(self):
        pts = TRIANGLE + [(64, 102)]
        for frame, way in ((pts, "broke out upward"), ([(b, 200 - p) for b, p in pts], "broke out downward")):
            df = zigzag_df(frame)
            self.assertIn(f"triangle (symmetrical), {way},", m.pattern_figure(df, one(df, "triangle"), "TEST", "4h").axes[0].get_title())


class NowFact(unittest.TestCase):
    """Each detection carries one fact about how fresh it is; the Patterns tab orders by it."""

    def test_broke_out_names_its_break_candle(self):
        pat = one(zigzag_df(RESIST_BREAK), "resistance")
        self.assertEqual(pat["state"], "broke out")
        self.assertEqual(list(pat["now"]), ["break_bar"])
        self.assertTrue(pat["captured_bar"] - 3 < pat["now"]["break_bar"] <= pat["captured_bar"])
        flag = one(flag_df(FLAG_BREAK), "flag")
        self.assertEqual((flag["state"], flag["now"]), ("broke out", {"break_bar": 69}))

    def test_at_and_near_the_line_give_the_distance_in_percent(self):
        for df, state in ((zigzag_df(RESIST), "at the line"), (zigzag_df(TRIANGLE), "near the line")):
            pat = one(df, "resistance")
            close = float(df["close"].iloc[-1])
            self.assertEqual(pat["state"], state)
            self.assertEqual(list(pat["now"]), ["gap_pct"])
            self.assertAlmostEqual(pat["now"]["gap_pct"], abs(pat["break_level"] - close) / close * 100)

    def test_forming_triangle_gives_its_progress(self):
        pat = one(zigzag_df(TRIANGLE), "triangle")
        self.assertEqual((pat["state"], list(pat["now"])), ("forming", ["progress"]))
        self.assertTrue(0.5 <= pat["now"]["progress"] <= 0.9)

    def test_forming_flag_counts_candles_since_the_pole(self):
        pat = one(flag_df(FLAG), "flag")
        self.assertEqual((pat["state"], pat["now"]), ("forming", {"bars": 68 - 40}))

    def test_row_keeps_the_fact_through_json(self):
        df = zigzag_df(RESIST_BREAK)
        pat = one(df, "resistance")
        row = json.loads(json.dumps(m.pattern_row(df, pat, "ENS/USDT:USDT", "binance", "4h")))
        close_ms = int(df.index[pat["now"]["break_bar"]].timestamp() * 1000) + 240 * 60_000
        self.assertEqual(row["now"], {"break_ms": close_ms})
        tri = one(zigzag_df(TRIANGLE), "triangle")
        row = json.loads(json.dumps(m.pattern_row(zigzag_df(TRIANGLE), tri, "ENS/USDT:USDT", "binance", "4h")))
        self.assertEqual(row["now"], tri["now"])


class PatternRows(unittest.TestCase):
    """A scan's pattern is saved by candle time and drawn later on a freshly fetched frame."""
    CASES = ((RESIST_BREAK, zigzag_df), (TRIANGLE, zigzag_df), (FLAG_BREAK, flag_df))

    def detections(self, extra=0):
        for pts, make in self.CASES:
            df = make(pts)
            longer = make(pts + [(pts[-1][0] + extra, pts[-1][1])]) if extra else df
            for pat in m.detect_patterns(df):
                yield df, longer, pat

    def test_pattern_row_survives_json(self):
        keys = ("kind", "side", "state", "sub", "lines", "touches", "pole", "captured_bar")
        seen = set()
        for df, _, pat in self.detections():
            row = json.loads(json.dumps(m.pattern_row(df, pat, "X/USDT:USDT", "binance", "4h")))
            got = m.place_pattern(df, row)
            self.assertEqual({k: got[k] for k in keys}, {k: pat[k] for k in keys}, pat["kind"])
            self.assertIsNone(got["stop_ref"])
            self.assertEqual((row["pair"], row["exchange"], row["tf"], row["n_touches"]),
                             ("X/USDT:USDT", "binance", "4h", len(pat["touches"])))
            self.assertEqual(row["captured"], int(df.index[pat["captured_bar"]].timestamp() * 1000) + 4 * 3600_000)
            if pat["state"] == "forming" and pat["kind"] == "triangle":
                self.assertIsInstance(got["break_level"], tuple)
                self.assertEqual(got["break_level"], pat["break_level"])
            seen.add(pat["kind"])
        self.assertEqual(seen, {"resistance", "triangle", "flag", "wedge"})

    def test_pattern_chart_is_frozen(self):
        for df, longer, pat in self.detections(extra=20):
            placed = m.place_pattern(longer, m.pattern_row(df, pat, "X/USDT:USDT", "binance", "4h"))
            self.assertEqual((placed["lines"], placed["touches"], placed["pole"], placed["captured_bar"]),
                             (pat["lines"], pat["touches"], pat["pole"], pat["captured_bar"]))
            self.assertEqual(m.render_pattern(longer, placed, "X", "4h"),
                             m.render_pattern(df, dict(pat, stop_ref=None), "X", "4h"), pat["kind"])

    def test_pattern_row_takes_numpy_values(self):
        f, i = np.float32, np.int64
        for df, _, pat in self.detections():
            lvl, pole = pat["break_level"], pat["pole"]
            npat = dict(pat, lines=[(i(a), f(p), i(b), f(q)) for a, p, b, q in pat["lines"]],
                        anchors=tuple(i(x) for x in pat["anchors"]), touches=[(i(b), f(p)) for b, p in pat["touches"]],
                        pole=(i(pole[0]), f(pole[1]), i(pole[2]), f(pole[3])) if pole else None,
                        break_level=tuple(f(x) for x in lvl) if isinstance(lvl, tuple) else f(lvl),
                        captured_bar=i(pat["captured_bar"]))
            json.dumps(m.pattern_row(df, npat, "X/USDT:USDT", "binance", "4h"))

    def test_pattern_placed_on_a_frame_that_starts_later(self):
        for df, _, pat in self.detections():
            bars = [b for b, _ in pat["touches"]] + [l[0] for l in pat["lines"]] + list(pat["anchors"])
            k = min(bars + ([pat["pole"][0]] if pat["pole"] else []))
            self.assertGreater(k, 0, pat["kind"])
            placed = m.place_pattern(df.iloc[k:], m.pattern_row(df, pat, "X/USDT:USDT", "binance", "4h"))
            sub = lambda l: [(a - k, p, b - k, q) for a, p, b, q in l]
            self.assertEqual(placed["lines"], sub(pat["lines"]), pat["kind"])
            self.assertEqual(placed["touches"], [(b - k, p) for b, p in pat["touches"]])
            self.assertEqual(placed["anchors"], tuple(a - k for a in pat["anchors"]))
            self.assertEqual(placed["pole"], sub([pat["pole"]])[0] if pat["pole"] else None)
            self.assertEqual(placed["captured_bar"], pat["captured_bar"] - k)
            self.assertTrue(m.render_pattern(df.iloc[k:], placed, "X", "4h").startswith(b"\x89PNG"))

    def test_place_pattern_needs_its_candles(self):
        df = zigzag_df(RESIST_BREAK)
        row = m.pattern_row(df, one(df, "resistance"), "X/USDT:USDT", "binance", "4h")
        with self.assertRaises(m.ChartError) as e:
            m.place_pattern(df.iloc[60:], row)
        self.assertEqual(str(e.exception), "This pattern's candles are no longer in the chart's range. Scan again.")

    def test_pattern_name(self):
        cases = {("flag", "bullish", None): "Bull flag", ("flag", "bearish", None): "Bear flag",
                 ("triangle", None, "ASCENDING"): "Ascending triangle",
                 ("triangle", "bullish", "DESCENDING"): "Descending triangle",
                 ("triangle", "bearish", "SYMMETRICAL"): "Symmetrical triangle",
                 ("resistance", "bearish", None): "Diagonal resistance",
                 ("support", "bullish", None): "Diagonal support",
                 ("double", "bullish", "BOTTOM"): "Double bottom", ("double", "bearish", "TOP"): "Double top",
                 ("head_shoulders", "bearish", None): "Head and shoulders",
                 ("head_shoulders", "bullish", "INVERSE"): "Inverse head and shoulders",
                 ("wedge", "bearish", "RISING"): "Rising wedge", ("wedge", "bullish", "FALLING"): "Falling wedge"}
        for (kind, side, sub), name in cases.items():
            self.assertEqual(m.pattern_name({"kind": kind, "side": side, "sub": sub}), name)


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

    def test_near_the_line_is_its_own_row(self):
        # RESIST comes within 1.5 ATR of its line on bar 69 and within 0.5 ATR on bar 70, then breaks out
        recs = [r for r in m.pattern_replay(self.frame(RESIST_BREAK, 125), "4h") if r["kind"] == "resistance"]
        got = [(r["state"], r["bar"] - 300) for r in recs]
        self.assertEqual([s for s, _ in got], ["near the line", "at the line", "broke out"])
        near = recs[0]
        self.assertEqual(m.pattern_label(near), "resistance line, near the line, short")
        self.assertIsNotNone(near["r2"])                                   # traded like at the line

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
        cost = {"fee_r": 0.0, "risk_pct": 1.0}
        recs = [{"r1": 1.0, "r2": 2.0, **cost}] * 20 + [{"r1": -1.0, "r2": -1.0, **cost}] * 20 + [{"r1": None, "r2": None}] * 9
        s = m.pattern_stats(recs)
        self.assertEqual((s["n"], s["win2"], s["exp2"]), (40, 50.0, 0.5))
        self.assertEqual(m.pattern_stats(recs[:29]), {"n": 29})

    def test_stats_give_the_result_before_fees_and_the_stop_distance(self):
        # 20 wins of 2R and 20 losses of 1R, each less a 0.1R fee; stops 1% and 2% from entry
        recs = [{"r1": 0.9, "r2": 1.9, "fee_r": 0.1, "risk_pct": 1.0}] * 20 + [{"r1": -1.1, "r2": -1.1, "fee_r": 0.1, "risk_pct": 2.0}] * 20
        s = m.pattern_stats(recs)
        self.assertEqual((s["exp2"], s["gross2"], s["risk"]), (0.4, 0.5, 1.5))

    def test_a_record_keeps_its_fee_in_r_and_its_stop_distance(self):
        df = self.frame(RESIST_BREAK, 125)
        r = [r for r in m.pattern_replay(df, "4h") if r["state"] == "broke out"][0]
        entry = df["close"].iloc[r["bar"]] * (1 + m.BT_SLIP)
        stop = m.min_risk_stop(entry, r["pat"]["stop_ref"], 1)
        self.assertAlmostEqual(r["fee_r"], entry * m.BT_FEE / (entry - stop))
        self.assertAlmostEqual(r["risk_pct"], 100 * (entry - stop) / entry)
        b = m.baseline_replay(df, "4h")[0]                                  # long, 1 ATR stop (above 0.5% here)
        i = m.MIN_HISTORY - 1
        entry = df["close"].iloc[i] * (1 + m.BT_SLIP)
        stop = m.min_risk_stop(entry, df["close"].iloc[i] - df["atr"].iloc[i], 1)
        self.assertAlmostEqual(b["fee_r"], entry * m.BT_FEE / (entry - stop))
        self.assertAlmostEqual(b["risk_pct"], 100 * (entry - stop) / entry)

    def test_a_triangle_that_drifts_through_its_apex_resolves_neither(self):
        # the apex is at bar 72, price 98.5; capture at 61
        p = one(zigzag_df(TRIANGLE), "triangle")
        flat = TRIANGLE + [(62, 98.5), (100, 98.5)]
        down = TRIANGLE + [(64, 96), (100, 96)]
        mirror = lambda pts: [(b, 200 - q) for b, q in pts]
        pm = one(zigzag_df(mirror(TRIANGLE)), "triangle")
        self.assertEqual(m.resolution(zigzag_df(flat), 61, p, 30), "neither")
        self.assertEqual(m.resolution(zigzag_df(mirror(flat)), 61, pm, 30), "neither")
        self.assertEqual(m.resolution(zigzag_df(down), 61, p, 30), "down")
        self.assertEqual(m.resolution(zigzag_df(mirror(down)), 61, pm, 30), "up")
        self.assertEqual(m.resolution(zigzag_df(flat), 61, p, 5), "neither")   # nothing within 5 candles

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
        name = m.sample_name({"kind": "flag", "sub": None, "state": "broke out", "side": "bearish"}, 3, "币安人生/USDT:USDT", "4h")
        self.assertTrue(name.isascii() and name.endswith("_4h.png") and " " not in name, name)
        self.assertIn("bearish", name)
        name = m.sample_name({"kind": "triangle", "sub": "SYMMETRICAL", "state": "forming", "side": None}, 1, "BTC/USDT:USDT", "1h")
        self.assertTrue("symmetrical" in name and "noside" in name and name.endswith("_1h.png") and " " not in name, name)


class PatternBacktestRun(unittest.TestCase):
    """run_pattern_backtest with the exchange and the replay mocked: no network."""

    def test_output_and_samples(self):
        raw = zigzag_df([(0, 100), (40, 110), (120, 100)]).drop(columns="atr")
        t = raw.index[100]
        def rec(kind, sub, side, state, resolved=None, r=None):
            cost = {"fee_r": 0.1, "risk_pct": 1.0} if r is not None else {}
            return {"kind": kind, "sub": sub, "side": side, "state": state, "tf": "4h", "bar": 100, "time": t,
                    "r1": r, "r2": r, "resolved": resolved, "pat": None, **cost}
        recs = ([rec("flag", None, "bearish", "forming", w, -1.1) for w in ("down", "down", "down", "up")]
                + [rec("triangle", "SYMMETRICAL", None, "forming", "up"), rec("flag", None, "bullish", "broke out", r=1.9),
                   rec("head_shoulders", None, "bearish", "forming", "up", -1.1)])
        out = io.StringIO()
        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.object(m, "make_exchange", return_value=mock.Mock()), \
             mock.patch.object(m, "usdt_perps", return_value=["AAA/USDT:USDT", "BBB/USDT:USDT"]), \
             mock.patch.object(m, "fetch_df_deep", side_effect=lambda ex, lim, sym, tf, n: raw if sym[0] == "A" else None), \
             mock.patch.object(m, "pattern_replay", side_effect=lambda df, tf: [dict(r) for r in recs] if tf == "4h" else []), \
             mock.patch.object(m, "baseline_replay", return_value=[]), \
             mock.patch.object(m, "render_pattern", return_value=b"png"), \
             mock.patch.object(m, "BT_MIN_N", 1), contextlib.redirect_stdout(out):
            m.run_pattern_backtest(symbols={"AAA", "BBB"}, samples=2, out_dir=tmp)
            files = sorted(os.listdir(tmp))
        text = out.getvalue()
        self.assertIn("BBB/USDT:USDT: skipped (no data)", text)
        self.assertIn("AAA/USDT:USDT: 7 pattern(s)", text)
        self.assertIn("must not be added together", text)
        self.assertIn("before-fee", text)
        flag = [l for l in text.splitlines() if l.startswith("bear flag, forming") and "|" in l][-1]   # the where-it-went row
        self.assertEqual(flag.split("|")[1].split(), ["4", "75.0", "25.0", "0.0"])                   # expected way, other way, neither
        tri = [l for l in text.splitlines() if l.startswith("symmetrical triangle, forming") and "|" in l][-1]
        self.assertEqual(tri.split("|")[1].split(), ["1", "100.0", "0.0", "0.0"])                    # up, down, neither
        self.assertIn("expected", text)
        hs = [l for l in text.splitlines() if l.startswith("head and shoulders, forming") and "|" in l][-1]
        self.assertEqual(hs.split("|")[1].split(), ["1", "0.0", "100.0", "0.0"])                      # went the other way
        row = [l for l in text.splitlines() if l.startswith("bull flag, broke out")][0]
        self.assertEqual(row.split("|")[1].split(), ["1", "100.0", "100.0", "+1.90", "+1.90", "+2.00", "1.00"])
        self.assertEqual(files, [
            "flag_broke-out_bullish_1_AAA_4h.png", "flag_forming_bearish_1_AAA_4h.png", "flag_forming_bearish_2_AAA_4h.png",
            "head_shoulders_forming_bearish_1_AAA_4h.png", "triangle_symmetrical_forming_noside_1_AAA_4h.png"])

    def test_negative_samples_or_skip_are_refused_before_any_fetch(self):
        script = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "macd_divergence_screener_v5.py")
        for flag in ("--samples", "--skip"):
            out = subprocess.run([sys.executable, script, "--backtest-patterns", flag, "-1"],
                                 capture_output=True, text=True, timeout=120)
            self.assertEqual(out.returncode, 2, out.stderr)
            self.assertIn(flag, out.stderr)
            self.assertIn("0 or more", out.stderr)


if __name__ == "__main__":
    unittest.main()
