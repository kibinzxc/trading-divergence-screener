"""Tests for the entry verdict, context and row grouping.

Run with:  python -m unittest tests.test_rows -v
"""
import datetime as dt
import os
import sys
import unittest

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import macd_divergence_screener_v5 as m  # noqa: E402

SIG = {"tf": "1h", "status": "active", "fresh": True, "bars_ago": 2, "r_reached": 0.0,
       "pct_chg": 0.4, "signal_price": 100.0, "stop_price": 97.0, "risk_pct": 3.0,
       "grade": "A", "score": 74, "regime": "WITH TREND",
       "forming": False, "trigger_first": False,
       "trend4h": 1, "m15": "on", "side": "bullish",
       "trend_d": 1, "hl": True, "hl_ref": {"price": 96.0, "ms": 1767225600000}, "pivot2_price": 98.0}


def sig(**kw):
    return dict(SIG, **kw)


class EntryVerdict(unittest.TestCase):
    def verdict(self, s, *a):
        return m.entry_verdict(s, *a)["verdict"]

    def test_confirmed_yes_when_every_check_passes(self):
        v = m.entry_verdict(sig())
        self.assertEqual((v["verdict"], v["level"]), ("enter", 97.0))
        self.assertTrue(v["reason"].startswith("Yes (confirmed)."))
        self.assertIn("Risk 3.0%", v["reason"])

    def test_invalidated_is_no(self):
        v = m.entry_verdict(sig(status="invalidated"))
        self.assertEqual(v["verdict"], "skip")
        self.assertIn("hit the stop", v["reason"])

    def test_ran_is_maybe_valid(self):
        for kw in ({}, {"grade": "B"}, {"tf": "4h"}, {"fresh": False, "bars_ago": 20}, {"trend4h": -1}, {"m15": "against"}):
            v = m.entry_verdict(sig(status="ran", r_reached=2.5, **kw))
            self.assertEqual((v["verdict"], v["level"]), ("maybe", None), kw)
            self.assertTrue(v["reason"].startswith("Maybe valid. Price already moved 2.5x the risk"), kw)

    def test_no_wins_over_ran_and_moved_away(self):
        rep = {"side": "bearish", "signal_time": "x"}
        for st in ({"status": "ran", "r_reached": 2.5}, {"status": "extended", "pct_chg": 3.1},
                   {"status": "extended", "pct_chg": 3.1, "fresh": False, "bars_ago": 20}):
            for dead, word in (({"grade": "C", "score": 41}, "Grade C"), ({"replaced_by": rep}, "Replaced"),
                               ({"grade": "C", "score": 41, "replaced_by": rep}, "Replaced")):
                v = m.entry_verdict(sig(**dict(st, **dead)))
                self.assertEqual(v["verdict"], "skip", (st, dead))
                self.assertTrue(v["short"].startswith("No. " + word), v["short"])
        v = m.entry_verdict(sig(status="invalidated", grade="C", replaced_by=rep, fresh=False, bars_ago=20))
        self.assertEqual((v["verdict"], v["short"]), ("skip", "No. Stop hit."))        # the stop is still checked first

    def test_fresh_windows_are_48h_on_4h_and_12h_on_1h(self):
        self.assertEqual((m.TF_CFG["4h"]["fresh_h"], m.TF_CFG["1h"]["fresh_h"]), (48, 12))

    def test_old_signal_with_price_still_at_entry_is_watch_only(self):
        v = m.entry_verdict(sig(fresh=False, bars_ago=20))
        self.assertEqual((v["verdict"], v["level"]), ("wait", None))
        self.assertTrue(v["reason"].startswith("Not yet. Watch only:"))
        self.assertIn("20 completed 1H bars (20h) have closed after the signal bar", v["reason"])
        self.assertIn("past the 12 bars (12h) for a fresh entry on 1H", v["reason"])
        v = m.entry_verdict(sig(tf="4h", fresh=False, bars_ago=13))
        self.assertIn("13 completed 4H bars (52h)", v["reason"])
        self.assertIn("past the 12 bars (48h) for a fresh entry on 4H", v["reason"])

    def test_old_signal_never_becomes_yes(self):
        for kw in ({}, {"forming": True, "trigger_first": True}, {"grade": "B"}, {"regime": "COUNTER TREND", "grade": "A"}):
            self.assertEqual(self.verdict(sig(fresh=False, bars_ago=20, **kw)), "wait", kw)

    def test_old_signal_is_maybe_valid_once_price_has_left_the_entry_and_no_if_dead(self):
        v = m.entry_verdict(sig(fresh=False, bars_ago=20, status="extended", pct_chg=3.1))
        self.assertEqual((v["verdict"], v["level"]), ("maybe", None))
        self.assertTrue(v["reason"].startswith("Maybe valid. 20 completed 1H bars (20h) have closed after the signal bar"))
        self.assertIn("limit on 1H is 12 bars, 12h", v["reason"])
        self.assertIn("moved away", v["reason"])
        self.assertEqual(self.verdict(sig(fresh=False, bars_ago=20, grade="B", status="extended", tf="4h")), "maybe")
        self.assertEqual(self.verdict(sig(fresh=False, bars_ago=20, grade="C", score=41)), "skip")
        self.assertEqual(self.verdict(sig(fresh=False, bars_ago=20, status="invalidated")), "skip")
        self.assertEqual(self.verdict(sig(fresh=False, bars_ago=20, status="ran", r_reached=2.5)), "maybe")
        # inside the fresh window a move of more than 2% is still Not yet: wait for the pullback
        self.assertEqual(self.verdict(sig(status="extended", pct_chg=3.1)), "wait")

    def test_grade_c_is_no(self):
        v = m.entry_verdict(sig(grade="C", score=41))
        self.assertEqual(v["verdict"], "skip")
        self.assertIn("grade C", v["reason"])

    def test_regime_no_longer_changes_the_answer(self):
        for reg in ("COUNTER TREND", "CHOP", "WITH TREND"):
            self.assertEqual(self.verdict(sig(regime=reg, grade="B")), "enter", reg)

    def test_against_the_4h_trend_is_watch_only_even_at_grade_a(self):
        v = m.entry_verdict(sig(trend4h=-1, grade="A"))
        self.assertEqual((v["verdict"], v["short"]), ("wait", "Not yet. Below its 4H 200 EMA: no longs."))
        v = m.entry_verdict(sig(trend4h=1, side="bearish", trend_d=-1))
        self.assertEqual(v["short"], "Not yet. Above its 4H 200 EMA: no shorts.")
        self.assertIn("price is above its 4H 200 EMA, so the 4H says no shorts", v["reason"])

    def test_a_4h_signal_never_answers_yes(self):
        v = m.entry_verdict(sig(tf="4h"))
        self.assertEqual((v["verdict"], v["short"]), ("wait", "Not yet. 4H sets the side only: watch."))

    def test_15m_against_is_not_yet(self):
        v = m.entry_verdict(sig(m15="against"))
        self.assertEqual((v["verdict"], v["short"]), ("wait", "Not yet. 15m MACD still bearish."))
        self.assertEqual(m.entry_verdict(sig(m15="against", side="bearish", trend4h=-1, trend_d=-1))["short"],
                         "Not yet. 15m MACD still bullish.")

    def test_15m_almost_is_yes_early(self):
        v = m.entry_verdict(sig(m15="almost"))
        self.assertEqual((v["verdict"], v["early"], v["short"]),
                         ("enter", True, "Yes (early). 15m MACD about to cross. Risk 3.0% to"))

    def test_15m_unknown_does_not_block(self):
        v = m.entry_verdict(sig(m15=None))
        self.assertEqual(v["verdict"], "enter")
        self.assertIn("15m not checked", v["short"])
        self.assertIn("The 15m could not be checked.", v["reason"])

    def test_unknown_4h_trend_does_not_block(self):
        v = m.entry_verdict(sig(trend4h=None))
        self.assertEqual(v["verdict"], "enter")
        self.assertIn("The 4H trend could not be checked.", v["reason"])
        self.assertEqual(m.entry_verdict(sig(trend4h=None))["verdict"], "enter")
        s = dict(SIG); del s["trend4h"]; del s["m15"]
        self.assertEqual(m.entry_verdict(s)["verdict"], "enter")

    def test_daily_against_blocks_even_with_the_4h_agreeing_and_the_reverse(self):
        v = m.entry_verdict(sig(trend_d=-1))
        self.assertEqual((v["verdict"], v["short"]), ("wait", "Not yet. Below its daily 200 EMA: no longs."))
        self.assertEqual(m.entry_verdict(sig(trend4h=-1))["short"], "Not yet. Below its 4H 200 EMA: no longs.")
        v = m.entry_verdict(sig(trend4h=-1, trend_d=-1))
        self.assertEqual(v["short"], "Not yet. Below its 4H and daily 200 EMAs: no longs.")
        self.assertEqual(v["reason"], "Not yet. Watch only: price is below its 4H and daily 200 EMAs, so both say no longs.")
        self.assertEqual(m.entry_verdict(sig(trend_d=-1))["reason"],
                         "Not yet. Watch only: price is below its daily 200 EMA, so the daily says no longs.")
        self.assertEqual(m.entry_verdict(sig(side="bearish", trend4h=-1, trend_d=1))["short"],
                         "Not yet. Above its daily 200 EMA: no shorts.")

    def test_a_lower_low_is_watch_only_and_names_the_leg_low(self):
        v = m.entry_verdict(sig(hl=False))
        self.assertEqual((v["verdict"], v["short"]), ("wait", "Not yet. 1H made a lower low."))
        self.assertIn("B (98) broke below the 1H low the last leg up started from (96 at", v["reason"])
        self.assertIn(" PHT), so the 1H uptrend structure is broken.", v["reason"])
        self.assertEqual(m.entry_verdict(sig(side="bearish", trend4h=-1, trend_d=-1, hl=False))["short"],
                         "Not yet. 1H made a higher high.")

    def test_no_leg_in_six_days_is_its_own_reason(self):
        self.assertEqual(m.entry_verdict(sig(hl=False, hl_ref=None))["short"], "Not yet. No 1H leg up in 6 days.")
        self.assertEqual(m.entry_verdict(sig(side="bearish", trend4h=-1, trend_d=-1, hl=False, hl_ref=None))["short"],
                         "Not yet. No 1H leg down in 6 days.")

    def test_unknown_daily_and_structure_never_block_and_are_named(self):
        sh = lambda s: m.entry_verdict(s)["short"]
        self.assertEqual(sh(sig(trend_d=None)), "Yes. All checks pass, daily not checked. Risk 3.0% to")
        self.assertEqual(sh(sig(trend4h=None, trend_d=None, hl=None, m15=None)),
                         "Yes. All checks pass, 4H, daily, 1H structure and 15m not checked. Risk 3.0% to")
        self.assertIn(" The 4H and daily trends agree, the 1H low held and the 15m MACD is on your side.",
                      m.entry_verdict(sig())["reason"])

    def test_rule_order_trend_before_structure_and_both_after_no(self):
        self.assertEqual(m.entry_verdict(sig(trend_d=-1, hl=False))["short"], "Not yet. Below its daily 200 EMA: no longs.")
        self.assertEqual(m.entry_verdict(sig(hl=False, status="invalidated"))["verdict"], "skip")
        self.assertEqual(m.entry_verdict(sig(hl=False, m15="against"))["short"], "Not yet. 1H made a lower low.")

    def test_short_lines_for_every_rule(self):
        sh = lambda s, *a: m.entry_verdict(s, *a)["short"]
        self.assertEqual(sh(sig(status="invalidated")), "No. Stop hit.")
        self.assertEqual(sh(sig(status="ran", r_reached=2.5)), "Maybe valid. Already ran 2.5R.")
        self.assertEqual(sh(sig(replaced_by={"side": "bearish", "signal_time": "x"})),
                         "No. Replaced by the newer short on 1H.")
        self.assertEqual(sh(sig(grade="C", score=41)), "No. Grade C (41).")
        self.assertEqual(sh(sig(fresh=False, bars_ago=20, status="extended")),
                         "Maybe valid. 20 of 12 bars, price moved away.")
        self.assertEqual(sh(sig(fresh=False, bars_ago=20)),
                         "Not yet. Watch only: 20 of 12 bars, past the fresh window.")
        self.assertEqual(sh(sig(tf="4h")), "Not yet. 4H sets the side only: watch.")
        self.assertEqual(sh(sig(trend4h=-1)), "Not yet. Below its 4H 200 EMA: no longs.")
        self.assertEqual(sh(sig(status="extended", pct_chg=3.1)), "Not yet. 3.1% past the signal; wait for")
        self.assertEqual(sh(sig(), (3.2, "CPI m/m")), "Not yet. CPI m/m in 3h.")
        self.assertEqual(sh(sig(), (-0.5, "CPI m/m")), "Not yet. CPI m/m printed 30m ago.")
        self.assertEqual(sh(sig(forming=True)), "Not yet. Signal bar still forming.")
        self.assertEqual(sh(sig(m15="against")), "Not yet. 15m MACD still bearish.")
        self.assertEqual(sh(sig(forming=True, trigger_first=True)),
                         "Yes (early). Lower timeframe triggered. Risk 3.0% to")
        self.assertEqual(sh(sig(m15="almost")), "Yes (early). 15m MACD about to cross. Risk 3.0% to")
        self.assertEqual(sh(sig()), "Yes. All checks pass. Risk 3.0% to")
        self.assertEqual(sh(sig(m15=None)), "Yes. All checks pass, 15m not checked. Risk 3.0% to")
        self.assertEqual(sh(sig(trend4h=None)), "Yes. All checks pass, 4H not checked. Risk 3.0% to")
        self.assertEqual(sh(sig(trend4h=None, m15=None)), "Yes. All checks pass, 4H and 15m not checked. Risk 3.0% to")

    def test_extended_waits_for_a_pullback_to_the_signal_price(self):
        v = m.entry_verdict(sig(status="extended", pct_chg=3.1))
        self.assertEqual((v["verdict"], v["level"]), ("wait", 100.0))
        self.assertIn("3.1%", v["reason"])

    def test_blocker_inside_the_timeframe_window_is_wait_and_names_it(self):
        v = m.entry_verdict(sig(), (3.2, "CPI m/m"))
        self.assertEqual(v["verdict"], "wait")
        self.assertIn("CPI m/m is due in 3h", v["reason"])

    def test_blocker_that_printed_in_the_last_hour_is_wait(self):
        v = m.entry_verdict(sig(), (-0.5, "Non-Farm Employment Change"))
        self.assertEqual(v["verdict"], "wait")
        self.assertIn("Non-Farm Employment Change printed 30m ago", v["reason"])

    def test_blocker_outside_the_window_or_unknown_does_not_block(self):
        self.assertEqual(self.verdict(sig(), (4.5, "CPI m/m")), "enter")        # 1H waits 4h
        self.assertEqual(self.verdict(sig(), (-1.5, "CPI m/m")), "enter")
        self.assertEqual(self.verdict(sig(), None), "enter")

    def test_forming_bar_is_early_only_with_the_trigger(self):
        v = m.entry_verdict(sig(forming=True, trigger_first=True))
        self.assertEqual(v["verdict"], "enter")
        self.assertTrue(v["reason"].startswith("Yes (early)."))
        v = m.entry_verdict(sig(forming=True))
        self.assertEqual(v["verdict"], "wait")
        self.assertIn("still forming", v["reason"])

    def test_rules_apply_in_order(self):
        self.assertEqual(self.verdict(sig(status="invalidated"), (2.0, "FOMC")), "skip")
        self.assertIn("pull back", m.entry_verdict(sig(status="extended"), (2.0, "FOMC"))["reason"])
        self.assertEqual(self.verdict(sig(status="invalidated", trend4h=-1, m15="against")), "skip")
        self.assertEqual(self.verdict(sig(grade="C", trend4h=-1)), "skip")
        self.assertIn("4H 200 EMA", m.entry_verdict(sig(trend4h=-1, status="extended"))["short"])


