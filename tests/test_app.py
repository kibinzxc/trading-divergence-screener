"""Tests for routes and saved state.

Run with:  python -m unittest tests.test_app -v
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import macd_divergence_screener_v5 as m  # noqa: E402
from tests.helpers import FLAG, LONG, RESIST_BREAK, TRIANGLE, wave_df, zigzag_df  # noqa: E402


class Routes(unittest.TestCase):
    def setUp(self):
        self.c = m.app.test_client()

    def test_removed_scans_are_gone(self):
        for path in ("/watchlist", "/watch_signals"):
            self.assertEqual(self.c.get(path).status_code, 404, path)

    def test_usdt_perps_keeps_only_active_crypto_linear_perps(self):
        mkts = {"ENS/USDT:USDT":  {"active": True,  "base": "ENS"},
                "USDC/USDT:USDT": {"active": True,  "base": "USDC"},
                "TSLA/USDT:USDT": {"active": True,  "base": "TSLA"},
                "OLD/USDT:USDT":  {"active": False, "base": "OLD"},
                "BTC/USD:BTC":    {"active": True,  "base": "BTC"}}
        self.assertEqual(m.usdt_perps(mkts), ["ENS/USDT:USDT"])

    def test_signals_returns_rows(self):
        m._state.update({"results": [{"pair": "ENS/USDT:USDT"}], "ts": None,
                         "meta": {"tfs": ["4h", "1h"]}})
        try:
            d = self.c.get("/signals").get_json()
            self.assertEqual((d["rows"], d["meta"]["tfs"], d["ts"]),
                             ([{"pair": "ENS/USDT:USDT"}], ["4h", "1h"], None))
        finally:
            m._state.update({"results": [], "ts": None, "meta": {}})

    def test_patterns_returns_rows_without_their_geometry(self):
        row = {"id": 0, "pair": "ENS/USDT:USDT", "tf": "4h", "kind": "flag", "captured": 5, "name": "Bull flag", "geom": {"at": 1}}
        m._state.update({"patterns": [row], "ts": None})
        try:
            d = self.c.get("/patterns").get_json()
            self.assertEqual(d, {"rows": [{k: v for k, v in row.items() if k != "geom"}], "ts": None})
            gone = {"error": "This pattern is not in the last scan any more. Scan again."}
            ok = {"id": 0, "pair": "ENS/USDT:USDT", "tf": "4h", "kind": "flag", "captured": 5}
            for q in (dict(ok, id=99), dict(ok, pair="BTC/USDT:USDT"), dict(ok, id="x"), dict(ok, id="²"),
                      dict(ok, id="-1"), dict(ok, tf="1h"), dict(ok, kind="triangle"), dict(ok, captured=6),
                      {"id": 0, "pair": "ENS/USDT:USDT"}):
                r = self.c.get("/pattern_chart", query_string=q)
                self.assertEqual((r.status_code, r.get_json()), (404, gone), q)
        finally:
            m._state["patterns"] = []

    def test_pattern_chart_refuses_another_pattern_of_the_same_coin(self):
        """After a newer scan the old page's id can name another pattern of the same coin: not served."""
        df = zigzag_df(RESIST_BREAK)
        pat = [p for p in m.detect_patterns(df) if p["kind"] == "resistance"][0]
        old = dict(m.pattern_row(df, pat, "ENS/USDT:USDT", "binance", "4h"), id=0)
        new = dict(old, kind="support", name="Diagonal support", captured=old["captured"] + 4 * 3600_000)
        fetch, m._fetch_frame = m._fetch_frame, lambda exid, pair, tf: df[["open", "high", "low", "close", "volume"]]
        m._state["patterns"] = [new]
        m._frames.clear()
        try:
            r = self.c.get("/pattern_chart", query_string={k: old[k] for k in ("id", "pair", "tf", "kind", "captured")})
            self.assertEqual((r.status_code, r.get_json()),
                             (404, {"error": "This pattern is not in the last scan any more. Scan again."}))
        finally:
            m._fetch_frame = fetch
            m._frames.clear()
            m._state["patterns"] = []

    def test_pattern_chart_is_drawn_on_fresh_candles(self):
        df = zigzag_df(RESIST_BREAK)
        pat = [p for p in m.detect_patterns(df) if p["kind"] == "resistance"][0]
        row = dict(m.pattern_row(df, pat, "ENS/USDT:USDT", "binance", "4h"), id=0)
        frames = [df[["open", "high", "low", "close", "volume"]]]
        fetch, m._fetch_frame = m._fetch_frame, lambda exid, pair, tf: frames[0]
        m._state["patterns"], q = [row], {k: row[k] for k in ("id", "pair", "tf", "kind", "captured")}
        m._frames.clear()
        try:
            r = self.c.get("/pattern_chart", query_string=q)
            self.assertEqual((r.status_code, r.mimetype, r.data[:4]), (200, "image/png", b"\x89PNG"))
            frames[0] = frames[0].iloc[60:]                 # the fresh candles no longer reach the first touch
            m._frames.clear()
            r = self.c.get("/pattern_chart", query_string=dict(q, w="narrow"))
            self.assertEqual((r.status_code, r.get_json()),
                             (502, {"error": "This pattern's candles are no longer in the chart's range. Scan again."}))
        finally:
            m._fetch_frame = fetch
            m._frames.clear()
            m._state["patterns"] = []


class SavedState(unittest.TestCase):
    def setUp(self):
        self._orig = m.STATE_FILE
        m.STATE_FILE = os.path.join(tempfile.mkdtemp(), "scan_state.json")
        m._state.update({"results": [], "ts": None, "meta": {}, "patterns": []})

    def tearDown(self):
        m.STATE_FILE = self._orig
        m._state.update({"results": [], "ts": None, "meta": {}, "patterns": []})

    def write(self, data):
        with open(m.STATE_FILE, "w") as f:
            json.dump(data, f)

    def test_state_from_before_wave_detection_is_ignored(self):
        self.write({"results": [{"pair": "X", "tfs": ["4h"]}],
                    "ts": "2026-11-01T00:00:00+00:00", "meta": {"tfs": ["4h", "1h"]}})
        m.load_state()
        self.assertEqual((m._state["results"], m._state["ts"]), ([], None))

    def test_state_from_version_6_is_ignored(self):
        self.assertEqual(m.STATE_VERSION, 7)
        self.write({"results": [{"pair": "X", "tfs": ["4h"]}],
                    "ts": "2026-11-19T00:00:00+00:00", "meta": {"tfs": ["4h", "1h"], "v": 6}})
        m.load_state()
        self.assertEqual((m._state["results"], m._state["ts"]), ([], None))

    def test_row_state_round_trips(self):
        self.write({"results": [{"pair": "X", "tfs": ["4h"]}],
                    "ts": "2026-11-19T00:00:00+00:00", "meta": {"tfs": ["4h", "1h"], "v": m.STATE_VERSION}})
        m._state["patterns"] = [{"id": 0, "pair": "STALE"}]
        m.load_state()
        self.assertEqual(m._state["results"], [{"pair": "X", "tfs": ["4h"]}])
        m.save_state()
        with open(m.STATE_FILE) as f:
            saved = json.load(f)
        self.assertEqual(sorted(saved), ["early", "meta", "patterns", "results", "ts"])
        self.assertEqual(saved["meta"]["v"], 7)
        self.assertEqual(m._state["patterns"], [])           # a file from before patterns has none

    def test_pattern_rows_round_trip(self):
        rows = [{"id": 0, "pair": "X", "geom": {"break_level": [2.0, 1.0], "pole": None}}]
        m._state.update({"patterns": rows, "meta": {"v": m.STATE_VERSION}})
        m.save_state()
        m._state["patterns"] = []
        m.load_state()
        self.assertEqual(m._state["patterns"], rows)

    def test_state_from_before_the_bar_times_is_ignored(self):
        self.write({"results": [{"pair": "X", "tfs": ["4h"]}],
                    "ts": "2026-11-19T00:00:00+00:00", "meta": {"tfs": ["4h", "1h"], "v": 4}})
        m.load_state()
        self.assertEqual(m._state["results"], [])

    def test_state_from_before_the_v3_score_is_ignored(self):
        self.write({"results": [{"pair": "X", "tfs": ["4h"]}],
                    "ts": "2026-11-19T00:00:00+00:00", "meta": {"tfs": ["4h", "1h"], "v": 2}})
        m.load_state()
        self.assertEqual(m._state["results"], [])


import re  # noqa: E402


class OldSignals(unittest.TestCase):
    def test_cutoff_counts_completed_bars_since_the_signal_bar(self):
        self.assertEqual(m.MAX_SIGNAL_AGE_H, 72)
        for tf, bars, old in (("4h", 18, False), ("4h", 19, True), ("1h", 72, False), ("1h", 73, True),
                              ("1h", 0, False)):
            self.assertEqual(m.signal_too_old({"tf": tf, "bars_ago": bars}), old, (tf, bars))

    def test_backtest_does_not_use_the_cutoff(self):
        import inspect
        for fn in (m.backtest_pair, m.run_backtest, m.signals_for_tf, m.detect_wave_divergence):
            for name in ("signal_too_old", "old_and_dead"):
                self.assertNotIn(name, inspect.getsource(fn), (fn.__name__, name))
        self.assertIn("old_and_dead", inspect.getsource(m.scan_route))

    # a graded signal 116h old on 4H (29 bars), 100h old on 1H: past the cutoff and the fresh window
    OLD = {"tf": "4h", "side": "bearish", "bars_ago": 29, "fresh": False, "forming": False, "status": "active",
           "grade": "B", "score": 61, "r_reached": 0.0, "pct_chg": 0.3, "signal_time": "Dec 21 2026, 12:00 PM"}

    def old(self, **kw):
        return dict(self.OLD, **kw)

    def test_old_signal_that_is_still_valid_is_kept(self):
        for tf, bars in (("4h", 29), ("1h", 100), ("4h", 700), ("1h", 499)):       # no second hour cap
            s = self.old(tf=tf, bars_ago=bars)
            self.assertTrue(m.signal_too_old(s))
            self.assertEqual(m.entry_verdict(s)["verdict"], "wait", (tf, bars))    # Not yet. Watch only
            self.assertFalse(m.old_and_dead(s, graded=False), (tf, bars))
            self.assertFalse(m.old_and_dead(s), (tf, bars))
        # a Yes is kept at any age too (cannot happen today: past the cutoff is past the fresh window)
        yes = self.old(tf="1h", bars_ago=100, fresh=True, trigger_first=False, m15="on", trend4h=-1,
                       trend_d=-1, hl=True, risk_pct=2.0, stop_price=1.0)
        self.assertEqual(m.entry_verdict(yes)["verdict"], "enter")
        self.assertFalse(m.old_and_dead(yes))

    def test_old_signal_that_is_already_no_is_dropped(self):
        rep = {"side": "bullish", "signal_time": "x"}
        ran, ext = {"status": "ran", "r_reached": 1.4}, {"status": "extended"}
        for kw in ({"status": "invalidated"}, {"replaced_by": rep}, dict(ran, replaced_by=rep), dict(ext, replaced_by=rep)):
            s = self.old(**kw)
            self.assertEqual(m.entry_verdict(s)["verdict"], "skip", kw)
            self.assertTrue(m.old_and_dead(s, graded=False), kw)       # settled before anything is fetched
            self.assertTrue(m.old_and_dead(s), kw)
        for kw in ({}, ran, ext):                                      # the grade is final only after context
            c = self.old(grade="C", score=40, **kw)
            self.assertFalse(m.old_and_dead(c, graded=False), kw)
            self.assertTrue(m.old_and_dead(c), kw)

    def test_old_maybe_valid_signal_is_kept(self):
        # the owner's PONS 4H short from Dec 21: 116h old, already ran 1.34R, stop untouched
        for kw in ({"status": "ran", "r_reached": 1.34}, {"status": "extended", "pct_chg": 4.0}):
            for tf, bars in (("4h", 29), ("1h", 100), ("4h", 700)):
                s = self.old(tf=tf, bars_ago=bars, **kw)
                self.assertTrue(m.signal_too_old(s))
                self.assertEqual(m.entry_verdict(s)["verdict"], "maybe", (kw, tf))
                self.assertFalse(m.old_and_dead(s, graded=False), (kw, tf))   # survives to be graded
                self.assertFalse(m.old_and_dead(s), (kw, tf))
        self.assertEqual(m.entry_verdict(self.old(status="ran", r_reached=1.34))["short"], "Maybe valid. Already ran 1.34R.")

    def test_no_inside_the_cutoff_is_still_listed(self):
        for kw in ({"status": "invalidated"},
                   {"grade": "C", "score": 40}, {"replaced_by": {"side": "bullish", "signal_time": "x"}}):
            s = self.old(bars_ago=18, **kw)                            # 72h: not past the cutoff
            self.assertEqual(m.entry_verdict(s)["verdict"], "skip", kw)
            self.assertFalse(m.old_and_dead(s, graded=False), kw)
            self.assertFalse(m.old_and_dead(s), kw)
        row = m.build_rows([dict(self.old(bars_ago=18, status="invalidated"), pair="X/USDT:USDT", base="X",
                                 current_price=1.0, weekly_volume=1.0, regime="WITH TREND")])[0]
        self.assertEqual(row["entry"]["verdict"], "skip")

    def test_past_the_cutoff_is_always_past_the_fresh_window(self):
        # so a signal past the cutoff is never a fresh Yes the cutoff could hide
        for cfg in m.TF_CFG.values():
            self.assertLessEqual(cfg["fresh_h"], m.MAX_SIGNAL_AGE_H)

    def test_replacement_is_marked_before_old_signals_are_dropped(self):
        # 4H short 116h old and still at its entry, 4H long 80h old that already ran: the long replaced the
        # short, so the short is No and goes; the long that ran is Maybe valid and stays.
        short, long_ = self.old(), self.old(side="bullish", bars_ago=20, status="ran", r_reached=1.2)
        fresh1h = self.old(tf="1h", bars_ago=3, fresh=True)
        m.mark_replaced([short, long_, fresh1h])
        self.assertEqual(short["replaced_by"]["side"], "bullish")
        self.assertNotIn("replaced_by", long_)
        self.assertEqual([s for s in (short, long_, fresh1h) if not m.old_and_dead(s, graded=False)], [long_, fresh1h])
        # a stopped or still-forming newer cross replaces nothing
        for kw in ({"status": "invalidated"}, {"forming": True, "bars_ago": 0}):
            short = self.old()
            m.mark_replaced([short, self.old(**dict({"side": "bullish", "bars_ago": 20}, **kw))])
            self.assertNotIn("replaced_by", short, kw)

    def test_row_loses_only_the_dropped_timeframe(self):
        base = {"pair": "X/USDT:USDT", "base": "X", "current_price": 1.0, "weekly_volume": 1.0,
                "regime": "WITH TREND"}
        dead4h = self.old(status="invalidated", **base)                             # 116h, No
        live1h = self.old(tf="1h", bars_ago=100, **base)                            # 100h, Not yet
        kept = [s for s in (dead4h, live1h) if not m.old_and_dead(s)]
        rows = m.build_rows(kept)
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["tfs"], rows[0]["primary_tf"], rows[0]["entry"]["verdict"]), (["1h"], "1h", "wait"))
        self.assertEqual(m.build_rows([s for s in (dead4h,) if not m.old_and_dead(s)]), [])
        ran4h = self.old(status="ran", r_reached=1.5, **base)                       # 116h, Maybe valid: stays, Not yet leads
        row = m.build_rows([s for s in (ran4h, live1h) if not m.old_and_dead(s)])[0]
        self.assertEqual((row["tfs"], row["primary_tf"], row["verdicts"]["4h"]["verdict"]), (["4h", "1h"], "1h", "maybe"))


class BriefMeta(unittest.TestCase):
    NOW = m.datetime.datetime(2026, 11, 20, 12, 0, tzinfo=m.datetime.timezone.utc)
    MS = int(NOW.timestamp() * 1000)

    def btc(self, rsi):
        import pandas as pd
        return pd.DataFrame({"rsi": [50.0, rsi], "close": [100.0, 110.0], "ema200": [100.0, 100.0]})

    def test_btc_is_the_last_completed_bar(self):
        d = m.brief_meta(self.btc(60.0), (None, None), self.NOW)
        self.assertEqual(d["btc"], {"state": "BULL", "rsi": 60.0, "close": 110.0, "ema200": 100.0})
        self.assertEqual(m.brief_meta(self.btc(50.0), (None, None), self.NOW)["btc"]["state"], "CHOP")

    def test_calendar_entries_become_absolute_times(self):
        d = m.brief_meta(None, ((6.0, "CPI m/m"), (-0.5, "BOJ Policy Rate")), self.NOW)
        self.assertEqual(d, {"btc": None,
                             "blocker": {"ts_ms": self.MS + 6 * 3_600_000, "title": "CPI m/m"},
                             "macro": {"ts_ms": self.MS - 1_800_000, "title": "BOJ Policy Rate"}})
        json.dumps(d)   # saved with the state

    def test_nothing_due_is_null_and_no_calendar_leaves_the_keys_out(self):
        self.assertEqual(m.brief_meta(None, (None, None), self.NOW),
                         {"btc": None, "blocker": None, "macro": None})
        self.assertEqual(m.brief_meta(None, None, self.NOW), {"btc": None})


