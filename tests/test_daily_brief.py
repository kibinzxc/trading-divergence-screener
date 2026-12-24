"""Tests for the News tab's daily brief (/daily_brief). No network: http_get is replaced."""
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock
from email.utils import format_datetime
from xml.sax.saxutils import escape

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import daily_brief as db  # noqa: E402
import macd_divergence_screener_v5 as m  # noqa: E402
from test_app import STUB  # noqa: E402

NOW = dt.datetime(2026, 12, 23, 6, 0, tzinfo=dt.timezone.utc)       # 2:00 PM PHT


def rss(*items):
    """items: (title, hours ago or None, summary, url)"""
    body = ""
    for title, ago, *rest in items:
        summary, url = (list(rest) + ["", ""])[:2]
        date = "" if ago is None else f"<pubDate>{format_datetime(NOW - dt.timedelta(hours=ago))}</pubDate>"
        body += (f"<item><title>{escape(title)}</title><link>{escape(url or 'https://x.test/' + str(abs(hash(title))))}</link>"
                 f"<description>{escape(summary)}</description>{date}</item>")
    return f"<?xml version='1.0'?><rss><channel><title>feed</title>{body}</channel></rss>".encode()


def fng(value, prev, label="Fear"):
    return json.dumps({"data": [{"value": str(value), "value_classification": label},
                                {"value": str(prev), "value_classification": "Fear"}]}).encode()


def binance(price, chg):
    return json.dumps({"lastPrice": str(price), "priceChangePercent": str(chg)}).encode()


SURGE = ("Bitcoin surges above $49,000 as quantum fears ease", 2,
         "Bitcoin briefly reached $49,580 before pulling back, after new research on quantum threats.")
HACK = ("Exchange hack drains $90 million in crypto", 3)
ETF = ("Ethereum ETF inflows hit a three-month high", 5)
BANK = ("Large bank rolls out crypto custody", 6)