def ev(ts, title, currency="USD", mover=True):
    return {"ts": ts, "title": title, "currency": currency, "mover": mover}


class MacroWindow(unittest.TestCase):
    NOW = dt.datetime(2026, 11, 19, 12, 0, tzinfo=dt.timezone.utc)

    def test_nearest_blocker_and_nearest_other_mover(self):
        events = [ev("2026-11-19T10:00:00Z", "CPI m/m"),                 # printed 2h ago: over
                  ev("2026-11-19T15:00:00Z", "Unemployment Claims", mover=False),
                  ev("2026-11-19T15:00:00Z", "CPI m/m", "CAD", mover=False),
                  ev("2026-11-19T20:00:00Z", "FOMC Meeting Minutes"),    # a mover, not a blocker
                  ev("2026-11-19T18:00:00Z", "BOJ Policy Rate", "JPY"),
                  ev("2026-11-20T13:30:00Z", "Core PCE Price Index m/m"),
                  ev("2026-11-21T19:00:00Z", "FOMC Statement")]
        self.assertEqual(m.macro_window(events, self.NOW),
                         ((25.5, "Core PCE Price Index m/m"), (6.0, "BOJ Policy Rate")))

    def test_a_blocker_keeps_blocking_for_an_hour_after_it_printed(self):
        events = [ev("2026-11-19T11:30:00Z", "Non-Farm Employment Change"),
                  ev("2026-11-19T14:00:00Z", "Federal Funds Rate")]
        self.assertEqual(m.macro_window(events, self.NOW)[0], (-0.5, "Non-Farm Employment Change"))

    def test_every_blocker_on_the_list(self):
        for t in ("CPI m/m", "Core CPI m/m", "Core PCE Price Index m/m", "PPI m/m", "Core PPI m/m",
                  "Non-Farm Employment Change", "Unemployment Rate", "Federal Funds Rate",
                  "FOMC Statement", "FOMC Press Conference", "Fed Chair Powell Speaks",
                  "Fed Chair Powell Testifies"):
            self.assertEqual(m.macro_window([ev("2026-11-19T14:00:00Z", t)], self.NOW),
                             ((2.0, t), None), t)
        for t in ("Average Hourly Earnings m/m", "Advance GDP q/q", "Retail Sales m/m",
                  "ISM Manufacturing PMI", "FOMC Economic Projections"):
            self.assertEqual(m.macro_window([ev("2026-11-19T14:00:00Z", t)], self.NOW),
                             (None, (2.0, t)), t)

    def test_other_movers_only_within_24h_and_none_when_nothing_is_scheduled(self):
        self.assertEqual(m.macro_window([ev("2026-11-20T13:00:00Z", "Main Refinancing Rate", "EUR")],
                                        self.NOW), (None, None))
        self.assertEqual(m.macro_window([], self.NOW), (None, None))


