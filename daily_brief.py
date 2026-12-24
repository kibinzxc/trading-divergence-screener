"""The News tab's daily brief: public crypto RSS, Fear & Greed, BTC / ETH tickers and the saved calendar, written up by
fixed rules (no LLM, no API key). Texts are plain except **bold**; the page escapes them before drawing."""
import datetime
import html
import json
import os
import re
import threading
import time
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from email.utils import parsedate_to_datetime

from screener_console import PHT

UTC = datetime.timezone.utc
FEEDS = {
    "CoinDesk": "https://www.coindesk.com/arc/outboundfeeds/rss/",
    "Cointelegraph": "https://cointelegraph.com/rss",
    "Decrypt": "https://decrypt.co/feed",
    "The Block": "https://www.theblock.co/rss.xml",
}
FNG_URL = "https://api.alternative.me/fng/?limit=2"
HTTP_TIMEOUT = 8         # seconds without data on one request
TOTAL_TIMEOUT = 15       # seconds for all of them together; whatever is still running is left out
MAX_BYTES = 3_000_000
MAX_BULLETS = 4
RETRY_MIN = 10           # minutes before a brief written without any headlines is tried again
UPCOMING_H = 72

_lock = threading.Lock()     # one build at a time


def _rx(words):
    return re.compile(r"\b(?:" + words + r")\b", re.I)


CRYPTO = _rx(r"bitcoin|btc|ether|ethereum|eth|solana|sol|xrp|zcash|zec|crypto\w*|stablecoins?|tokens?|tokeni[sz]\w+|defi|"
             r"blockchain|altcoins?|memecoins?|binance|coinbase|tether|onchain|web3")
# Round-ups, listicles and explainers: not something that happened in the last day.
NOISE = re.compile(r"^(?:the )?(?:year in|best|top \d+|\d+ )|\btop \d+\b|\bbest\b|morning minute|what happened in crypto|"
                   r"^how (?:to|a|an|the)\b|and more$|interviews|of the year|\b(?:price prediction|sponsored|podcast)\b", re.I)
NOISE_URL = re.compile(r"/(?:magazine|newsletters?|learn|podcasts?|sponsored|press-releases?)/", re.I)
BULL = _rx(r"surg(?:e|es|ed|ing)|soar\w*|rall(?:y|ies|ied)|jump(?:s|ed)?|gains?|climb(?:s|ed)?|rebound\w*|recover(?:s|ed|y)?|"
           r"rises?|rose|record high|all-time high|inflows?|approv(?:e|es|ed|al)|truce|eas(?:e|es|ed|ing)|rate cuts?|"
           r"adopt(?:s|ion)|accumulat\w+|short squeeze|rolls out|launch(?:es|ed)|buys?|bought|cheer|nears|tops|topped")
BEAR = _rx(r"outflows?|withdrawals?|hack(?:s|ed|ers?)?|exploit(?:s|ed)?|stolen|theft|thefts|drain(?:s|ed)?|unlocks?|"
           r"plung\w+|crash\w*|slump\w*|tumbl\w+|slid(?:e|es)?|falls?|fell|drops?|dropped|sinks?|sell-?off|losses|loses|"
           r"rate hikes?|inflation|tariffs?|war|sanctions?|lawsuit|sues|sued|probe|indict\w*|ban(?:s|ned)?|bankrupt\w*|"
           r"insolven\w+|shut(?:s|ting)? down|breach|liquidat\w+|risks?|warns?|fears?|weak|headwinds?|recession")
MAJOR = _rx(r"etfs?|fed|fomc|sec|cftc|treasury|inflation|cpi|pce|tariffs?|truce|war|hack\w*|exploit\w*|liquidat\w+|"
            r"record|quantum|rate (?:cuts?|hikes?)|surg\w+|plung\w+|crash\w*|soar\w*|billion")
UPCOMING = _rx(r"options? expir\w+|expiry|fomc|fed (?:meeting|decision)|rate decision|token unlocks?|hard fork|halving")
FIGURE = re.compile(r"[$€£]\d[\d,]*(?:\.\d+)?(?:\s?(?:[KMBT]\b|thousand|million|billion|trillion))?|\d[\d,]*(?:\.\d+)?%", re.I)
STOP = set("a an and are as at by for from has in into is it its of on or over that the to up with after amid says new "
           "crypto will be than".split())


# ── Fetching ──────────────────────────────────────────────────────────────────
def http_get(url):
    # CoinDesk's firewall answers 429 to some requests, more so after several in a row; the brief then does without it.
    req = urllib.request.Request(url, headers={"User-Agent": "divergence-screener/5"})
    with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as r:
        return r.read(MAX_BYTES)