def event(hours, title="Core PCE Price Index m/m", cur="USD", impact="High", mover=True):
    return {"ts": (NOW + dt.timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ"), "currency": cur, "title": title,
            "impact": impact, "mover": mover}


class Base(unittest.TestCase):
    def setUp(self):
        self.path = os.path.join(tempfile.mkdtemp(), "daily_brief_state.json")
        self.web = {db.FEEDS["CoinDesk"]: rss(SURGE, HACK), db.FEEDS["Cointelegraph"]: rss(ETF),
                    db.FEEDS["Decrypt"]: rss(BANK), db.FEEDS["The Block"]: rss(),
                    db.FNG_URL: fng(45, 40), "symbol=BTC": binance(49100, 4.2), "symbol=ETH": binance(1550, 2.5)}
        self.calls = []

        def get(url):
            self.calls.append(url)
            for key, val in self.web.items():
                if key in url:
                    if isinstance(val, Exception):
                        raise val
                    return val
            raise OSError("no route to " + url)
        p = mock.patch.object(db, "http_get", get)
        p.start()
        self.addCleanup(p.stop)

    def down(self, *names):
        for n in names or db.FEEDS:
            self.web[db.FEEDS[n]] = OSError("timed out")

    def brief(self, **kw):
        kw.setdefault("now", NOW)
        return db.get_brief(self.path, **kw)

    def write(self, rec, encoding="utf-8"):
        with open(self.path, "w", encoding=encoding) as f:
            f.write(rec if isinstance(rec, str) else json.dumps(rec))

    def saved(self):
        with open(self.path, encoding="utf-8") as f:
            return json.load(f)


class Parsing(unittest.TestCase):
    def test_rss_is_cleaned_to_plain_text(self):
        got = db.parse_feed(rss(("Bitcoin &amp; **Ether** <b>up</b>", 1, "<p>One</p>\n<p>two</p>", "https://a.test/1")), "S")[0]
        self.assertEqual((got["title"], got["summary"], got["url"], got["source"]), ("Bitcoin & Ether up", "One two", "https://a.test/1", "S"))
        self.assertEqual(got["ts"], NOW - dt.timedelta(hours=1))

    def test_atom_takes_the_alternate_link(self):
        got = db.parse_feed(b"""<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Bitcoin news</title>
            <link rel="self" href="https://a.test/self"/><link rel="alternate" href="https://a.test/story"/>
            <summary>Sum</summary><updated>2026-12-23T05:00:00Z</updated></entry></feed>""", "S")
        self.assertEqual([(g["url"], g["summary"], g["ts"].hour) for g in got], [("https://a.test/story", "Sum", 5)])

    def test_only_web_links_are_taken(self):
        self.assertEqual(db.parse_feed(rss(("Bitcoin", 1, "", "javascript:alert(1)")), "S"), [])

    def test_dates(self):
        self.assertIsNone(db.parse_date("soon"))
        self.assertIsNone(db.parse_date(None))
        self.assertEqual(db.parse_date("Wed, 23 Dec 2026 01:00:00 -0500"), NOW)

    def test_bad_xml_raises_for_fetch_all_to_catch(self):
        with self.assertRaises(db.ET.ParseError):
            db.parse_feed(b"<!doctype html><html><p>429", "S")


class Ranking(unittest.TestCase):
    def rank(self, *items, chg=None):
        return db.rank(db.parse_feed(rss(*items), "A"), NOW, chg)

    def test_old_offtopic_and_roundup_stories_are_left_out(self):
        got = self.rank(SURGE, HACK, ETF, ("Bitcoin falls", 30), ("New phone released", 1), ("The Year in Bitcoin 2026", 1),
                        ("Top 10 crypto coins", 1), ("Bitcoin letter", 1, "", "https://x.test/newsletters/a"))
        self.assertEqual({s["title"] for s in got}, {SURGE[0], HACK[0], ETF[0]})

    def test_a_thin_day_reaches_back_to_48_hours_but_no_further(self):
        got = self.rank(SURGE, ("Solana outage", 30), ("Old Bitcoin story", 50))
        self.assertEqual([s["title"] for s in got], [SURGE[0], "Solana outage"])

    def test_a_story_without_a_date_is_kept(self):
        self.assertEqual(len(self.rank(("Bitcoin undated", None))), 1)

    def test_one_event_in_two_feeds_is_one_story_and_ranks_higher(self):
        items = db.parse_feed(rss(("Zcash surges 25% after Anthropic cryptography research", 4)), "A") + \
            db.parse_feed(rss(("Zcash jumps after Anthropic publishes cryptography research", 5), ("Solana DEX adds a new feature", 1)), "B")
        got = db.rank(items, NOW)
        self.assertEqual(len(got), 2)
        self.assertEqual(got[0]["sources"], {"A", "B"})

    def test_a_bitcoin_drop_does_not_lead_a_day_on_which_it_is_up(self):
        slide, other = ("Bitcoin slides below $46,000", 1), ("Ethereum ETF inflows hit $300 million", 3)
        self.assertEqual(self.rank(slide, other, HACK, chg=-3.0)[0]["title"], slide[0])
        self.assertNotEqual(self.rank(slide, other, HACK, chg=4.0)[0]["title"], slide[0])


class AutoBrief(Base):
    def test_shape_and_wording(self):
        d = self.brief(events=[event(7)], covered_to="2027-01-06")
        self.assertEqual((d["date"], d["source"], d["degraded"], d["error"]), ("2026-12-23", "auto", False, None))
        self.assertEqual(d["headline"], SURGE[0])
        self.assertEqual(len(d["bullets"]), 4)
        self.assertEqual(d["bullets"][0]["text"], SURGE[2].replace("$49,580", "**$49,580**"))    # explains, not repeats
        self.assertTrue(all(b["url"].startswith("https://") and b["source"] in db.FEEDS for b in d["bullets"]))
        self.assertEqual(d["market"]["btc"], {"price": 49100.0, "chg_pct": 4.2, "venue": "Binance"})
        self.assertEqual(d["market"]["fng"], {"value": 45, "label": "Fear", "prev": 40})
        s = d["sentiment"]
        self.assertTrue(s["short_term"].startswith("Bitcoin is up **4.2%** in 24h; " + SURGE[0]))
        self.assertIn("Fear & Greed improved from 40 to 45", s["short_term"])
        self.assertIn(HACK[0], s["medium_term"])
        self.assertIn("**USD Core PCE Price Index m/m** (Dec 23, 9:00 PM PHT)", s["upcoming"])
        self.assertEqual(self.saved(), d)

    def test_no_clear_signal_is_said_plainly(self):
        self.web.update({db.FEEDS["CoinDesk"]: rss(("Crypto firm names a new chair", 1)), db.FEEDS["Cointelegraph"]: rss(),
                         db.FEEDS["Decrypt"]: rss(), "symbol=BTC": binance(49000, 0.01), db.FNG_URL: fng(50, 48)})
        s = self.brief()["sentiment"]
        self.assertEqual(s["short_term"], "No clear bullish signal in the last 24h; Bitcoin is flat over 24h.")
        self.assertTrue(s["medium_term"].startswith("No clear risk signal"))

    def test_stretched_sentiment_and_a_falling_bitcoin_are_cautions(self):
        self.web.update({db.FNG_URL: fng(82, 80, "Extreme Greed"), "symbol=BTC": binance(45000, -5)})
        s = self.brief()["sentiment"]
        self.assertTrue(s["medium_term"].startswith("Bitcoin is down **5.0%** in 24h; "))
        self.assertIn("**82** (Extreme Greed)", s["medium_term"])

    def test_the_top_mover_is_named_only_when_it_really_moved(self):
        self.assertIn("ZEC led the last movers scan, up **21%**",
                      self.brief(movers=[{"base": "ZEC", "chg_1d_pct": 21.2}, {"base": "A", "chg_1d_pct": -40}])["sentiment"]["short_term"])
        self.assertNotIn("movers", self.brief(refresh=True, movers=[{"base": "ZEC", "chg_1d_pct": 3}])["sentiment"]["short_term"])

    def test_okx_stands_in_for_binance(self):
        self.web["symbol=BTC"] = OSError("451")
        self.web["instId=BTC-USDT-SWAP"] = json.dumps({"data": [{"last": "50000", "open24h": "40000"}]}).encode()
        self.assertEqual(self.brief()["market"]["btc"], {"price": 50000.0, "chg_pct": 25.0, "venue": "OKX"})


class Upcoming(unittest.TestCase):
    def up(self, *events, covered="2027-01-06", now=NOW, stories=()):
        return db.upcoming(events, covered, stories, now)

    def test_only_high_impact_events_inside_72_hours(self):
        got = self.up(event(-1, "Past"), event(10, "Minor", impact="Low", mover=False), event(20, "Ueda Speaks", "JPY", mover=False),
                      event(71, "CPI m/m"), event(73, "Too far"))
        self.assertIn("**JPY Ueda Speaks**", got)
        self.assertIn("**USD CPI m/m**", got)
        for gone in ("Past", "Minor", "Too far"):
            self.assertNotIn(gone, got)

    def test_an_empty_calendar_and_a_short_one_are_not_called_quiet(self):
        self.assertTrue(self.up().startswith("No calendar data yet"))
        quiet = event(1, "x", impact="Low", mover=False)
        self.assertTrue(self.up(quiet).startswith("No high-impact prints in the next 72h"))
        self.assertTrue(self.up(quiet, covered="2026-12-24").startswith("No high-impact prints through Dec 24, where the saved calendar ends"))

    def test_an_event_with_a_bad_time_is_skipped(self):
        self.assertIn("No high-impact", self.up({"ts": None, "title": "CPI", "mover": True}))

    def test_monthly_options_expiry(self):
        utc = dt.timezone.utc
        for now, want in ((NOW, (2026, 12, 25)), (dt.datetime(2026, 12, 25, 8, tzinfo=utc), (2027, 1, 29)),
                          (dt.datetime(2026, 11, 3, tzinfo=utc), (2026, 11, 27)), (dt.datetime(2027, 2, 27, tzinfo=utc), (2027, 3, 26))):
            self.assertEqual(db.options_expiry(now), dt.datetime(*want, 8, tzinfo=utc))
        self.assertIn("**options expiry** (Dec 25, 4:00 PM PHT)", self.up())
        self.assertNotIn("expiry", self.up(now=NOW - dt.timedelta(days=9)))

    def test_an_event_headline_is_added(self):
        self.assertIn("Token unlock due Friday (A)", self.up(stories=[{"title": "Token unlock due Friday", "source": "A"}]))


class Resilience(Base):
    def test_one_feed_down_and_one_serving_html(self):
        self.down("Decrypt")
        self.web[db.FEEDS["Cointelegraph"]] = b"<!doctype html><p>429"
        d = self.brief()
        self.assertEqual(d["headline"], SURGE[0])
        self.assertFalse(d["degraded"])
        self.assertEqual(d["error"], "Not reached: Cointelegraph, Decrypt.")

    def test_all_feeds_down_leaves_market_and_calendar(self):
        self.down()
        d = self.brief(events=[event(7)])
        self.assertTrue(d["degraded"])
        self.assertIn("No news feed could be reached", d["error"])
        self.assertEqual(d["headline"], "Bitcoin at $49,100, +4.2% in 24h")
        self.assertEqual(d["bullets"][0]["text"], "Bitcoin trades at **$49,100**; it is up **4.2%** in 24h.")
        self.assertIn("Core PCE", d["sentiment"]["upcoming"])

    def test_no_network_at_all(self):
        self.web.clear()
        d = self.brief()
        self.assertEqual((d["bullets"], d["market"]), ([], {"btc": None, "eth": None, "fng": None}))
        self.assertTrue(d["headline"] and all(d["sentiment"].values()))

    def test_a_hanging_feed_is_left_behind(self):
        gate, real = threading.Event(), db.http_get
        self.addCleanup(gate.set)

        def slow(url):
            if url == db.FEEDS["Decrypt"]:
                gate.wait(20)
            return real(url)
        with mock.patch.object(db, "http_get", slow), mock.patch.object(db, "TOTAL_TIMEOUT", 0.5):
            d = self.brief()
        self.assertEqual((d["headline"], d["error"]), (SURGE[0], "Not reached: Decrypt."))

    def test_a_degraded_brief_is_tried_again_after_ten_minutes(self):
        self.down()
        self.brief()
        self.web[db.FEEDS["CoinDesk"]] = rss(SURGE)
        self.assertTrue(self.brief(now=NOW + dt.timedelta(minutes=5))["degraded"])
        self.assertEqual(self.brief(now=NOW + dt.timedelta(minutes=11))["headline"], SURGE[0])

    def test_a_refresh_without_headlines_keeps_the_good_brief(self):
        good = self.brief()
        self.down()
        d = self.brief(refresh=True)
        self.assertEqual(d["headline"], good["headline"])
        self.assertIn("earlier brief", d["error"])
        self.assertEqual(self.saved(), good)

    def test_an_unwritable_folder_still_answers(self):
        self.path = os.path.join(self.path, "missing", "x.json")
        d = self.brief()
        self.assertEqual(d["headline"], SURGE[0])
        self.assertIn("Could not save", d["error"])


class Caching(Base):
    CUSTOM = {"date": "2026-12-23", "source": "custom", "headline": "Mine", "bullets": [{"text": "a"}]}

    def test_saved_brief_is_served_without_fetching(self):
        first = self.brief()
        self.calls.clear()
        self.assertEqual(self.brief(now=NOW + dt.timedelta(hours=5)), first)
        self.assertEqual(self.calls, [])

    def test_the_day_turns_at_midnight_philippine_time(self):
        self.assertEqual(self.brief(now=NOW.replace(hour=15, minute=59))["date"], "2026-12-23")
        self.calls.clear()
        self.assertEqual(self.brief(now=NOW.replace(hour=16, minute=0))["date"], "2026-12-24")
        self.assertTrue(self.calls)

    def test_custom_brief_is_served_as_is(self):
        for enc in ("utf-8", "utf-8-sig"):       # PowerShell's utf8 has a BOM
            self.write(self.CUSTOM, enc)
            self.assertEqual(self.brief(), self.CUSTOM)
        self.assertEqual(self.calls, [])

    def test_refresh_replaces_a_custom_brief_and_keeps_a_copy(self):
        self.write(self.CUSTOM)
        self.assertEqual(self.brief(refresh=True)["source"], "auto")
        with open(self.path + ".bak", encoding="utf-8") as f:
            self.assertEqual(json.load(f), self.CUSTOM)

    def test_refresh_with_every_feed_down_leaves_the_custom_brief(self):
        self.write(self.CUSTOM)
        self.down()
        self.assertEqual(self.brief(refresh=True)["headline"], "Mine")
        self.assertEqual(self.saved(), self.CUSTOM)

    def test_a_custom_brief_written_during_the_fetch_wins(self):
        real = db.fetch_all

        def fetch():
            self.write(self.CUSTOM)
            return real()
        with mock.patch.object(db, "fetch_all", fetch):
            self.assertEqual(self.brief(), self.CUSTOM)
        self.assertEqual(self.saved(), self.CUSTOM)

    def test_yesterdays_custom_brief_is_not_served(self):
        self.write(dict(self.CUSTOM, date="2026-12-22"))
        self.assertEqual(self.brief()["source"], "auto")

    def test_an_unreadable_file_is_kept_aside(self):
        for bad in ("{broken", "[1, 2]"):
            self.write(bad)
            self.assertEqual(self.brief()["source"], "auto")
            with open(self.path + ".bak", encoding="utf-8") as f:
                self.assertEqual(f.read(), bad)


class Endpoint(Base):
    def setUp(self):
        super().setUp()
        for p in (mock.patch.object(m, "BRIEF_STATE_FILE", self.path),
                  mock.patch.object(m, "refresh_calendar", side_effect=AssertionError("must not fetch the calendar")),
                  mock.patch.dict(m._cal_state, {"events": [], "meta": {}}), mock.patch.dict(m._movers_state, {"rows": [], "ts": None})):
            p.start()
            self.addCleanup(p.stop)
        self.c = m.app.test_client()

    def test_cached_until_refresh(self):
        r = self.c.get("/daily_brief")
        self.assertEqual((r.status_code, r.get_json()["source"]), (200, "auto"))
        self.calls.clear()
        self.c.get("/daily_brief")
        self.assertEqual(self.calls, [])
        self.assertEqual(self.c.get("/daily_brief?refresh=1").status_code, 200)
        self.assertTrue(self.calls)

    def test_custom_brief(self):
        today = dt.datetime.now(db.PHT).date().isoformat()
        custom = {"date": today, "source": "custom", "headline": "Mine"}
        self.write(custom)
        self.assertEqual(self.c.get("/daily_brief").get_json(), custom)
        self.web[db.FEEDS["CoinDesk"]] = rss(("Bitcoin undated story", None))
        self.assertEqual(self.c.get("/daily_brief?refresh=1").get_json()["source"], "auto")

    def test_everything_down_is_still_200(self):
        self.web.clear()
        r = self.c.get("/daily_brief?refresh=1")
        self.assertEqual((r.status_code, r.get_json()["degraded"]), (200, True))

    def test_movers_count_only_while_fresh(self):
        self.web["symbol=BTC"] = binance(49000, 4)
        now = dt.datetime.now(dt.timezone.utc)
        for hours, there in ((1, True), (30, False)):
            m._movers_state.update(rows=[{"base": "ZEC", "chg_1d_pct": 20}], ts=now - dt.timedelta(hours=hours))
            text = self.c.get("/daily_brief?refresh=1").get_json()["sentiment"]["short_term"]
            self.assertEqual("ZEC" in text, there)

    def test_state_file_is_ignored_by_git(self):
        with open(os.path.join(os.path.dirname(m.__file__), ".gitignore")) as f:
            self.assertIn("daily_brief_state.json*", f.read().split())


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class Rendering(unittest.TestCase):
    def html(self, brief):
        page = m.app.test_client().get("/").get_data(as_text=True)
        js = STUB + re.search(r"<script>(.*?)</script>", page, re.S).group(1)
        path = os.path.join(tempfile.mkdtemp(), "page.js")
        with open(path, "w", encoding="utf-8") as f:
            f.write(js + "\nprocess.stdout.write(newsHtml(" + json.dumps(brief) + "));")
        out = subprocess.run(["node", path], capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        return out.stdout

    def test_outside_text_is_escaped_everywhere(self):
        x = '<img src=x onerror="alert(1)">'
        got = self.html({"headline": x, "error": x, "bullets": [{"text": x, "url": 'https://a.test/"onclick="x', "source": x},
                                                                {"text": "b", "url": "javascript:alert(1)", "source": "S"}],
                         "market": {"btc": {"price": x, "chg_pct": 1}, "fng": {"value": x, "label": x}},
                         "sentiment": {"short_term": x, "medium_term": x, "upcoming": x}})
        self.assertNotIn("<img", got)
        self.assertNotIn("javascript:", got)
        self.assertIn('href="https://a.test/&quot;onclick=&quot;x"', got)

    def test_links_bold_and_the_three_rows(self):
        got = self.html({"headline": "H", "bullets": [{"text": "At **$49,580** now", "url": "https://a.test/1", "source": "CoinDesk"}],
                         "market": {"btc": {"price": 49022.8, "chg_pct": -4.26}}, "sentiment": {"short_term": "Up"}})
        self.assertIn("At <b>$49,580</b> now", got)
        self.assertIn('href="https://a.test/1" target="_blank" rel="noopener noreferrer"', got)
        self.assertIn("$49,023", got)
        self.assertIn("-4.26%", got)
        self.assertEqual(re.findall(r"<b>([^<]+):</b>", got), ["Short-term bullish", "Medium-term caution", "Upcoming volatility"])

    def test_a_sparse_custom_brief_still_draws(self):
        self.assertIn("Market sentiment", self.html({"date": "2026-12-23", "source": "custom", "headline": "Only this"}))


if __name__ == "__main__":
    unittest.main()