def oi_hist(values):
    idx = pd.date_range("2026-01-01", periods=len(values), freq="D")
    return [{"timestamp": int(t.timestamp() * 1000), "openInterestValue": v}
            for t, v in zip(idx, values)]


def daily(closes):
    idx = pd.date_range("2026-01-01", periods=len(closes), freq="D")
    return pd.DataFrame({"close": closes}, index=idx)


class FlowContext(unittest.TestCase):
    RISING = [100, 104, 108, 112, 116, 120, 125, 130]      # +30% over 7 days
    UP = [10, 10.2, 10.4, 10.6, 10.8, 11.0, 11.2, 11.5]    # +15%

    def test_new_longs_with_flat_funding_is_spot_led(self):
        f = m.flow_context(oi_hist(self.RISING), daily(self.UP), 11.5, 0.0, 7e9)
        self.assertEqual((f["quadrant"], f["flags"], f["oi_chg_pct"]),
                         ("NEW LONGS", ["SPOT-LED"], 30.0))

    def test_oi_above_daily_volume_multiple_is_flagged(self):
        f = m.flow_context(oi_hist(self.RISING), daily(self.UP), 11.5, None, 70.0)
        self.assertEqual(f["flags"], ["HIGH OI/VOL"])      # OI 130 vs $10/day volume

    def test_quiet_oi_keeps_the_number_but_no_tags(self):
        flat = [100, 100, 101, 100, 101, 100, 101, 102]
        self.assertEqual(m.flow_context(oi_hist(flat), daily(self.UP), 11.5, 0.0, 7e9),
                         {"quadrant": None, "flags": [], "oi_chg_pct": 2.0})

    def test_short_history_gives_no_context(self):
        self.assertIsNone(m.flow_context(oi_hist([100, 130]), daily(self.UP), 11.5, 0.0, 7e9))
        self.assertIsNone(m.flow_context(None, daily(self.UP), 11.5, 0.0, 7e9))


