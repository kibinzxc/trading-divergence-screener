"""Tests for the bar-by-bar replay.

Run with:  python -m unittest tests.test_backtest -v
"""
import os
import sys
import unittest
from unittest import mock

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import macd_divergence_screener_v5 as m  # noqa: E402
from tests.helpers import W, wave_df  # noqa: E402

RULES = m.STRICTNESS["balanced"]
# 154 bars. Wave B is closed by the cross at bar 124; the gap clears the
# whipsaw filter two bars later, so the signal first exists at bar 126.
REPLAY = [(90, 1, 0)] + W[1:4] + [(30, 1, 0)]


def padded(df, n):
    """df plus n copies of its last bar: MACD stays above the signal line, no new cross."""
    idx = pd.date_range(df.index[-1], periods=n + 1, freq=df.index.freq)[1:]
    return pd.concat([df, pd.DataFrame([df.iloc[-1]] * n, index=idx)])


def frame(pad=60, **after_130):
    # 214 bars: entries up to bar 165 still have the 48-bar 1H time exit ahead
    df = padded(wave_df(REPLAY), pad)
    for col, val in after_130.items():
        df.iloc[130:, df.columns.get_loc(col)] = val
    return df


def bars(high, low, close):
    return pd.DataFrame({"high": high, "low": low, "close": close}, dtype=float)


class Outcome(unittest.TestCase):
    # entry 100, risk 10: the 0.10% round-trip fee is 0.1 / 10 = 0.01R off every result
    def test_stop_is_checked_before_the_target_inside_one_bar(self):
        df = bars([100, 140], [100, 80], [100, 100])
        self.assertEqual(m.trade_result(df, 0, "bullish", 100.0, 90.0, 2, 30),
                         {"r": -1.01, "bars": 1, "mae_r": 2.0})

    def test_each_target_is_its_own_exit(self):
        df = bars([100, 101, 100], [100, 79, 69], [100, 90, 70])
        self.assertEqual(m.trade_result(df, 0, "bearish", 100.0, 110.0, 3, 30),
                         {"r": 2.99, "bars": 2, "mae_r": 0.1})
        self.assertEqual(m.trade_result(df, 0, "bearish", 100.0, 110.0, 2, 30),
                         {"r": 1.99, "bars": 1, "mae_r": 0.1})

    def test_time_exit_marks_the_close_and_short_history_is_unresolved(self):
        df = bars([100, 105, 108], [100, 98, 99], [100, 104, 106])
        self.assertEqual(m.trade_result(df, 0, "bullish", 100.0, 90.0, 3, 2),
                         {"r": 0.59, "bars": 2, "mae_r": 0.2})
        self.assertIsNone(m.trade_result(df, 0, "bullish", 100.0, 90.0, 3, 5))

    def test_fee_uses_the_risk_floor_of_half_a_percent(self):
        df = bars([100, 101], [100, 99], [100, 100])
        # stop 0.1 away, risk floored at 0.5: fee 0.1 / 0.5 = 0.2R
        self.assertEqual(m.trade_result(df, 0, "bullish", 100.0, 99.9, 1, 30)["r"], -1.2)


@mock.patch.object(m, "MIN_HISTORY", 80)   # the synthetic frames are shorter than the live 300
class Replay(unittest.TestCase):
    def test_signal_is_taken_on_the_bar_it_first_exists(self):
        t = m.backtest_pair(frame(), "1h", RULES)
        self.assertEqual(len(t), 1)
        self.assertEqual((t[0]["side"], t[0]["tf"], t[0]["time"]),
                         ("bullish", "1h", str(wave_df(REPLAY).index[126])))
        # flat after the signal, nothing hit: out at the close 48 bars later
        self.assertEqual(t[0]["bars"], 48)
        # no HTF, OI or BTC here: the pattern points alone, rescaled (46.5 / 70)
        self.assertEqual((t[0]["score"], t[0]["grade"], t[0]["regime"]), (66, "B", "COUNTER TREND"))
        # 0.05% slippage against a long; bar 126 of replayed 79..165 is in the first 70%
        self.assertAlmostEqual(t[0]["entry"], wave_df(REPLAY)["close"].iloc[126] * 1.0005)
        self.assertTrue(t[0]["in_sample"])

    def test_no_entry_without_the_full_time_exit_ahead(self):
        # A win 4 bars in is still not taken when the history could not have shown
        # a loss or a time exit: keeping only early outcomes would bias the stats.
        self.assertEqual(m.backtest_pair(frame(pad=0, high=130.0), "1h", RULES), [])
        self.assertEqual(m.backtest_pair(frame(pad=20, high=130.0), "1h", RULES), [])   # 47 bars after 126
        self.assertEqual(len(m.backtest_pair(frame(pad=21, high=130.0), "1h", RULES)), 1)

    def test_replay_starts_at_the_live_minimum_history(self):
        with mock.patch.object(m, "MIN_HISTORY", 128):     # signal first seen at bar 126
            self.assertEqual(m.backtest_pair(frame(), "1h", RULES), [])
        with mock.patch.object(m, "MIN_HISTORY", 127):     # bar 126 is the 127th bar
            self.assertEqual(len(m.backtest_pair(frame(), "1h", RULES)), 1)

    def test_outcome_follows_the_bars_after_entry(self):
        win = m.backtest_pair(frame(high=130.0), "1h", RULES)[0]
        self.assertEqual(win["bars"], 4)
        self.assertAlmostEqual(win["r3"] - win["r1"], 2)
        self.assertTrue(0.8 < win["r1"] < 1)                 # 1R less the fee
        loss = m.backtest_pair(frame(low=80.0), "1h", RULES)[0]
        self.assertEqual(loss["bars"], 4)
        self.assertTrue(loss["r1"] == loss["r2"] == loss["r3"] < -1)

    def test_no_lookahead_what_happens_later_cannot_change_the_signal(self):
        keys = ("time", "side", "score", "grade", "regime")
        a = m.backtest_pair(frame(), "1h", RULES)[0]
        b = m.backtest_pair(frame(high=130.0, low=80.0), "1h", RULES)[0]
        self.assertEqual([a[k] for k in keys], [b[k] for k in keys])