class Chart(unittest.TestCase):
    KEY = "ENS/USDT:USDT|bullish|1h"

    def setUp(self):
        s = m.signals_for_tf(wave_df(LONG), "1h", m.STRICTNESS["balanced"],
                             100.5, "ENS/USDT:USDT", 9e7)[0]
        self.hit = (s.pop("_df"), s.pop("_d"), s)

    def test_render_is_a_png(self):
        self.assertEqual(m.render_chart(*self.hit)[:4], b"\x89PNG")

    # A support line whose first touch (bar 20) is left of the chart's window (it starts at bar 50).
    PAT = {"kind": "support", "side": "bearish", "state": "broke out", "sub": None, "lines": [(20, 99.0, 101, 97.0)],
           "anchors": (20, 80), "touches": [(20, 99.0), (55, 98.1), (80, 97.5)], "pole": None,
           "break_level": 97.0, "stop_ref": None, "captured_bar": 101}

    def test_now_view_draws_the_pattern_without_moving_the_chart(self):
        for narrow in (False, True):
            plain = m.chart_figure(*self.hit, narrow=narrow, view="now")
            both = m.chart_figure(*self.hit, narrow=narrow, view="now", pat=self.PAT)
            ax0, ax1 = plain.axes[0], both.axes[0]
            self.assertEqual(ax1.get_xlim(), ax0.get_xlim())
            self.assertEqual(ax1.get_ylim(), ax0.get_ylim())
            violet = [l for l in ax1.lines if l.get_color() == m.CHART_PAT or l.get_markeredgecolor() == m.CHART_PAT]
            self.assertEqual(len(violet), len(ax1.lines) - len(ax0.lines))
            self.assertGreaterEqual(len(violet), 2)              # the line and its rings
            self.assertEqual(len(both.axes[1].lines), len(plain.axes[1].lines))   # nothing on the MACD panel
            self.assertIn("violet: diagonal support, broke out", both.axes[1].get_xlabel())
            self.assertEqual([t.get_text() for t in ax1.texts], [t.get_text() for t in ax0.texts])   # no Break / Stop labels added

    def test_a_divergence_adds_the_macd_panel_to_the_pattern_chart(self):
        df, d, sig = self.hit
        late = dict(self.PAT, lines=[(70, 99.0, 101, 97.0)], touches=[(70, 99.0), (80, 98.4), (90, 97.7)])
        for pat, first in ((self.PAT, 5), (late, d["a_start"] - 10)):       # the window reaches back to wave A
            self.assertEqual(m.pattern_span(pat, [(d, sig)]), (first, 102))  # and still ends on the capture candle
        self.assertEqual(m.pattern_span(late), (55, 102))
        for narrow in (False, True):
            fig = m.pattern_figure(df, late, "ENS", "1h", narrow, divs=[(d, sig)])
            self.assertEqual(len(fig.axes), 2)
            ax, am = fig.axes
            amber = m.CHART_HUES[2]
            self.assertTrue([l for l in ax.lines if l.get_color() == m.CHART_PAT])      # the pattern is violet here
            self.assertEqual(len([l for l in ax.lines if l.get_color() == amber]), 1)   # A to B on price
            self.assertEqual(len([l for l in am.lines if l.get_color() == amber]), 1)   # and on MACD
            title = ax.get_title() + (fig._suptitle.get_text() if fig._suptitle else "")
            self.assertIn("diagonal support, broke out, bullish divergence A to B", title.replace("\n", " "))
            if narrow:                                           # a phone's width holds about 40 characters of title
                self.assertLessEqual(max(map(len, title.split("\n"))), 40, title)
            self.assertIn("captured", title)
            texts = " ".join(self.all_text(fig))
            for word in ("Entry", "1R", "2R", "3R", "Now", "grade"):
                self.assertNotIn(word, texts)
            self.assertEqual(m.render_pattern(df, late, "ENS", "1h", narrow, divs=[(d, sig)])[:4], b"\x89PNG")

    def test_without_a_divergence_the_pattern_chart_is_todays(self):
        df, d, sig = self.hit
        for divs in ((), [(dict(d, signal_bar=102), sig)]):                 # none, or one whose signal bar is after the capture candle
            fig = m.pattern_figure(df, self.PAT, "ENS", "1h", divs=divs)
            self.assertEqual(len(fig.axes), 1)
            self.assertFalse([l for l in fig.axes[0].lines if l.get_color() == m.CHART_PAT])
            self.assertNotIn("divergence", fig.axes[0].get_title())

    def test_signal_view_ignores_the_pattern(self):
        a = m.chart_figure(*self.hit, view="signal", pat=self.PAT)
        b = m.chart_figure(*self.hit, view="signal")
        self.assertEqual(len(a.axes[0].lines), len(b.axes[0].lines))
        self.assertNotIn("violet", a.axes[1].get_xlabel())

    def test_signal_carries_its_score_parts(self):
        sig = self.hit[2]
        self.assertEqual(len(sig["score_parts"]), 10)
        json.dumps(sig["score_parts"])       # plain numbers and booleans: saved with the row

    def tiny(self):
        """The fixture with MACD values around 1e-5, where %g switches to an exponent."""
        df, d, sig = self.hit
        df = df.copy()
        df[["macd", "signal"]] *= 1e-5
        return df, dict(d, a_macd=d["a_macd"] * 1e-5, b_macd=d["b_macd"] * 1e-5), sig

    def all_text(self, fig):
        from matplotlib.backends.backend_agg import FigureCanvasAgg
        from matplotlib.text import Text
        FigureCanvasAgg(fig)
        fig.canvas.draw()
        return [t.get_text() for t in fig.findobj(Text) if t.get_text().strip() and t.get_visible()]

    def test_no_scientific_notation_anywhere_on_the_chart(self):
        for hit, narrow in [(h, n) for h in (self.hit, self.tiny()) for n in (False, True)]:
            texts = self.all_text(m.chart_figure(*hit, narrow=narrow))
            self.assertEqual([t for t in texts if re.search(r"\de[-+]?\d|1e|\u00d710", t)], [], texts)
        self.assertTrue(any("0.0000198" in t for t in self.all_text(m.chart_figure(*self.tiny()))))

    def test_x_axis_is_12_hour_philippine_time_and_labels_never_touch(self):
        from matplotlib.backends.backend_agg import FigureCanvasAgg
        for narrow in (False, True):
            fig = m.chart_figure(*self.hit, narrow=narrow)
            FigureCanvasAgg(fig)
            fig.canvas.draw()
            r, ax = fig.canvas.get_renderer(), fig.axes[1]
            labels = [t for t in ax.get_xticklabels() if t.get_text()]
            self.assertGreaterEqual(len(labels), 3)
            for t in labels:
                self.assertRegex(t.get_text(), r"^[A-Z][a-z]{2} \d{1,2}\n(1[0-2]|[1-9]):[0-5]\d (AM|PM)$")
            boxes = [t.get_window_extent(r) for t in labels]
            for a, b in zip(boxes, boxes[1:]):
                self.assertGreater(b.x0 - a.x1, 4, (narrow, [t.get_text() for t in labels]))
            # the frame is indexed in UTC: every tick is one of its bars, eight hours on
            self.assertLessEqual({t.get_text() for t in labels}, {m.pht_tick(ts) for ts in self.hit[0].index})
        self.assertEqual([m.pht_tick(m.pd.Timestamp(t)) for t in ("2026-11-21 05:00", "2026-11-20 16:30",
                                                                 "2026-11-20 20:05")],
                         ["Nov 21\n1:00 PM", "Nov 21\n12:30 AM", "Nov 21\n4:05 AM"])

    def test_macd_lines_are_named_in_words_not_by_a_legend_over_them(self):
        for narrow in (False, True):
            fig = m.chart_figure(*self.hit, narrow=narrow)
            self.assertTrue(all(ax.get_legend() is None for ax in fig.axes))
            self.assertIn("MACD", fig.axes[1].get_xlabel())
            self.assertIn("PHT", fig.axes[1].get_xlabel())

    def test_level_labels_keep_plain_digits(self):
        self.assertEqual([m._plain(v) for v in (65432.1, 1.25, 0.0000098)],
                         ["65432.1", "1.25", "0.0000098"])

    def test_level_labels_are_nudged_apart_in_their_own_order(self):
        self.assertEqual(m.spread_labels([100.0, 100.2, 109.0], 2.0), [100.0, 102.0, 109.0])
        self.assertEqual(m.spread_labels([109.0, 100.2, 100.0], 2.0), [109.0, 102.0, 100.0])
        ys = sorted(m.spread_labels([1.0, 1.0, 1.0, 1.0, 1.0], 0.5))
        self.assertTrue(all(b - a >= 0.5 for a, b in zip(ys, ys[1:])), ys)
        self.assertEqual(m.spread_labels([5.0, 1.0, 9.0], 2.0), [5.0, 1.0, 9.0])   # nothing collides

    def boxes(self, hit, narrow=False, view="signal"):
        """Per panel: the A / B value labels, the right-hand level labels, and the
        A-to-B line, all in pixels as the PNG is drawn."""
        from matplotlib.backends.backend_agg import FigureCanvasAgg
        fig = m.chart_figure(*hit, narrow=narrow, view=view, forming=view == "now")
        FigureCanvasAgg(fig)
        fig.canvas.draw()
        r = fig.canvas.get_renderer()
        out = []
        for ax in fig.axes:
            ab = [t.get_window_extent(r) for t in ax.texts if t.get_text().split(" ")[0] in ("A", "B")]
            lv = [t.get_window_extent(r) for t in ax.texts if t.get_text().split(" ")[0] not in ("A", "B", "signal")]
            seg = next(l for l in ax.lines if l.get_marker() == "o" and len(l.get_xdata()) == 2)
            out.append((ab, lv, ax.transData.transform(seg.get_xydata()), ax.get_window_extent(r)))
        return fig, out

    def variants(self):
        """The fixture as found, its bearish mirror, and each with B squeezed up against A,
        with B right before the signal bar, and at a sub-cent price (long labels)."""
        s = m.signals_for_tf(wave_df(LONG, side="bearish"), "1h", m.STRICTNESS["balanced"],
                             99.5, "ENS/USDT:USDT", 9e7)[0]
        for df, d, sig in (self.hit, (s.pop("_df"), s.pop("_d"), s)):
            yield df, d, sig
            yield df, dict(d, b_p=d["a_p"] + 2, b_m=d["a_m"] + 2), sig
            yield df, dict(d, b_p=d["signal_bar"] - 1, b_m=d["signal_bar"] - 1), sig
            yield df, dict(d, a_price=d["a_price"] * 1e-7, b_price=d["b_price"] * 1e-7), sig

    def test_a_and_b_labels_touch_neither_each_other_nor_their_line(self):
        for hit, narrow, view in [(h, n, v) for h in self.variants() for n in (False, True) for v in ("signal", "now")]:
            for ab, _, ((x0, y0), (x1, y1)), panel in self.boxes(hit, narrow, view)[1]:
                self.assertEqual(len(ab), 2)
                for b in ab:      # inside the panel: not over the axis ticks, not over the level labels
                    self.assertTrue(panel.x0 <= b.x0 and b.x1 <= panel.x1 and panel.y0 <= b.y0 and b.y1 <= panel.y1,
                                    (hit[1]["side"], b, panel))
                self.assertFalse(ab[0].overlaps(ab[1]), (hit[1]["side"], ab))
                for k in range(101):
                    pt = (x0 + (x1 - x0) * k / 100, y0 + (y1 - y0) * k / 100)
                    self.assertFalse(any(b.contains(*pt) for b in ab), (hit[1]["side"], pt))

    def test_level_labels_do_not_overlap_on_the_drawn_chart(self):
        for hit, narrow, view in [(h, n, v) for h in self.variants() for n in (False, True) for v in ("signal", "now")]:
            lv = self.boxes(hit, narrow, view)[1][0][1]
            self.assertEqual(len(lv), 5 if view == "signal" else 6)      # the Now view adds the Now line
            if hit[1]["a_price"] < 1:      # the sub-cent variant only stretches the A / B labels
                continue
            for i, a in enumerate(lv):
                for b in lv[i + 1:]:
                    self.assertFalse(a.overlaps(b), (a, b))

    def test_chart_text_reads_at_12px_in_the_opened_row(self):
        # the chart spans the opened row: 958px wide on a 1280px window, and is never stretched
        from matplotlib.text import Text
        # ... and the phone render is drawn 344px wide on a 420px screen
        for narrow, shown in ((False, 958), (True, 344)):
            fig = self.boxes(self.hit, narrow)[0]
            self.assertGreaterEqual(fig.get_figwidth() * fig.dpi, shown)
            sizes = [t.get_fontsize() for t in fig.findobj(Text) if t.get_text().strip() and t.get_visible()]
            self.assertGreaterEqual(min(sizes) / 72 * shown / fig.get_figwidth(), 12, (narrow, sorted(set(sizes))))

    def test_phone_chart_keeps_the_a_and_b_values_in_the_panel_titles(self):
        fig = m.chart_figure(*self.hit, narrow=True)
        titles = [ax.get_title(loc="left") for ax in fig.axes]
        d = self.hit[1]
        self.assertIn("A %s" % m._plain(m.px(d["a_price"])), titles[0])
        self.assertIn("B %s" % m._plain(m.px(d["b_price"])), titles[0])
        self.assertIn("A %.3g" % d["a_macd"], titles[1])
        self.assertIn("B %.3g" % d["b_macd"], titles[1])

    # ── the two views ──
    def candles(self, fig):
        """(x, low end, high end) of every candle body drawn on the price panel, left to right."""
        segs = [s for c in fig.axes[0].collections for s in c.get_segments()]
        bodies = {}
        for (x0, y0), (x1, y1) in segs:
            if x0 == x1:
                bodies.setdefault(round(x0), []).append((min(y0, y1), max(y0, y1)))
        return sorted(bodies.items())

    def grown(self, extra=15):
        """The fixture's frame with `extra` later bars, price drifting up from the signal close."""
        df, d, sig = self.hit
        more = df.iloc[-extra:].copy()
        more.index = m.pd.date_range(df.index[-1] + m.pd.Timedelta(hours=1), periods=extra, freq="1h")
        step = m.np.arange(1, extra + 1) * 0.2
        for c in ("open", "high", "low", "close"):
            more[c] = df[c].iloc[-1] + step
        return m.pd.concat([df, more])

    def test_signal_view_never_shows_a_bar_after_the_signal_bar(self):
        df, d, sig = self.hit
        for frame in (df, self.grown()):
            for narrow in (False, True):
                self.assertEqual(m.chart_span(d, len(frame), "signal", narrow)[1], d["signal_bar"] + 1)
                got = self.candles(m.chart_figure(frame, d, sig, narrow=narrow, view="signal"))
                last_x, _ = got[-1]
                start = d["signal_bar"] - last_x                    # the frame index of x = 0
                self.assertEqual([x for x, _ in got], list(range(last_x + 1)))      # every bar up to it, none after
                self.assertGreater(d["a_start"], start)             # wave A is in view
                bar = frame.iloc[d["signal_bar"]]
                self.assertIn((bar["low"], bar["high"]), got[-1][1])          # the last candle is the signal bar
                texts = [t.get_text() for ax in m.chart_figure(frame, d, sig, view="signal").axes for t in ax.texts]
                self.assertFalse([t for t in texts if t.startswith(("Now", "signal"))], texts)

    def test_now_view_runs_to_the_last_candle_and_marks_now_and_the_signal_bar(self):
        df, d, sig = self.hit
        frame = self.grown()
        for narrow in (False, True):
            fig = m.chart_figure(frame, d, sig, narrow=narrow, view="now", forming=True)
            got = self.candles(fig)
            self.assertEqual([x for x, _ in got], list(range(got[-1][0] + 1)))
            self.assertEqual(len(got) - len(self.candles(m.chart_figure(frame, d, sig, narrow=narrow, view="signal"))),
                             len(frame) - 1 - d["signal_bar"])       # the same start, plus every bar since
            last = frame.iloc[-1]
            self.assertIn((last["low"], last["high"]), got[-1][1])
            texts = [t.get_text() for ax in fig.axes for t in ax.texts]
            self.assertIn("signal", texts)
            now = [t for t in texts if t.startswith("Now")]
            self.assertEqual(len(now), 1)
            if not narrow:
                self.assertEqual(now[0], "Now " + m._plain(m.px(float(frame["close"].iloc[-1]))))
            # the still-forming candle is drawn faded and the MACD reaches it dashed
            self.assertTrue(any(c.get_alpha() is not None and c.get_alpha() < 1 for c in fig.axes[0].collections))
            self.assertTrue(any(l.get_linestyle() == "--" and len(l.get_xdata()) == 2 for l in fig.axes[1].lines))
            closed = m.chart_figure(frame, d, sig, narrow=narrow, view="now", forming=False)
            self.assertFalse(any(c.get_alpha() is not None and c.get_alpha() < 1 for c in closed.axes[0].collections))
            self.assertFalse(any(l.get_linestyle() == "--" and len(l.get_xdata()) == 2 for l in closed.axes[1].lines))

    def test_a_long_now_view_is_capped_but_keeps_a_b_and_the_signal_bar(self):
        d = self.hit[1]
        for narrow in (False, True):
            start, end = m.chart_span(d, 5000, "now", narrow)
            self.assertLessEqual(end - start, m.CHART_MAX_BARS[narrow])
            self.assertLess(start, d["a_start"])
            self.assertGreater(end, d["signal_bar"])
            self.assertEqual(m.chart_span(d, len(self.hit[0]), "now", narrow)[1], len(self.hit[0]))
        late = dict(d, a_start=100, a_p=120, a_m=120, b_p=380, b_m=380, signal_bar=395)     # a leg longer than the phone cap
        self.assertGreater(m.chart_span(late, 5000, "now", True)[1], 395)

    def test_the_chart_starts_five_bars_before_the_leg_low(self):
        d = dict(self.hit[1], l0=self.hit[1]["a_start"] - 40)
        self.assertEqual(m.chart_span(d, len(self.hit[0]), "signal", False)[0], d["l0"] - 5)
        self.assertEqual(m.chart_span(dict(d, l0=None), len(self.hit[0]), "signal", False)[0], d["a_start"] - 10)
        self.assertEqual(m.chart_span(dict(d, l0=0), len(self.hit[0]), "signal", False)[0], 0)

    def test_a_far_leg_low_never_pushes_the_phone_now_view_off_the_last_bar_or_past_the_cap(self):
        d = dict(self.hit[1], a_start=300, a_p=310, signal_bar=360, l0=170)
        start, end = m.chart_span(d, 372, "now", True)
        self.assertEqual(end, 372)
        self.assertLessEqual(end - start, 200)
        start, end = m.chart_span(d, 372, "signal", True)
        self.assertEqual(end, 361)
        self.assertLessEqual(end - start, 200)
        self.assertEqual(m.chart_span(d, 372, "signal", False)[0], 165)      # wide: room for l0 - 5

    def test_both_views_draw_a_dashed_leg_low_line_on_the_price_panel_only(self):
        frame, d, sig = self.hit
        sig = dict(sig, hl_ref={"price": 99.0, "ms": int(frame.index[d["a_start"] - 20].timestamp() * 1000)})
        d = dict(d, l0=d["a_start"] - 20)
        for view in ("signal", "now"):
            fig = m.chart_figure(frame, d, sig, view=view)
            texts = lambda ax: [t.get_text() for t in ax.texts]
            self.assertTrue(any(t.startswith("leg low") for t in texts(fig.axes[0])))
            self.assertFalse(any(t.startswith("leg low") for t in texts(fig.axes[1])))
            self.assertTrue(any(l.get_linestyle() == "--" and list(l.get_ydata()) == [99.0, 99.0]
                                for l in fig.axes[0].lines))
        bear = m.chart_figure(frame, dict(d, side="bearish"), sig)
        self.assertTrue(any(t.get_text().startswith("leg high") for t in bear.axes[0].texts))