def full_sig(tf, side, **kw):
    base = dict(SIG, tf=tf, side=side, pair="ENS/USDT:USDT", base="ENS",
                current_price=100.5, weekly_volume=9e7, score=60,
                trend4h=1 if side == "bullish" else -1, trend_d=1 if side == "bullish" else -1)
    return dict(base, **kw)


class BuildRows(unittest.TestCase):
    def test_same_side_on_both_timeframes_is_one_row_4h_first(self):
        rows = m.build_rows([full_sig("1h", "bullish", score=80),
                             full_sig("4h", "bullish", score=70)])
        self.assertEqual(len(rows), 1)
        r = rows[0]
        self.assertEqual((r["tfs"], r["score"], sorted(r["signals"]), r["primary_tf"]),
                         (["4h", "1h"], 80, ["1h", "4h"], "1h"))

    def test_opposite_sides_are_two_rows(self):
        rows = m.build_rows([full_sig("4h", "bullish"), full_sig("1h", "bearish")])
        self.assertEqual(sorted((r["side"], r["tfs"][0]) for r in rows),
                         [("bearish", "1h"), ("bullish", "4h")])

    def test_same_tf_newer_opposite_signal_replaces_the_older(self):
        old = full_sig("1h", "bearish", bars_ago=14, signal_time="Nov 25 2026, 03:00 AM")
        new = full_sig("1h", "bullish", bars_ago=5, signal_time="Nov 25 2026, 12:00 PM")
        r = {r["side"]: r for r in m.build_rows([old, new])}
        self.assertEqual(r["bearish"]["entry"]["verdict"], "skip")
        self.assertIn("Replaced by the newer long divergence on 1H (signal Nov 25 2026, 12:00 PM PHT)",
                      r["bearish"]["entry"]["reason"])
        self.assertEqual(r["bullish"]["entry"]["verdict"], "enter")

    def test_forming_stopped_or_other_tf_opposite_signal_replaces_nothing(self):
        for new in (full_sig("1h", "bullish", bars_ago=0, forming=True, signal_time="x"),
                    full_sig("1h", "bullish", bars_ago=5, status="invalidated", signal_time="x"),
                    full_sig("4h", "bullish", bars_ago=1, signal_time="x")):
            old = full_sig("1h", "bearish", bars_ago=14, fresh=False, signal_time="y")
            r = {r["side"]: r for r in m.build_rows([old, new])}
            self.assertNotIn("Replaced", r["bearish"]["entry"]["reason"])

    def test_fresh_1h_is_primary_when_the_4h_signal_is_dead(self):
        r = m.build_rows([full_sig("4h", "bullish", status="invalidated"),
                          full_sig("1h", "bullish")])[0]
        self.assertEqual((r["primary_tf"], r["entry"]["verdict"], r["status"], r["tfs"]),
                         ("1h", "enter", "active", ["4h", "1h"]))

    def test_row_carries_each_timeframes_own_verdict(self):
        r = m.build_rows([full_sig("4h", "bullish", status="invalidated"), full_sig("1h", "bullish")])[0]
        self.assertEqual({tf: v["verdict"] for tf, v in r["verdicts"].items()}, {"4h": "skip", "1h": "enter"})
        self.assertIn("hit the stop", r["verdicts"]["4h"]["reason"])
        self.assertEqual(r["verdicts"][r["primary_tf"]], r["entry"])
        one = m.build_rows([full_sig("1h", "bearish")])[0]
        self.assertEqual(list(one["verdicts"]), ["1h"])

    def test_1h_is_primary_on_a_verdict_tie(self):
        r = m.build_rows([full_sig("4h", "bullish"), full_sig("1h", "bullish", m15="against")])[0]
        self.assertEqual((r["primary_tf"], r["entry"]["verdict"]), ("1h", "wait"))

    def test_wait_beats_skip(self):
        r = m.build_rows([full_sig("4h", "bullish", status="invalidated"),
                          full_sig("1h", "bullish", status="extended")])[0]
        self.assertEqual((r["primary_tf"], r["entry"]["verdict"]), ("1h", "wait"))

    def test_maybe_ranks_below_wait_and_above_skip(self):
        self.assertEqual(sorted(m._VERDICT_RANK, key=m._VERDICT_RANK.get), ["enter", "wait", "maybe", "watch", "skip"])
        ran = dict(status="ran", r_reached=1.34)
        pick = lambda *sigs: (lambda r: (r["primary_tf"], r["entry"]["verdict"]))(m.build_rows(list(sigs))[0])
        self.assertEqual(pick(full_sig("4h", "bullish"), full_sig("1h", "bullish", **ran)), ("4h", "wait"))
        self.assertEqual(pick(full_sig("4h", "bullish", **ran), full_sig("1h", "bullish", m15="against")), ("1h", "wait"))
        self.assertEqual(pick(full_sig("4h", "bullish", **ran), full_sig("1h", "bullish", status="invalidated")), ("4h", "maybe"))
        self.assertEqual(pick(full_sig("4h", "bullish", status="invalidated"), full_sig("1h", "bullish", **ran)), ("1h", "maybe"))
        self.assertEqual(pick(full_sig("4h", "bullish", **ran), full_sig("1h", "bullish", **ran)), ("1h", "maybe"))   # tie: 1H
        self.assertEqual(pick(full_sig("4h", "bullish", **ran), full_sig("1h", "bullish")), ("1h", "enter"))

    def test_row_takes_grade_and_regime_from_the_primary_signal(self):
        r = m.build_rows([full_sig("4h", "bullish", status="invalidated", grade="A"),
                          full_sig("1h", "bullish", grade="B", score=61)])[0]
        self.assertEqual((r["primary_tf"], r["grade"], r["score"], r["regime"]),
                         ("1h", "B", 61, "WITH TREND"))

    def test_context_and_event_are_carried_onto_the_row(self):
        rows = m.build_rows([full_sig("1h", "bearish")], mover={"flags": ["VOLUME SPIKE"]},
                            flow=None, context_error=None,
                            blocker=(3.0, "FOMC Statement"), macro=(6.2, "BOJ Policy Rate"))
        r = rows[0]
        self.assertEqual((r["mover"], r["flow"]), ({"flags": ["VOLUME SPIKE"]}, None))
        self.assertIn("FOMC Statement is due in 3h", r["entry"]["reason"])
        self.assertEqual(r["macro"], "MACRO BOJ Policy Rate in 6h")
        self.assertIsNone(m.build_rows([full_sig("1h", "bearish")])[0]["macro"])

    def test_a_blocker_6h_out_holds_the_4h_signal_but_not_the_1h(self):
        r = m.build_rows([full_sig("4h", "bullish"), full_sig("1h", "bullish")],
                         blocker=(6.0, "CPI m/m"))[0]
        self.assertEqual((r["primary_tf"], r["entry"]["verdict"]), ("1h", "enter"))
        self.assertEqual(r["macro"], "MACRO CPI m/m in 6h")      # due, and the answer does not say so

    def test_a_blocker_due_within_24h_that_the_answer_does_not_name_is_the_macro_tag(self):
        def tag(sigs, blocker, macro=None):
            return m.build_rows(sigs, blocker=blocker, macro=macro)[0]["macro"]
        h4 = [full_sig("1h", "bullish")]
        self.assertEqual(tag(h4, (13.0, "CPI m/m")), "MACRO CPI m/m in 13h")
        self.assertIsNone(tag(h4, (3.0, "CPI m/m")))                       # the answer names it
        self.assertIsNone(tag(h4, (25.0, "CPI m/m")))                      # beyond 24h
        self.assertIsNone(tag(h4, (-0.5, "CPI m/m")))                      # already printed
        self.assertEqual(tag([full_sig("1h", "bullish", grade="C")], (3.0, "CPI m/m")),
                         "MACRO CPI m/m in 3h")                            # No for another reason
        self.assertEqual(tag(h4, (13.0, "CPI m/m"), (2.0, "BOJ Policy Rate")),
                         "MACRO BOJ Policy Rate in 2h")                    # the sooner one
        self.assertEqual(tag(h4, (13.0, "CPI m/m"), (20.0, "BOJ Policy Rate")),
                         "MACRO CPI m/m in 13h")