def http_json(url):
    return json.loads(http_get(url))


def clean(text):
    """Feed HTML to one line of plain text. Asterisks go: ** is this module's own bold mark."""
    text = html.unescape(re.sub(r"<[^>]+>", " ", text or "")).replace("*", "")
    return re.sub(r"\s+", " ", text).strip()


def parse_date(raw):
    raw = (raw or "").strip()
    try:
        d = datetime.datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        try:
            d = parsedate_to_datetime(raw)
        except (TypeError, ValueError):
            return None
    return d.replace(tzinfo=d.tzinfo or UTC).astimezone(UTC)


def parse_feed(data, source):
    """RSS <item> and Atom <entry> alike. Raises ET.ParseError on anything that is not XML."""
    out = []
    for node in ET.fromstring(data).iter():
        if str(node.tag).rsplit("}", 1)[-1] not in ("item", "entry"):
            continue
        f = {}
        for c in node:
            tag = str(c.tag).rsplit("}", 1)[-1]
            if tag == "link" and c.get("href") and c.get("rel", "alternate") != "alternate":
                continue
            f.setdefault(tag, (c.get("href") if tag == "link" else None) or "".join(c.itertext()))
        title, url = clean(f.get("title")), (f.get("link") or "").strip()
        if title and re.match(r"https?://", url, re.I):
            out.append({"title": title, "summary": clean(f.get("description") or f.get("summary")), "url": url,
                        "source": source, "ts": parse_date(f.get("pubDate") or f.get("published") or f.get("updated"))})
    return out


def fetch_ticker(coin):
    """The perpetual's 24h ticker: Binance, else OKX."""
    try:
        d = http_json(f"https://fapi.binance.com/fapi/v1/ticker/24hr?symbol={coin}USDT")
        return {"price": float(d["lastPrice"]), "chg_pct": round(float(d["priceChangePercent"]), 2), "venue": "Binance"}
    except Exception:
        d = http_json(f"https://www.okx.com/api/v5/market/ticker?instId={coin}-USDT-SWAP")["data"][0]
        last = float(d["last"])
        return {"price": last, "chg_pct": round((last / float(d["open24h"]) - 1) * 100, 2), "venue": "OKX"}


def fetch_fng():
    rows = http_json(FNG_URL)["data"]
    return {"value": int(rows[0]["value"]), "label": str(rows[0]["value_classification"]),
            "prev": int(rows[1]["value"]) if len(rows) > 1 else None}


def fetch_all():
    """({job: result}, {job: error}), every request at once. One that fails or hangs only loses its own part."""
    jobs = {name: (lambda n=name, u=url: parse_feed(http_get(u), n)) for name, url in FEEDS.items()}
    jobs.update(btc=lambda: fetch_ticker("BTC"), eth=lambda: fetch_ticker("ETH"), fng=fetch_fng)
    pool, end = ThreadPoolExecutor(len(jobs)), time.monotonic() + TOTAL_TIMEOUT
    futs, got, errors = {k: pool.submit(f) for k, f in jobs.items()}, {}, {}
    for k, f in futs.items():
        try:
            got[k] = f.result(timeout=max(0, end - time.monotonic()))
        except Exception as e:
            errors[k] = str(e) or type(e).__name__
    pool.shutdown(wait=False, cancel_futures=True)
    return got, errors


# ── Ranking ───────────────────────────────────────────────────────────────────
def words(title):
    return {w.rstrip("s") for w in re.findall(r"[a-z0-9$]+", title.lower()) if w not in STOP and len(w) > 1}


def tone(title):
    """+1 good news, -1 bad news, 0 mixed or neither."""
    n = len(BULL.findall(title)) - len(BEAR.findall(title))
    return (n > 0) - (n < 0)


def score(s, now, btc_chg):
    t = s["title"]
    age = min(24.0, max(0.0, (now - s["ts"]).total_seconds() / 3600)) if s["ts"] else 12.0
    btc = bool(re.search(r"\b(?:bitcoin|btc)\b", t, re.I))
    pts = 3 * (1 - age / 24) + 3 * (len(s["sources"]) - 1) + 4 * btc + min(2, len(set(MAJOR.findall(t.lower())))) * 1.5
    pts += bool(re.search(r"\b(?:ether|ethereum|eth|solana|xrp)\b", t, re.I)) + bool(FIGURE.search(t))
    if btc and btc_chg is not None and abs(btc_chg) >= 1 and tone(t) * btc_chg < 0:
        pts -= 4         # "Bitcoin slides" must not lead a day on which it is up
    return pts