class ChartData(unittest.TestCase):
    """Charts are drawn on demand from candles fetched then. The exchange is mocked: no network."""
    Q = {"pair": "ENS/USDT:USDT", "side": "bullish", "tf": "1h"}
    OHLCV = ["open", "high", "low", "close", "volume"]

    def setUp(self):
        self.df = wave_df(LONG)
        s = m.signals_for_tf(self.df, "1h", m.STRICTNESS["balanced"], 100.5, "ENS/USDT:USDT", 9e7)[0]
        s.pop("_df")
        self.d, self.sig = s.pop("_d"), s
        row = m.build_rows([dict(s)])[0]
        row.update(exchange="binance", venue_tags=[])
        m._state.update({"results": [row], "ts": None, "meta": {}})
        self.frame, self.calls, self.fail = self.df[self.OHLCV], [], None
        self._fetch, m._fetch_frame = m._fetch_frame, self.fetch
        m._frames.clear()
        self.c = m.app.test_client()

    def tearDown(self):
        m._fetch_frame = self._fetch
        m._frames.clear()
        m._state.update({"results": [], "ts": None, "meta": {}})

    def fetch(self, exid, pair, tf):
        self.calls.append((exid, pair, tf))
        if self.fail:
            raise m.ChartError(self.fail)
        return self.frame

    def later(self, extra, **cols):
        """`extra` bars after the fixture's last, flat at 100.5 unless a column is given per bar."""
        idx = m.pd.date_range(self.df.index[-1] + m.pd.Timedelta(hours=1), periods=extra, freq="1h")
        more = m.pd.DataFrame({"open": 100.5, "high": 101.0, "low": 100.0, "close": 100.5, "volume": 1.0}, index=idx)
        for k, v in cols.items():
            more[k] = v
        return m.pd.concat([self.df[self.OHLCV], more])

    def pattern(self, first=20, mid=55, late=80):
        """A saved support line on the fixture's coin and timeframe, as pattern_row() saves one."""
        ms = lambda i: int(self.df.index[i].timestamp() * 1000)
        last = len(self.df) - 1
        return {"id": 0, "pair": "ENS/USDT:USDT", "exchange": "binance", "tf": "1h", "kind": "support", "sub": None,
                "side": "bearish", "state": "broke out", "name": "Diagonal support", "n_touches": 3,
                "captured": ms(last) + 3600_000, "now": {"break_ms": ms(last) + 3600_000},
                "geom": {"lines": [[ms(first), 99.0, ms(last), 97.0]], "anchors": [ms(first), ms(late)],
                         "touches": [[ms(first), 99.0], [ms(mid), 98.1], [ms(late), 97.5]], "pole": None,
                         "break_level": 97.0, "at": ms(last)}}

    def m15_frame(self, gaps):
        """Completed 15m candles whose MACD-signal gaps are `gaps`, then a forming one."""
        now = m.pd.Timestamp.now(tz="UTC").floor("15min").tz_localize(None)
        idx = m.pd.date_range(end=now, periods=len(gaps), freq="15min")
        return m.pd.DataFrame({"open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0, "volume": 1.0,
                               "macd": gaps, "signal": 0.0}, index=idx)

    def with_gaps(self, gaps):
        self.frame = self.m15_frame(gaps)
        wi, m.with_indicators = m.with_indicators, lambda d: d
        self.addCleanup(setattr, m, "with_indicators", wi)

    Q15 = {"pair": "ENS/USDT:USDT", "side": "bullish", "exchange": "binance"}

    def test_m15_route_reads_completed_15m_candles(self):
        self.with_gaps([-10, -8, -6, 5])                    # forming candle alone would be "on"
        r = self.c.get("/m15", query_string=self.Q15)
        self.assertEqual((r.status_code, r.get_json()["state"]), (200, "almost"))
        self.assertIsInstance(r.get_json()["as_of"], int)
        self.assertEqual(self.calls, [("binance", "ENS/USDT:USDT", "15m")])

    def test_m15_route_refuses_a_row_not_in_the_last_scan(self):
        for bad in (dict(side="bearish"), dict(exchange="okx"), dict(pair="X/USDT:USDT")):
            r = self.c.get("/m15", query_string=dict(self.Q15, **bad))
            self.assertEqual((r.status_code, "error" in r.get_json()), (404, True), bad)
        self.assertEqual(self.calls, [])

    def test_m15_route_answers_for_a_watch_row(self):
        m._state["results"] = [{"pair": "ENS/USDT:USDT", "side": "bullish", "exchange": "binance",
                                "kind": "watch", "signals": {}}]
        self.with_gaps([-5, -4, 1, 2])
        self.assertEqual(self.c.get("/m15", query_string=self.Q15).get_json()["state"], "on")

    def test_m15_route_502_on_a_chart_error_and_null_when_too_short(self):
        self.with_gaps([-5, -4, 1])
        self.assertIsNone(self.c.get("/m15", query_string=self.Q15).get_json()["state"])   # 2 completed rows
        self.fail = "no candles"
        self.assertEqual(self.c.get("/m15", query_string=dict(self.Q15)).status_code, 200)  # reused within 60 s
        m._frames.clear()
        self.assertEqual(self.c.get("/m15", query_string=self.Q15).status_code, 502)

    def test_the_now_chart_draws_the_rows_pattern_and_never_fails_over_it(self):
        row = self.pattern()
        m._state["patterns"] = [row]
        try:
            get = lambda **x: self.c.get("/chart", query_string=dict(self.Q, view="now", **x))
            plain, both = get(), get(pat=0, pcap=row["captured"])
            self.assertEqual((both.status_code, both.data[:4]), (200, b"\x89PNG"))
            self.assertNotEqual(both.data, plain.data)                       # the pattern is on it
            for stale in (dict(pat=99, pcap=row["captured"]), dict(pat=0, pcap=row["captured"] + 1), dict(pat="x", pcap=1),
                          dict(pat=0)):
                r = get(**stale)
                self.assertEqual((r.status_code, r.data), (200, plain.data), stale)
            self.assertEqual(self.c.get("/chart", query_string=dict(self.Q, view="signal", pat=0, pcap=row["captured"])).data,
                             self.c.get("/chart", query_string=dict(self.Q, view="signal")).data)
            m._state["patterns"] = [dict(row, tf="4h")]                      # another timeframe's pattern is not drawn
            self.assertEqual(get(pat=0, pcap=row["captured"]).data, plain.data)
            m._state["patterns"] = [dict(row, exchange="okx")]
            self.assertEqual(get(pat=0, pcap=row["captured"]).data, plain.data)
            m._state["patterns"] = [row]
            self.frame = self.frame.iloc[30:]                                # the fresh candles start after its first touch
            m._frames.clear()
            r = get(pat=0, pcap=row["captured"])
            self.assertEqual((r.status_code, r.data[:4]), (200, b"\x89PNG"))
        finally:
            m._state["patterns"] = []

    def test_the_pattern_chart_draws_the_coins_divergence_and_never_fails_over_it(self):
        row = self.pattern(85, 90, 95)
        q = {k: row[k] for k in ("id", "pair", "tf", "kind", "captured")}
        scan = m._state["results"]
        m._state["patterns"] = [row]
        try:
            both = self.c.get("/pattern_chart", query_string=q)
            self.assertEqual((both.status_code, both.data[:4]), (200, b"\x89PNG"))
            m._state["results"] = []
            plain = self.c.get("/pattern_chart", query_string=q)
            self.assertNotEqual(both.data, plain.data)                       # the divergence is on it
            m._state["results"] = [dict(scan[0], exchange="okx")]            # another exchange's row is not this coin's
            self.assertEqual(self.c.get("/pattern_chart", query_string=q).data, plain.data)
            m._state["results"] = [scan[0], dict(scan[0], side="bearish")]   # both sides have a signal on this timeframe
            r = self.c.get("/pattern_chart", query_string=q)
            self.assertEqual((r.status_code, r.data[:4]), (200, b"\x89PNG"))
            m._state["results"] = []
            self.frame = self.frame.iloc[70:]                                # wave A is no longer in the fresh candles
            m._frames.clear()
            cut = self.c.get("/pattern_chart", query_string=q)
            m._state["results"] = scan
            r = self.c.get("/pattern_chart", query_string=q)
            self.assertEqual((r.status_code, r.data), (200, cut.data))       # drawn without it
        finally:
            m._state["patterns"] = []

    # ── the same charts as numbers, for the interactive view ──
    def pat_q(self, row):
        return {k: row[k] for k in ("id", "pair", "tf", "kind", "captured")}

    def test_chart_data_holds_every_candle_and_the_marked_bars(self):
        self.frame = self.later(5)
        r = self.c.get("/chart_data", query_string=self.Q)
        self.assertEqual(r.status_code, 200)
        self.assertNotIn(b"NaN", r.data)                 # a browser's JSON.parse refuses it
        j, df = r.get_json(), m.fresh_frame("binance", "ENS/USDT:USDT", "1h")[0]
        self.assertEqual((len(j["bars"]), j["step"], j["end"], j["forming"]), (len(df), 3600, self.d["signal_bar"], False))
        last = df.iloc[-1]
        self.assertEqual(j["bars"][-1][:5], [int(df.index[-1].timestamp())] + [float(last[k]) for k in self.OHLCV[:4]])
        self.assertAlmostEqual(j["bars"][-1][5], float(last["macd"]), places=5)
        self.assertAlmostEqual(j["bars"][-1][6], float(last["signal"]), places=5)
        s, d, (ab,) = self.sig, self.d, j["divs"]
        self.assertEqual((ab["side"], ab["price"], ab["macd"]),
                         ("bullish", [[d["a_p"], s["pivot1_price"]], [d["b_p"], s["pivot2_price"]]],
                          [[d["a_m"], s["pivot1_macd"]], [d["b_m"], s["pivot2_macd"]]]))
        self.assertEqual(ab["crosses"], [list(c) for c in d["crosses"]])
        t = s["targets"]
        self.assertEqual(j["levels"], [["entry", "Entry", s["entry_ref_price"]], ["stop", "Stop", s["stop_price"]],
                                       ["target", "1R", t["1r"]], ["target", "2R", t["2r"]], ["target", "3R", t["3r"]]])
        self.assertIsNone(j["pattern"])
        self.assertEqual(self.calls, [("binance", "ENS/USDT:USDT", "1h")])        # one fetch, shared with the other routes

    def test_chart_data_opens_60_to_80_bars_before_wave_a(self):
        self.assertTrue(60 <= m.CHART_CONTEXT <= 80)
        self.assertEqual(self.c.get("/chart_data", query_string=self.Q).get_json()["from"], 0)    # history shorter than that
        old = self.df[self.OHLCV]
        idx = m.pd.date_range(end=old.index[0] - m.pd.Timedelta(hours=1), periods=100, freq="1h")
        self.frame = m.pd.concat([m.pd.DataFrame(100.0, index=idx, columns=self.OHLCV), old])
        m._frames.clear()
        self.assertEqual(self.c.get("/chart_data", query_string=self.Q).get_json()["from"],
                         100 + self.d["a_start"] - m.CHART_CONTEXT)

    def test_chart_data_carries_the_leg_low_and_the_open_candle(self):
        ref = {"price": 90.0, "ms": int(self.df.index[30].timestamp() * 1000)}
        m._state["results"][0]["signals"]["1h"]["hl_ref"] = ref
        now = m.pd.Timestamp.now(tz="UTC").floor("h").tz_localize(None)
        shift = now - self.df.index[-1]                  # the fixture moved so that its last bar is open now
        self.frame = self.frame.set_axis(self.frame.index + shift)
        sig = m._state["results"][0]["signals"]["1h"]
        by, was = int(shift.total_seconds() * 1000), dict(sig)
        for k in ("a_start_ms", "a_ms", "a_m_ms", "b_ms", "b_m_ms", "signal_ms"):
            sig[k] += by
        sig["hl_ref"] = dict(ref, ms=ref["ms"] + by)
        try:
            j = self.c.get("/chart_data", query_string=self.Q).get_json()
            self.assertEqual((j["leg"], j["forming"]), ([30, 90.0], True))
        finally:
            sig.update(was)

    def test_chart_data_draws_the_rows_pattern_and_never_fails_over_it(self):
        row = self.pattern()
        m._state["patterns"] = [row]
        try:
            j = self.c.get("/chart_data", query_string=dict(self.Q, pat=0, pcap=row["captured"])).get_json()
            last = len(self.df) - 1
            self.assertEqual(j["pattern"]["title"], "diagonal support, broke out")
            (a, p, b, q, c, z), = j["pattern"]["lines"]
            self.assertEqual((a, p, b, c), (20, 99.0, last, last + 8))           # dashed 8 candles on
            self.assertAlmostEqual(q, 97.0)
            self.assertAlmostEqual(z, 97.0 - 8 * 2.0 / (last - 20))
            self.assertEqual(j["pattern"]["touches"], [[20, 99.0], [55, 98.1], [80, 97.5]])
            r = self.c.get("/chart_data", query_string=dict(self.Q, pat=99, pcap=1))
            self.assertEqual((r.status_code, r.get_json()["pattern"]), (200, None))
        finally:
            m._state["patterns"] = []

    def test_pattern_chart_data_runs_past_the_capture_candle(self):
        row = self.pattern(85, 90, 95)
        m._state["patterns"], self.frame = [row], self.later(6)
        try:
            j = self.c.get("/pattern_chart_data", query_string=self.pat_q(row)).get_json()
            cap = len(self.df) - 1
            self.assertEqual((j["end"], len(j["bars"])), (cap, cap + 7))         # the bars after the capture are there to show
            self.assertEqual(j["levels"], [["break", "Break", 97.0]])            # context only: no entry, stop or target
            self.assertEqual([x["side"] for x in j["divs"]], ["bullish"])
            self.assertEqual(j["from"], max(0, self.d["a_start"] - m.CHART_CONTEXT))        # wave A comes before the first touch
            m._state["results"] = []
            j = self.c.get("/pattern_chart_data", query_string=self.pat_q(row)).get_json()
            self.assertEqual((j["divs"], j["from"]), ([], 85 - m.CHART_CONTEXT))
        finally:
            m._state["patterns"] = []

    def test_pattern_data_shapes_flag_pole_and_two_sided_levels(self):
        from tests.test_patterns import flag_df
        flag = [p for p in m.detect_patterns(flag_df(FLAG)) if p["kind"] == "flag"][0]
        got = m.pattern_data(flag)
        self.assertEqual(got["pole"], flag["pole"])
        self.assertEqual(m.first_bar(flag), flag["pole"][0])                     # the context counts from the pole's start
        tri = [p for p in m.detect_patterns(zigzag_df(TRIANGLE)) if p["kind"] == "triangle"][0]
        self.assertEqual([l[:2] for l in m.pattern_levels(tri)], [["up", "Up"], ["down", "Down"]])
        self.assertEqual(m.first_bar(tri), tri["touches"][0][0])
        apex = m.apex_bar(tri["lines"])
        for line in m.pattern_data(tri)["lines"]:
            self.assertLessEqual(line[4], max(apex, line[2]))                    # no line runs past the apex
            self.assertTrue(all(isinstance(line[k], int) for k in (0, 2, 4)))    # bars, so each has a time on the axis
        json.dumps([got, m.pattern_data(tri), m.pattern_levels(tri)])

    def test_the_data_routes_fail_like_the_image_routes(self):
        row = self.pattern()
        m._state["patterns"] = [row]
        try:
            gone = [("/chart_data", dict(self.Q, tf="4h")), ("/pattern_chart_data", dict(self.pat_q(row), captured=1)),
                    ("/pattern_chart_data", dict(self.pat_q(row), id="x"))]
            for path, q in gone:
                r = self.c.get(path, query_string=q)
                self.assertEqual((r.status_code, "error" in r.get_json()), (404, True), (path, q))
            self.fail = "no candles"
            for path, q in (("/chart_data", self.Q), ("/pattern_chart_data", self.pat_q(row))):
                r = self.c.get(path, query_string=q)
                self.assertEqual((r.status_code, r.get_json()), (502, {"error": "no candles"}), path)
        finally:
            m._state["patterns"] = []

    # ── saved times -> bars of a fresh frame ──
    def test_the_saved_signal_carries_the_time_of_every_bar_the_chart_marks(self):
        ms = lambda i: int(self.df.index[i].timestamp() * 1000)
        d, s = self.d, self.sig
        self.assertEqual([s[k] for k in ("a_start_ms", "a_ms", "a_m_ms", "b_ms", "b_m_ms", "signal_ms")],
                         [ms(d[k]) for k in ("a_start", "a_p", "a_m", "b_p", "b_m", "signal_bar")])
        self.assertEqual(s["cross_ms"], [[ms(b), k] for b, k in d["crosses"]])
        json.dumps(s)

    def test_bars_are_placed_by_time_on_the_same_frame_and_on_one_that_has_grown(self):
        keys = ("a_start", "a_p", "a_m", "b_p", "b_m", "signal_bar")
        got = m.place_signal(self.df, self.sig)
        self.assertEqual([got[k] for k in keys], [self.d[k] for k in keys])
        self.assertEqual(got["crosses"], [tuple(c) for c in self.d["crosses"]])
        self.assertEqual((got["side"], got["a_price"], got["b_macd"]),
                         ("bullish", self.sig["pivot1_price"], self.sig["pivot2_macd"]))
        grown = self.later(40).iloc[25:]             # 25 old bars gone, 40 new ones: every index moves
        moved = m.place_signal(grown, self.sig)
        self.assertEqual([moved[k] for k in keys], [self.d[k] - 25 for k in keys])
        self.assertEqual(grown.index[moved["signal_bar"]], self.df.index[self.d["signal_bar"]])

    def test_a_time_missing_from_the_fresh_frame_is_an_error_not_a_marker_on_the_wrong_bar(self):
        for drop, name in ((self.d["b_p"], "B"), (self.d["signal_bar"], "signal bar"), (self.d["a_p"], "A")):
            with self.assertRaises(m.ChartError) as e:
                m.place_signal(self.df.drop(self.df.index[drop]), self.sig)
            self.assertIn(name, str(e.exception))
            self.assertIn("PHT", str(e.exception))
        with self.assertRaises(m.ChartError):        # history that no longer reaches back to wave A
            m.place_signal(self.df.iloc[self.d["a_p"] + 1:], self.sig)

    def test_the_leg_low_bar_is_found_by_time_and_never_raises(self):
        ms = lambda i: int(self.df.index[i].timestamp() * 1000)
        ref = lambda t: dict(self.sig, hl_ref={"price": 90.0, "ms": t})
        self.assertEqual(m.place_signal(self.df, ref(ms(30)))["l0"], 30)
        self.assertEqual(m.place_signal(self.df, ref(ms(30) + 1_800_000))["l0"], 30)     # between bars: the bar at or before
        self.assertIsNone(m.place_signal(self.df, dict(self.sig, hl_ref=None))["l0"])
        old = ref(ms(0) - 3_600_000 * 50)
        d = m.place_signal(self.df, old)
        self.assertEqual(d["l0"], 0)
        m.render_chart(self.df, d, old)          # older than the candles: no error

    # ── facts since the signal ──
    def facts(self, frame, forming=False, sig=None, side="bullish"):
        sig = sig or self.sig
        return m.chart_facts(frame, m.place_signal(frame, sig), sig, forming, 1234)

    def test_facts_quiet_since_the_signal(self):
        f = self.facts(self.later(5))
        self.assertEqual((f["as_of_ms"], f["forming"], f["stop_touched"], f["stop_ms"], f["bars_since"]),
                         (1234, False, False, None, 5 + len(self.df) - 1 - self.d["signal_bar"]))
        self.assertEqual(f["last"], 100.5)
        self.assertAlmostEqual(f["chg_pct"], round((100.5 / self.sig["signal_price"] - 1) * 100, 2))
        self.assertEqual(f["closed"]["stop_touched"], False)
        json.dumps(f)

    def test_facts_stop_touched_and_r_reached_bullish(self):
        s = self.sig
        risk = abs(s["targets"]["1r"] - s["entry_ref_price"])
        hi = [101.0, s["entry_ref_price"] + 1.5 * risk, 101.0, 101.0]
        lo = [100.0, 100.0, s["stop_price"] - 0.1, 100.0]
        frame = self.later(4, high=hi, low=lo)
        f = self.facts(frame)
        self.assertTrue(f["stop_touched"])
        self.assertEqual(f["stop_ms"], int(frame.index[-2].timestamp() * 1000))
        self.assertFalse(f["stop_on_live"])
        self.assertAlmostEqual(f["best_r"], 1.5, places=2)
        self.assertEqual((f["high"], f["low"]), (m.px(max(hi)), m.px(min(lo))))
        self.assertAlmostEqual(f["chg_r"], round((100.5 - s["entry_ref_price"]) / risk, 2))

    def test_facts_keep_the_forming_candle_apart_from_completed_bars(self):
        s = self.sig
        frame = self.later(3, low=[100.0, 100.0, s["stop_price"] - 0.1])      # only the open candle is through the stop
        f = self.facts(frame, forming=True)
        self.assertEqual((f["forming"], f["stop_touched"], f["stop_on_live"], f["closed"]["stop_touched"]),
                         (True, True, True, False))
        self.assertEqual(f["closed"]["bars"], f["bars_since"])
        self.assertEqual(self.facts(frame, forming=False)["closed"]["stop_touched"], True)
        only = self.df[self.OHLCV].iloc[:self.d["signal_bar"] + 1]              # the signal bar is the open candle
        f = self.facts(only, forming=True)
        self.assertEqual((f["bars_since"], f["stop_touched"], f["best_r"], f["high"], f["low"]), (0, False, 0.0, None, None))

    def test_facts_bearish_mirror(self):
        df = wave_df(LONG, side="bearish")
        s = m.signals_for_tf(df, "1h", m.STRICTNESS["balanced"], 99.5, "ENS/USDT:USDT", 9e7)[0]
        risk = abs(s["targets"]["1r"] - s["entry_ref_price"])
        idx = m.pd.date_range(df.index[-1] + m.pd.Timedelta(hours=1), periods=3, freq="1h")
        more = m.pd.DataFrame({"open": 99.5, "high": [100.0, 100.0, s["stop_price"] + 0.1],
                               "low": [99.0, s["entry_ref_price"] - 2 * risk, 99.0], "close": 99.0, "volume": 1.0}, index=idx)
        frame = m.pd.concat([df[self.OHLCV], more])
        f = self.facts(frame, sig=s)
        self.assertTrue(f["stop_touched"])
        self.assertEqual(f["stop_ms"], int(idx[-1].timestamp() * 1000))
        self.assertAlmostEqual(f["best_r"], 2.0, places=2)
        self.assertGreater(f["chg_r"], 0)                # price fell: that is in a short's favour
        self.assertLess(f["chg_pct"], 0)

    # ── one fetch shared for about a minute ──
    def test_frames_are_cached_briefly_and_refresh_bypasses_the_cache(self):
        a = m.fresh_frame("binance", "ENS/USDT:USDT", "1h")
        b = m.fresh_frame("binance", "ENS/USDT:USDT", "1h")
        self.assertEqual(len(self.calls), 1)
        self.assertIs(a[0], b[0])
        self.assertIn("macd", a[0].columns)
        m.fresh_frame("binance", "ENS/USDT:USDT", "4h")
        self.assertEqual(len(self.calls), 2)             # another timeframe is another frame
        c = m.fresh_frame("binance", "ENS/USDT:USDT", "1h", refresh=True)
        self.assertEqual(len(self.calls), 3)
        self.assertGreaterEqual(c[2], a[2])
        key = ("binance", "ENS/USDT:USDT", "1h")
        m._frames[key] = (m._frames[key][0] - m.FRAME_TTL_S - 1,) + m._frames[key][1:]
        m.fresh_frame("binance", "ENS/USDT:USDT", "1h")
        self.assertEqual(len(self.calls), 4)             # older than the limit: fetched again

    def test_both_routes_and_both_views_share_one_fetch(self):
        for q in (dict(self.Q, view="now"), dict(self.Q, view="signal"), dict(self.Q, view="now", w="narrow")):
            r = self.c.get("/chart", query_string=q)
            self.assertEqual((r.status_code, r.mimetype, r.data[:4]), (200, "image/png", b"\x89PNG"), q)
            self.assertIn("no-store", r.headers["Cache-Control"])
        f = self.c.get("/chart_facts", query_string=self.Q)
        self.assertEqual(f.status_code, 200)
        self.assertEqual(self.calls, [("binance", "ENS/USDT:USDT", "1h")])
        self.assertEqual(self.c.get("/chart_facts", query_string=dict(self.Q, refresh="1")).status_code, 200)
        self.assertEqual(len(self.calls), 2)
        for k in ("as_of_ms", "last", "forming", "chg_pct", "chg_r", "high", "low", "stop_touched", "stop_ms",
                  "stop_on_live", "best_r", "bars_since", "closed"):
            self.assertIn(k, f.get_json(), k)

    def test_route_serves_a_narrower_png_for_phones(self):
        import struct
        w = [struct.unpack(">I", self.c.get("/chart", query_string=dict(self.Q, **x)).data[16:20])[0]
             for x in ({}, {"w": "narrow"})]             # IHDR width
        self.assertLess(w[1], w[0], w)

    def test_charts_draw_from_saved_state_alone(self):
        self.assertFalse(hasattr(m, "_charts"))          # nothing is kept from the scan
        import inspect
        self.assertNotIn("fresh_frame", inspect.getsource(m.scan_route))     # and the scan fetches nothing for charts

    def test_a_failed_fetch_is_a_clear_error_and_nothing_else_breaks(self):
        self.fail = "BINANCE did not return candles for ENS/USDT:USDT (1h)."
        for path in ("/chart", "/chart_facts"):
            r = self.c.get(path, query_string=self.Q)
            self.assertEqual(r.status_code, 502, path)
            self.assertEqual(r.get_json(), {"error": self.fail})
        self.assertEqual(self.c.get("/").status_code, 200)
        self.assertEqual(self.c.get("/signals").status_code, 200)
        self.fail = None                                 # the failure was not cached
        self.assertEqual(self.c.get("/chart_facts", query_string=self.Q).status_code, 200)

    def test_an_error_inside_the_exchange_call_becomes_a_chart_error(self):
        m._fetch_frame = self._fetch
        make, m.make_exchange = m.make_exchange, lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom"))
        try:
            with self.assertRaises(m.ChartError) as e:
                m._chart_venues.clear()
                m._fetch_frame("binance", "ENS/USDT:USDT", "1h")
            self.assertIn("BINANCE", str(e.exception))
        finally:
            m.make_exchange = make
            m._chart_venues.clear()

    def test_fetch_uses_the_apps_exchange_and_limiter_and_no_candles_is_an_error(self):
        class Ex:
            id = "binance"
            def parse_timeframe(self, tf): return 3600
            def fetch_ohlcv(self, sym, timeframe=None, limit=None, since=None, params=None): return self.rows
        ex, made = Ex(), []
        m._fetch_frame = self._fetch
        make, m.make_exchange = m.make_exchange, lambda exid, rate_limit=True: (made.append((exid, rate_limit)), ex)[1]
        try:
            m._chart_venues.clear()
            ex.rows = [[int(t.timestamp() * 1000), 1.0, 2.0, 0.5, 1.5, 9.0] for t in self.df.index]
            got = m._fetch_frame("binance", "ENS/USDT:USDT", "1h")
            self.assertEqual((len(got), list(got.columns)), (len(self.df), self.OHLCV))
            m._fetch_frame("binance", "ENS/USDT:USDT", "1h")
            self.assertEqual(made, [("binance", False)])          # one exchange object, paced by the app's limiter
            self.assertIsInstance(m._chart_venues["binance"][1], m.RateLimiter)
            ex.rows = []
            with self.assertRaises(m.ChartError):
                m._fetch_frame("binance", "ENS/USDT:USDT", "1h")
        finally:
            m.make_exchange = make
            m._chart_venues.clear()

    def test_unknown_row_or_timeframe_is_404(self):
        for q in (dict(self.Q, pair="NOPE/USDT:USDT"), dict(self.Q, tf="4h"), dict(self.Q, side="bearish")):
            for path in ("/chart", "/chart_facts"):
                r = self.c.get(path, query_string=q)
                self.assertEqual(r.status_code, 404, q)
                self.assertIn("error", r.get_json())
        self.assertEqual(self.calls, [])

    def test_a_signal_the_fresh_candles_no_longer_cover_is_a_clear_error(self):
        self.frame = self.df[self.OHLCV].iloc[self.d["b_p"]:]
        r = self.c.get("/chart", query_string=self.Q)
        self.assertEqual(r.status_code, 502)
        self.assertIn("A", r.get_json()["error"])