def pat(tf="1h", side="bullish", state="broke out", captured=1_700_000_000_000, **kw):
    return dict({"pair": "ENS/USDT:USDT", "exchange": "binance", "tf": tf, "kind": "flag", "sub": "bull",
                 "side": side, "state": state, "name": "Bull flag", "n_touches": 3,
                 "captured": captured, "now": {"break_ms": captured + 3_600_000}, "geom": {}}, **kw)


COMMON = {"pair": "ENS/USDT:USDT", "base": "ENS", "exchange": "binance", "current_price": 1.0,
          "weekly_volume": 9e7, "mover": None, "flow": None, "context_error": None, "venue_tags": []}
M15 = {"bullish": "on", "bearish": "against"}


def row_with(tf, side, verdict):
    return {"side": side, "signals": {tf: {}}, "entry": {"verdict": verdict}, "verdicts": {tf: {"verdict": verdict}}}


class WatchRows(unittest.TestCase):
    def test_only_1h_breakouts_with_the_trend_become_watch_rows(self):
        pats = [pat("4h"), pat(state="at the line"), pat(side="bearish")]
        self.assertEqual(m.watch_rows(pats, [], 1, M15, COMMON), [])
        out = m.watch_rows([pat()], [], 1, M15, COMMON)
        self.assertEqual(len(out), 1)
        self.assertEqual((out[0]["entry"]["verdict"], out[0]["signals"], out[0]["kind"], out[0]["m15"]),
                         ("watch", {}, "watch", "on"))

    def test_a_live_1h_divergence_row_takes_the_place_of_the_watch_row(self):
        self.assertEqual(m.watch_rows([pat()], [row_with("1h", "bullish", "wait")], 1, M15, COMMON), [])
        self.assertEqual(m.watch_rows([pat()], [row_with("1h", "bullish", "enter")], 1, M15, COMMON), [])
        self.assertEqual(len(m.watch_rows([pat()], [row_with("1h", "bullish", "skip")], 1, M15, COMMON)), 1)
        self.assertEqual(len(m.watch_rows([pat()], [row_with("4h", "bullish", "wait")], 1, M15, COMMON)), 1)

    def test_a_merged_row_is_judged_by_its_1h_verdict_not_the_best_one(self):
        merged = {"side": "bullish", "signals": {"4h": {}, "1h": {}}, "entry": {"verdict": "wait"},
                  "verdicts": {"4h": {"verdict": "wait"}, "1h": {"verdict": "skip"}}}
        self.assertEqual(len(m.watch_rows([pat()], [merged], 1, M15, COMMON)), 1)
        merged["verdicts"]["1h"]["verdict"] = "wait"
        self.assertEqual(m.watch_rows([pat()], [merged], 1, M15, COMMON), [])

    def test_a_breakout_against_the_daily_gets_no_watch_row_and_unknown_daily_does_not_stop_it(self):
        self.assertEqual(m.watch_rows([pat()], [], 1, M15, COMMON, trend_d=-1), [])
        out = m.watch_rows([pat()], [], 1, M15, COMMON, trend_d=None)
        self.assertEqual(len(out), 1)
        self.assertIsNone(out[0]["trend_d"])
        self.assertEqual(m.watch_rows([pat()], [], 1, M15, COMMON, trend_d=1)[0]["trend_d"], 1)
        self.assertEqual(m.watch_rows([pat(side="bearish")], [], -1, M15, COMMON, trend_d=1), [])
        self.assertIn("with the 4H and daily trend", m.watch_rows([pat()], [], 1, M15, COMMON, trend_d=1)[0]["entry"]["reason"])
        self.assertIn("with the 4H trend (daily not checked)", out[0]["entry"]["reason"])

    def test_a_lower_low_row_does_not_hide_the_watch_row(self):
        r = row_with("1h", "bullish", "wait")
        r["signals"]["1h"]["hl"] = False
        self.assertEqual(len(m.watch_rows([pat()], [r], 1, M15, COMMON)), 1)
        r["signals"]["1h"]["hl"] = True
        self.assertEqual(m.watch_rows([pat()], [r], 1, M15, COMMON), [])

    def test_unknown_trend_makes_no_watch_rows(self):
        self.assertEqual(m.watch_rows([pat()], [], None, M15, COMMON), [])

    def test_newest_breakout_per_side(self):
        out = m.watch_rows([pat(captured=1_000), pat(captured=2_000)], [], 1, M15, COMMON)
        self.assertEqual([r["pattern"]["captured"] for r in out], [2_000])

    def test_watch_text_has_no_entry_stop_or_target_numbers(self):
        e = m.watch_rows([pat()], [], 1, M15, COMMON, trend_d=1)[0]["entry"]
        self.assertEqual(e["short"], "Watch. Bull flag broke up.")
        self.assertIsNone(e["level"])
        self.assertTrue(e["reason"].startswith("Watch. 1H Bull flag broke up at Nov 15, "))
        self.assertTrue(e["reason"].endswith(" PHT, with the 4H and daily trend. Context only: no entry, stop or target. "
                                             "15m MACD: on your side."))
        bear = m.watch_rows([pat(side="bearish")], [], -1, {"bearish": None}, COMMON)[0]["entry"]
        self.assertIn("broke down", bear["short"])
        self.assertIn("15m MACD: not checked.", bear["reason"])

    def test_plus_pattern_marks_1h_rows_only(self):
        rows = [row_with("1h", "bullish", "wait"), row_with("4h", "bearish", "wait"), row_with("1h", "bearish", "wait")]
        m.mark_plus_pattern(rows, [pat(), pat(side="bearish", tf="4h")])
        self.assertEqual([r["plus_pattern"] for r in rows], [True, False, False])


if __name__ == "__main__":
    unittest.main()