@mock.patch.object(m, "MIN_HISTORY", 80)
class SameMomentAsLive(unittest.TestCase):
    def test_context_is_judged_at_the_signal_bar_close_not_the_first_seen_bar(self):
        df = frame()
        # signal bar 124 closes 05:00; first seen at bar 126, whose close is 07:00.
        # The 4H bar opening 02:00 completes at 06:00: between the two moments.
        hi = pd.date_range("2026-01-04 18:00", periods=20, freq="4h")
        htf = pd.DataFrame({"macd": [float(i) if t < pd.Timestamp("2026-01-06 02:00") else -100.0
                                     for i, t in enumerate(hi)]}, index=hi)
        # BTC 4H is read 4h before the close: 01:00 vs 03:00. BULL up to 01:00, CHOP after.
        bi = pd.date_range("2026-01-05", periods=72, freq="h")
        btc = pd.DataFrame({"rsi": [60.0 if t <= pd.Timestamp("2026-01-06 01:00") else 40.0
                                    for t in bi], "close": 110.0, "ema200": 100.0}, index=bi)
        sig = m.signals_for_tf(df, "1h", RULES, 100.5, "X/USDT:USDT", 9e7)[0]
        m.add_context(sig, htf, None, None, None, btc)
        t = m.backtest_pair(df, "1h", RULES, htf, btc)[0]
        self.assertEqual((sig["htf_ok"], sig["regime"]), (True, "WITH TREND"))   # the moments differ
        self.assertEqual((t["score"], t["grade"], t["regime"]),
                         (sig["score"], sig["grade"], sig["regime"]))


def trade(day, r1, r2, bars=2, mae=1.0, score=60, in_sample=True):
    return {"time": f"2026-01-{day:02d}", "r1": r1, "r2": r2, "bars": bars, "mae_r": mae,
            "score": score, "in_sample": in_sample}


class Summary(unittest.TestCase):
    def thirty(self):
        # every third trade runs to 2R; the next one reaches 1R and is then stopped; the third is stopped
        return [trade(d, .99, 1.99, 6, .2) if d % 3 == 1 else
                trade(d, .99, -1.01) if d % 3 == 2 else
                trade(d, -1.01, -1.01) for d in range(1, 31)]

    def test_group_statistics_on_the_2r_policy(self):
        ts = self.thirty() + [trade(31, .99, None)]           # unresolved at 2R: left out
        self.assertEqual(m.group_stats(ts[::-1]), {
            "n": 30, "win1": 66.7, "win2": 33.3, "exp1": 0.32, "exp2": -0.01,
            "pf": 0.99, "bars": 2, "mae": 0.73, "streak": 2})

    def test_losing_streak_follows_time_not_list_order(self):
        ts = self.thirty()
        for d in (4, 7, 10):                                  # wins on days 1, 13, 16 ...
            ts[d - 1] = trade(d, -1.01, -1.01)
        self.assertEqual(m.group_stats(sorted(ts, key=lambda t: t["r2"]))["streak"], 11)

    def test_fewer_than_30_is_insufficient(self):
        self.assertEqual(m.group_stats(self.thirty()[1:]), {"n": 29})


class Tuning(unittest.TestCase):
    def trades(self, oos_r2):
        return ([trade(1, 0, .5, score=80) for _ in range(30)] +
                [trade(1, 0, -.5, score=60) for _ in range(30)] +
                [trade(1, 0, oos_r2, score=80, in_sample=False) for _ in range(5)])

    def test_lowest_in_sample_score_with_30_trades_at_plus_0_3r(self):
        c, why = m.tune_cutoff(self.trades(.3))               # 0.3 >= half of 0.5
        self.assertEqual(c, 80)
        self.assertIn("80", why)

    def test_rejected_when_out_of_sample_falls_below_half(self):
        c, why = m.tune_cutoff(self.trades(.2))
        self.assertIsNone(c)
        self.assertIn("70 / 55", why)

    def test_nothing_qualifies_in_sample(self):
        c, why = m.tune_cutoff(self.trades(.3)[30:])
        self.assertIsNone(c)
        self.assertIn("70 / 55", why)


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
        df = building_frame()
        recs = {df.index.get_loc(r["time"]): r for r in m.building_replay(df)}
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


if __name__ == "__main__":
    unittest.main()