class Page(unittest.TestCase):
    def setUp(self):
        self.html = m.app.test_client().get("/").get_data(as_text=True)

    def test_eight_pages(self):
        self.assertEqual(re.findall(r'class="nav-btn[^"]*" data-pg="(\w+)"', self.html),
                         ["scan", "early", "movers", "patterns", "calendar", "news", "tags", "learn"])
        self.assertEqual(sorted(re.findall(r'<div id="pg-(\w+)"', self.html)),
                         ["calendar", "early", "learn", "movers", "news", "patterns", "scan", "tags"])

    def test_the_top_bar_floats_and_can_start_a_scan_from_any_page(self):
        bar = re.search(r"\n\.topbar\{([^}]*)\}", self.html).group(1)
        for want in ("position:sticky", "top:12px", "border-radius:14px", "backdrop-filter:blur(12px)"):
            self.assertIn(want, bar, want)
        self.assertNotIn("border-bottom", bar)
        header = re.search(r'<header class="topbar">(.*?)</header>', self.html, re.S).group(1)
        self.assertIn('id="barRun"', header)
        self.assertIn('id="slbl"', header)
        # on a phone the page names take their own scrolling line under the logo and the button
        self.assertRegex(self.html, r"@media \(max-width:640px\)\{[^@]*\.nav\{[^}]*order:3[^}]*flex-basis:100%")

    def test_patterns_tab_is_context_only(self):
        page = re.search(r'<div id="pg-patterns".*?<div id="pg-calendar"', self.html, re.S).group(0)
        for want in ("Patterns &mdash; chart setups in the last scan",
                     'id="ptWhen"',
                     "Context only, not entry signals. Ordered by what happened most recently. In the backtest the short setups beat random shorts on 1H but not on 4H, on about 60 days of 1H history: a lead, not a rule. "
                     "See Tags for what each pattern looks like.",
                     'data-pf="all"', 'data-pf="flag"', 'data-pf="triangle"', 'data-pf="line"',
                     'data-pf="double"', 'data-pf="head_shoulders"', 'data-pf="wedge"', ">Doubles<", ">H&amp;S<", ">Wedges<"):
            self.assertIn(want, page, want)
        head = re.search(r'<table id="ptT"[^>]*>\s*<thead>(.*?)</thead>', page, re.S).group(1)
        self.assertEqual(re.findall(r"<th[^>]*>([^<]+)</th>", head),
                         ["Coin", "TF", "Pattern", "State", "Now", "Divergence", "Touches"])
        for word in ("Stop", "Entry"):
            self.assertNotIn(word, page, word)

    def test_the_link_buttons_look_like_tags_not_browser_buttons(self):
        rule = re.search(r"\.tag\.pchip,\.tag\.pdiv\{([^}]*)\}", self.html).group(1)
        self.assertIn("background:none", rule)               # else the browser paints its own grey button face
        self.assertIn("background:var(--violet-bg)", re.search(r"\n\.tag\.pchip\{([^}]*)\}", self.html).group(1))

    def test_patterns_load_once_the_results_are_shown(self):
        """Their reply redraws the Scan table, so asking earlier would show it under the dissolving progress."""
        done = [h for h in re.findall(r"es\.addEventListener\('done'.*?\n  \}\);", self.html, re.S) if "showResults()" in h][0]
        self.assertEqual(done.count("loadPatterns()"), 1)
        self.assertLess(done.index("showResults()"), done.index("loadPatterns()"))

    def test_tags_page_lists_the_chart_patterns(self):
        groups = re.search(r"var TAG_GROUPS = \[(.*?)\n\];", self.html, re.S).group(1)
        line = [l for l in groups.splitlines() if "Chart patterns" in l][0]
        self.assertIn("['FLAG','TRIANGLE','DIAGONAL RESISTANCE','DIAGONAL SUPPORT','DOUBLE TOP / BOTTOM','HEAD AND SHOULDERS','WEDGE']", line)
        tip = re.search(r"var TIP = \{(.*?)\n\};", self.html, re.S).group(1)
        for k in ("FLAG", "TRIANGLE", "DIAGONAL RESISTANCE", "DIAGONAL SUPPORT", "DOUBLE TOP / BOTTOM", "HEAD AND SHOULDERS", "WEDGE"):
            self.assertIn("'" + k + "':", tip, k)

    def test_oi_column_and_tags_page(self):
        for want in ('data-sort="oi"', "function oiCell", 'id="tagsBody"', 'colspan="10"'):
            self.assertIn(want, self.html, want)
        # every tag the Tags page lists has a definition
        groups = re.search(r"var TAG_GROUPS = \[(.*?)\n\];", self.html, re.S).group(1)
        tip = re.search(r"var TIP = \{(.*?)\n\};", self.html, re.S).group(1)
        for k in ("'CHOP'", "'PARTIAL DATA'"):
            self.assertIn(k, groups, k)
        for line in groups.splitlines():
            for k in re.findall(r"'([^']+)'", line.split(", [", 1)[-1]):
                self.assertIn("'" + k + "':", tip, k)

    def test_words_describe_three_timeframes(self):
        groups = re.search(r"var TAG_GROUPS = \[(.*?)\n\];", self.html, re.S).group(1)
        tip = re.search(r"var TIP = \{(.*?)\n\};", self.html, re.S).group(1)
        self.assertIn("'+ PATTERN':", tip)
        self.assertIn("'+ PATTERN'", groups)
        self.assertNotIn("FAM['+ PATTERN']", self.html)
        tags = re.search(r'<div id="pg-tags".*?<div id="tagsBody"', self.html, re.S).group(0)
        for want in ("Watch", "Trend", "daily", "15m MACD", "Almost"):
            self.assertIn(want, tags, want)
        ans = re.search(r'<th class="sortable sorted" data-sort="score" title="([^"]*)"', self.html).group(1)
        for want in ("daily trend", "lower low", "15m MACD", "Watch", "almost"):
            self.assertIn(want, ans, want)
        stop = re.search(r'<th title="([^"]*)">Stop</th>', self.html).group(1)
        self.assertIn("most recent 1H swing", stop)
        self.assertNotIn("grade A", ans)
        self.assertNotRegex(self.html, r"(?i)counter[- ]trend[^.]{0,80}needs grade A")
        self.assertNotIn("needs grade A", self.html)
        for stale in ("4H wins a tie", "actual entry moment"):
            self.assertNotIn(stale, self.html, stale)
        readme = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "README.md"),
                      encoding="utf-8").read()
        for want in ("/m15", "Watch", "docs/superpowers/backtests/2026-12-18-three-timeframes-binance.txt",
                     "Three timeframes", "56.1%", "47.6%"):
            self.assertIn(want, readme, want)
        self.assertNotIn("needs grade A", readme)
        for stale in ("eight-column", "no trend/regime gate", "means for entries"):
            self.assertNotIn(stale, readme, stale)
        self.assertIn("A ten-column table", readme)
        self.assertIn("Trend (4H and daily), 15m MACD", readme)

    def test_building_filter_and_tags(self):
        for want in ('data-mf="build"', "function mvPick", "'BUILDING':", "'BUILDING AT HIGHS':"):
            self.assertIn(want, self.html, want)
        groups = re.search(r"var TAG_GROUPS = \[(.*?)\n\];", self.html, re.S).group(1)
        mover_line = [l for l in groups.splitlines() if "'mover'" in l][0]
        self.assertIn("'BUILDING','BUILDING AT HIGHS'", mover_line)
        tip = re.search(r"var TIP = \{(.*?)\n\};", self.html, re.S).group(1)
        for line in [l for l in tip.splitlines() if "'BUILDING" in l]:
            self.assertIn("not an entry signal", line)
        # the backtest measured how often a BUILDING coin moves, not how many movers were building
        readme = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "README.md"),
                      encoding="utf-8").read()
        for text in (self.html, readme):
            self.assertNotIn("usually have", text)
            self.assertNotIn("22-29%", text)

    def test_tags_page_rows_hold_a_sample(self):
        for want in ("function tagSample(", "var TAG_SAMPLES", ".rule-s", "Example, made-up data"):
            self.assertIn(want, self.html, want)

    def test_chart_enlarges_in_the_page_not_a_new_tab(self):
        for want in ('<dialog id="zoom"', "function zoomChart", 'onclick="return zoomChart(this.href, this.dataset.cap)"', 'id="zoomCap"', "dialog.zoom{margin:auto"):
            self.assertIn(want, self.html, want)
        self.assertNotIn('target="_blank" rel="noopener" title="Open the chart', self.html)

    def test_tab_title_and_icon(self):
        for want in ("<title>Divergence Screener</title>", '<link rel="icon" href="data:image/svg+xml,',
                     "' Yes \u00b7 '", "+ 'Divergence Screener';"):
            self.assertIn(want, self.html, want)

    def test_no_unfilled_template_placeholders(self):
        self.assertEqual(re.findall(r"__[A-Z][A-Z_]+__", self.html), [])

    def test_removed_features_leave_no_code_behind(self):
        for gone in ("startWatch", "rtGo", "loadDash",
                     'data-val="loose"', 'data-val="1d"', "/watchlist"):
            self.assertNotIn(gone, self.html, gone)

    def test_new_table_and_filters(self):
        for want in ('data-f="enter"', 'data-f="both"', "function evCell", "function tagChips",
                     'id="scan-age"', 'id="dash-cal"',
                     "function gradeCell", "/chart?pair=", "'W-PATTERN'", "'LTF TRIGGER'"):
            self.assertIn(want, self.html, want)

    def test_ten_columns(self):
        head = re.search(r'<table id="resT">\s*<thead>(.*?)</thead>', self.html, re.S).group(1)
        self.assertEqual(re.findall(r"<th[^>]*>([^<]+)</th>", head),
                         ["Coin", "Side and TF", "Signal", "Grade", "Answer", "Trend", "15m MACD", "Entry", "Stop", "7d OI"])
        marks = re.findall(r'<th title="([^"]*)">(?:Trend|15m MACD)</th>', head)
        self.assertEqual(len(marks), 2)
        for th in marks:                                      # each says what its marks mean
            self.assertIn("\u2713", th)
            self.assertIn("\u00d7", th)
        self.assertIn('data-f="pat"', self.html)
        for gone in ('colspan="11"', 'colspan="8"', "function ctxCell", "function whatToDo"):
            self.assertNotIn(gone, self.html, gone)

    def test_brief_and_fold(self):
        for want in ('id="briefH"', 'id="briefState"', 'id="picks"', "function renderBrief",
                     "Worth a look", "Closest to qualifying", "Nothing passes right now.",
                     '<button class="fold" id="fold"', "that did not pass, newest first",
                     # rows open with click, Enter or Space
                     'tabindex="0"', "e.key === 'Enter' || e.key === ' '",
                     # the brief copes with a scan saved before its meta fields existed
                     "m.blocker === null", "b === null"):
            self.assertIn(want, self.html, want)

    def test_settings_live_in_a_closed_panel_on_the_scan_page(self):
        scan = re.search(r'<div id="pg-scan".*?<div id="pg-movers"', self.html, re.S).group(0)
        # the panel sits beside <details>, not inside it, so opening it cannot move the summary
        self.assertIn("""ontoggle="document.getElementById('scanSetBody').hidden = !this.open"><summary>Scan settings</summary></details>""", scan)
        panel = re.search(r'<div class="setbody" id="scanSetBody" hidden>(.*?)\n    </div>\n', scan, re.S).group(1)
        for cid in ("exchange", "minVol", "uniBtn", "uniOut", "strG", "strHint", "maxPairs", "spdG",
                    "symOverride"):
            self.assertIn('id="%s"' % cid, panel, cid)
        for cid in ("runBtn", "pgSec", "pbFill", "pbLbl", "lc", "sl", "scan-audit"):
            self.assertIn('id="%s"' % cid, scan, cid)
        self.assertNotIn("<aside", self.html)

    def test_the_look(self):
        for token in ("--bg:#0C111B", "--sf:#121926", "--sf2:#182132", "--line:#222D40", "--tx:#DCE3EE",
                      "--tx2:#9AA8BD", "--tx3:#6E7D94", "--acc:#8FB4E8",
                      "--yes:#8FBF9F", "--yes-bg:#1B2A24", "--wait:#D8BE8A", "--wait-bg:#2B2619",
                      "--no:#C9A0A5", "--no-bg:#2A2023", "--short:#D99AA0", "--short-bg:#2E1F23",
                      "--blue:#9DB7DA", "--blue-bg:#1C2636", "--violet:#B3A6D6", "--violet-bg:#252238",
                      "--teal:#8CC2C0", "--teal-bg:#18292B",
                      "font-size:15px", ":focus-visible", "prefers-reduced-motion"):
            self.assertIn(token, self.html, token)
        # nothing below 12px (the Method drawings are SVG user units, scaled up on screen)
        css = "\n".join(l for l in self.html.splitlines() if not l.startswith(".lp-"))
        small = [v for v in re.findall(r"font-size:\s*([\d.]+)px", css) if float(v) < 12]
        self.assertEqual(small, [])
        # the old palette is gone
        for gone in ("var(--bull", "var(--bear", "var(--fresh", "var(--bd", "var(--sf3"):
            self.assertNotIn(gone, self.html, gone)

    def test_matte_pills_chips_and_tag_families(self):
        for want in (".side-long{", ".side-short{", ".gr-A{", ".gr-B{", ".gr-C{", ".oi-up{", ".oi-dn{",
                     ".tag.t-pattern{", ".tag.t-flow{", ".tag.t-mover{", ".tag.t-caution{", ".tag.t-venue{",
                     ".brief .mkt-bear b{", ".brief .mkt-bull b{", ".brief .mkt-chop b{", ".ans.watch{"):
            self.assertIn(want, self.html, want)
        self.assertNotIn("Kevin", self.html)

    def test_text_on_the_tints_keeps_4_5_to_1(self):
        tok = dict(re.findall(r"--([a-z0-9-]+):(#[0-9A-Fa-f]{6})", self.html))

        def lum(h):
            c = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]
            r, g, b = [v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4 for v in c]
            return 0.2126 * r + 0.7152 * g + 0.0722 * b

        for fg, bg in [(k, k + "-bg") for k in ("yes", "wait", "no", "short", "blue", "violet", "teal")] + \
                      [("tx", "short-bg"), ("tx", "yes-bg"), ("tx", "wait-bg"), ("tx2", "sf2"), ("acc-ink", "acc")]:
            hi, lo = sorted((lum(tok[fg]), lum(tok[bg])), reverse=True)
            self.assertGreaterEqual((hi + 0.05) / (lo + 0.05), 4.5, (fg, bg))

    def test_rows_stack_on_a_phone(self):
        for want in ("@media (max-width:640px)", 'data-l="Entry"', 'data-l="Stop"', 'data-l="7d OI"', 'data-l="Trend"', 'data-l="15m MACD"',
                     "content:attr(data-l)"):
            self.assertIn(want, self.html, want)

    def test_old_signal_cutoff_is_explained(self):
        for want in ("older than 3 days and already No hidden", "more than 72 hours ago", "m.old_hidden",
                     "Three days, then gone, if it is already a No.", "still valid (Yes / Not yet) stays listed",
                     "stays listed as Maybe valid", "No comes first, then Maybe valid.", ".ans.maybe{", "--maybe:"):
            self.assertIn(want, self.html, want)
        tip = re.search(r"'PARTIAL DATA':\s*'([^']*)'", self.html).group(1)
        self.assertIn("open interest", tip)
        self.assertIn("first bar of wave B", tip)
        self.assertIn("&w=narrow", self.html)

    def test_opened_row_markup_and_filters(self):
        for want in ('data-f="h4"', 'data-f="h1"', 'data-f="both"', "Rows that diverge on 4H only", "Rows that diverge on 1H only",
                     "function verdictStrip", "function chartBlock", "function levelsStrip", "function contextCards",
                     "function scoreCard", "function tagsCard", "function words", ".tfsw button[aria-pressed",
                     "function loadChart", "function showChart", "function chartFailed", ".vsw button[aria-pressed",
                     ".cbox{position:relative;aspect-ratio:", "fetched from the exchange when you open the row",
                     "timeZone: 'Asia/Manila'", "Times are Philippine time (PHT)", "<th>Time (PHT)</th>"):
            self.assertIn(want, self.html, want)
        for gone in ("dgrid", "Why this answer", "toLocaleTimeString('en-GB'", ".getHours()", "your local time",
                     "function tfBlock", "noChart", "nochartbar", "not in memory", "chart needs a fresh scan"):
            self.assertNotIn(gone, self.html, gone)

    def test_pivot_era_ui_is_gone(self):
        for gone in ("macd_cross", "volCell", "FROM CURRENT PRICE", "MACD pivot must align"):
            self.assertNotIn(gone, self.html, gone)


