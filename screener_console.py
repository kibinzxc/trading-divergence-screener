"""What the screener prints while it runs: the startup card, a few short notes and failed requests. Never scans."""
import ctypes
import datetime
import os
import shutil
import socket
import sys

from werkzeug.serving import WSGIRequestHandler

PHT = datetime.timezone(datetime.timedelta(hours=8))
STYLES = {"bold": "1", "dim": "90", "red": "91", "green": "92", "amber": "93", "cyan": "96"}
# Only glyphs Consolas has: the classic console window does not borrow missing ones from another font.
UNICODE = dict(zip(("tl", "tr", "bl", "br", "h", "v", "up", "down", "dot"), "┌┐└┘─│▲▼·"))
ASCII = dict(zip(UNICODE, "++++-|^v-"))


TRADING_RULES = (
    "1. Wait for candle close - no FOMO, no chasing.",
    "2. Follow the 4H bias; take clean 15m entries.",
    "3. Respect your stop loss and risk per trade.",
    "4. No A+ setup, no trade. Protect your capital.",
)


def greeting(now, name="Kevin"):
    """Time-of-day greeting in PHT."""
    h = now.hour
    if 5 <= h < 12:
        return f"Hello {name}, good morning!"
    if 12 <= h < 18:
        return f"Hello {name}, good afternoon!"
    if 18 <= h < 22:
        return f"Hello {name}, good evening!"
    return f"Hello {name}, good day - trade sharp!"


def enable_vt():
    """Turn on ANSI escapes in this console window. False when it cannot show them."""
    if os.name != "nt":
        return True
    try:
        k = ctypes.WinDLL("kernel32")
        k.GetStdHandle.restype = ctypes.c_void_p
        handle, mode = ctypes.c_void_p(k.GetStdHandle(-11)), ctypes.c_uint32()
        return bool(k.GetConsoleMode(handle, ctypes.byref(mode)) and
                    k.SetConsoleMode(handle, mode.value | 4))      # ENABLE_VIRTUAL_TERMINAL_PROCESSING
    except Exception:
        return False


def lan_ip():
    """This PC's address on the local network, or None. Connecting a UDP socket sends nothing, so it cannot hang."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))
            ip = s.getsockname()[0]
        return None if ip.startswith(("127.", "0.")) else ip
    except OSError:
        return None


def clean(text):
    """One printable line: an exception or a URL cannot send escapes to the terminal."""
    return "".join(c if c.isprintable() else " " for c in str(text))[:300]


class Console:
    """Colour when a terminal shows it or the launcher asks for it (SCREENER_CONSOLE=ansi); NO_COLOR always wins."""

    def __init__(self, stream=None, env=None):
        env = os.environ if env is None else env
        self.stream = stream
        out = stream or sys.stdout
        try:
            tty = out.isatty()
        except Exception:         # no stdout at all (pythonw)
            tty = False
        self.color = not env.get("NO_COLOR") and (env.get("SCREENER_CONSOLE") == "ansi" or (tty and enable_vt()))
        self.enc = getattr(out, "encoding", None) or "ascii"
        try:
            "".join(UNICODE.values()).encode(self.enc)
            self.g = UNICODE
        except (UnicodeError, LookupError):
            self.g = ASCII

    def paint(self, text, *styles):
        return f"\x1b[{';'.join(STYLES[s] for s in styles)}m{text}\x1b[0m" if self.color and styles else text

    def _write(self, text):
        try:
            out = self.stream or sys.stdout
            out.write(text.encode(self.enc, "replace").decode(self.enc) + "\n")
            out.flush()
        except Exception:
            pass        # a closed or broken console must never stop a request

    def line(self, tag, text, style="dim"):
        now = datetime.datetime.now(PHT).strftime("%H:%M")
        self._write("  " + self.paint(f"{now}  {tag:<10}", "dim") + self.paint(clean(text), style))

    def banner(self, port, venues, lan_on, ip, now=None):
        g, now = self.g, now or datetime.datetime.now(PHT)
        inner = max(20, min(62, shutil.get_terminal_size((100, 24)).columns - 5))
        title, stamp = "DIVERGENCE SCREENER", now.strftime("%d %b %Y  %H:%M PHT")
        phone = (f"http://{ip}:{port}", "cyan" if lan_on else "dim") if ip else ("no network found", "dim")
        rows = [[],
                [(f"   {g['up']}", "green"), (g["down"], "red"), (f"  {title}", "bold", "cyan"),
                 (" " * max(2, inner - 10 - len(title) - len(stamp)) + stamp, "dim")],
                [("       " + f" {g['dot']} ".join(venues), "dim")],
                [],
                [(f"   {greeting(now)}", "bold", "amber")],
                [],
                [("       Local   ", "dim"), (f"http://127.0.0.1:{port}", "bold", "green")],
                [("       Phone   ", "dim"), phone]]
        if ip and not lan_on:
            rows.append([(f"               off {g['dot']} SCREENER_LAN=1 in .env turns it on", "dim")])
        rows.append([])
        rows.append([("   " + g["h"] * max(0, inner - 6), "dim")])
        rows.append([("   TRADING RULES", "bold", "cyan")])
        for rule in TRADING_RULES:
            rows.append([(f"   {rule}",)])
        rows.append([])

        side, out = self.paint(g["v"], "dim"), ["", "  " + self.paint(g["tl"] + g["h"] * inner + g["tr"], "dim")]
        for row in rows:
            left, cells = inner, ""
            for text, *styles in row:       # cut at the border: a wrapped row breaks the card
                cells += self.paint(text[:left], *styles)
                left -= len(text[:left])
            out.append("  " + side + cells + " " * left + side)
        self._write("\n".join(out + ["  " + self.paint(g["bl"] + g["h"] * inner + g["br"], "dim"), ""]))


def request_handler(con):
    """Werkzeug's request handler without a line per successful request."""
    class Handler(WSGIRequestHandler):
        def log_request(self, code="-", size="-"):
            try:
                n = int(code)
            except ValueError:
                n = 0
            if not 100 <= n < 400:
                con.line(f"HTTP {n or code}", f"{getattr(self, 'command', None) or '?'} {getattr(self, 'path', '?')}",
                         "red" if n >= 500 else "amber")
    return Handler
