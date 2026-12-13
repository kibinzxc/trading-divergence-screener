"""Tests for the chart-pattern scanner: swing points, lines, patterns.

Run with:  python -m unittest tests.test_patterns -v
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import macd_divergence_screener_v5 as m  # noqa: E402
from tests.helpers import RESIST, zigzag_df  # noqa: E402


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


if __name__ == "__main__":
    unittest.main()