# The page script run in node against a stub DOM: enough to call its pure helpers
# and read back what the brief writes.
STUB = """
var P = new Proxy(function(){}, {get: function(){ return P; }, apply: function(){ return P; }, set: function(){ return true; }});
var els = {};
var document = {getElementById: function(id){ return els[id] || (els[id] = {style: {}, dataset: {}, classList: P,
                  addEventListener: function(){}, setAttribute: function(){}, querySelectorAll: function(){ return []; },
                  appendChild: function(){}}); },
                createElement: function(){ return {style: {}}; },
                querySelectorAll: function(){ return []; }, querySelector: function(){ return P; }, addEventListener: function(){}};
var location = {hash: ''}, fetch = P, matchMedia = function(){ return {matches: false}; };
globalThis.setInterval = function(){};
"""
ROWS = """
function row(base, v, reason, extra){
  var s = Object.assign({grade: 'A', score: 74, regime: 'WITH TREND', status: 'active', bars_ago: 1, fresh: true,
    forming: false, trigger_first: false, entry_ref_price: 10, stop_price: 9.5, risk_pct: 5, tags: ['TRIPLE'],
    targets: {'1r': 10.5, '2r': 11, '3r': 11.5, structure: 10.8}}, extra || {});
  return {pair: base + '/USDT:USDT', base: base, side: 'bullish', tfs: ['4h'], primary_tf: '4h', signals: {'4h': s},
          score: s.score, current_price: 10.1, entry: {verdict: v, reason: reason, level: v === 'skip' ? null : 9.5}};
}
var YES = row('AAA', 'enter', 'Yes (confirmed). The signal bar has closed, the grade is A and the stop is untouched. Risk 5% to the stop at');
var BEST = row('BBB', 'enter', 'Yes (early). The lower timeframe triggered while the signal bar is still forming. Risk 5% to the stop at', {score: 90, forming: true, trigger_first: true});
var WAIT = row('CCC', 'wait', 'Not yet. Price has already moved 3% away from the signal. Wait for it to pull back to', {grade: 'B', score: 60, status: 'extended', pct_chg: 3});
var NO = row('DDD', 'skip', 'No. Weak setup: grade C, score 40 of 100.', {grade: 'C', score: 40});
var MAYBE = row('MMM', 'maybe', 'Maybe valid. Price already moved 1.34x the risk toward the target with the stop untouched.', {grade: 'B', score: 62, status: 'ran', r_reached: 1.34, fresh: false, bars_ago: 29});
MAYBE.entry.short = 'Maybe valid. Already ran 1.34R.'; MAYBE.entry.level = null;
/* the same row answered from a 1H signal */
function row1h(base, v, reason, extra){ var r = row(base, v, reason, extra); r.tfs = ['1h']; r.primary_tf = '1h'; r.signals = {'1h': r.signals['4h']}; return r; }
/* a 1H pattern breakout with the 4H trend: context only, as watch_rows builds it */
var WATCH = {kind: 'watch', pair: 'EEE/USDT:USDT', base: 'EEE', side: 'bullish', exchange: 'binance', tfs: ['1h'], primary_tf: '1h',
  signals: {}, score: 0, current_price: 2.5, weekly_volume: 9e7, mover: null, flow: {oi_chg_pct: 4.4}, venue_tags: [],
  trend4h: 1, m15: 'almost',
  pattern: {kind: 'flag', name: 'Bull flag', state: 'broke out', captured: Date.now() - 3600000, tf: '1h', sub: null, now: {break_ms: Date.now() - 3600000}},
  entry: {verdict: 'watch', short: 'Watch. Bull flag broke up.', level: null, early: false,
          reason: 'Watch. 1H Bull flag broke up at Dec 14, 03:00 PM PHT, with the 4H trend. Context only: no entry, stop or target. 15m MACD: about to cross.'}};
function brief(rows, meta){ pendR = rows; scanMeta = meta; scanTs = Date.now(); renderBrief();
  return {h: els.briefH.textContent, lbl: els.briefLbl.textContent, state: els.briefState.innerHTML, picks: els.picks.innerHTML}; }
"""


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class PageLogic(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        html = m.app.test_client().get("/").get_data(as_text=True)
        cls.js = STUB + re.search(r"<script>(.*?)</script>", html, re.S).group(1) + ROWS

    def js_value(self, expr, tz=None):
        path = os.path.join(tempfile.mkdtemp(), "page.js")
        with open(path, "w", encoding="utf-8") as f:
            # a promise is waited for, so replies arriving out of order can be tested
            f.write(self.js + "\nPromise.resolve(" + expr + ").then(function(v){ process.stdout.write(JSON.stringify(v)); });")
        out = subprocess.run(["node", path], capture_output=True, text=True, encoding="utf-8", timeout=60,
                             env=dict(os.environ, TZ=tz) if tz else None)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout)

    def test_page_defaults_take_700_pairs_and_20m(self):
        page = m.app.test_client().get("/").get_data(as_text=True)
        self.assertIn('id="maxPairs" value="700" min="10" max="1000"', page)
        self.assertIn("$20M/week is about $3M/day", page)
        self.assertNotIn("|| 70)", page)
        self.assertEqual(self.js_value("(document.getElementById('maxPairs').value = '975', stepPairs(25), stepPairs(25),"
                                       " document.getElementById('maxPairs').value)"), 1000)

    def test_early_rows_and_what_an_empty_list_says(self):
        row = {"base": "SKY", "exchange": "okx", "current_price": 1.5, "live_pct": 0.4, "score": 60, "chg_7d": 3.7,
               "groups": {"squeeze": 25, "base": 20, "setup": 15}, "setups": ["Bull flag forming 4H"], "unchecked": ["market cap"],
               "oi": {"oi_chg": 57.2, "oi_usd": 18e6, "rise_mcap": None, "rise_vol": 47.1}, "funding": {"day_pct": -0.02, "flipped": True},
               "base_facts": {"bb_pct": 5, "atr_ratio": 0.6, "hl_4h": True, "hl_1d": False, "vol3_mult": 1.2}}
        meta = {"scanned": 9, "early_extended": 2, "early_thin": 1, "early_errors": 0, "complete": True}
        show = "(renderEarly(%s), [els.erB.innerHTML, els['er-audit'].innerHTML, els.erEmpty.textContent])"
        html, audit, _ = self.js_value(show % json.dumps({"rows": [row], "meta": meta, "ts": "2026-12-24T00:00:00+00:00"}))
        for want in ("OI +57.2% in 7d, $18M", "rise is 47.1% of 24h volume", "just flipped negative", "tighter than 95%",
                     "higher lows on 4H", "Bull flag forming 4H", "market cap"):
            self.assertIn(want, html)
        self.assertIn("1 listed of 9 analysed · 2 left out: already ran · 1 left out: open interest under $2M", audit)
        for d, want in (({"rows": [], "ts": None}, "No scan yet"), ({"rows": [], "ts": "2026-12-24T00:00:00+00:00"}, "before this tab existed"),
                        ({"rows": [], "meta": meta, "ts": "2026-12-24T00:00:00+00:00"}, "No coin cleared the bar")):
            self.assertIn(want, self.js_value(show % json.dumps(d))[2])

    def test_the_interactive_chart_is_pinned_and_falls_back_to_the_image(self):
        self.assertRegex(self.js_value("LWC.src"), r"lightweight-charts@\d+\.\d+\.\d+/dist/lightweight-charts\.standalone\.production\.js$")
        self.assertRegex(self.js_value("LWC.sri"), r"^sha384-[A-Za-z0-9+/]{64}$")
        watch = self.js_value("(_prows = [{id: 7, pair: 'EEE/USDT:USDT', exchange: 'binance', tf: '1h', kind: 'flag', side: 'bullish',"
                              " state: 'broke out', captured: WATCH.pattern.captured}], detailRow(WATCH))")
        self.assertIn('data-src="/pattern_chart_data?id=7&amp;', watch)
        self.assertRegex(watch, r"<template><a .*<img class=\"chart\".*</a></template>")      # inert: no image is drawn unless needed

    def test_chart_times_decimals_and_future_bars(self):
        self.assertEqual(self.js_value("[decimals(100.5), decimals(0.0000198), decimals(97000), decimals(0), decimals(1e-20)]"), [3, 10, 1, 5, 12])
        bars = "{step: 3600, bars: [[1000], [4600], [8200]]}"
        self.assertEqual(self.js_value("[0, 2, 3, 5].map(function(i){ return barTime(%s, i); })" % bars),
                         [x + 8 * 3600 for x in (1000, 8200, 11800, 19000)])     # PHT, and on past the last candle

    def test_both_scan_buttons_follow_the_scan(self):
        got = self.js_value("(function(){ setRunBtns('disabled', true); var a = [els.runBtn.disabled, els.barRun.disabled];"
                            " setRunBtns('textContent', 'Scan again'); return a.concat([els.runBtn.textContent, els.barRun.textContent]); })()")
        self.assertEqual(got, [True, True, "Scan again", "Scan again"])

    def test_every_chart_shaped_tag_has_a_sample_and_no_other(self):
        want = ['VOLUME SPIKE', 'RANGE EXPANSION', 'BIG MOVE', 'AT RANGE HIGH', 'ABOVE 7D HIGH', 'AT RANGE LOW',
                'BELOW 7D LOW', 'BUILDING', 'BUILDING AT HIGHS', 'TRIPLE', 'W-PATTERN', 'ZERO-LINE CROSS',
                'NEW LONGS', 'NEW SHORTS', 'SHORT COVERING', 'CAPITULATION',
                'FLAG', 'TRIANGLE', 'DIAGONAL RESISTANCE', 'DIAGONAL SUPPORT',
                'DOUBLE TOP / BOTTOM', 'HEAD AND SHOULDERS', 'WEDGE']
        self.assertEqual(self.js_value("TAG_SAMPLES"), want)
        svgs = self.js_value("TAG_SAMPLES.map(tagSample)")
        for k, s in zip(want, svgs):
            self.assertTrue(s.startswith("<svg") and 'role="img"' in s and "aria-label=" in s, k)
        self.assertEqual(self.js_value("[tagSample('MACRO'), tagSample('ALSO ON'), tagSample('WITH TREND')]"), ["", "", ""])

    def test_sample_numbers_meet_the_real_thresholds(self):
        f = self.js_value("{th: TH, b: tagSampleData('BUILDING').facts, bh: tagSampleData('BUILDING AT HIGHS').facts,"
                          " vs: tagSampleData('VOLUME SPIKE').facts, bm: tagSampleData('BIG MOVE').facts}")
        self.assertGreaterEqual(f["b"]["vol3_mult"], f["th"]["build"])
        self.assertLess(f["b"]["pos_in_20d"], f["th"]["buildPos"])
        self.assertGreaterEqual(f["bh"]["vol3_mult"], f["th"]["build"])
        self.assertGreaterEqual(f["bh"]["pos_in_20d"], f["th"]["buildPos"])
        self.assertGreaterEqual(f["vs"]["vol_mult"], f["th"]["vol"])
        self.assertGreaterEqual(f["bm"]["chg_pct"], f["th"]["chg"])

    def test_divergence_samples_meet_the_detector_rules(self):
        # consecutive troughs 8 to 80 bars apart; price lower and MACD higher at each
        tags = ['TRIPLE', 'W-PATTERN', 'ZERO-LINE CROSS']
        for k, d in zip(tags, self.js_value("['TRIPLE', 'W-PATTERN', 'ZERO-LINE CROSS'].map(tagSampleData)")):
            m = d["marks"]
            self.assertTrue(all(8 <= b - a <= 80 for a, b in zip(m, m[1:])), (k, m))
            self.assertTrue(all(d["price"][b] < d["price"][a] and d["macd"][b] > d["macd"][a]
                                for a, b in zip(m, m[1:])), k)

    def test_the_other_mover_samples_meet_their_rules_too(self):
        f = self.js_value("(function(){ var o = {}; TAG_SAMPLES.slice(0, 7).forEach(function(k){"
                          " o[k] = tagSampleData(k).facts; }); return o; })()")
        th = self.js_value("TH")
        self.assertGreaterEqual(f["RANGE EXPANSION"]["range_mult"], th["rng"])
        self.assertTrue(0 < f["AT RANGE HIGH"]["to_r_hi_pct"] <= th["edge"], f["AT RANGE HIGH"])
        self.assertLessEqual(f["ABOVE 7D HIGH"]["to_r_hi_pct"], 0)
        self.assertTrue(0 < f["AT RANGE LOW"]["to_r_lo_pct"] <= th["edge"], f["AT RANGE LOW"])
        self.assertLessEqual(f["BELOW 7D LOW"]["to_r_lo_pct"], 0)
        # a BUILDING coin is quiet: none of the three mover triggers fires on it
        for q in self.js_value("['BUILDING', 'BUILDING AT HIGHS'].map(function(k){ var d = tagSampleData(k);"
                               " return moverFacts(d.candles, d.vols); })"):
            self.assertTrue(q["vol_mult"] < th["vol"] and q["range_mult"] < th["rng"] and q["chg_pct"] < th["chg"], q)

    def test_tag_family_comes_from_the_tags_page_groups(self):
        got = self.js_value("[tag('TRIPLE'), tag('CAPITULATION'), tag('HIGH OI/VOL'), tag('BIG MOVE'), "
                            "tag('PARTIAL DATA'), tag('MACRO', 'MACRO CPI m/m in 3h'), tag('NOT ON BINANCE'), "
                            "tag('ALSO ON', 'ALSO ON OKX'), tag('WITH TREND')]")
        fams = [(re.search(r'class="tag t-(\w+)"', h) or [None, None])[1] for h in got]
        self.assertEqual(fams, ["pattern", "flow", "flow", "mover", "caution", "caution", "caution", "venue",
                                None])
        self.assertIn(">MACRO CPI m/m in 3h<", got[5])

    def test_answer_cell_shows_the_first_sentence_only(self):
        self.assertEqual(self.js_value("[shortWhy(YES), shortWhy(BEST), shortWhy(WAIT), shortWhy(NO)]"),
                         ["The signal bar has closed, the grade is A and the stop is untouched",
                          "The lower timeframe triggered while the signal bar is still forming",
                          "Price has already moved 3% away from the signal",
                          "Weak setup: grade C, score 40 of 100"])
        self.assertTrue(self.js_value("reason(WAIT)").endswith("pull back to 9.5"))

    def test_the_pill_says_which_yes(self):
        got = self.js_value("[ansPill(YES), ansPill(BEST), ansPill(WAIT), ansPill(NO), evCell(BEST)]")
        self.assertEqual([re.sub(r"<[^>]+>", "", h) for h in got[:4]], ["Yes", "Yes (early)", "Not yet", "No"])
        self.assertEqual(re.findall(r'class="ans (\w+)"', "".join(got)), ["enter", "enter", "wait", "skip", "enter"])
        self.assertIn(">Yes (early)</span>", got[4])

    def test_answer_cell_shows_the_short_line_and_the_full_reason_on_hover(self):
        got = self.js_value("(function(){ var y = row1h('SSS', 'enter', 'Yes (confirmed). The signal bar has closed. Risk 5% to the stop at');"
                            " y.entry.short = 'Yes. All checks pass. Risk 5% to';"
                            " var w = row1h('TTT', 'wait', 'Not yet. The 15m MACD is still bearish. Enter when it turns.'); w.entry.level = null;"
                            " w.entry.short = 'Not yet. 15m MACD still bearish.';"
                            " var e = row1h('UUU', 'enter', 'Yes (early). The 15m MACD is about to cross your way. Risk 5% to the stop at');"
                            " e.entry.short = 'Yes (early). 15m MACD about to cross. Risk 5% to'; e.entry.early = true;"
                            " return [shortWhy(y), shortWhy(w), shortWhy(e), shortWhy(WATCH), evCell(y), ansPill(e), ansPill(WATCH)]; })()")
        self.assertEqual(got[:4], ["All checks pass. Risk 5% to 9.5", "15m MACD still bearish",
                                   "15m MACD about to cross. Risk 5% to 9.5", "Bull flag broke up"])
        self.assertIn('title="Yes (confirmed). The signal bar has closed. Risk 5% to the stop at 9.5"', got[4])
        self.assertIn('<span class="sub">All checks pass. Risk 5% to 9.5</span>', got[4])
        self.assertIn(">Yes (early)</span>", got[5])                 # early from the answer, the signal bar has closed
        self.assertRegex(got[6], r'^<span class="ans watch" title="Watch\. 1H Bull flag broke up[^"]*">Watch</span>$')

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
        got = self.js_value("[{hl: true, hl_ref: {price: 96, ms: 0}}, {hl: false, hl_ref: null}, {hl: null, hl_ref: null}, {}].map(function(x){"
                            " return hlChip(row1h('H', 'wait', 'Not yet.', x)); }).concat([(function(r, s){ r.side = s; return hlChip(r); })(row1h('S', 'wait', 'Not yet.', {hl: true, hl_ref: {price: 5, ms: 0}}), 'bearish')])")
        self.assertEqual(got, [["", "1H: higher low above 96"], ["x", "1H: no leg up in 6 days"],
                               ["w", "1H structure: not checked"], ["w", "1H structure: not checked"], ["", "1H: lower high below 5"]])

    def test_trend_and_15m_cells(self):
        got = self.js_value("(function(){ function w(t, m, side){ return Object.assign({}, WATCH, {trend4h: t, m15: m, side: side || 'bullish'}); }"
                            " var four = row('FFF', 'wait', 'Not yet.', {trend4h: 1, m15: 'on'}), one = row1h('GGG', 'wait', 'Not yet.', {trend4h: -1, m15: 'against'});"
                            " return [[w(1), w(-1), w(null), w(-1, null, 'bearish'), w(1, null, 'bearish'), four, one].map(trendCell),"
                            " [w(1, 'on'), w(1, 'almost'), w(1, 'against'), w(1, null), four, one].map(m15Cell)]; })()")
        txt = [[re.sub(r"<[^>]+>", "", h) for h in hs] for hs in got]
        self.assertEqual(txt[0], ["\u2713 4H \u2013 D", "\u00d7 4H \u2013 D", "\u2013 4H \u2013 D", "\u2713 4H \u2013 D", "\u00d7 4H \u2013 D",
                                  "\u2713 4H \u2013 D", "\u00d7 4H \u2013 D"])
        self.assertEqual(txt[1], ["\u2713 On side", "\u2026 Almost", "\u00d7 Against", "\u2013", "\u2013", "\u00d7 Against"])  # a 4H row: no 15m

    def test_watch_rows_filters_and_order(self):
        fs = ["all", "live", "enter", "bull", "bear", "both", "h4", "h1", "pat"]
        self.assertEqual(self.js_value(json.dumps(fs) + ".map(function(f){ return matches(WATCH, f); })"),
                         [True, True, False, True, False, False, False, False, True])
        self.assertEqual(self.js_value("[YES, WAIT, NO].map(function(r){ return matches(r, 'pat'); })"), [False, False, False])
        order = lambda rows: self.js_value("(renderAll(" + rows + "), (els.resB.innerHTML.match(/data-k=\"\\w+/g) || []).map(function(k){ return k.slice(8); }))")
        self.assertEqual(order("[NO, WATCH, WAIT, YES]"), ["AAA", "CCC", "EEE", "DDD"])
        plus = "(function(){ var p = row1h('PPP', 'enter', 'Yes.', {score: 60}); p.score = 60; p.plus_pattern = true; return [YES, p]; })()"
        self.assertEqual(order(plus), ["PPP", "AAA"])              # + PATTERN first within its answer, over a higher score

    def test_maybe_valid_rows_stay_visible(self):
        fs = ["all", "live", "enter", "bull", "bear", "both", "h4", "h1", "pat"]
        self.assertEqual(self.js_value(json.dumps(fs) + ".map(function(f){ return matches(MAYBE, f); })"),
                         [True, True, False, True, False, False, True, False, False])     # a bullish 4H-only row
        self.assertEqual(self.js_value("(function(){ var b = row('NNN', 'maybe', 'Maybe valid. x'); b.tfs = ['4h', '1h'];"
                                       " var s = row1h('OOO', 'maybe', 'Maybe valid. x'); s.side = 'bearish';"
                                       " return [matches(b, 'both'), matches(s, 'h1'), matches(s, 'bear'), matches(s, 'enter')]; })()"),
                         [True, True, True, False])
        pill = self.js_value("[ansPill(MAYBE), shortWhy(MAYBE), unprefixed('Maybe valid. 20 of 12 bars, price moved away.')]")
        self.assertIn('class="ans maybe"', pill[0])
        self.assertEqual((re.sub(r"<[^>]+>", "", pill[0]), pill[1], pill[2]),
                         ("Maybe valid", "Already ran 1.34R", "20 of 12 bars, price moved away."))
        # Yes, Not yet, Maybe valid, Watch, No; an unknown verdict sorts with No instead of NaN
        shown = "(els.resB.innerHTML.match(/data-k=\"\\w+/g) || []).map(function(k){ return k.slice(8); })"
        self.assertEqual(self.js_value("(showNo = true, renderAll([NO, WATCH, MAYBE, WAIT, YES]), " + shown + ")"),
                         ["AAA", "CCC", "MMM", "EEE", "DDD"])
        self.assertEqual(self.js_value("(showNo = true, renderAll([row('ZZZ', 'odd', 'x'), MAYBE, YES]), " + shown + ")"),
                         ["AAA", "MMM", "ZZZ"])
        # folding the No rows away leaves Maybe valid on the table; the fold counts only the No
        got = self.js_value("(showNo = false, renderAll([NO, MAYBE, YES]), [" + shown + ", els.fold.textContent])")
        self.assertEqual(got, [["AAA", "MMM"], "Show 1 that did not pass, newest first"])
        self.assertEqual(self.js_value("(showNo = false, renderAll([MAYBE]), [" + shown + ", els.fold.style.display])"), [["MMM"], "none"])
        b = self.js_value("brief([MAYBE, NO], {})")
        self.assertEqual((b["h"], b["lbl"]), ("1 Maybe valid", "Nothing to act on. The three newest signals, and why each is a No or only Maybe valid"))

    # One row per timeframe mix and answer: F* diverge on 4H only, B* on 4H and 1H, H* on 1H only.
    ALL4H = ("(function(){ var V = ['enter', 'wait', 'maybe', 'skip'], out = [];"
             " V.forEach(function(v, i){ out.push(row('F' + i, v, 'x'));"
             " var b = row('B' + i, v, 'x'); b.tfs = ['4h', '1h']; b.signals['1h'] = b.signals['4h']; out.push(b);"
             " out.push(row1h('H' + i, v, 'x')); }); return out.concat([WATCH]); })()")
    SHOWN = "(els.resB.innerHTML.match(/data-k=\"\\w+/g) || []).map(function(k){ return k.slice(8); }).sort()"

    def test_all_4h_matches_every_row_with_a_4h_divergence_at_any_answer(self):
        got = self.js_value(self.ALL4H + ".filter(function(r){ return matches(r, 'any4h'); }).map(function(r){ return r.base; })")
        self.assertEqual(got, ["F0", "B0", "F1", "B1", "F2", "B2", "F3", "B3"])     # no 1H-only row, no Watch row
        # a Watch row is left out even if it ever carried 4h, and the row's side does not matter
        odd = self.js_value("(function(){ var w = Object.assign({}, WATCH, {tfs: ['4h']}), s = row('SSS', 'skip', 'x'); s.side = 'bearish';"
                            " return [matches(w, 'any4h'), matches(s, 'any4h'), matches(row1h('HHH', 'enter', 'x'), 'any4h')]; })()")
        self.assertEqual(odd, [False, True, False])

    def test_all_4h_beside_the_other_filters(self):
        by = self.js_value("(function(){ var R = " + self.ALL4H + ", o = {};"
                           " ['all', 'live', 'enter', 'bull', 'bear', 'any4h', 'both', 'h4', 'h1', 'pat'].forEach(function(f){"
                           " o[f] = R.filter(function(r){ return matches(r, f); }).map(function(r){ return r.base; }).sort(); }); return o; })()")
        live = sorted(p + str(i) for p in "FBH" for i in range(3)) + ["EEE"]
        self.assertEqual(len(by["all"]), 13)
        self.assertEqual(sorted(by["live"]), sorted(live))
        self.assertEqual(by["bull"], by["live"])                                    # every sample row is bullish
        self.assertEqual((by["enter"], by["bear"], by["pat"]), (["B0", "F0", "H0"], [], ["EEE"]))
        self.assertEqual((by["both"], by["h4"], by["h1"]), (["B0", "B1", "B2"], ["F0", "F1", "F2"], ["H0", "H1", "H2"]))
        # All 4H is 4H+1H and 4H only together, plus the No rows those two leave out
        self.assertEqual(by["any4h"], sorted(by["both"] + by["h4"] + ["B3", "F3"]))
        self.assertTrue(set(by["any4h"]) <= set(by["all"]))

    def test_all_4h_shows_its_no_rows_until_folded(self):
        pick = lambda f: "setF({dataset: {f: '%s'}})" % f
        got = self.js_value("(hasScanned = false, showNo = false, " + pick("any4h") + ", renderAll(" + self.ALL4H + "), ["
                            + self.SHOWN + ", els.fold.textContent, showNo])")
        self.assertEqual(got, [["B0", "B1", "B2", "B3", "F0", "F1", "F2", "F3"], "Hide the 2 that did not pass", True])
        # the fold button hides only the No rows, and counts only this filter's
        got = self.js_value("(hasScanned = false, " + pick("any4h") + ", showNo = false, renderAll(" + self.ALL4H + "), ["
                            + self.SHOWN + ", els.fold.textContent])")
        self.assertEqual(got, [["B0", "B1", "B2", "F0", "F1", "F2"], "Show 2 that did not pass, newest first"])
        # All shows the No rows too; every other tab starts with them folded away
        for f, want in (("all", True), ("live", False), ("enter", False), ("both", False), ("h4", False), ("h1", False), ("pat", False)):
            self.assertEqual(self.js_value("(hasScanned = false, showNo = !%s, %s, showNo)" % (str(want).lower(), pick(f))), want, f)
        # nothing but No rows: they are on the table, not an empty-filter message
        got = self.js_value("(hasScanned = false, " + pick("any4h") + ", renderAll([NO]), [" + self.SHOWN + ", els.resB.innerHTML.indexOf('No setup matches')])")
        self.assertEqual(got, [["DDD"], -1])
        # ...and once folded the message does not claim nothing matched: the fold button still offers them
        got = self.js_value("(hasScanned = false, " + pick("any4h") + ", showNo = false, renderAll([NO]), [els.resB.innerHTML.indexOf('No setup passes or is waiting right now.') >= 0,"
                            " els.resB.innerHTML.indexOf('No setup matches'), els.fold.textContent])")
        self.assertEqual(got, [True, -1, "Show 1 that did not pass, newest first"])
        self.assertIn("No setup matches this filter.", self.js_value("(hasScanned = false, " + pick("any4h") + ", renderAll([WATCH, row1h('HHH', 'enter', 'x')]), els.resB.innerHTML)"))

    def test_all_4h_tab_sits_before_4h_1h_and_says_what_each_lists(self):
        page = m.app.test_client().get("/").get_data(as_text=True)
        tabs = re.findall(r'<button class="ftab[^"]*" data-f="(\w+)"[^>]*title="([^"]*)">([^<]+)</button>', page.split('<div class="fbar">')[1].split("</div>")[0])
        self.assertEqual([(f, label) for f, _, label in tabs],
                         [("live", "Live"), ("enter", "Enter now"), ("bull", "Bullish"), ("bear", "Bearish"), ("any4h", "All 4H"),
                          ("both", "4H+1H"), ("h4", "4H only"), ("h1", "1H only"), ("pat", "Patterns"), ("all", "All")])
        tip = {f: t for f, t, _ in tabs}
        for want in ("Every row with a 4H divergence", "Yes, Not yet, Maybe valid or No", "4H+1H and 4H only together", "folds the No rows away"):
            self.assertIn(want, tip["any4h"])
        self.assertIn("not only the ones good to enter now", tip["both"])
        self.assertIn("never answers Yes", tip["h4"])
        self.assertNotIn("answering Yes", tip["h4"])              # a 4H-only row cannot answer Yes
        for f in ("both", "h4"):
            self.assertIn("under All 4H and All", tip[f])

    def test_watch_row_has_no_levels_and_never_prints_undefined(self):
        row, det = self.js_value("(_prows = [], [buildRow(WATCH), detailRow(WATCH)])")
        for h in (row, det):
            self.assertNotRegex(h, r"undefined|NaN|\bnull\b")
        cells = [re.sub(r"<[^>]+>", "", c) for c in re.findall(r"<td[^>]*>(.*?)</td>", row)]
        self.assertEqual(len(cells), 10)
        self.assertEqual([cells[i] for i in (3, 7, 8)], ["\u2013"] * 3)          # Grade, Entry, Stop
        self.assertEqual((cells[5], cells[6], cells[9]), ("\u2713 4H \u2013 D", "\u2026 Almost", "+4.4%"))
        self.assertIn('colspan="10"', det)
        self.assertIn("Chart unavailable until the patterns load. Open the Patterns tab.", det)
        self.assertIn('id="m15Now"', det)
        self.assertIn("Context only: no entry, stop or target.", det)                 # the full reason
        for gone in ('class="levels"', "Context</b>", "Score ", 'class="tfsw"'):
            self.assertNotIn(gone, det)
        img = self.js_value("(_prows = [{id: 7, pair: 'EEE/USDT:USDT', exchange: 'binance', tf: '1h', kind: 'flag', side: 'bullish', state: 'broke out', captured: WATCH.pattern.captured},"
                            " {id: 8, pair: 'EEE/USDT:USDT', exchange: 'okx', tf: '1h', kind: 'flag', side: 'bullish', state: 'broke out', captured: WATCH.pattern.captured}], detailRow(WATCH))")
        self.assertIn('src="/pattern_chart?id=7&', img)
        self.assertNotIn("Chart unavailable", img)
        both = self.js_value("(_prows = [{id: 1, pair: 'EEE/USDT:USDT', exchange: 'binance', tf: '1h', kind: 'flag', side: 'bullish', state: 'broke out', captured: WATCH.pattern.captured},"
                             " {id: 2, pair: 'EEE/USDT:USDT', exchange: 'binance', tf: '1h', kind: 'flag', side: 'bearish', state: 'broke out', captured: WATCH.pattern.captured}],"
                             " (function(){ var w = Object.assign({}, WATCH, {side: 'bearish', pattern: Object.assign({}, WATCH.pattern, {name: 'Bear flag'})}); w.pattern.state = 'broke out'; return detailRow(w); })())")
        self.assertIn('src="/pattern_chart?id=2&', both)
        self.assertIn("onerror=", img)

    def test_both_sides_and_age_sort_with_a_watch_row(self):
        got = self.js_value("(function(){ var s = row1h('EEE', 'wait', 'Not yet. x'); s.side = 'bearish'; pendR = [WATCH, s];"
                            " sortKey = 'age'; renderAll(pendR);"
                            " var same = row('EEE', 'skip', 'No. x'); same.exchange = 'binance';"
                            " return [bothSides(WATCH), bothSides(s), rowTags(WATCH)[0][0], rowTags(s)[0][0], ageMin(WATCH), rowKey(WATCH) === rowKey(same),"
                            " (els.resB.innerHTML.match(/class=\"row\"/g) || []).length]; })()")
        self.assertIn("short divergence on 1H", got[0])
        self.assertIn("long Watch row", got[1])
        self.assertEqual(got[2:4], ["BOTH SIDES", "BOTH SIDES"])
        self.assertTrue(55 <= got[4] <= 65, got[4])                 # minutes since the break, from the scan time
        self.assertFalse(got[5])                                     # a same-side divergence row is another row
        self.assertEqual(got[6], 2)
        tags = self.js_value("(function(){ var r = row1h('PPP', 'enter', 'Yes.'); r.plus_pattern = true; return [rowTags(r)[0], tag(rowTags(r)[0][0])]; })()")
        self.assertEqual(tags[0], ["+ PATTERN", "+ PATTERN"])
        self.assertIn('class="tag t-flow"', tags[1])                 # the violet family

    def test_opened_row_has_the_15m_now_line_and_no_plain_words_line(self):
        r = "row1h('GGG', 'enter', 'Yes (confirmed). Long reason. Risk 5% to the stop at', {trend4h: 1, m15: 'on'})"
        strip, lv = self.js_value("[verdictStrip(%s), levelsStrip(%s, %s.signals['1h'], '1h')]" % (r, r, r))
        self.assertNotIn('class="plain"', strip)
        self.assertIn('<div class="m15now" id="m15Now" role="status">', strip)
        self.assertNotIn('class="h"', lv)
        self.assertIn('title="get out here if wrong"', lv)
        say = self.js_value("[m15Say(%s, {state: 'on', as_of: Date.UTC(2026, 11, 14, 14, 52)}), m15Say(%s, {state: 'against', as_of: 1}),"
                            " m15Say(%s, {error: 'The exchange <did> not answer.'})]" % (r, r, r), tz="UTC")
        txt = [re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", h)).strip() for h in say]
        self.assertEqual(txt[0], "15m now on side \u00b7 checked 10:52 PM PHT Same as the scan Check again")
        self.assertIn("against", txt[1])
        self.assertIn("Changed since the scan: it was on side", txt[1])
        self.assertIn("&lt;did&gt;", say[2])
        # an older reply that arrives last is dropped, like the chart's
        got = self.js_value("(function(){ var replies = [], el = document.getElementById('m15Now');"
                            " fetch = function(){ return new Promise(function(ok){ replies.push(ok); }); };"
                            " pendR = [%s]; openKey = rowKey(pendR[0]); loadM15(); loadM15();"
                            " var reply = function(st){ return {ok: true, json: function(){ return Promise.resolve({state: st, as_of: 1}); }}; };"
                            " replies[1](reply('almost'));"
                            " return new Promise(function(done){ setTimeout(function(){ replies[0](reply('against'));"
                            " setTimeout(function(){ done(el.innerHTML); }, 0); }, 0); }); })()" % r)
        self.assertIn("almost", got)
        self.assertNotIn("against", got)

    def test_brief_with_yes_rows(self):
        b = self.js_value("brief([NO, WAIT, YES, BEST], {btc: {state: 'BEAR', rsi: 32.4, close: 61959.3, ema200: 73736.56},"
                          " blocker: {ts_ms: Date.now() + 3 * 3600000 + 10000, title: 'CPI m/m'}, macro: null})")
        self.assertEqual(b["h"], "2 Yes \u00b7 1 Not yet")
        self.assertEqual(b["lbl"], "Worth a look")
        self.assertEqual(re.findall(r'class="coin">(\w+)<', b["picks"]), ["BBB", "AAA"])   # highest score first
        self.assertEqual(re.findall(r'class="ans enter"[^>]*>([^<]+)<', b["picks"]), ["Yes (early)", "Yes"])
        self.assertEqual(b["state"].count("<p"), 1)                                       # one line
        self.assertIn('class="mkt mkt-bear"', b["state"])
        line = re.sub(r"<[^>]+>", "", b["state"])
        self.assertIn("BTC 4H BEAR", line)
        self.assertIn("Next USD print CPI m/m in 3h 0m", line)
        self.assertIn("4H + daily trend picks the side \u00b7 1H divergence is the setup \u00b7 B holds above the last 1H leg \u00b7 15m MACD says enter now", line)

    def test_brief_with_only_not_yet_rows_and_a_far_print(self):
        b = self.js_value("brief([NO, WAIT], {btc: null,"
                          " blocker: {ts_ms: Date.now() + 8 * 3600000 + 10000, title: 'FOMC Statement'},"
                          " macro: {ts_ms: Date.now() + 2 * 3600000 + 10000, title: 'BOJ Policy Rate'}})")
        self.assertEqual(b["h"], "1 Not yet")
        self.assertEqual(b["lbl"], "Closest to qualifying")
        line = re.sub(r"<[^>]+>", "", b["state"])
        self.assertIn("BTC 4H not available", line)
        self.assertIn("Next USD print FOMC Statement in 8h 0m", line)
        self.assertIn("Also due BOJ Policy Rate in 2h 0m", line)

    def test_brief_of_a_scan_saved_before_the_brief_says_nothing_about_market_or_macro(self):
        b = self.js_value("brief([NO], {})")
        self.assertEqual(b["h"], "Nothing passes right now.")
        self.assertEqual(re.findall(r'class="coin">(\w+)<', b["picks"]), ["DDD"])
        for gone in ("BTC", "USD print", "Also due"):
            self.assertNotIn(gone, b["state"])
        self.assertIn("15m MACD says enter now", re.sub(r"<[^>]+>", "", b["state"]))

    def test_brief_counts_watch_but_never_shows_it(self):
        b = self.js_value("brief([YES, WATCH, NO], {})")
        self.assertEqual(b["h"], "1 Yes \u00b7 1 Watch")
        self.assertNotIn("EEE", b["picks"])
        only = self.js_value("brief([WATCH, NO], {})")                    # no Yes or Not yet: the newest No rows, never the Watch
        self.assertEqual(only["h"], "1 Watch")
        self.assertEqual(re.findall(r'class="coin">(\w+)<', only["picks"]), ["DDD"])

    def test_audit_line_counts_hidden_old_signals(self):
        got = self.js_value("[auditLine({dispatched: 9, scanned: 7, old_hidden: 5}), auditLine({dispatched: 9, scanned: 7}),"
                            " auditLine({dispatched: 9, scanned: 7, old_hidden: 1})]")
        self.assertIn("5 signals older than 3 days and already No hidden (stopped, replaced or grade C; Maybe valid stays)", got[0])
        self.assertNotIn("hidden", got[1])       # a scan saved before the cutoff, or nothing hidden
        self.assertIn("1 signal older than 3 days and already No hidden", got[2])

    def test_checks_follow_the_row(self):
        got = self.js_value("(scanMeta = {blocker: {ts_ms: 3 * 3600000, title: 'CPI m/m'}}, scanTs = 1,"
                            " [checks(YES), checks(WAIT), checks(NO)])")
        # fresh, grade, 4H trend (not checked), 4H signal (side only), price, the print inside the 12h window
        self.assertEqual([c[0] for c in got[0]], ["", "", "w", "w", "w", "", "w"])
        self.assertEqual([c[0] for c in got[1]], ["", "", "w", "w", "w", "w", "w"])
        self.assertEqual(got[0][2:5], [["w", "4H: not checked"], ["w", "Daily: not checked"], ["w", "4H signal: sets the side, needs a 1H divergence"]])
        self.assertNotIn("With trend", json.dumps(got))
        self.assertEqual(got[2][1], ["x", "Grade C, needs B or better"])
        self.assertEqual(got[0][0][1], "Fresh: 1 of 12 bars used")
        old = self.js_value("[checks(row('EEE', 'wait', 'Not yet. Watch only: old', {fresh: false, bars_ago: 14})),"
                            " checks(row('FFF', 'skip', 'No. old', {fresh: false, bars_ago: 14, status: 'extended'}))]")
        self.assertEqual(old[0][0], ["w", "Past the fresh window: 14 4H bars (limit 12), watch only"])
        self.assertEqual(old[1][0], ["w", "Past the fresh window: 14 4H bars (limit 12)"])     # moved away: Maybe valid, not failed
        dead = self.js_value("checks(row('FFF', 'skip', 'No. Stop hit.', {fresh: false, bars_ago: 14, status: 'invalidated'}))")
        self.assertEqual(dead[0], ["x", "Too old: 14 4H bars (limit 12)"])
        self.assertIn(["w", "Already ran 1.34R"], self.js_value("checks(MAYBE)"))
        one = self.js_value("(scanMeta = {}, [[1, 'on'], [-1, 'almost'], [1, 'against'], [null, null]].map(function(x){"
                            " return checks(row1h('GGG', 'enter', 'Yes.', {trend4h: x[0], m15: x[1]})).map(function(c){ return c.join(' '); }); }))")
        self.assertEqual([[c[2], c[5]] for c in one], [[" 4H: above 200 EMA", " 15m: on side"], ["x 4H: below 200 EMA", " 15m: almost"],
                                                      [" 4H: above 200 EMA", "w 15m: against"], ["w 4H: not checked", "w 15m: not checked"]])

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

    def test_building_tooltips_lead_with_their_caveat(self):
        # the opened row's Tags card shows only the first sentence
        for k in ("BUILDING", "BUILDING AT HIGHS"):
            first = self.js_value("firstSentence(TIP['" + k + "'])")
            self.assertIn("no direction", first, k)
            self.assertNotIn("usually", first, k)
            self.assertIn("no direction, not an entry signal", self.js_value("TIP['" + k + "']"), k)

    def test_building_rows_show_what_they_are_ranked_by(self):
        b = self.js_value("mvRow({base:'B1', building:true, vol3_mult:1.62, pos_in_20d:88.5, pos_in_range:40, flags:['BUILDING AT HIGHS']}, 0, false).innerHTML")
        self.assertIn('<span class="sub">3-day 1.62x</span>', b)
        self.assertIn('<span class="sub num">20-day 88.5%</span>', b)
        bare = self.js_value("mvRow({base:'B2', building:true, flags:['BUILDING']}, 0, false).innerHTML")
        mover = self.js_value("mvRow({base:'M', vol3_mult:1.62, pos_in_20d:88.5, flags:['VOLUME SPIKE']}, 0, false).innerHTML")
        for h in (bare, mover):
            self.assertNotIn(">3-day ", h)
            self.assertNotIn(">20-day ", h)

    def test_empty_filter_points_to_the_building_tab(self):
        say = lambda rows, f: self.js_value("(_mrows = " + rows + ", _mf = '" + f + "', renderMovers(), els.mvEmpty.textContent)")
        build = "[{base:'B1', building:true, flags:['BUILDING']}, {base:'B2', building:true, flags:['BUILDING']}]"
        self.assertEqual(say(build, "all"), "No movers match. 2 coin(s) are under the Building tab.")
        self.assertEqual(say(build, "hi"), "No movers match. 2 coin(s) are under the Building tab.")
        self.assertEqual(say("[{base:'M', score:5, flags:['VOLUME SPIKE']}]", "hi"), "No pairs match this filter.")
        self.assertEqual(say("[{base:'M', score:5, flags:['VOLUME SPIKE']}]", "build"), "No pairs match this filter.")
        self.assertEqual(say("[]", "all"), "No movers scan yet - hit Scan Movers.")

    PATS = ("[{id:0, pair:'BBB/USDT:USDT', tf:'4h', kind:'flag', side:'bullish', state:'forming', name:'Bull flag', n_touches:4, captured:3000},"
            " {id:1, pair:'AAA/USDT:USDT', tf:'1h', kind:'flag', side:'bearish', state:'forming', name:'Bear flag', n_touches:5, captured:3000},"
            " {id:2, pair:'CCC/USDT:USDT', tf:'4h', kind:'resistance', side:'bullish', state:'broke out', name:'Diagonal resistance', n_touches:3, captured:1000},"
            " {id:3, pair:'DDD/USDT:USDT', tf:'4h', kind:'support', side:'bullish', state:'at the line', name:'Diagonal support', n_touches:3, captured:5000},"
            " {id:4, pair:'EEE/USDT:USDT', tf:'1h', kind:'triangle', side:null, state:'forming', name:'Symmetrical triangle', n_touches:5, captured:4000}]")

    def test_pattern_rows_order_and_filters(self):
        pick = lambda f: self.js_value("ptPick(" + self.PATS + ", '" + f + "').map(function(r){ return r.id; })")
        self.assertEqual(pick("all"), [2, 3, 4, 1, 0])     # broke out, at the line, forming; newest; coin A to Z
        self.assertEqual(pick("flag"), [1, 0])
        self.assertEqual(pick("triangle"), [4])
        self.assertEqual(pick("line"), [2, 3])

    def test_the_reversal_filters_pick_only_their_kind(self):
        rows = ("[{id:0, pair:'A/USDT:USDT', tf:'1h', kind:'double', state:'forming', captured:9, now:{gap_pct:1}},"
                " {id:1, pair:'B/USDT:USDT', tf:'1h', kind:'head_shoulders', state:'forming', captured:9, now:{gap_pct:1}},"
                " {id:2, pair:'C/USDT:USDT', tf:'1h', kind:'wedge', state:'forming', captured:9, now:{progress:0.6}},"
                " {id:3, pair:'D/USDT:USDT', tf:'1h', kind:'flag', state:'forming', captured:9, now:{bars:6}}]")
        pick = lambda f: self.js_value("ptPick(" + rows + ", '" + f + "').map(function(r){ return r.id; })")
        self.assertEqual(pick("double"), [0])
        self.assertEqual(pick("head_shoulders"), [1])
        self.assertEqual(pick("wedge"), [2])
        self.assertEqual(pick("line"), [])
        self.assertEqual(self.js_value("PT_TIP"), {"flag": "FLAG", "triangle": "TRIANGLE", "resistance": "DIAGONAL RESISTANCE",
                         "support": "DIAGONAL SUPPORT", "double": "DOUBLE TOP / BOTTOM", "head_shoulders": "HEAD AND SHOULDERS", "wedge": "WEDGE"})

    def test_an_empty_reversal_filter_says_so(self):
        rows = "[{id:0, pair:'A/USDT:USDT', exchange:'binance', tf:'1h', kind:'flag', state:'forming', captured:9, now:{bars:6}}]"
        for f in ("double", "head_shoulders", "wedge"):
            got = self.js_value("(_prows = " + rows + ", _pts = '2026-01-01T00:00:00Z', _pf = '" + f + "', renderPatterns(), els.ptEmpty.textContent)")
            self.assertEqual(got, "No patterns match this filter.", f)

    def test_near_the_line_sorts_between_at_the_line_and_forming(self):
        near = (self.PATS[:-1] + ", {id:5, pair:'FFF/USDT:USDT', tf:'1h', kind:'resistance', side:'bearish',"
                " state:'near the line', name:'Diagonal resistance', n_touches:3, captured:9000}]")
        pick = lambda f: self.js_value("ptPick(" + near + ", '" + f + "').map(function(r){ return r.id; })")
        self.assertEqual(pick("all"), [2, 3, 5, 4, 1, 0])
        self.assertEqual(pick("line"), [2, 3, 5])

    def test_retest_sorts_between_broke_out_and_at_the_line(self):
        rows = (self.PATS[:-1] + ", {id:6, pair:'GGG/USDT:USDT', tf:'1h', kind:'head_shoulders', side:'bullish',"
                " state:'retest', name:'Inverse head and shoulders', n_touches:5, captured:9000, now:{break_ms:500}}]")
        pick = lambda f: self.js_value("ptPick(" + rows + ", '" + f + "').map(function(r){ return r.id; })")
        self.assertEqual(pick("all"), [2, 6, 3, 4, 1, 0])
        self.assertEqual(pick("head_shoulders"), [6])

    ORDER = ("[{id:0, pair:'B/USDT:USDT', tf:'1h', kind:'flag', state:'forming', captured:9, now:{bars:9}},"
             " {id:1, pair:'A/USDT:USDT', tf:'1h', kind:'flag', state:'forming', captured:9, now:{bars:6}},"
             " {id:2, pair:'C/USDT:USDT', tf:'1h', kind:'triangle', state:'forming', captured:9, now:{progress:0.6}},"
             " {id:3, pair:'D/USDT:USDT', tf:'1h', kind:'triangle', state:'forming', captured:9, now:{progress:0.85}},"
             " {id:4, pair:'E/USDT:USDT', tf:'1h', kind:'resistance', state:'near the line', captured:9, now:{gap_pct:1.1}},"
             " {id:5, pair:'F/USDT:USDT', tf:'1h', kind:'support', state:'at the line', captured:9, now:{gap_pct:0.4}},"
             " {id:6, pair:'G/USDT:USDT', tf:'1h', kind:'support', state:'at the line', captured:9, now:{gap_pct:0.2}},"
             " {id:7, pair:'H/USDT:USDT', tf:'4h', kind:'triangle', state:'broke out', captured:9, now:{break_ms:1000}},"
             " {id:8, pair:'I/USDT:USDT', tf:'1h', kind:'support', state:'broke out', captured:9, now:{break_ms:5000}},"
             " {id:9, pair:'J/USDT:USDT', tf:'1h', kind:'support', state:'broke out', captured:9},"
             " {id:10, pair:'A/USDT:USDT', tf:'1h', kind:'support', state:'at the line', captured:9, now:{gap_pct:0.2}}]")

    def test_pattern_rows_are_ordered_by_freshness(self):
        pick = lambda f: self.js_value("ptPick(" + self.ORDER + ", '" + f + "').map(function(r){ return r.id; })")
        # broke out: latest break first, a row saved without the fact last; lines: closest first, ties coin A to Z;
        # forming: triangles furthest along first, then flags, fewest candles first
        self.assertEqual(pick("all"), [8, 7, 9, 10, 6, 5, 4, 3, 2, 1, 0])
        self.assertEqual(pick("flag"), [1, 0])
        self.assertEqual(pick("line"), [8, 9, 10, 6, 5, 4])

    def test_now_says_one_fact_per_state(self):
        H = 3600000
        say = lambda row: self.js_value("ptNow(" + row + ")", tz="America/New_York")
        cap = "Date.UTC(2026, 11, 14, 7, 0)"
        self.assertEqual(say("{tf:'1h', captured:" + cap + ", now:{break_ms:" + cap + "}}"), "this candle, Dec 14, 3:00 PM")
        self.assertEqual(say("{tf:'1h', captured:" + cap + ", now:{break_ms:" + cap + " - %d}}" % H), "1 candle ago, Dec 14, 2:00 PM")
        self.assertEqual(say("{tf:'4h', captured:" + cap + ", now:{break_ms:" + cap + " - %d}}" % (8 * H)), "2 candles ago, Dec 14, 7:00 AM")
        self.assertEqual(say("{tf:'1h', captured:1, now:{gap_pct:0.234}}"), "0.2% away")
        self.assertEqual(say("{tf:'1h', captured:1, now:{progress:0.849}}"), "85% to the tip")
        self.assertEqual(say("{tf:'1h', captured:1, now:{bars:1}}"), "1 candle")
        self.assertEqual(say("{tf:'1h', captured:1, now:{bars:6}}"), "6 candles")
        self.assertEqual(say("{tf:'1h', captured:1}"), "\u2014")        # a row saved before the fact existed

    def test_the_scan_time_is_said_once_above_the_table(self):
        say = lambda ts: self.js_value("(_prows = [], _pts = " + ts + ", renderPatterns(), els.ptWhen.textContent)", tz="America/New_York")
        self.assertEqual(say("'2026-12-14T07:00:00+00:00'"), "Scanned Dec 14, 3:00 PM PHT")
        self.assertEqual(say("null"), "")

    def test_pattern_row_colours_only_the_name_and_shows_pht(self):
        rows = self.js_value("(function(){ var p = " + self.PATS + "; p[0].captured = Date.UTC(2026, 11, 14, 7, 0);"
                             " p[0].now = {break_ms: p[0].captured};"
                             " return p.map(ptRow); })()", tz="America/New_York")
        self.assertIn('<span class="up">Bull flag</span>', rows[0])
        self.assertIn('<span class="dn">Bear flag</span>', rows[1])
        self.assertIn('<td class="pn">Symmetrical triangle</td>', rows[4])
        self.assertIn('<td class="num" data-l="Now">this candle, Dec 14, 3:00 PM</td>', rows[0])
        self.assertIn('<td class="num" data-l="Now">\u2014</td>', rows[1])
        self.assertTrue(rows[0].index('data-l="Now"') < rows[0].index('data-l="Touches"'))
        self.assertEqual(sum(h.count('class="up"') + h.count('class="dn"') for h in rows), 4)
        for h in rows:
            for word in ("Stop", "Entry", "stop", "entry"):
                self.assertNotIn(word, h)

    def test_pattern_chart_address_and_empty_states(self):
        self.assertEqual(self.js_value("[ptSrc({id:3, pair:'DDD/USDT:USDT', tf:'4h', kind:'support', captured:5000}, true),"
                                       " ptSrc({id:0, pair:'B/USDT:USDT', tf:'1h', kind:'flag', captured:7}, false)]"),
                         ["/pattern_chart?id=3&pair=DDD%2FUSDT%3AUSDT&tf=4h&kind=support&captured=5000&w=narrow",
                          "/pattern_chart?id=0&pair=B%2FUSDT%3AUSDT&tf=1h&kind=flag&captured=7"])
        say = lambda rows, ts, f: self.js_value("(_prows = " + rows + ", _pts = " + ts + ", _pf = '" + f + "', renderPatterns(), els.ptEmpty.textContent)")
        self.assertEqual(say("[]", "null", "all"), "No scan yet. Run a scan on the Scan tab; patterns are found in the same pass.")
        self.assertEqual(say("[]", "'2026-12-14T07:00:00+00:00'", "all"), "No patterns in the last scan.")
        self.assertEqual(say("[{id:0, pair:'B/USDT:USDT', tf:'4h', kind:'flag', side:'bullish', state:'forming', name:'Bull flag', n_touches:4, captured:1}]",
                             "'2026-12-14T07:00:00+00:00'", "line"), "No patterns match this filter.")

    # One coin with a long on 1H and a short on 4H, and three patterns: two on that coin, one on another.
    LINKS = ("(function(){ function mk(side, tf, v){ var r = row('AAA', v, 'x'); r.side = side; r.exchange = 'binance';"
             " r.tfs = [tf]; r.primary_tf = tf; r.signals = {}; r.signals[tf] = row('AAA', v, 'x').signals['4h'];"
             " r.verdicts = {}; r.verdicts[tf] = {verdict: v}; return r; }"
             " pendR = [mk('bullish', '1h', 'enter'), mk('bearish', '4h', 'skip')]; hasScanned = true; _pts = 'x';"
             " _prows = [{id:0, pair:'AAA/USDT:USDT', exchange:'binance', tf:'1h', kind:'support', side:'bearish', state:'broke out',"
             "            name:'Diagonal support', n_touches:3, captured:9000, now:{break_ms:9000}},"
             "           {id:1, pair:'AAA/USDT:USDT', exchange:'binance', tf:'4h', kind:'triangle', side:null, state:'forming',"
             "            name:'Symmetrical triangle', n_touches:5, captured:9000, now:{progress:0.7}},"
             "           {id:2, pair:'BBB/USDT:USDT', exchange:'binance', tf:'1h', kind:'flag', side:'bullish', state:'forming',"
             "            name:'Bull flag', n_touches:4, captured:9000, now:{bars:6}}];"
             " return %s; })()")

    def test_a_touch_near_a_tag_button_is_not_a_tap_on_it(self):
        # the browser hands a touch on the coin's name to the pattern chip under it; only a finger on the chip itself counts
        h = self.js_value("(function(){ var chip = {getBoundingClientRect: function(){ return {left: 27, top: 309, right: 198, bottom: 334}; }};"
                          " function hit(x, y, late){ tapAt = [x, y, 1000]; return chipHit({target: {closest: function(){ return chip; }}, timeStamp: late || 1010}, '.pchip') === chip; }"
                          " var r = [hit(50, 292), hit(50, 301), hit(50, 320), hit(50, 306), hit(50, 292, 5000)]; tapAt = null;"
                          " r.push(chipHit({target: {closest: function(){ return chip; }}, timeStamp: 1}, '.pchip') === chip); return r; })()")
        self.assertEqual(h, [False, False, True, True, True, True])   # name, name's foot, chip, 3px above it, a later mouse click, no touch at all

    def test_scan_row_shows_its_coins_first_pattern_and_the_count(self):
        h = self.js_value(self.LINKS % "[patChips(pendR[0]), patChips(pendR[1]), patChips({pair:'ZZZ/USDT:USDT', exchange:'binance'})]")
        for chip in h[:2]:                                   # both sides of the coin carry it
            self.assertIn('class="tag pchip" data-pid="0"', chip)
            self.assertIn(">Diagonal support broke out 1H</button>", chip)
            self.assertIn('<span class="tag">+1</span>', chip)
            self.assertIn("title=", chip)                    # the Tags text for a diagonal support
        self.assertEqual(h[2], "")

    def test_a_pattern_on_another_exchange_is_not_this_rows(self):
        self.assertEqual(self.js_value(self.LINKS % "patChips({pair:'AAA/USDT:USDT', exchange:'okx'})"), "")

    def test_collapsed_row_and_tags_card_carry_the_chips(self):
        row, card = self.js_value(self.LINKS % "[buildRow(pendR[0]), tagsCard(pendR[0])]")
        self.assertIn('data-pid="0"', row)
        self.assertNotIn('data-pid="1"', row)
        self.assertIn('data-pid="0"', card)
        self.assertIn('data-pid="1"', card)                  # the opened row lists every pattern
        self.assertIn(">Symmetrical triangle forming 4H</button>", card)

    def test_divergence_cell_lists_the_coins_divergences_own_timeframe_first(self):
        d = self.js_value(self.LINKS % "[ptDivs(_prows[0]), ptDivs(_prows[1]), ptDivs(_prows[2])]")
        self.assertEqual([(x["side"], x["tf"], x["ans"]) for x in d[0]], [("bullish", "1h", "Yes"), ("bearish", "4h", "No")])
        self.assertEqual([(x["side"], x["tf"]) for x in d[1]], [("bearish", "4h"), ("bullish", "1h")])
        self.assertEqual(d[0][0]["k"], "AAA/USDT:USDT|bullish")
        self.assertEqual(d[2], [])
        rows = self.js_value(self.LINKS % "[ptRow(_prows[0]), ptRow(_prows[2])]")
        self.assertIn('<button type="button" class="tag pdiv" data-k="AAA/USDT:USDT|bullish">Bullish 1H &middot; Yes</button>', rows[0])
        self.assertIn('data-k="AAA/USDT:USDT|bearish">Bearish 4H &middot; No</button>', rows[0])
        self.assertIn('<td data-l="Divergence">\u2014</td>', rows[1])
        self.assertTrue(rows[0].index('data-l="Now"') < rows[0].index('data-l="Divergence"') < rows[0].index('data-l="Touches"'))
        for h in rows:
            for word in ("Stop", "Entry", "stop", "entry"):
                self.assertNotIn(word, h)

    def test_a_chip_opens_that_pattern_on_the_patterns_tab(self):
        got = self.js_value(self.LINKS % "(function(){ var shown; showPg = function(n){ shown = n; }; _pf = 'flag';"
                                         " openPattern(1); return [shown, _pf, _popen]; })()")
        self.assertEqual(got, ["patterns", "all", 1])

    def test_patterns_list_shows_the_first_40_until_unfolded_or_a_later_row_is_opened(self):
        many = ("_prows = Array.from({length: 50}, function(_, i){ return {id:i, pair:'C' + (100 + i) + '/USDT:USDT', exchange:'binance',"
                " tf:'1h', kind:'flag', name:'Bull flag', side:'bullish', state:'forming', age:i, n_touches:4, captured:7}; }),"
                " _pts = '2026-12-14T00:00:00Z', _popen = null, _pall = false,")
        shown = "[(els.ptB.innerHTML.match(/class=\"row\"/g) || []).length, els.ptFold.textContent, els.ptFold.style.display]"
        self.assertEqual(self.js_value("(" + many + " renderPatterns(), " + shown + ")"), [40, "Show all 50 patterns", ""])
        self.assertEqual(self.js_value("(" + many + " _pall = true, renderPatterns(), " + shown + ")"), [50, "Show the first 40 only", ""])
        self.assertEqual(self.js_value("(" + many + " _popen = 49, renderPatterns(), " + shown + ")")[0], 50)   # row 49 sorts last
        self.assertEqual(self.js_value("(" + many + " _prows = _prows.slice(0, 40), renderPatterns(), " + shown + ")")[2], "none")

    def test_a_divergence_opens_that_scan_row(self):
        got = self.js_value(self.LINKS % "(function(){ var shown; showPg = function(n){ shown = n; }; showNo = false; af = 'bull';"
                                         " openScanRow('AAA/USDT:USDT|bearish');"
                                         " return [shown, openKey, af, showNo]; })()")
        self.assertEqual(got, ["scan", "AAA/USDT:USDT|bearish", "all", True])    # a hidden No row is unfiltered and unfolded

    def test_a_scan_that_stops_early_still_loads_its_patterns(self):
        """The server has saved the partial scan's patterns: chips from the scan before would open nothing."""
        got = self.js_value("(function(){ var urls = []; fetch = function(u){ urls.push(u); return new Promise(function(){}); };"
                            " setTimeout = function(f){ f(); }; pendR = [YES]; scanStopped('The connection was lost.'); return urls; })()")
        self.assertEqual(got, ["/patterns"])

    def test_an_older_patterns_reply_is_dropped(self):
        got = self.js_value("(function(){ var replies = [];"
                            " fetch = function(){ return new Promise(function(ok){ replies.push(ok); }); };"
                            " var reply = function(ts){ return {json: function(){ return {rows: [{id: 0, pair: ts + '/USDT:USDT'}], ts: ts}; }}; };"
                            " loadPatterns(); loadPatterns();"
                            " replies[1](reply('NEW'));"
                            " return new Promise(function(done){ setTimeout(function(){ replies[0](reply('OLD'));"
                            " setTimeout(function(){ done([_pts, _prows[0].pair]); }, 0); }, 0); }); })()")
        self.assertEqual(got, ["NEW", "NEW/USDT:USDT"])

    def test_pattern_samples_meet_the_scanner_rules(self):
        names = ['FLAG', 'TRIANGLE', 'DIAGONAL RESISTANCE', 'DIAGONAL SUPPORT']
        d = dict(zip(names, self.js_value(json.dumps(names) + ".map(tagSampleData)")))
        self.assertEqual(self.js_value("['DOUBLE TOP / BOTTOM','HEAD AND SHOULDERS','WEDGE'].map(function(k){ return !!tagSampleData(k).rings.length; })"),
                         [True, True, True])
        at = lambda l, i: l[1] + (l[3] - l[1]) * (i - l[0]) / (l[2] - l[0])
        for k, s in d.items():
            self.assertTrue(s["rings"], k)
            for i, p in s["rings"]:      # every ring sits on a line
                self.assertTrue(any(abs(at(l, i) - p) < 1e-9 for l in s["lines"]), (k, i))
        cs = d["FLAG"]["candles"]
        p0, lo, p1, hi = d["FLAG"]["pole"]
        rng = sum(c["h"] - c["l"] for c in cs) / len(cs)
        self.assertTrue(p1 - p0 <= 10 and hi - lo >= 3 * rng)                       # 3 ATR within 10 candles
        self.assertTrue(5 <= len(cs) - 1 - p1 <= 30)                                  # then 5 to 30 candles
        self.assertLess(hi - min(c["l"] for c in cs[p1:]), 0.5 * (hi - lo))          # giving back under half
        tri = d["TRIANGLE"]
        self.assertEqual(len(tri["rings"]), 5)
        (a1, p1_, b1, q1, _), (a2, p2, b2, q2, _) = tri["lines"]
        s1, s2 = (q1 - p1_) / (b1 - a1), (q2 - p2) / (b2 - a2)
        apex = a1 + (at(tri["lines"][1], a1) - p1_) / (s1 - s2)
        t0, last = min(i for i, _ in tri["rings"]), len(tri["candles"]) - 1
        self.assertTrue(0.5 <= (last - t0) / (apex - t0) <= 0.9, (last, t0, apex))
        for k, upper in (("DIAGONAL RESISTANCE", True), ("DIAGONAL SUPPORT", False)):
            s, line = d[k], d[k]["lines"][0]
            t = [i for i, _ in s["rings"]]
            self.assertTrue(len(t) == 3 and t[-1] - t[0] >= 30, k)
            for i in range(t[0], t[-1] + 1):                                          # no close beyond it
                self.assertTrue((s["candles"][i]["c"] <= at(line, i)) if upper else (s["candles"][i]["c"] >= at(line, i)), (k, i))

    def test_reversal_samples_are_found_by_the_scanner(self):
        want = {'DOUBLE TOP / BOTTOM': ("double", "BOTTOM", "bullish"),
                'HEAD AND SHOULDERS': ("head_shoulders", "INVERSE", "bullish"),
                'WEDGE': ("wedge", "FALLING", "bullish")}
        d = dict(zip(want, self.js_value(json.dumps(list(want)) + ".map(function(k){ return tagSampleData(k).candles; })")))
        for k, (kind, sub, side) in want.items():
            df = pd.DataFrame(d[k]).rename(columns={"o": "open", "h": "high", "l": "low", "c": "close"})
            df["volume"] = 1.0
            df.index = pd.date_range("2026-01-01", periods=len(df), freq="4h")
            got = [p for p in m.detect_patterns(df.join(m.compute_indicators(df)[["atr"]])) if p["kind"] == kind]
            self.assertEqual([(p["sub"], p["side"], p["state"]) for p in got], [(sub, side, "forming")], k)


def real_rows():
    """Rows as the scan builds them: one coin diverging on 4H and 1H (the 4H one dead, so 1H answers),
    one 1H-only row, one 4H-only row, with and without flow / mover context."""
    def sigs(tf, **kw):
        out = m.signals_for_tf(wave_df(LONG, freq=tf), tf, m.STRICTNESS["balanced"], 100.5,
                               kw.pop("pair", "ENS/USDT:USDT"), 9e7)
        for s in out:
            s.pop("_df"), s.pop("_d")
            s.update(kw)
        return out

    flow = {"quadrant": "CAPITULATION", "flags": ["HIGH OI/VOL"], "oi_chg_pct": -29.1, "price_chg_pct": -28.6,
            "funding_day_pct": 0.0112}
    mover = {"chg_1d_pct": -5.31, "chg_live_pct": 1.2, "range_mult": 1.61, "vol_mult": 0.97, "pdh": 104.0,
             "pdl": 96.0, "r_hi": 120.0, "r_lo": 95.0, "pos_in_range": 22.0, "to_r_hi_pct": 19.4,
             "to_r_lo_pct": 5.5, "flags": ["BIG MOVE", "RANGE EXPANSION"]}
    both = m.build_rows(sigs("4h", status="invalidated") + sigs("1h"), mover, flow)[0]
    one = m.build_rows(sigs("1h", pair="SOL/USDT:USDT", base="SOL", trend4h=-1))[0]  # 4H against: Not yet
    four = m.build_rows(sigs("4h", pair="XRP/USDT:USDT", base="XRP", fresh=True, bars_ago=2), None, None,
                        "no daily candles")[0]
    for r, v in ((both, "binance"), (one, "okx"), (four, "binance")):
        r.update(exchange=v, venue_tags=[])
    both["venue_tags"], one["venue_tags"] = ["ALSO ON OKX, BYBIT"], ["NOT ON BINANCE"]
    return [both, one, four]


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class OpenedRow(PageLogic):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.js += "\nvar REAL = " + json.dumps(real_rows()) + ", BOTH = REAL[0], ONE = REAL[1], FOUR = REAL[2];" \
                  "\npendR = REAL; scanMeta = {exchange: 'all', min_weekly_vol: 7e7, btc: null, blocker: null}; scanTs = Date.now();" \
                  "\nfunction vary(r, o){ var c = JSON.parse(JSON.stringify(r)); Object.keys(o).forEach(function(k){ " \
                  "if(k === 'sig') Object.assign(c.signals[c.primary_tf], o.sig); else c[k] = o[k]; }); return c; }" \
                  "\nfunction text(h){ return h.replace(/<[^>]+>/g, ' ').replace(/\\s+/g, ' '); }"

    def test_filters_4h_only_1h_only_and_both(self):
        got = self.js_value("['both', 'h4', 'h1', 'all', 'live'].map(function(f){ return REAL.map(function(r){ return matches(r, f); }); })")
        self.assertEqual(got, [[True, False, False], [False, False, True], [False, True, False],
                               [True, True, True], [True, True, True]])
        no = self.js_value("(function(){ var r = vary(FOUR, {entry: {verdict: 'skip', reason: 'No.'}}); return [matches(r, 'h4'), matches(r, 'all')]; })()")
        self.assertEqual(no, [False, True])       # like the other filters: No rows only under All
        # rows as build_rows makes them: All 4H takes the 4H+1H and the 4H-only row, not the 1H-only one, at any answer
        self.assertEqual(self.js_value("REAL.map(function(r){ return [r.tfs, matches(r, 'any4h')]; })"),
                         [[["4h", "1h"], True], [["1h"], False], [["4h"], True]])
        dead = self.js_value("[BOTH, FOUR, ONE].map(function(r){ return matches(vary(r, {entry: {verdict: 'skip', reason: 'No.'}}), 'any4h'); })")
        self.assertEqual(dead, [True, True, False])

    def test_tabs_only_when_both_timeframes_diverge_and_open_on_the_answer(self):
        got = self.js_value("(openTf = null, [BOTH.primary_tf, shownTf(BOTH), detailRow(BOTH), detailRow(ONE), detailRow(FOUR)])")
        self.assertEqual(got[:2], ["1h", "1h"])
        self.assertEqual(re.findall(r'data-tf="(\w+)" aria-pressed="(\w+)"', got[2]), [("4h", "false"), ("1h", "true")])
        self.assertRegex(got[2], r'data-tf="1h" aria-pressed="true">1H<span class="sr">, gives the answer')
        self.assertIn("the 4H | 1H switch on the chart", re.sub(r"<[^>]+>", "", got[2]))
        self.assertIn('data-chart-tf="1h"', got[2])
        self.assertNotIn("alone this would be", got[2])
        self.assertIn("Both 4H and 1H show the same bullish divergence", re.sub(r"<[^>]+>", "", got[2]))
        for one in got[3:]:
            self.assertNotIn('class="tfsw"', one)
            self.assertNotIn("show the same", one)

    def test_the_other_tab_changes_the_chart_and_says_its_own_verdict_but_not_the_answer(self):
        a, b = self.js_value("(function(){ openTf = null; var a = detailRow(BOTH); openTf = '4h'; return [a, detailRow(BOTH)]; })()")
        strip = lambda h: re.search(r'<div class="verdict">.*?id="m15Now"', h, re.S).group(0)
        self.assertEqual(strip(a), strip(b))                    # the row's answer does not move with the tab
        self.assertIn('data-chart-tf="4h"', b)
        self.assertNotIn('data-chart-tf="1h"', b)
        self.assertRegex(re.sub(r"<[^>]+>", "", b), r"On 4H alone this would be: No\. Price already hit the stop")
        self.assertEqual(re.findall(r'data-tf="(\w+)" aria-pressed="true"', b), ["4h"])
        self.assertEqual(self.js_value("(openTf = '4h', shownTf(ONE))"), "1h")     # a tab the row does not have

    def test_the_timeframe_switch_sits_in_the_chart_header(self):
        head = lambda h: re.search(r'<div class="chead">(.*?)<div class="cbox[^>]*>', h, re.S)
        a, b, one, four, watch, src = self.js_value(
            "(function(){ openTf = null; var a = detailRow(BOTH); openTf = '4h'; var b = detailRow(BOTH), s = chartSrc(BOTH, shownTf(BOTH), 'now', 1, false);"
            " openTf = null; return [a, b, detailRow(ONE), detailRow(FOUR), detailRow(WATCH), s]; })()")
        for h, tf, other in ((a, "1h", "4h"), (b, "4h", "1h")):
            self.assertEqual(h.count('class="tfsw"'), 1)                 # one switch, and it is the chart's
            self.assertRegex(head(h).group(1), r'<span class="cname"><b>\w+</b><div class="tfsw" role="group" aria-label="Timeframe shown">')
            self.assertNotIn('class="tfb"', head(h).group(1))            # the pressed tab is the badge
            self.assertEqual(re.findall(r'data-tf="(\w+)" aria-pressed="(\w+)"', head(h).group(1)),
                             [("4h", str(tf == "4h").lower()), ("1h", str(tf == "1h").lower())])
            self.assertIn('data-chart-tf="%s"' % tf, head(h).group(0))
            self.assertNotIn('data-chart-tf="%s"' % other, h)
        self.assertIn("&tf=4h&", src)                                    # the other tab asks for its own candles and markup
        self.assertLess(b.index('class="tfsw"'), b.index('class="alone"'))   # the note opens under the switch, not above it
        for h, tf in ((one, "1H"), (four, "4H")):                        # one timeframe: the badge, as before
            self.assertNotIn('class="tfsw"', h)
            self.assertIn('<span class="tfb">%s</span>' % tf, head(h).group(1))
        self.assertNotIn('class="tfsw"', watch)
        self.assertNotIn('class="alone"', a)

    def test_score_card_is_drawn_from_the_backend_parts(self):
        full = [dict(p, checked=True) for p in m.score_parts(dict(side="bullish", price_atr=2.0, macd_frac=0.5,
                bump_frac=0.75, zero_ok=True, vol_dry=False, wick=True, triple=False), True, 9.0, 0.02, "BULL")]
        got = self.js_value("(function(){ var s = BOTH.signals['1h']; var a = text(scoreCard(s, '1h')); "
                            "var c = text(scoreCard(Object.assign({}, s, {score: 60, partial: false, oi_chg_pct: 9, score_parts: %s}), '1h'));"
                            " return [a, c, s.score, s.score_parts]; })()" % json.dumps(full))
        parts = got[3]
        ps = sum(p["pts"] for p in parts if p["group"] == "pattern")
        self.assertIn("Pattern %d / 70" % round(ps), got[0])
        self.assertIn("Context 0 / 0", got[0])                  # no context was fetched for this fixture
        self.assertEqual(got[0].count("not checked"), 3)
        self.assertIn("scaled to 100", got[0])
        self.assertIn("Score %d of 100" % got[2], got[0])
        self.assertIn("Pattern 52 / 70", got[1])
        self.assertIn("Context 10 / 30", got[1])                # 10 + 10 - 10
        self.assertIn("-10 / 10", got[1])
        self.assertIn("costs 10 points", got[1])
        self.assertNotIn("scaled to 100", got[1])

    def test_trend_words_for_every_regime_and_missing_btc(self):
        got = self.js_value("[['WITH TREND', 'BULL'], ['CHOP', 'CHOP'], ['COUNTER TREND', 'BEAR'], ['COUNTER TREND', 'BULL'],"
                            " ['COUNTER TREND', null]].map(function(x){ return trendSay(BOTH, {regime: x[0], btc_state: x[1]}); })")
        for want, say in zip(("same way", "no clear direction", "moving the other way", "wrong side of its own 200 EMA",
                              "BTC data was unavailable"), got):
            self.assertIn(want, say)
        self.assertIn("a bet on a fall", self.js_value("trendSay(vary(BOTH, {side: 'bearish'}), {regime: 'COUNTER TREND', btc_state: 'BULL'})"))

    def test_positioning_words_for_every_quadrant_flag_and_missing_data(self):
        groups = re.search(r"var TAG_GROUPS = \[(.*?)\n\];", self.js, re.S).group(1)
        flow_tags = [k for line in groups.splitlines() if "'flow'" in line
                     for k in re.findall(r"'([^']+)'", line.split(", [", 1)[-1]) if k not in ("7d OI", "+ PATTERN")]
        self.assertEqual(len(flow_tags), 8)
        quads, flags = flow_tags[:4], flow_tags[4:]
        got = self.js_value("[%s.map(function(q){ return flowSay({flow: {quadrant: q, flags: [], funding_day_pct: 0.01}}); }),"
                            " %s.map(function(f){ return flowSay({flow: {quadrant: 'NEW LONGS', flags: [f], funding_day_pct: 0.01}}); }),"
                            " flowSay({flow: null}), flowSay({flow: null, context_error: 'no daily candles'}),"
                            " flowSay({flow: {quadrant: null, flags: [], oi_chg_pct: 1.2}}),"
                            " flowSay({flow: {quadrant: 'NEW SHORTS', flags: [], funding_day_pct: null}})]"
                            % (json.dumps(quads), json.dumps(flags)))
        self.assertEqual(len(set(got[0])), 4)                   # a sentence of its own per quadrant
        base = got[0][quads.index("NEW LONGS")]
        for say in got[1]:
            self.assertGreater(len(say), len(base) + 20)        # every flag adds its own sentence
        self.assertEqual(len(set(got[1])), 4)
        self.assertIn("unavailable", got[2])
        self.assertIn("no daily candles", got[3])
        self.assertIn("barely changed", got[4])
        self.assertIn("Funding is not reported", got[5])
        for say in got[0] + got[1] + got[2:]:
            self.assertNotRegex(say, r"undefined|NaN|null")

    def test_daily_bar_and_market_words(self):
        got = self.js_value("[daySay(BOTH), daySay(ONE), daySay(vary(BOTH, {mover: {chg_1d_pct: 1.1, vol_mult: null, range_mult: null,"
                            " pos_in_range: 90, flags: ['ABOVE 7D HIGH']}})), marketSay(BOTH), marketSay(ONE),"
                            " marketSay(vary(FOUR, {weekly_volume: 1e7})), (scanMeta.exchange = 'binance', marketSay(FOUR))]")
        self.assertRegex(got[0], r"A big down day on normal volume.*near the bottom of its week.*unusually wide")
        self.assertIn("unavailable", got[1])
        self.assertRegex(got[2], r"An ordinary up day.*above its 7-day high")
        self.assertIn("OKX, BYBIT", got[3])
        self.assertIn("Binance does not list", got[4])
        self.assertIn("below the volume floor", got[5])
        self.assertIn("Only this exchange was scanned", got[6])
        for say in got:
            self.assertNotRegex(say, r"undefined|NaN|null")

    def test_opened_row_never_prints_undefined_whatever_is_missing(self):
        got = self.js_value("(function(){ var out = []; [BOTH, ONE, FOUR, vary(BOTH, {flow: {quadrant: null, flags: [], oi_chg_pct: 0.4}}),"
                            " vary(ONE, {weekly_volume: null, sig: {trigger_price: 99.1, forming: true, trigger_first: true, targets_from: 'trigger'}}),"
                            " vary(FOUR, {side: 'bearish', macro: 'MACRO CPI m/m in 20h'})].forEach(function(r){"
                            " r.tfs.forEach(function(t){ openTf = t; out.push(text(detailRow(r))); }); }); return out; })()")
        self.assertEqual(len(got), 8)
        for h in got:
            self.assertNotRegex(h, r"undefined|NaN|\bnull\b|\de-\d")
            for want in ("In plain words", "How to read it", "Stop", "Entry", "Now", "1R", "2R", "3R", "Structure",
                         "Trend", "Positioning", "Last daily bar", "Market", "The setup", "Score", "Tags",
                         "Words used here", "PHT", "Data from"):
                self.assertIn(want, h, want)
        self.assertIn("traded a week", got[0])
        self.assertIn("trigger price", got[6])
        self.assertIn("two highs", got[7])                       # mirrored wording for a bearish row
        self.assertIn("higher high", got[7])
        self.assertIn("two lows", got[0])
        self.assertIn("lower low", got[0])

    def test_tags_card_gives_each_tag_the_first_sentence_of_its_definition(self):
        got = self.js_value("[tagsCard(BOTH), tagsCard(vary(ONE, {sig: {tags: []}, venue_tags: [], macro: null}))]")
        self.assertIn('<span class="tag t-flow" title="Price down + OI down: longs closing. Movement without new conviction.">CAPITULATION</span>', got[0])
        self.assertIn('<span class="m">Price down + OI down: longs closing.</span>', got[0])
        self.assertIn(">ALSO ON OKX, BYBIT</span>", got[0])
        self.assertIn("No tags", got[1])

    # ── the chart: two views, fetched when the row opens ──
    F = ("{as_of_ms: Date.UTC(2026, 10, 22, 7, 42), forming: false, last: 10.36, chg_pct: 3.6, chg_r: 0.7, high: 10.4,"
         " low: 9.9, stop_touched: false, stop_ms: null, stop_on_live: false, best_r: 0.8, bars_since: 5, closed: {}}")

    def facts(self, **kw):
        return "Object.assign(%s, %s)" % (self.F, json.dumps(kw))

    def test_chart_block_opens_on_now_with_a_switch_refresh_and_reserved_space(self):
        now, sig = self.js_value("(function(){ openView = 'now'; var a = chartBlock(ONE, '1h'); openView = 'signal'; "
                                 "var b = chartBlock(ONE, '1h'); openView = 'now'; return [a, b]; })()")
        self.assertEqual(self.js_value("openView"), "now")
        self.assertEqual(re.findall(r'data-view="(\w+)" aria-pressed="(\w+)">([^<]+)<', now),
                         [("signal", "false", "At the signal"), ("now", "true", "Now")])
        self.assertEqual(re.findall(r'data-view="(\w+)" aria-pressed="true"', sig), ["signal"])
        self.assertIn('onclick="loadChart(true)">Refresh</button>', now)
        self.assertNotIn("Refresh", sig)                         # nothing to refresh on the frozen view
        for h in (now, sig):
            self.assertIn('<div class="cbox" id="chBox" data-chart-tf="1h">', h)
            self.assertIn('role="status">Fetching candles from OKX', h)
            self.assertNotIn("<img", h)                          # the image arrives with its facts
            self.assertIn('id="chAsOf"', h)
            self.assertIn('id="lvNow"', h)
        self.assertIn("nothing after it is drawn", sig)
        self.assertIn("dotted line marked Now is the last price", now)

    def test_chart_address_names_the_view_and_is_unique_per_fetch(self):
        got = self.js_value("[chartSrc(ONE, '1h', 'now', 111, false), chartSrc(ONE, '1h', 'signal', 222, true)]")
        self.assertEqual(got, ["/chart?pair=SOL%2FUSDT%3AUSDT&side=bullish&tf=1h&view=now&v=111",
                               "/chart?pair=SOL%2FUSDT%3AUSDT&side=bullish&tf=1h&view=signal&w=narrow&v=222"])
        pat = ("(_prows = [{id:4, pair:ONE.pair, exchange:ONE.exchange, tf:'4h', kind:'flag', state:'forming', captured:7},"
               " {id:5, pair:ONE.pair, exchange:ONE.exchange, tf:'1h', kind:'support', state:'at the line', captured:9}],"
               " [chartSrc(ONE, '1h', 'now', 111, false), chartSrc(ONE, '1h', 'signal', 111, false)])")
        self.assertEqual(self.js_value(pat), ["/chart?pair=SOL%2FUSDT%3AUSDT&side=bullish&tf=1h&view=now&v=111&pat=5&pcap=9",
                                              "/chart?pair=SOL%2FUSDT%3AUSDT&side=bullish&tf=1h&view=signal&v=111"])
        src = re.search(r"function showChart\(.*?\n\}", self.js, re.S).group(0)
        for want in ("f.as_of_ms", "zoomChart(this.href, this.dataset.cap)", "'candles as of ' + phtTime(f.as_of_ms) + ' PHT'",
                     "chartFailed(", "lvNow"):
            self.assertIn(want, src, want)
        load = re.search(r"function loadChart\(.*?\n\}", self.js, re.S).group(0)
        for want in ("/chart_facts?", "&refresh=1", "chartFailed(", "seq !== chartSeq"):
            self.assertIn(want, load, want)
        fail = re.search(r"function chartFailed\(.*?\n\}", self.js, re.S).group(0)
        self.assertIn('onclick="loadChart(true)">Try again</button>', fail)

    def test_plain_words_since_the_signal(self):
        bear = "vary(ONE, {side: 'bearish'})"
        cases = [
            ("ONE", self.facts(), r"^Since the signal, price went up 3\.6% \(0\.7R toward the targets\) and has not touched the stop\.$"),
            (bear, self.facts(chg_pct=-3.6), r"price went down 3\.6% \(0\.7R toward the targets\) and has not touched the stop"),
            ("ONE", self.facts(chg_pct=-1.2, chg_r=-0.4), r"price went down 1\.2%, against the trade \(0\.4R toward the stop\), but has not touched it"),
            (bear, self.facts(chg_pct=1.2, chg_r=-0.4), r"price went up 1\.2%, against the trade \(0\.4R toward the stop\)"),
            ("ONE", self.facts(chg_pct=0.1, chg_r=0.03), r"price has barely moved \(\+0\.1%, 0\.03R\) and has not touched the stop"),
            ("ONE", self.facts(best_r=1.4), r"went as far as 1\.4R toward the targets: the move has happened\. It is now up 3\.6% from the signal \(0\.7R\) and has not touched the stop"),
            ("ONE", self.facts(stop_touched=True, stop_ms=1795323600000), r"price traded through the stop \(Nov 22, 1:00 PM PHT\)\. The setup has failed\.$"),
            (bear, self.facts(stop_touched=True, stop_ms=1795323600000, stop_on_live=True, forming=True, best_r=1.2),
             r"through the stop on the candle that is still open \(Nov 22, 1:00 PM PHT\)\. The setup has failed\. It also got as far as 1\.2R toward the targets\. The last candle is still open, so this can change\.$"),
            ("ONE", self.facts(forming=True), r"has not touched the stop\. The last candle is still open, so this can change\.$"),
            ("ONE", self.facts(high=None, low=None, bars_since=0, forming=True), r"^Nothing has happened since the signal yet: its bar is the latest one and is still open\.$"),
        ]
        got = self.js_value("[" + ", ".join("nowSay(%s, null, %s)" % (r, f) for r, f, _ in cases) + "]")
        for say, (_, _, want) in zip(got, cases):
            self.assertRegex(say, want)
            self.assertNotRegex(say, r"undefined|NaN|null")

    def test_stale_answer_warning_only_when_the_facts_contradict_a_live_answer(self):
        yes = "vary(ONE, {entry: {verdict: 'enter', reason: 'Yes (confirmed).'}, sig: {forming: false}})"
        no = "vary(ONE, {entry: {verdict: 'skip', reason: 'No.'}})"
        got = self.js_value("[staleSay(%s, %s), staleSay(ONE, %s), staleSay(%s, %s), staleSay(%s, %s), staleSay(ONE, %s), staleHtml('x'), staleHtml('')]"
                            % (yes, self.facts(stop_touched=True), self.facts(best_r=1.4), yes, self.facts(),
                               no, self.facts(stop_touched=True, best_r=2), self.facts(best_r=0.99)))
        self.assertRegex(got[0], r"The scan answered Yes, but price has since traded through the stop\. That answer is out of date\.")
        self.assertRegex(got[1], r"The scan answered Not yet, but price has since gone 1\.4R toward the targets")
        self.assertEqual(got[2:5], ["", "", ""])                # nothing contradicts; a No stays a No; 0.99R is not 1R
        maybe = "vary(ONE, {entry: {verdict: 'maybe', reason: 'Maybe valid.'}})"
        mb = self.js_value("[staleSay(%s, %s), staleSay(%s, %s)]" % (maybe, self.facts(best_r=1.4), maybe, self.facts(stop_touched=True)))
        self.assertEqual(mb[0], "")                             # it already ran: 1R is not news
        self.assertRegex(mb[1], r"The scan answered Maybe valid, but price has since traded through the stop")
        self.assertIn('onclick="startScan()">Scan again</button>', got[5])
        self.assertIn("Out of date", got[5])
        self.assertEqual(got[6], "")

    def test_now_cell_says_whether_its_price_is_the_scans_or_fresh(self):
        got = self.js_value("(function(){ var s = ONE.signals['1h']; return [levelsStrip(ONE, s, '1h'), text(nowCell(s, s.entry_ref_price * 1.02))]; })()")
        self.assertIn('id="lvNow" title="price at the scan"', got[0])          # showChart() retitles it with the fresh price's time
        self.assertRegex(got[1], r"Now [\d.]+ \+2\.0%")
        self.assertIn("cell.title = 'fresh price, ' + phtTime(f.as_of_ms) + ' PHT'", self.js)

    def test_every_clock_time_is_12_hour_philippine_time_whatever_the_zone(self):
        expr = ("[new Date(2026, 0, 1).getTimezoneOffset(), phtTime(new Date('2026-11-21T05:00:00Z')),"
                " phtTime(new Date('2026-11-20T16:05:09Z'), true), calDayKey(new Date('2026-11-20T17:00:00Z')),"
                " calDayLabel(new Date('2026-11-20T17:00:00Z')), calHM(new Date('2026-11-21T13:30:00Z')),"
                " phtParts(new Date('2026-11-20T23:30:00Z')).h, calFFUrl(new Date('2026-11-20T17:00:00Z'))]")
        want = ["1:00 PM", "12:05:09 AM", "2026-11-21", "Sat 21 Nov", "9:30 PM", 7,
                "https://www.forexfactory.com/calendar?day=nov21.2026"]
        for tz, offset in (("America/New_York", 300), ("Asia/Manila", -480), ("UTC", 0)):
            got = self.js_value(expr, tz=tz)
            self.assertEqual((got[0], got[1:]), (offset, want), tz)

    def test_glossary_is_a_closed_details_with_the_ten_terms(self):
        got = self.js_value("[words(true), words(false)]")
        self.assertTrue(got[0].startswith('<details class="words"><summary>Words used here</summary>'))
        self.assertNotIn("<details open", got[0])
        self.assertEqual(re.findall(r"<dt>([^<]+)</dt>", got[0]),
                         ["Divergence", "MACD", "R", "Stop", "Grade and score", "Counter trend", "Open interest (OI)",
                          "Funding", "200 EMA", "PHT"])
        self.assertIn("new low", got[0])
        self.assertIn("new high", got[1])


if __name__ == "__main__":
    unittest.main()