def rank(items, now, btc_chg=None):
    """The last day's stories, one per event, best first. A thin day (a holiday) reaches back to 48h."""
    items = [i for i in items if CRYPTO.search(i["title"] + " " + i["summary"])
             and not NOISE.search(i["title"]) and not NOISE_URL.search(i["url"])]
    for hours in (24, 48):
        out = []
        for i in sorted(items, key=lambda i: i["ts"] or now - datetime.timedelta(hours=12), reverse=True):
            if i["ts"] and now - i["ts"] > datetime.timedelta(hours=hours):
                continue
            w = words(i["title"])
            for s in out:
                both = len(w & s["words"])
                if both >= 3 and both >= 0.5 * min(len(w), len(s["words"])):
                    s["sources"].add(i["source"])
                    break
            else:
                out.append(dict(i, words=w, sources={i["source"]}))
        if len(out) >= 3:
            break
    return sorted(out, key=lambda s: score(s, now, btc_chg), reverse=True)


# ── Wording ───────────────────────────────────────────────────────────────────
def sentence(text, limit=230):
    if len(text) > limit:
        text = text[:limit].rsplit(" ", 1)[0].rstrip(",;:-") + "…"
    return text if text[-1:] in ".!?…" else text + "."


def bold(text):
    """Mark the figures, or without any the first word that made the story count."""
    if FIGURE.search(text):
        return FIGURE.sub(lambda m: f"**{m.group()}**", text)
    return MAJOR.sub(lambda m: f"**{m.group()}**", text, count=1)


def money(p):
    return f"${p:,.0f}" if p >= 1000 else f"${p:,.2f}"


def move(name, t):
    c = t["chg_pct"]
    return f"{name} is flat over 24h" if abs(c) < 0.05 else f"{name} is {'up' if c > 0 else 'down'} **{abs(c):.1f}%** in 24h"


def quote(s):
    return f"{s['title'].rstrip('.')} ({s['source']})"


def short_term(stories, market, movers):
    btc, fng = market["btc"], market["fng"]
    good = next((s for s in stories if tone(s["title"]) > 0), None)
    parts = [move("Bitcoin", btc)] if btc and btc["chg_pct"] >= 1 else []
    if good:
        parts.append(quote(good))
    if not parts:
        return "No clear bullish signal in the last 24h" + (f"; {move('Bitcoin', btc)}." if btc else ".")
    if fng and fng["prev"] is not None and fng["value"] > fng["prev"]:
        parts.append(f"Fear & Greed improved from {fng['prev']} to {fng['value']}")
    up = max(movers, key=lambda r: r.get("chg_1d_pct") or 0, default=None)
    if up and (up.get("chg_1d_pct") or 0) >= 10:
        parts.append(f"{up['base']} led the last movers scan, up **{up['chg_1d_pct']:.0f}%**")
    return "; ".join(parts) + "."


def medium_term(stories, market):
    btc, fng = market["btc"], market["fng"]
    parts = [quote(s) for s in stories if tone(s["title"]) < 0][:2]
    if btc and btc["chg_pct"] <= -3:
        parts.insert(0, move("Bitcoin", btc))
    if fng and not 25 < fng["value"] < 75:
        parts.append(f"sentiment is stretched, Fear & Greed at **{fng['value']}** ({fng['label']})")
    text = "; ".join(parts) or "No clear risk signal in the last 24h's headlines or sentiment"
    return text[0].upper() + text[1:] + "."


def options_expiry(now):
    """The next monthly crypto options expiry: Deribit's, the last Friday of the month at 08:00 UTC."""
    for add in (0, 1):
        y, mo = divmod(now.year * 12 + now.month - 1 + add, 12)
        nxt = datetime.datetime(y + (mo == 11), (mo + 1) % 12 + 1, 1, 8, tzinfo=UTC)
        last = nxt - datetime.timedelta(days=1)
        last -= datetime.timedelta(days=(last.weekday() - 4) % 7)
        if last > now:
            return last


def when(d):
    d = d.astimezone(PHT)
    return f"{d:%b} {d.day}, {d.hour % 12 or 12}:{d:%M %p} PHT"


