"""Tests for the Early tab: the score, its filters and how the scan feeds it. No network.

skyai_4h.json holds SKYAI's real 4H candles (Binance) up to 2026-08-02 and 2026-12-18 00:00 UTC.
"""
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import macd_divergence_screener_v5 as m  # noqa: E402

DAY = 86_400_000
T1 = 1_798_070_400_000          # 2026-12-24 00:00 UTC
with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "skyai_4h.json")) as fh:
    SKYAI = json.load(fh)


def raw(key):
    return m._to_df(SKYAI[key])


def daily(df):
    return df.resample("1D").agg({"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"})


def flat4h(n=360, last=100.0):
    close = np.full(n, 100.0)
    close[-1] = last
    return pd.DataFrame({"open": close, "high": close + 1, "low": close - 1, "close": close, "volume": 1.0, "atr": 1.0},
                        index=pd.date_range("2026-01-01", periods=n, freq="4h"))


def oi(chg_pct, supply=None, amount=30_000.0, step=DAY, end=T1):
    """Eight daily points; the last is chg_pct above the first."""
    a = np.linspace(amount / (1 + chg_pct / 100), amount, 8)
    return [{"timestamp": end - (7 - i) * step, "openInterestAmount": x, "openInterestValue": x * 100,
             "info": {"CMCCirculatingSupply": supply}} for i, x in enumerate(a)]


def funding(*rates):
    """Settled 8-hour rates in %, oldest first."""
    return [{"timestamp": T1 - (len(rates) - 1 - i) * 8 * 3_600_000 + i % 3, "fundingRate": r / 100} for i, r in enumerate(rates)]


PAT = {"name": "Bull flag", "state": "forming", "tf": "4h", "side": "bullish", "sub": None}
SIG = {"tf": "1h", "side": "bullish", "status": "active", "forming": False}


class Squeeze(unittest.TestCase):
    def test_oi_climb_earns_points_only_while_price_is_flat(self):
        pts, f = m.early_oi(oi(30, 200_000), flat4h(), "ENS", 1e7)
        self.assertEqual((round(pts), f["oi_chg"], f["rise_mcap"], f["rise_vol"]), (25, 30.0, 3.46, 6.9))
        self.assertEqual(m.early_oi(oi(30, 200_000), flat4h(last=112), "ENS", 1e7)[0], 0)
        self.assertEqual(m.early_oi(oi(4, 200_000), flat4h(), "ENS", 1e7)[0], 0)
        self.assertEqual(m.early_oi(oi(-20, 200_000), flat4h(), "ENS", 1e7)[0], 0)

    def test_without_supply_the_24h_volume_is_used_and_market_cap_is_unknown(self):
        pts, f = m.early_oi(oi(30), flat4h(), "ENS", 1e6)
        self.assertEqual((round(pts), f["rise_mcap"]), (25, None))
        self.assertEqual(m.early_oi(None, flat4h(), "ENS", 1e6), (0.0, None))

    def test_market_cap_of_a_1000x_contract(self):
        one = m.early_oi(oi(30, 200_000), flat4h(), "PEPE", 1e7)[1]["rise_mcap"]
        for base in ("1000PEPE", "1MPEPE"):
            k = 1000 if base[:4] == "1000" else 1_000_000
            self.assertEqual(m.early_oi(oi(30, 200_000 * k), flat4h(), base, 1e7)[1]["rise_mcap"], one, base)
        self.assertEqual(m.early_oi(oi(30, 200_000), flat4h(), "1INCH", 1e7)[1]["rise_mcap"], one)

    def test_an_okx_day_still_open_is_not_read(self):
        end = T1 - 8 * 3_600_000                                  # OKX days start at 16:00 UTC
        hist = oi(10, end=end) + [{"timestamp": end + DAY, "openInterestValue": 9e9, "openInterestAmount": 9e7, "info": []}]
        with mock.patch.object(m.time, "time", return_value=(end + DAY + 3_600_000) / 1000):
            self.assertEqual(m.early_oi(hist, flat4h(), "ENS", 1e7)[1]["oi_chg"], 10.0)

    def test_funding(self):
        for rates, want in (((.01,) * 9, (0, False)), ((.01,) * 6 + (-.01,) * 3, (15, True)),
                            ((-.01,) * 9, (10, False)), ((-.05,) * 9, (15, False))):
            pts, f = m.early_funding(funding(*rates))
            self.assertEqual((pts, f["flipped"]), want, rates)
        self.assertAlmostEqual(f["day_pct"], -0.15)               # three settlements, ms jitter and all
        self.assertEqual(m.early_funding(None), (0.0, None))


