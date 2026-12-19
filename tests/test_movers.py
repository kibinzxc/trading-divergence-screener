"""Tests for the movers classification used for context badges.

Run with:  python -m unittest tests.test_movers -v
"""
import inspect
import os
import sys
import unittest

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import macd_divergence_screener_v5 as m  # noqa: E402


class ScanDefaults(unittest.TestCase):
    def test_scan_floor_is_20m_and_building_keeps_its_tested_70m(self):
        self.assertEqual((m.DEFAULT_MIN_WEEKLY_VOL, m.DEFAULT_MAX_PAIRS, m.BUILDING_MIN_WEEKLY_VOL),
                         (20_000_000, 700, 70_000_000))
        self.assertEqual(inspect.signature(m.building_replay).parameters["min_weekly"].default, 70_000_000)


class ClassifyMover(unittest.TestCase):
    BASE = {"chg_1d_pct": 0.0, "to_r_hi_pct": 10.0, "to_r_lo_pct": 10.0}

    def row(self, **kw):
        return dict(self.BASE, **kw)

    def test_one_trigger_qualifies(self):
        self.assertTrue(m.classify_mover(self.row(vol_mult=3.0, range_mult=1.0))[0])
        self.assertTrue(m.classify_mover(self.row(vol_mult=1.0, range_mult=1.0, chg_1d_pct=8.0))[0])

    def test_flags_name_what_fired(self):
        flags = m.classify_mover(self.row(vol_mult=3.0, range_mult=2.0, to_r_hi_pct=1.0))[1]
        self.assertEqual(flags, ["VOLUME SPIKE", "RANGE EXPANSION", "AT RANGE HIGH"])

    def test_thin_coin_needs_volume_and_range_together(self):
        self.assertFalse(m.classify_mover(self.row(vol_mult=3.0, range_mult=1.0), thin=True)[0])
        self.assertTrue(m.classify_mover(self.row(vol_mult=3.0, range_mult=2.0), thin=True)[0])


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

    def test_no_tag_outside_the_tested_volume_gate(self):
        row = dict(self.QUIET, vol3_mult=1.6, pos_in_20d=90.0)
        off, on = m.classify_mover(row, building_ok=False), m.classify_mover(row, building_ok=True)
        self.assertEqual(off[1], [])
        self.assertEqual(on[1], ["BUILDING AT HIGHS"])
        self.assertEqual((off[0], off[2]), (on[0], on[2]))

    def test_zero_volume_and_a_flat_range_do_not_crash(self):
        a = m.analyse_mover(days([100] * 25, [0] * 25).assign(high=100.0, low=100.0), 100.0)
        self.assertEqual((a["vol3_mult"], a["pos_in_20d"]), (None, 50.0))

    def test_a_deeper_daily_frame_gives_the_same_mover_and_flow(self):
        n = 400
        closes = [100 + (i % 7) for i in range(n)]
        df = days(closes, [100 + (i % 5) * 10 for i in range(n)])
        tail = df.iloc[-200:]
        price = float(closes[-1])
        idx = pd.date_range(end=df.index[-1], periods=8, freq="D")
        hist = [{"timestamp": int(t.timestamp() * 1000), "openInterestValue": v}
                for t, v in zip(idx, [100, 104, 108, 112, 116, 120, 125, 130])]
        self.assertEqual(m.analyse_mover(df, price), m.analyse_mover(tail, price))
        self.assertEqual(m.flow_context(hist, df, price, 0.0, 7e9),
                         m.flow_context(hist, tail, price, 0.0, 7e9))
        self.assertEqual(m.HTF_BARS_1D, 400)

    def test_is_building(self):
        self.assertTrue(m.is_building(["AT RANGE HIGH", "BUILDING AT HIGHS"]))
        self.assertTrue(m.is_building(["BUILDING"]))
        self.assertFalse(m.is_building(["VOLUME SPIKE"]))


class MoverSignals(unittest.TestCase):
    def test_returns_the_cached_movers_scan(self):
        d = m.app.test_client().get("/mover_signals").get_json()
        self.assertEqual(sorted(d), ["meta", "rows", "ts"])


if __name__ == "__main__":
    unittest.main()