def upcoming(events, covered_to, stories, now):
    end, due = now + datetime.timedelta(hours=UPCOMING_H), []
    for e in events:
        ts = parse_date(str(e.get("ts") or ""))
        if ts and now < ts <= end and (e.get("mover") or e.get("impact") == "High"):
            due.append((not e.get("mover"), ts, f"{e.get('currency', '')} {e.get('title', '')}".strip()))
    parts = [f"**{clean(t)}** ({when(ts)})" for _, ts, t in sorted(sorted(due)[:3], key=lambda x: x[1])]
    if not parts:
        # The free calendar feed ends on Saturday, so late in the week it cannot speak for all 72 hours.
        if not events:
            parts = ["No calendar data yet"]
        elif covered_to and covered_to < end.astimezone(UTC).date().isoformat():
            d = datetime.date.fromisoformat(covered_to)
            parts = [f"No high-impact prints through {d:%b} {d.day}, where the saved calendar ends"]
        else:
            parts = [f"No high-impact prints in the next {UPCOMING_H}h"]
    expiry = options_expiry(now)
    if expiry <= end:
        parts.append(f"monthly crypto **options expiry** ({when(expiry)})")
    news = next((s for s in stories if UPCOMING.search(s["title"])), None)
    if news:
        parts.append(quote(news))
    return "; ".join(parts) + "."


def build(events, covered_to, movers, now):
    got, errors = fetch_all()
    market = {k: got.get(k) for k in ("btc", "eth", "fng")}
    btc, eth = market["btc"], market["eth"]
    stories = rank([i for name in FEEDS for i in got.get(name, [])], now, btc and btc["chg_pct"])
    bullets = []
    for n, s in enumerate(stories[:MAX_BULLETS]):
        # The first bullet explains the headline, so it does not repeat it.
        text = s["summary"] if n == 0 and len(s["summary"]) >= 40 else s["title"]
        bullets.append({"text": bold(sentence(text)), "url": s["url"], "source": s["source"]})
    if len(bullets) < 3:
        bullets += [{"text": f"{name} trades at **{money(t['price'])}**; {move('it', t)}.", "url": None, "source": t["venue"]}
                    for name, t in (("Bitcoin", btc), ("Ethereum", eth)) if t]
    if stories:
        headline = stories[0]["title"]
    elif btc:
        headline = f"Bitcoin at {money(btc['price'])}, {btc['chg_pct']:+.1f}% in 24h"
    else:
        headline = "No headlines or market data right now"
    down = [k for k in FEEDS if k in errors]
    error = None
    if len(down) == len(FEEDS):
        error = "No news feed could be reached: market data and calendar only."
    elif down:
        error = "Not reached: " + ", ".join(down) + "."
    return {"date": now.astimezone(PHT).date().isoformat(), "source": "auto", "updated": now.isoformat(),
            "headline": headline, "bullets": bullets, "market": market,
            "sentiment": {"short_term": short_term(stories, market, movers), "medium_term": medium_term(stories, market),
                          "upcoming": upcoming(events, covered_to, stories, now)},
            "degraded": not stories, "error": error}


# ── The day's record ──────────────────────────────────────────────────────────
def load(path):
    try:
        with open(path, encoding="utf-8-sig") as f:       # -sig: PowerShell writes a BOM
            rec = json.load(f)
        return rec if isinstance(rec, dict) else None
    except (OSError, ValueError):
        return None


def get_brief(path, refresh=False, events=(), covered_to=None, movers=(), now=None):
    """Today's brief (PHT): the saved one, else a new one. `refresh` always writes a new auto brief; a custom one it
    replaces is kept as <path>.bak. When no headline comes back, a saved brief that has some is worth more and stays."""
    now = now or datetime.datetime.now(UTC)
    with _lock:
        rec = load(path)
        if rec and rec.get("date") != now.astimezone(PHT).date().isoformat():
            rec = None
        if rec and not refresh:
            tried = parse_date(str(rec.get("updated") or ""))
            if not (rec.get("source") == "auto" and rec.get("degraded")
                    and (tried is None or now - tried >= datetime.timedelta(minutes=RETRY_MIN))):
                return rec
        new = build(events, covered_to, movers, now)
        if rec and new["degraded"] and not rec.get("degraded"):
            return dict(rec, error="Refresh found no headlines, so this is the earlier brief.")
        cur = load(path)        # an outside routine may have written its brief while the feeds were loading
        if not refresh and cur and cur.get("source") == "custom" and cur.get("date") == new["date"]:
            return cur
        try:
            if os.path.exists(path) and (cur or {}).get("source") != "auto":      # custom, or not readable
                os.replace(path, path + ".bak")
            with open(path + ".tmp", "w", encoding="utf-8") as f:
                json.dump(new, f, ensure_ascii=False, indent=1)
            os.replace(path + ".tmp", path)
        except OSError as e:
            new["error"] = " ".join(filter(None, [new["error"], f"Could not save the brief: {e}"]))
        return new