class Score(unittest.TestCase):
    def score(self, s=0, b=0, t=0):
        fund = mock.Mock(return_value=None)
        facts = {"atr_ratio": 1, "bb_pct": 1}
        with mock.patch.multiple(m, early_base=lambda *a: (b, facts), early_oi=lambda *a: (s, {"rise_mcap": 1}),
                                 early_setup=lambda *a: (t, [])):
            return m.early_score(flat4h(), None, None, [], [], "X", 1, fund), fund

    def test_base_and_setup_qualify_without_a_squeeze_but_one_group_never_does(self):
        for s, b, t, want in ((0, 40, 20, True), (0, 25, 15, True), (0, 24, 15, False), (25, 0, 15, True),
                              (40, 0, 0, False), (0, 40, 0, False), (14, 40, 0, False), (40, 19, 0, False)):
            self.assertEqual(self.score(s, b, t)[0]["listed"], want, (s, b, t))

    def test_funding_is_fetched_only_when_oi_climbs_and_a_gap_is_named(self):
        r, fund = self.score(0, 40, 20)
        fund.assert_not_called()
        self.assertEqual(r["unchecked"], [])
        r, fund = self.score(25, 40, 20)
        fund.assert_called_once()
        self.assertEqual(r["unchecked"], ["funding"])

    def test_setup_counts_only_live_bullish_things(self):
        for sigs, pats, want in (([SIG], [PAT], 20), ([SIG], [], 15), ([], [PAT], 15), ([], [], 0),
                                 ([dict(SIG, forming=True)], [], 0), ([dict(SIG, status="ran")], [], 0),
                                 ([dict(SIG, status="invalidated")], [], 0), ([dict(SIG, side="bearish")], [], 0),
                                 ([], [dict(PAT, state="broke out")], 0), ([], [dict(PAT, state="retest")], 0),
                                 ([], [dict(PAT, side="bearish")], 0),
                                 ([], [dict(PAT, side=None, sub="ASCENDING")], 15), ([], [dict(PAT, side=None, sub="SYMMETRICAL")], 0)):
            self.assertEqual(m.early_setup(sigs, pats)[0], want, (sigs, pats))

    def test_a_coin_that_already_ran_is_left_out(self):
        self.assertIsNone(m.early_extended(flat4h(), daily(flat4h())))
        self.assertIn("7 days", m.early_extended(flat4h(last=121), None))
        self.assertIn("daily ATR", m.early_extended(flat4h(last=112), daily(flat4h())))


class Skyai(unittest.TestCase):
    def read(self, key, cut=None):
        r = raw(key).iloc[:cut]
        df4 = m.with_indicators(r)
        d1 = m.drop_forming_candle(daily(r), 1440)
        pats = [m.pattern_row(df4, p, "SKYAI/USDT:USDT", "binance", "4h") for p in m.detect_patterns(df4)]
        return df4, d1, pats

    def test_december_base_is_listed_the_day_before_without_a_squeeze(self):
        df4, d1, pats = self.read("dec")
        r = m.early_score(df4, d1, oi(-11.6), [], pats, "SKYAI", 1e7, None)     # OI fell: funding is not asked for
        self.assertIsNone(m.early_extended(df4, d1))
        self.assertTrue(r["listed"], r)
        self.assertEqual(r["groups"]["squeeze"], 0)

    def test_august_base_is_listed_with_its_setup_and_not_without(self):
        df4, d1, _ = self.read("aug")
        self.assertIsNone(m.early_extended(df4, d1))
        self.assertTrue(m.early_score(df4, d1, None, [], [PAT], "SKYAI", 1e7, None)["listed"])
        self.assertFalse(m.early_score(df4, d1, None, [], [], "SKYAI", 1e7, None)["listed"])


