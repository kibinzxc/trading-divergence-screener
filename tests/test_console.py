"""Tests for the console output and the Windows launcher.

Run with:  python -m unittest tests.test_console -v
"""
import datetime
import io
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from flask import Flask
from werkzeug.serving import make_server

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import screener_console as sc  # noqa: E402

ANSI = {"SCREENER_CONSOLE": "ansi"}
NOW = datetime.datetime(2026, 12, 25, 6, 6, tzinfo=sc.PHT)
VENUES = ["BINANCE", "OKX", "BYBIT"]


def console(env=None, enc="utf-8", tty=False):
    out = io.TextIOWrapper(io.BytesIO(), encoding=enc, newline="\n", write_through=True)
    out.isatty = lambda: tty
    return sc.Console(out, env or {})


def text(con):
    return con.stream.buffer.getvalue().decode(con.enc)


def bare(s):
    return re.sub(r"\x1b\[[0-9;]*m", "", s)


class Colour(unittest.TestCase):
    def test_only_a_terminal_or_the_launcher_gets_escapes_and_no_color_wins(self):
        with mock.patch.object(sc, "enable_vt", return_value=True):
            for env, tty, want in (({}, False, False), ({}, True, True), (ANSI, False, True), ({"SCREENER_CONSOLE": "plain"}, False, False),
                                   ({"NO_COLOR": "1"}, True, False), (dict(ANSI, NO_COLOR="1"), True, False)):
                con = console(env, tty=tty)
                con.line("state", "hello")
                self.assertEqual("\x1b" in text(con), want, (env, tty))
                self.assertIn("hello", text(con))

    def test_a_terminal_without_vt_gets_plain_text(self):
        with mock.patch.object(sc, "enable_vt", return_value=False):
            self.assertFalse(console(tty=True).color)

    def test_a_message_cannot_send_escapes_or_break_the_line(self):
        con = console()
        con.line("state", "load failed: \x1b[2J\nboo", "red")
        self.assertNotIn("\x1b", text(con))
        self.assertEqual(text(con).count("\n"), 1)

    def test_a_missing_or_closed_stdout_is_ignored(self):
        with mock.patch.object(sys, "stdout", None):
            con = sc.Console(env={})
            con.line("state", "x")
        con = console()
        con.stream.close()
        con.line("state", "x")


class Banner(unittest.TestCase):
    def box(self, con, lan_on=False, ip="192.168.1.64"):
        con.banner(5099, VENUES, lan_on, ip, NOW)
        return text(con)

    def test_says_what_it_should_and_every_row_is_as_wide(self):
        for enc, env in (("utf-8", {}), ("utf-8", ANSI), ("cp1252", {}), ("ascii", {})):
            got = self.box(console(env, enc))
            for want in ("DIVERGENCE SCREENER", "http://127.0.0.1:5099", "http://192.168.1.64:5099", "SCREENER_LAN=1",
                         "BINANCE", "OKX", "BYBIT", "25 Dec 2026  06:06 PHT",
                         "Hello Kevin, good morning!", "TRADING RULES", "Wait for candle close"):
                self.assertIn(want, bare(got))
            self.assertEqual(len({len(r) for r in bare(got).splitlines() if r}), 1, bare(got))
            self.assertEqual("┌" in got, enc == "utf-8")

    def test_phone_row_when_allowed_and_offline(self):
        self.assertNotIn("SCREENER_LAN", self.box(console(), lan_on=True))
        self.assertIn("no network found", self.box(console(), ip=None))

    def test_a_narrow_window_clips_instead_of_wrapping(self):
        with mock.patch.dict(os.environ, COLUMNS="40"):
            self.assertLess(max(len(r) for r in self.box(console()).splitlines()), 40)

    def test_greeting_matches_time_of_day(self):
        for hour, want in ((6, "good morning"), (14, "good afternoon"), (19, "good evening"), (2, "good day")):
            dt = datetime.datetime(2026, 12, 25, hour, 0, tzinfo=sc.PHT)
            self.assertIn(want, sc.greeting(dt))

    def test_lan_ip_offline(self):
        with mock.patch.object(sc.socket.socket, "connect", side_effect=OSError):
            self.assertIsNone(sc.lan_ip())


class Requests(unittest.TestCase):
    def test_only_failed_requests_are_logged(self):
        con, app = console(), Flask("t")
        app.add_url_rule("/ok", "ok", lambda: "ok")
        app.add_url_rule("/bad", "bad", lambda: ("bad", 503))
        srv = make_server("127.0.0.1", 0, app, request_handler=sc.request_handler(con))
        try:
            for path in ("/ok", "/gone", "/bad"):
                with socket.create_connection(("127.0.0.1", srv.server_port), 5) as s:
                    s.sendall(f"GET {path} HTTP/1.0\r\n\r\n".encode())
                    srv.handle_request()
                    s.recv(9999)
        finally:
            srv.server_close()
        self.assertNotIn("/ok", text(con))
        self.assertRegex(text(con), r"HTTP 404 +GET /gone\n")
        self.assertRegex(text(con), r"HTTP 503 +GET /bad\n")


STUB = r'''
import http.server, os, sys, threading, time
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.end_headers(); self.wfile.write(b"ok")
    def log_message(self, *a): pass
print("banner \u2502", os.environ["SCREENER_CONSOLE"], flush=True)
if os.environ.get("STUB_FAILS"): sys.exit("cannot start")
s = http.server.HTTPServer(("127.0.0.1", int(os.environ["SCREENER_PORT"])), H)
threading.Thread(target=s.serve_forever, daemon=True).start()
time.sleep(4)
sys.stdout.write("half a "); sys.stdout.flush(); time.sleep(1); print("line", flush=True)
print("a warning", file=sys.stderr, flush=True)
time.sleep(1)
'''


@unittest.skipUnless(os.name == "nt" and shutil.which("powershell") and shutil.which("python"), "Windows launcher")
class Launcher(unittest.TestCase):
    def launch(self, **env):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, True)
        with open(os.path.join(folder, "stub.py"), "w") as f:
            f.write(STUB)
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", os.path.join(ROOT, "start_screener.ps1"),
                            "-Port", str(port), "-Script", "stub.py", "-NoBrowser"], cwd=folder, stdin=subprocess.DEVNULL,
                           capture_output=True, timeout=90, env=dict(os.environ, TEMP=folder, **env))
        self.assertEqual(r.stderr, b"")
        return r.returncode, r.stdout.decode("utf-8")

    def test_the_apps_output_is_shown_live(self):
        code, out = self.launch()
        self.assertEqual(code, 1)          # the app went away by itself
        lines = [x.strip() for x in out.splitlines() if x.strip()]
        self.assertEqual(lines[0], "banner │ plain")
        self.assertRegex(lines[1], r"^Ready in ")
        self.assertEqual(lines[2], "O open in browser    L show log    Q quit")
        self.assertIn("Closing this window", lines[3])
        self.assertEqual(lines[4:], ["half a line", "a warning", "The screener stopped. Its last messages are above."])

    def test_a_failed_start_shows_the_log(self):
        code, out = self.launch(STUB_FAILS="1")
        self.assertEqual(code, 1)
        self.assertIn("stopped while starting", out)
        self.assertIn("cannot start", out)


if __name__ == "__main__":
    unittest.main()