class Scan(unittest.TestCase):
    """The whole /scan route on SKYAI's December candles, the exchange replaced by them."""

    def run_scan(self, oi_usd, boom=False):
        r = raw("dec")
        # shifted so the last completed 4H candle has just closed, the next one is open
        now = pd.Timestamp.now(tz="UTC").tz_localize(None).floor("4h")
        r = r.set_axis(r.index + (now - pd.Timedelta(hours=4) - r.index[-1]))
        opened = pd.concat([r, r.iloc[-1:].set_axis([now]).assign(high=9.0, close=r["close"].iloc[-1] * 1.01)])
        d1 = r.iloc[-360:].groupby(np.arange(360) // 6).agg({"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"})
        d1.index = pd.date_range(end=now.floor("1D") - pd.Timedelta(days=1), periods=60, freq="1D")
        sym, frames = "SKYAI/USDT:USDT", {"4h": opened, "1d": d1}
        hist = oi(-11.6, amount=oi_usd / 100)
        venue = {"ex": mock.Mock(has={}), "mkts": {}, "perps": [sym], "tickers": {sym: {"quoteVolume": 2e7, "bid": 1, "ask": 1}}}
        folder = tempfile.mkdtemp()
        patches = {"load_venue": lambda v: venue, "fetch_funding_map": lambda ex: {}, "refresh_calendar": lambda: None,
                   "make_exchange": lambda *a, **k: mock.Mock(), "fetch_btc": lambda *a: None,
                   "fetch_df_deep": lambda ex, lim, s, tf, n: frames.get(tf), "STATE_FILE": os.path.join(folder, "s.json"),
                   "fetch_oi_history": lambda *a, **k: hist}
        if boom:
            patches["early_score"] = mock.Mock(side_effect=RuntimeError("boom"))
        saved = dict(m._state)
        try:
            with mock.patch.multiple(m, **patches):
                c = m.app.test_client()
                stream = c.get("/scan?exchange=binance").get_data(as_text=True)
                got = c.get("/early").get_json()
                m._state["early"] = []
                m.load_state()
                return stream, got, m._state["early"]
        finally:
            m._state.update(saved)

    def test_the_scan_fills_the_tab_from_completed_candles_and_saves_it(self):
        stream, got, loaded = self.run_scan(3e6)                  # $3M OI: under the Scan tab's floor, over this one's
        self.assertIn("event: done", stream)
        self.assertNotIn("event: early", stream)
        self.assertEqual([r["base"] for r in got["rows"]], ["SKYAI"])
        row = got["rows"][0]
        self.assertEqual((row["close"], row["live_pct"]), (m.px(raw("dec")["close"].iloc[-1]), 1.0))   # the open candle is not scored
        self.assertEqual(loaded, got["rows"])

    def test_the_2m_floor(self):
        _, got, _ = self.run_scan(1.9e6)
        self.assertEqual((got["rows"], got["meta"]["early_thin"]), ([], 1))
        self.assertEqual((m.EARLY["min_oi"], m.MIN_OI_USD), (2_000_000, 5_000_000))

    def test_a_failure_is_counted_and_does_not_error_the_coin(self):
        stream, got, _ = self.run_scan(3e6, boom=True)
        self.assertEqual((got["rows"], got["meta"]["early_errors"], got["meta"]["scanned"]), ([], 1, 1))
        self.assertIn('"errors": 0', stream)


if __name__ == "__main__":
    unittest.main()
