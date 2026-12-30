#!/usr/bin/env python3
"""MACD Divergence Screener v5 — 4H + 1H regular divergences read on MACD crossover waves

WAVE DETECTION (spec v2, docs/superpowers/specs/2026-11-19-macd-wave-divergence-v2.md)
──────────────────────────────────────────────────────────────────────────────────────
Divergence is no longer found from price pivots. The MACD/signal crossovers
split the MACD line into waves; each wave below the signal line is one trough
(above it, one peak); two neighbouring troughs A and B are compared with the
price lows inside those same waves (detect_wave_divergence). A signal exists
only once the cross that ends wave B has printed: that bar is the signal bar.
Each signal gets a 0-100 quality score and an A/B/C grade (score_signal), a
WITH TREND / CHOP / COUNTER TREND tag from the BTC 4H state (RSI and 200 EMA,
btc_state) and the coin's 200 EMA, and an
optional early entry from the lower timeframe (ltf_trigger; a 4H signal also
checks 15m). `--backtest`
replays the same detector bar by bar (backtest_pair) and reports win rate and
expectancy after costs per timeframe, grade and regime, in and out of sample. Everything below about pivots, PIVOT_SYNC, the clean
line and the setup score describes the detector this replaced.

WHAT CHANGED IN v5
──────────────────
One scan instead of three. /scan reads 4H and 1H for every pair, groups the
signals into one row per coin and side, and attaches an entry verdict
(entry_verdict: a checklist, not a prediction). The OI-flow scan no longer
exists as a list; its classifier runs only for coins that have a divergence
and shows up as context tags, next to the daily-movers tags. The daily-movers
scan (/movers) keeps its own tab. 1D and the Loose preset are
gone. A pivot is confirmed 3 closed bars after it instead of 5, the two
pivots may be at most 60 bars apart, and Balanced needs the MACD pivots to
differ by 15% of the leg's range. Those last two numbers are a first guess,
not tuned against missed examples.

WHAT CHANGED FROM v3.3 (and why)
────────────────────────────────
1. WEEKLY EMA20 REGIME: REMOVED.
   It gated which signals were allowed to show. Regular divergences are
   counter-trend BY DEFINITION, so a trend filter mostly argued with the
   signal it was filtering. The weekly timeframe is now used for ONE thing:
   liquidity (see #2).
   Since 2026-12-18 the coin's own 4H trend (close vs 4H 200 EMA) gates the
   side, and since 2026-12-20 so does its daily trend: a signal against either
   is watch only. On 1H, wave B must also hold above (below, for shorts) the
   low the last 1H leg started from: a lower low, or no leg in 6 days, is watch
   only. Unknown never blocks.

2. WEEKLY VOLUME GATE: NEW, and it is the only universe filter.
   A pair is scanned if its rolling 7-day traded value clears the floor
   (default $20M/week ≈ $3M/day). That is the "can I actually hold this
   for a week" test. See weekly_usd_volume() for how it is computed without
   trusting any exchange's OHLCV volume units.

3. RSI: REMOVED EVERYWHERE.
   No RSI30 timing gate, no RSI trigger-price alert, no 1H fetch (which also
   removes one API call per pair — a third of the old scan cost) (v5 brings 1H
   back as its own divergence timeframe.). Entry
   judgement is yours. What replaced it is mechanical and needs no second
   indicator: a signal is dead when price traded through the stop, and the
   screener reports how far it has run in R since the pivot.

4. HIDDEN DIVERGENCES: REMOVED. Only REGULAR BULLISH and REGULAR BEARISH.

5. BASKET / AVOID TIERS AND BACKTEST WIN RATES: REMOVED.
   Those numbers were measured on the v3 config — weekly-regime gate on,
   hidden divergences included, 22 fixed pairs. None of that is true here,
   so quoting 38.5% @2R next to these signals would be a lie with a
   confidence interval attached. The score is now a SETUP score: it
   describes how textbook the divergence structure is. It is not a win-rate
   estimate and has not been backtested.

6. THE "ONLY TOP 10 COINS" PROBLEM: FIXED.
   v3 defaulted to "smart" mode = a hardcoded 22-coin basket, so a fresh
   listing like ENS could never appear no matter how good the setup. There
   is no basket now. The scanner walks every active linear USDT perp on the
   exchange, keeps the ones above the weekly volume floor, and scans all of
   them (bounded by Max pairs, default 700).

7. SPEED: the scan is now threaded (per-thread ccxt instance, one shared
   token-bucket limiter) because scanning 300+ pairs sequentially at
   exchange rate limit would take most of an hour.

ACCURACY WORK (the actual point of the rewrite)
───────────────────────────────────────────────
v3 found price pivots and read MACD at those bars. That fires on any bar
where the numbers happen to disagree, including bars where MACD was not
making a swing at all. v4 requires the divergence to be a thing you could
draw:

  a. Pivots are found on real swing extremes — low for troughs, high for
     peaks — not on closes.
  b. The still-forming candle is dropped before anything is computed, so
     nothing repaints between scans.
  c. A price pivot only counts if a MACD pivot sits within PIVOT_SYNC bars
     of it, and the MACD value used is that pivot's own extreme. Momentum
     routinely turns a bar or two off price; requiring exact alignment
     misses real setups, requiring none accepts noise.
  d. The line has to be clean: no bar between A and B undercuts B's low
     (bullish) and no bar's MACD undercuts A's MACD low. If either happens,
     the swing you would have drawn isn't there.
  e. Minimum size: the price difference must clear both a floor and a
     fraction of ATR, and the MACD difference must be a meaningful share of
     the MACD range across the leg. Kills micro-divergences.
  f. The right pivot is compared against ALL prior pivots in the window
     (kept from v3.2 — this is what makes regular divergences show up at
     all), and among those that pass every test, the deepest MACD extreme
     wins, which is the line you would draw by hand.

Strictness is selectable. STRICT adds the classic zero-line condition
(both bullish MACD pivots below zero, both bearish above) and a larger
minimum divergence.

NOTHING GETS SILENTLY SKIPPED
─────────────────────────────
"3 live setups" must never be readable as "the market is quiet" when 40
coins failed to fetch. The scan now reports, per run: pairs dispatched,
pairs actually analysed, how many fell short on 7-day volume, how many
returned no usable candles, how many errored, how many the exchange gave
no 24h volume for at all, and whether the run finished. If the browser is
closed mid-scan the partial result is still saved — and flagged as
incomplete on the dashboard, because a partial scan silently overwriting a
complete one is how you end up trusting an empty table.
"""

from flask import Flask, Response, jsonify, request
from concurrent.futures import ThreadPoolExecutor
import ccxt, pandas as pd, numpy as np, json, time, threading, queue, datetime, os, io
import re, statistics, urllib.request, urllib.error, math, random
from matplotlib.figure import Figure   # no pyplot: Figure alone is safe across Flask threads
from matplotlib.text import Annotation
from matplotlib.ticker import FuncFormatter
import daily_brief
import screener_console

app = Flask(__name__)
con = screener_console.Console()

# ── Indicator constants ────────────────────────────────────────────────────────
MACD_FAST, MACD_SLOW, MACD_SIG = 12, 26, 9
ATR_PERIOD  = 14
EMA_TREND   = 200
RSI_PERIOD  = 14

# ── Wave detection (spec v2, Steps 1-4) ───────────────────────────────────────
MIN_WAVE    = 3        # bars; a shorter wave is merged into its neighbours
WHIP_FRAC   = 0.05     # a cross counts once |MACD - signal| reaches this share...
WHIP_RANGE  = 50       # ...of the MACD range over this many bars...
WHIP_BARS   = 3        # ...within this many bars, the cross bar being the first
WHIP_ATR    = 0.05     # ...and also reaches this many ATR (a tiny range is not a real gap)
SPACING     = (8, 80)  # bars allowed between MACD trough A and MACD trough B
BUMP_MIN    = 0.25     # height of the middle of the W, as a share of the leg's MACD range
PRICE_TAIL  = 2        # a wave's price extreme may print up to 2 bars after the wave ends
MAX_BUMPS   = 1        # 2 = the spec's extended mode (off by default)
STOP_ATR       = 0.25   # the stop sits this many ATR beyond price extreme B (a 1H divergence: beyond its most recent 1H swing, see recent_swing; else beyond B)
STOP_SWING     = 3      # candles each side of a 1H swing the stop may sit beyond
HL_SWING       = 5      # candles each side of a 1H swing high in the higher-low check
HL_LOOKBACK    = 150    # 1H candles before A searched for the last leg up
# 150 1H candles ≈ 6 days; the answer text says "6 days"
OI_AGAINST_PCT = 5.0    # OI rising more than this into B, against the signal, costs points
GRADE_A, GRADE_B = 70, 55

# Per-timeframe settings. `fresh_h` is how many hours after its close a signal
# bar stays enterable (counted in bars, so the backtest stays deterministic).
# htf / ltf are the timeframes used for agreement and for the early-entry trigger.
TF_CFG = {
    "4h": {"label": "4H", "minutes": 240, "bars": 720, "fresh_h": 48,
           "htf_minutes": 1440, "ltf": "1h", "ltf_minutes": 60},
    "1h": {"label": "1H", "minutes": 60,  "bars": 500, "fresh_h": 12,
           "htf_minutes": 240, "ltf": "15m", "ltf_minutes": 15},
}
M15_ALMOST_BARS = 3   # 15m MACD "almost": the gap to its signal line closes within this many candles at its current pace
LTF15_WINDOW_H = 8    # a 4H signal's 15m trigger must close within this many hours of the 4H close
MAX_SIGNAL_AGE_H = 72  # the live scan hides a signal whose signal bar closed longer ago than this, once its answer is No (Maybe valid is kept)
OI_H_POINTS = 200      # hourly open-interest history per pair: covers wave B of any listed signal (Bybit's cap)

# Minimum divergence size. Strict also wants both troughs below zero
# (both peaks above zero for bearish).
STRICTNESS = {
    "balanced": {"min_price_pct": 0.25, "atr_frac": 0.20, "min_macd_frac": 0.15,
                 "zero_line": False},
    "strict":   {"min_price_pct": 0.50, "atr_frac": 0.55, "min_macd_frac": 0.22,
                 "zero_line": True},
}

ALLOWED_EXCHANGES = {"okx", "binance", "bybit"}
DEFAULT_TYPE      = {"okx": "swap", "binance": "future", "bybit": "swap"}
# exchange=all: Binance is the primary venue (you trade there); a coin it does not
# list is scanned on whichever of OKX / Bybit trades it more. Tags name venues in
# VENUE_ORDER.
PRIMARY_VENUE = "binance"
VENUE_ORDER   = ("okx", "bybit", "binance")

# Thin-coin filters (skipped under a symbol override, like the volume gate).
# Unknown data (no bid/ask, no OI) never filters.
MAX_SPREAD_PCT = 0.10            # top-of-book spread at scan time
ATR_PCT_RANGE  = (0.6, 8.0)      # 4H ATR as % of price: below is too dead for 1R, above too wild
MIN_HISTORY    = 300             # completed bars a timeframe needs (the 200 EMA has settled)
MIN_OI_USD     = 5_000_000       # open interest of a pair with a signal
STABLE_BASES      = {"USDC","BUSD","TUSD","USDP","DAI","FDUSD","USDD","USDE",
                     "EUR","USD1","PYUSD","XAUT","PAXG","EURC","USDG"}

# ── TradFi perp filter ─────────────────────────────────────────────────────────
# All three exchanges now list stock / ETF / commodity perps as ordinary linear
# USDT swaps (Bybit ~170, OKX ~160 + 8 commodities, Binance ~180 — TSLA, NVDA,
# BABA, SONY, SPY, oil, gold, ...). Tesla clears any sane volume floor, so
# without a filter they land in the scan next to the coins — on an instrument
# tracking a market that CLOSES, which the divergence logic was never meant for.
#
# Primary check is each exchange's own instrument metadata (see is_tradfi) —
# that is what separates METAUSDT-the-stock from META-the-crypto-token and
# needs no upkeep as they list more. The list below is only a name backstop in
# case a venue ships an untagged listing. Curated, NOT a pattern: plain
# META/OPEN/MAX are deliberately absent because those are also real crypto
# tokens; the metadata check catches the stock versions where they exist.
EQUITY_BASES      = {
    # plain equity tickers
    # (no plain META/OPEN/MAX — those tickers are real crypto tokens)
    "TSLA","NVDA","AAPL","GOOGL","GOOG","AMZN","MSFT","COIN","HOOD","MSTR",
    "CRCL","SPY","QQQ","GME","PLTR","AMD","INTC","NFLX","ORCL","AVGO",
    # xStock (Backed) variants
    "TSLAX","NVDAX","AAPLX","GOOGLX","AMZNX","MSFTX","METAX","COINX","HOODX",
    "MSTRX","CRCLX","SPYX","QQQX","GMEX","PLTRX","AMDX","INTCX","NFLXX",
    "ORCLX","AVGOX","OPENX","LLYX","UNHX","VX","JNJX","PGX","KOX","WMTX",
    "XOMX","CVXX","MCDX","CSCOX","IBMX","BAX","PFEX","ABTX","MRKX","TMOX",
    "ACNX","LINX","DHRX","NVOX","AZNX","GLDX","TQQQX","ABBVX","BRKBX",
    "CRWDX","DFDVX","HONX","MDTX","MRVLX","NKEX","PMX","BACX","JPMX",
    "CRMX","PEPX","HDX","APPX","AMBRX","TBLLX",
}


def is_tradfi(mkt):
    """True for a stock / ETF / commodity perp, from the exchange's own
    instrument metadata (verified against live listings, Aug 2026):

      bybit    info.symbolType   in stock / ETF / commodity
                                                (crypto: "" / "innovation")
      binance  info.contractType == "TRADIFI_PERPETUAL"  (crypto: "PERPETUAL")
      okx      info.instCategory == "3" equities/pre-IPO, "4" commodities
                                                (crypto: "1")

    Falls back to the EQUITY_BASES name list for anything untagged.
    """
    mkt = mkt or {}
    info = mkt.get("info") or {}
    if str(info.get("symbolType", "")).lower() in ("stock", "etf", "commodity"):
        return True
    if str(info.get("contractType", "")).upper().startswith("TRADIFI"):
        return True
    if str(info.get("instCategory", "")) in ("3", "4"):
        return True
    return mkt.get("base") in EQUITY_BASES

DEFAULT_MIN_WEEKLY_VOL = 20_000_000      # $20M / 7 days ≈ $3M/day
DEFAULT_MAX_PAIRS      = 700
BUILDING_MIN_WEEKLY_VOL = 70_000_000     # BUILDING was measured on $70M+ coins only
PREGATE_SLACK          = 0.30            # loose: the real gate is the 7-day measurement
MOVED_PCT              = 2.0             # beyond this the setup is "extended"
DISPLAY_TZ_OFFSET_H    = 8               # PHT / UTC+8 for displayed timestamps

# Threading: workers and requests/sec per exchange. OKX's candle endpoints are
# the tightest of the three, so it gets its own (lower) numbers.
SPEED = {
    "safe":   {"workers": 3,  "rps": {"okx": 4,  "binance": 6,  "bybit": 6}},
    "normal": {"workers": 6,  "rps": {"okx": 8,  "binance": 14, "bybit": 14}},
    "fast":   {"workers": 10, "rps": {"okx": 14, "binance": 22, "bybit": 22}},
}

# ── OI flow (context tags) ─────────────────────────────────────────────────────
# The "check OI on Sunday" routine, mechanised. These thresholds classify OI flow
# for a coin that already has a divergence: whether its open interest moved
# meaningfully over the lookback; direction of price and
# OI together give the quadrant, and funding says whether the move is spot-led
# or leveraged-crowded. Thresholds are heuristics, stated here once:
OI_LOOKBACK_D      = 7      # compare OI now vs ~7 days ago
OI_MIN_CHANGE_PCT  = 5.0    # below this the pair's OI flow is "quiet" and gets no tag
OI_MIN_HISTORY     = 6      # fewer OI points than this = fresh listing → skip.
                            # A new listing's OI always ramps from zero; that is
                            # the classic false positive of this method.
# Funding is normalised to % PER DAY (intervals differ per contract: 1h/4h/8h).
# Neutral perp funding is 0.01%/8h ≈ 0.03%/day.
FUND_SPOT_LED_MAX  = 0.02   # ≤ this with price+OI up: buyers are in spot, not leverage
FUND_CROWDED_MIN   = 0.10   # ≥ this with price+OI up: longs paying 3x+ neutral — late & crowded
FUND_SQUEEZE_MAX   = -0.10  # ≤ this with price down + OI up: shorts crowded — squeeze fuel
OI_VOL_RATIO_HIGH  = 1.5    # OI larger than 1.5x average daily volume = crowded either way

# ── Daily movers ───────────────────────────────────────────────────────────────
# A different question from everything above: no MACD, no divergence, no OI.
# "Which liquid perps did something UNUSUAL in the last completed day, and what
# level is that move sitting against?" — i.e. what a daily watchlist post is
# actually built from, made explicit.
#
# Three triggers; any ONE qualifies a pair:
#   move    |1-day close-to-close change|  >= MOVER_MIN_CHG_PCT
#   volume  last day's traded value        >= MOVER_VOL_MULT  x its 20-day average
#   range   last day's true range          >= MOVER_RANGE_MULT x ATR20
#
# The volume and range tests are the ones that earn their keep. A coin can be
# up 5% on nothing; 3x its normal volume with a range twice its ATR is someone
# actually doing something. Sorting by raw % change — the lazy version of this
# scan — systematically misses dormant coins waking up, which is exactly the
# kind of name that makes these lists interesting.
#
# Everything is measured on COMPLETED daily bars, so a scan at 02:00 and one at
# 22:00 agree about the same day. That means the scan describes YESTERDAY and
# you trade it TODAY, which is the honest version of a "daily watchlist".
MOVER_LOOKBACK_D  = 20      # baseline window for "normal" volume and range
MOVER_RANGE_D     = 7       # the range whose boundaries get quoted as levels
MOVER_MIN_CHG_PCT = 5.0
MOVER_VOL_MULT    = 2.0
MOVER_RANGE_MULT  = 1.5
MOVER_EDGE_PCT    = 2.0     # within this % of a 7-day boundary = "at the edge"
# BUILDING tags for quiet coins; measured odds in the README's Movers table, re-run with --backtest-building
MOVER_BUILD_MULT  = 1.3     # 3-day volume vs 20-day average
MOVER_BUILD_POS   = 70      # place in the 20-day range, 0-100, for BUILDING AT HIGHS

# Thin band (opt-in, /movers?thin=1). Pairs between this and the volume floor
# are measured too, but listed separately and held to a stricter test: volume
# spike AND range expansion together. On a $3M/day perp one whale order is a
# "7x volume day" on its own; needing the range to expand with it is what
# separates real participation from a single fill. The costs that justify the
# main floor (spread, slippage through stops, wicks that clear stops and snap
# back) do not go away — the band is labelled so size can come down with it.
MOVER_THIN_MIN_WEEKLY_VOL = 20_000_000   # ≈ $3M/day

# ── Chart patterns ────────────────────────────────────────────────────────────
# Straight lines through swing points (diagonal trendlines, triangles, flags).
# Every distance is in ATRs so one set of numbers fits a $0.01 coin and BTC.
PATTERN = {
    "pivot": 5, "flag_pivot": 2,          # closed candles each side of a swing point
    "touch_atr": 0.3,                     # a swing point this close to a line touches it; also the break margin
    "near_atr": 0.5,                      # last close this close to a line = "at the line"
    "watch_atr": 1.5,                     # farther, but this close on the unbroken side = "near the line" (diagonals)
    "lookback": 150, "min_touches": 3, "min_span": 30, "break_bars": 3,
    "tri_min_touches": 5, "tri_window": (0.5, 0.9), "flat_atr": 0.05, "line_flat_atr": 1.0,
    "pole_atr": 3.0, "pole_bars": 10, "flag_bars": (5, 30), "flag_retrace": 0.5, "flag_parallel": 0.25,
    "stop_atr": 0.25, "min_risk_atr": 0.5,
    "dbl_gap": (10, 100), "dbl_tol_atr": 0.3, "dbl_depth_atr": 2.5, "dbl_recent": 30,   # double top / bottom
    "hs_span": 120, "hs_head_atr": 1.0, "hs_shoulder_atr": 1.5, "hs_symmetry": (0.4, 2.5),
    "hs_head_share": 0.55, "hs_neck_tilt": 0.4,   # head and shoulders: the head stands out; the neckline is nearly flat (shares of head to neckline)
    "hs_flat_share": 0.30, "hs_flat_tilt": 0.2,   # a head standing out less than hs_head_share passes down to this share, on a neckline this flat
    "hs_head_body_atr": 0.5,                      # the head in the candle bodies (hs_head_atr is the wicks)
    "hs_height_atr": 3.0,                         # least head-to-neckline height
    "hs_rs_tol_atr": 0.5,                         # a close this far past the right shoulder is still tolerated
    "hs_skip": 2, "hs_minor_share": 0.5,          # minor swings skipped per side; minor = under this share of its shoulder-to-neckline height
    "hs_retest_run_atr": 2.0, "hs_retest_near_atr": 1.0, "hs_retest_fail_atr": 0.3, "hs_retest_bars": 3,   # neckline retest after a break
}


# ── Early tab (coins that have not run yet) ───────────────────────────────────
# Three groups of clues, longs only: squeeze 40 + base 40 + setup 20. A coin needs the cutoff AND two groups
# at their own minimum, so base + setup can qualify without a squeeze but one group alone never can.
# Starting values: only the cutoff was checked, against SKYAI's August and December 2026 bases.
# (lo, hi) pairs: no points at lo, full points at hi.
EARLY = {
    "cutoff": 40, "min_oi": 2_000_000,    # the Early tab's own open-interest floor; the Scan tab keeps MIN_OI_USD
    "group_min": {"squeeze": 15, "base": 20, "setup": 15}, "min_groups": 2,
    "max_7d": 20.0, "max_stretch": 3.0,   # already ran: up more than this % in 7 days, or this many daily ATR above the 20-day average
    "flat_7d": 10.0,                      # squeeze points need price within this % of 7 days ago
    "oi_chg": (5, 30), "oi_mcap": (0.3, 1.5), "oi_vol": (5, 40),   # 7d OI rise in %; that rise as % of market cap / of 24h volume
    "fund_neg": -0.01,                    # settled funding, % per day, that counts as negative
    "bb_bars": 120, "bb_pct": (50, 10), "atr_ratio": (0.9, 0.5), "vol3": (1.0, 1.5),
}


STATE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                          "scan_state.json")
# Own file on purpose: a movers scan must never be able to clobber the
# divergence scan's saved state, and vice versa.
MOVERS_STATE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                 "movers_state.json")
STATE_VERSION = 7    # scan_state.json written by an older row shape is ignored (7: trend_d / hl / hl_ref on signals; 6: row kind, trend4h / m15 on signals; 5: the bar times a chart is drawn from)
HTF_BARS_1D   = 400   # daily history: the 4H signal's higher-timeframe check and the daily 200 EMA trend
LTF_BARS_15M  = 300   # 15m history (75h), for the 1H and 4H signals' early-entry triggers

# ── News calendar ──────────────────────────────────────────────────────────────
# Scheduled macro prints, so a setup is never sized into a CPI or FOMC release
# by accident. JBlanked (ForexFactory's data behind a free API key) is the
# primary source; ForexFactory's own weekly JSON is the keyless fallback.
CAL_STATE_FILE    = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                 "calendar_state.json")
BRIEF_STATE_FILE  = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                 "daily_brief_state.json")
CAL_REFRESH_MIN   = 30    # minutes between ForexFactory fetches (free feed)
# JBlanked's calendar endpoints are metered: every call costs an account credit.
# It only supplies the schedule past the ForexFactory week, which barely moves,
# so it runs on a much slower clock than the feed carrying today's forecasts —
# 4 credits a day instead of 48.
CAL_JB_REFRESH_MIN = 360
CAL_MIN_REFRESH_S = 300   # floor for a manual Refresh, so a click cannot spend credits in a loop
CAL_DAYS_AHEAD    = 14    # JBlanked range horizon (ForexFactory only serves this week)
JB_KEY_ENV        = "JBLANKED_API_KEY"   # read from the environment or a .env file
JB_CAL_URL        = "https://www.jblanked.com/news/api/forex-factory/calendar/range/"
# JBlanked serves broker time and its `offset` parameter is loosely documented.
# Whatever it returns, the clock difference is measured against the shared
# ForexFactory events on every refresh and corrected (merge_calendars); this
# constant only sets the request so the correction is as small as possible.
JB_TIME_OFFSET    = 3
FF_CAL_URL        = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"

# "Market movers": the prints that actually move crypto perps. Everything else
# ForexFactory rates High (RBA speeches, Australian jobs, weekly claims, ...) is
# hidden by default. Each rule is a currency plus a regex on the event title.
CAL_MOVERS = [
    ("USD", r"^(core )?cpi\b"),                     # CPI m/m, Core CPI m/m, CPI y/y
    ("USD", r"^core pce"),
    ("USD", r"^(core )?ppi\b"),
    ("USD", r"^non-farm employment"),
    ("USD", r"^unemployment rate"),                 # not the weekly Unemployment Claims
    ("USD", r"^average hourly earnings"),
    ("USD", r"^federal funds rate"),
    ("USD", r"^fomc (statement|press conference|meeting minutes|economic projections)"),
    ("USD", r"^fed chair \w+ (speaks|testifies)"),
    ("USD", r"^(advance|prelim|final) gdp"),
    ("USD", r"^(core )?retail sales"),
    ("USD", r"^ism (manufacturing|services) pmi"),
    ("JPY", r"^boj policy rate"),
    ("EUR", r"^main refinancing rate"),
    ("GBP", r"^official bank rate"),
]
_CAL_MOVERS_RE = [(c, re.compile(p, re.I)) for c, p in CAL_MOVERS]
# The USD movers that hold an entry (spec "Good to enter?" rule 10). Every
# other mover above only puts a MACRO tag on the row.
MACRO_BLOCKERS = [re.compile(p, re.I) for p in (
    r"^(core )?cpi\b", r"^core pce", r"^(core )?ppi\b", r"^non-farm employment",
    r"^unemployment rate", r"^federal funds rate", r"^fomc (statement|press conference)",
    r"^fed chair \w+ (speaks|testifies)")]

# ── Server state ───────────────────────────────────────────────────────────────
_state = {"results": [], "ts": None, "meta": {}, "patterns": [], "early": []}
_lock  = threading.Lock()
_movers_state = {"rows": [], "ts": None, "meta": {}}
_cal_state = {"events": [], "ts": None, "attempt": None, "meta": {},
              "jb": {"events": [], "ts": None, "attempt": None}}

# Candles and geometry of the last scan's signals, for /chart.
# shortcut: memory only, so charts need a fresh scan after a restart; persist
# a slice per signal in scan_state.json if that becomes annoying.


# ── Indicators ─────────────────────────────────────────────────────────────────
def ema(s, p):
    return s.ewm(span=p, adjust=False).mean()


def compute_indicators(df):
    """MACD line / signal / histogram, ATR14 (Wilder), MACD in ATR units and EMA 200,
    on completed bars."""
    close = df["close"]
    ml = ema(close, MACD_FAST) - ema(close, MACD_SLOW)
    sl = ema(ml, MACD_SIG)

    prev = close.shift(1)
    tr = pd.concat([df["high"] - df["low"],
                    (df["high"] - prev).abs(),
                    (df["low"] - prev).abs()], axis=1).max(axis=1)
    atr = tr.ewm(alpha=1.0 / ATR_PERIOD, adjust=False).mean()

    return pd.DataFrame({"macd": ml, "signal": sl, "hist": ml - sl, "atr": atr,
                         # zero ATR (flat opening bars) gives 0, not NaN, so dropna keeps the row
                         "macd_atr": (ml / atr.where(atr > 0)).fillna(0.0),
                         "ema200": ema(close, EMA_TREND)}, index=df.index)


def rsi(close, p=RSI_PERIOD):
    """Wilder RSI. Used on BTC 4H only, for the regime tag."""
    d = close.diff()
    up = d.clip(lower=0).ewm(alpha=1.0 / p, adjust=False).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1.0 / p, adjust=False).mean()
    return 100 - 100 / (1 + up / dn)


# ── Pivots ─────────────────────────────────────────────────────────────────────
def find_pivots(vals, lb, rb=None):
    """Indices that are the extreme of a window of lb bars before and rb after.

    Ties resolve to the EARLIEST bar (np.argmax/argmin return the first
    occurrence), so a flat double-bottom produces exactly one pivot instead of
    zero. v3 required a strictly unique extreme and silently dropped every
    flat-bottomed swing — common on low-tick-size alts.

    A pivot needs rb CLOSED bars after it, so the newest possible pivot is rb
    bars old. That is what makes this non-repainting: a pivot never appears,
    moves, or disappears on a later scan. rb defaults to lb.
    """
    rb = lb if rb is None else rb
    n = len(vals)
    highs, lows = [], []
    for i in range(lb, n - rb):
        w = vals[i - lb:i + rb + 1]
        if i - lb + int(np.argmax(w)) == i:
            highs.append(i)
        if i - lb + int(np.argmin(w)) == i:
            lows.append(i)
    return highs, lows


# ── Wave divergence (spec v2) ─────────────────────────────────────────────────
def macd_crosses(macd, signal, atr=None):
    """Confirmed MACD/signal crossovers as [(bar, +1 bullish | -1 bearish)].

    The list alternates direction, so consecutive entries bound one wave. A
    cross that never opens a real gap (the whipsaw filter: WHIP_FRAC of the
    MACD range AND, when `atr` is given and positive, WHIP_ATR x ATR) is dropped. One
    that opens it only after its first WHIP_BARS bars is placed on the bar where
    the gap became real (it used to be lost for good). A
    wave shorter than MIN_WAVE bars is removed together with the two crosses
    around it. Either way the waves on both sides join into one, which is what
    stops a tiny double dot from splitting one trough into two.
    """
    d = macd - signal
    m = pd.Series(macd)
    rng = (m.rolling(WHIP_RANGE, min_periods=1).max()
           - m.rolling(WHIP_RANGE, min_periods=1).min()).values
    raw = np.flatnonzero(((d[1:] > 0) & (d[:-1] <= 0)) | ((d[1:] < 0) & (d[:-1] >= 0))) + 1
    out = []
    for i in raw:
        i = int(i)
        s = 1 if d[i] > 0 else -1
        if out and out[-1][1] == s:
            continue                                   # already on that side
        gap = (s * d[i:i + WHIP_BARS]).max()
        if gap < WHIP_FRAC * rng[i] or (atr is not None and atr[i] > 0 and gap < WHIP_ATR * atr[i]):
            # A slow cross: keep watching while the line stays on this side, and
            # count it on the first bar whose own gap is real. That bar is the
            # cross (and the signal bar), so nothing is known before it prints.
            for j in range(i + WHIP_BARS, len(d)):
                g = s * d[j]
                if g <= 0:
                    j = None                           # crossed back: a whipsaw after all
                    break
                if g >= WHIP_FRAC * rng[j] and not (atr is not None and atr[j] > 0 and g < WHIP_ATR * atr[j]):
                    break
            else:
                j = None
            if j is None:
                continue                               # whipsaw
            i = j
        if out and i - out[-1][0] < MIN_WAVE:
            out.pop()                                  # the wave it would close is too short
            continue
        out.append((i, s))
    return out


def detect_wave_divergence(df, side, preset):
    """REGULAR divergences of one side, read trough to trough on the MACD line.

    Bullish : two bear waves (MACD below signal) A then B with one bull wave,
              the bump, between them. Price low B < price low A while MACD
              trough B > MACD trough A.
    Bearish : the same picture upside down, so it is computed as the bullish
              case on a negated MACD line and negated highs.

    A divergence exists only once wave B has been closed by a cross; that
    cross is the signal bar. The function reads nothing but `df`, so calling
    it on df.iloc[:i + 1] is exactly what was knowable at bar i. The live scan
    and the backtest both rely on that.
    """
    s = 1 if side == "bullish" else -1
    macd = df["macd"].values * s
    ext = df["low"].values if s > 0 else -df["high"].values
    o, c, h, l = (df[k].values for k in ("open", "close", "high", "low"))
    vol, atr = df["volume"].values, df["atr"].values
    n = len(df)
    crosses = macd_crosses(df["macd"].values, df["signal"].values, atr)

    waves = []                                         # closed waves on the trough side
    for (c0, d0), (c1, _) in zip(crosses, crosses[1:]):
        if d0 != -s:
            continue
        tm = c0 + int(np.argmin(macd[c0:c1]))
        tp = c0 + int(np.argmin(ext[c0:min(c1 + PRICE_TAIL, n)]))
        waves.append({"start": c0, "end": c1, "tm": tm, "tp": tp,
                      "m": float(macd[tm]), "p": float(ext[tp])})

    out = []
    for k in range(1, len(waves)):
        B = waves[k]
        for j in range(k - 1, max(k - 1 - MAX_BUMPS, -1), -1):
            A = waves[j]
            if not (B["p"] < A["p"] and B["m"] > A["m"]):
                continue
            if not (SPACING[0] <= B["tm"] - A["tm"] <= SPACING[1]):
                continue
            seg = macd[A["tm"]:B["tm"] + 1]
            leg = float(seg.max() - seg.min())
            if leg <= 0:
                continue
            bump = A["end"] + int(np.argmax(macd[A["end"]:B["start"]]))
            bump_frac = (float(macd[bump]) - B["m"]) / leg      # B is the higher trough
            if bump_frac < BUMP_MIN:
                continue
            tp = B["tp"]
            atr_pct = atr[tp] / c[tp] * 100 if c[tp] else 0.0
            if (A["p"] - B["p"]) / abs(A["p"]) * 100 < max(preset["min_price_pct"],
                                                         preset["atr_frac"] * atr_pct):
                continue
            macd_frac = (B["m"] - A["m"]) / leg
            if macd_frac < preset["min_macd_frac"]:
                continue
            zero_ok = B["m"] < 0                                # then A, the lower one, is too
            if preset["zero_line"] and not zero_ok:
                continue
            C = waves[j - 1] if j else None
            bar_rng = h[tp] - l[tp]
            wick = (min(o[tp], c[tp]) - l[tp]) if s > 0 else (h[tp] - max(o[tp], c[tp]))
            out.append({
                "side": side, "a_m": A["tm"], "b_m": B["tm"], "a_p": A["tp"], "b_p": tp,
                "a_macd": A["m"] * s, "b_macd": B["m"] * s,
                "a_price": abs(A["p"]), "b_price": abs(B["p"]),
                "a_start": A["start"], "b_start": B["start"], "signal_bar": B["end"],
                "bump_bar": bump, "bump_frac": bump_frac, "macd_frac": macd_frac,
                "price_atr": float((A["p"] - B["p"]) / atr[tp]) if atr[tp] > 0 else 0.0,
                "zero_ok": bool(zero_ok),
                "triple": bool(C and A["p"] < C["p"] and A["m"] > C["m"]),
                "vol_dry": bool(vol[B["start"]:B["end"]].mean() < vol[A["start"]:A["end"]].mean()),
                "wick": bool(bar_rng > 0 and wick >= 0.5 * bar_rng),
                "crosses": [x for x in crosses if A["start"] <= x[0] <= B["end"]],
            })
            break
    return out


# ── Chart patterns: swing points and lines ────────────────────────────────────
def swing_points(df, lb):
    """(swing-high bars from df['high'], swing-low bars from df['low']).

    Same non-repainting pivots as the divergence scan: each needs lb closed
    bars on both sides, so the newest possible swing point is lb bars old.
    """
    return (find_pivots(df["high"].values, lb, lb)[0],
            find_pivots(df["low"].values, lb, lb)[1])


def line_at(line, bar):
    """Price of a fitted line at a bar position (may be past the last bar)."""
    return line["pa"] + line["slope"] * (bar - line["a"])


def fit_lines(df, pivots, upper, min_touches, rules=PATTERN, first=0):
    """Every clean line through two of `pivots` (bar positions >= first) with at
    least min_touches touching pivots.

    upper=True draws through highs: a pivot touches when its high is within
    touch_atr x ATR of the line, and the line is clean when no close between
    its first and last touch sits above it by more than that. upper=False is
    the mirror through lows. A bar whose ATR is not a positive finite number
    can neither touch nor pass the clean check, so a dead frame gives nothing.

    Each line is {"a", "b", "pa", "pb", "slope", "touches"}, a and b the pivot
    pair it was drawn through. Lines with the same touches are one line, kept
    once: through the clean pair farthest apart (tie: the earliest a), so a is
    not always the first touch. Sorted best first: most touches, longest span,
    most recent last touch.
    """
    s = 1 if upper else -1
    vals = (df["high"] if upper else df["low"]).values
    close, atr = df["close"].values, df["atr"].values
    ok = np.isfinite(atr) & (atr > 0)
    tol = rules["touch_atr"] * np.where(ok, atr, 0.0)
    piv = sorted(p for p in pivots if p >= first)
    pts = [(p, float(vals[p]), float(tol[p])) for p in piv if ok[p]]
    pairs = {}                                          # touches -> [(a, b), ...]
    for i, a in enumerate(piv):
        for b in piv[i + 1:]:
            pa, slope = float(vals[a]), float((vals[b] - vals[a]) / (b - a))
            touches = tuple(p for p, v, t in pts if abs(v - (pa + slope * (p - a))) <= t)
            if len(touches) >= min_touches:
                pairs.setdefault(touches, []).append((a, b))
    out = []
    for touches, cands in pairs.items():
        span = np.arange(touches[0], touches[-1] + 1)
        if not ok[span].all():
            continue
        for a, b in sorted(cands, key=lambda ab: (ab[0] - ab[1], ab[0])):    # farthest apart first
            line = {"a": a, "b": b, "pa": float(vals[a]), "pb": float(vals[b]),
                    "slope": float((vals[b] - vals[a]) / (b - a))}
            if not (s * (close[span] - line_at(line, span)) > tol[span]).any():
                line["touches"] = list(touches)
                out.append(line)
                break
    out.sort(key=lambda l: (-len(l["touches"]), -(l["touches"][-1] - l["touches"][0]), -l["touches"][-1]))
    return out


def detect_patterns(df, rules=PATTERN, pivots=None):
    """Patterns standing on the last candle of df (completed candles, with an 'atr' column).
    Only the last rules['lookback'] candles are searched. `pivots` is an optional
    {"hi": [...], "lo": [...], "fhi": [...], "flo": [...]} of swing points already found on a
    LONGER frame that df is a prefix of (5/5 highs and lows, 2/2 highs and lows); only those
    confirmed by df's last candle are used, so the result is identical to pivots=None."""
    n, lb, fl = len(df), rules["pivot"], rules["flag_pivot"]
    first = max(0, n - rules["lookback"])
    since = max(first, n - rules["flag_bars"][1] - rules["break_bars"])   # no live flag's pole end is older than this
    if pivots is None:
        s = max(0, first - lb)                      # lb bars before the window, so its first pivots are found too
        hi, lo = swing_points(df.iloc[s:], lb)
        f = max(0, since - fl)
        fhi, flo = swing_points(df.iloc[f:], fl)
        pivots = {"hi": [p + s for p in hi], "lo": [p + s for p in lo], "fhi": [p + f for p in fhi], "flo": [p + f for p in flo]}
    hi, lo = ([p for p in pivots[k] if first <= p <= n - 1 - lb] for k in ("hi", "lo"))
    fhi, flo = ([p for p in pivots[k] if since <= p <= n - 1 - fl] for k in ("fhi", "flo"))
    # fitted once with 2 touches and shared: the 3-touch diagonals are a filter of the same list
    ups, downs = fit_lines(df, hi, True, 2, rules, first), fit_lines(df, lo, False, 2, rules, first)
    return [d for d in (_diagonal(df, ups, lo, True, rules),
                        _diagonal(df, downs, hi, False, rules),
                        _triangle(df, ups, downs, rules)) if d] + _flags(df, fhi, flo, rules) + (
        _doubles(df, hi, lo, rules) + _head_shoulders(df, hi, lo, rules) + _wedges(df, ups, downs, hi, lo, rules))


def _break_bar(close, atr, line, upper, rules):
    """First candle after the line's last touch that closed beyond it (above an
    upper line, below a lower one) by more than touch_atr x ATR, else None. A
    candle whose ATR is not a positive finite number is never a break."""
    after = np.arange(line["touches"][-1] + 1, len(close))
    tol = rules["touch_atr"] * atr[after]
    broke = after[(tol > 0) & ((1 if upper else -1) * (close[after] - line_at(line, after)) > tol)]   # tol > 0 is False for NaN too
    return int(broke[0]) if len(broke) else None


def _min_risk(stop, close, a, bull, rules):
    """Push a stop out to at least min_risk_atr x ATR from the close."""
    risk = rules["min_risk_atr"] * a
    return min(stop, close - risk) if bull else max(stop, close + risk)


def _diagonal(df, fits, opp, upper, rules):
    """Falling resistance among `fits`, the fit_lines() through the highs
    (upper), or rising support among those through the lows, at the line,
    near the line or just broken on df's last candle, else None. Falling
    (rising) means by more than line_flat_atr x ATR from the first touch to
    the last candle, judged over the whole line as for a triangle's flat side:
    a flatter line is a horizontal level, not a diagonal. At the line: the
    last close within near_atr x ATR of it; near the line: farther, but within
    watch_atr x ATR on its unbroken side. The best-ranked such line is
    reported; a dead or distant line does not hide a live one, and neither
    does a broken line price has closed back inside of. `opp` are the swing
    points on the other side, for a breakout stop. A candle whose ATR is not a
    positive finite number can be neither a break nor the capture candle.
    "now" is how fresh it is: the break candle, or the last close's distance
    from the line as % of price."""
    s, last = (1 if upper else -1), len(df) - 1
    atr = df["atr"].values
    a = float(atr[last])
    if not (np.isfinite(a) and a > 0):
        return None
    lines = [l for l in fits if len(l["touches"]) >= rules["min_touches"]
             and -s * l["slope"] * (last - l["touches"][0]) > rules["line_flat_atr"] * a
             and l["touches"][-1] - l["touches"][0] >= rules["min_span"]]
    close = df["close"].values
    ext = df["low" if upper else "high"].values         # the side a breakout stop sits under (over)
    for line in lines:
        t, level = line["touches"], line_at(line, last)
        j = _break_bar(close, atr, line, upper, rules)
        if j is not None:
            if j <= last - rules["break_bars"]:         # broke long ago: the line is dead
                continue
            if s * (close[last] - level) <= 0:          # closed back inside: not broke out, nor at the line
                continue
            bull, state, now = upper, "broke out", {"break_bar": j}
            p = max((q for q in opp if q < j), default=None)
            ref = ext[p] if p is not None else (ext[t[-1]:j].min() if upper else ext[t[-1]:j].max())
            stop = ref - s * rules["stop_atr"] * a
            break
        gap = s * (level - close[last])                 # > 0 on the unbroken side
        if abs(gap) <= rules["near_atr"] * a or 0 < gap <= rules["watch_atr"] * a:
            bull, state = not upper, "at the line" if abs(gap) <= rules["near_atr"] * a else "near the line"
            now = {"gap_pct": float(abs(gap) / close[last] * 100)}
            stop = level + s * rules["near_atr"] * a
            break
    else:
        return None
    stop = _min_risk(stop, close[last], a, bull, rules)
    vals = df["high" if upper else "low"].values
    return {"kind": "resistance" if upper else "support", "side": "bullish" if bull else "bearish",
            "state": state, "sub": None, "lines": [(t[0], float(line_at(line, t[0])), last, float(level))],
            "anchors": (line["a"], line["b"]), "touches": [(b, float(vals[b])) for b in t],
            "pole": None, "break_level": float(level), "stop_ref": float(stop), "captured_bar": last, "now": now}


def _triangle(df, ups, downs, rules):
    """A triangle between a falling-or-flat upper line among `ups` (fit_lines
    through the highs) and a rising-or-flat lower line among `downs` (through
    the lows), forming or just broken on df's last candle, else None. Two
    lines sloping the same way (a wedge) or both flat are not a triangle, nor
    two lines that do not converge, nor two lines whose touches do not overlap
    in time (one ends before the other starts). A line is flat when it moves
    at most line_flat_atr x ATR from its first touch to the last candle, judged
    over the whole line, not per candle. Shown only while the last candle (for a breakout, its break
    candle) is tri_window of the way from the earliest touch to the apex, and
    a breakout only while the last close is still beyond the broken line. Among the
    reportable pairs the best is kept: most touches, longest span, most
    recent last touch. "now" is the break candle, or for a forming triangle
    how far the last candle is from the earliest touch to the apex (0 to 1)."""
    need = rules["tri_min_touches"]
    if not ups or not downs or len(ups[0]["touches"]) + len(downs[0]["touches"]) < need:
        return None                                     # sorted by touches: no pair can have enough
    last = len(df) - 1
    close, atr = df["close"].values, df["atr"].values
    a = float(atr[last])
    if not (np.isfinite(a) and a > 0):
        return None
    tol = rules["line_flat_atr"] * a                    # a line's whole drift, first touch to last candle
    drift = lambda l: l["slope"] * (last - l["touches"][0])
    ups = [l for l in ups if drift(l) <= tol]
    downs = [l for l in downs if drift(l) >= -tol] if ups else []
    w0, w1 = rules["tri_window"]
    best, best_key = None, None
    for u in ups:
        for d in downs:                                 # sorted by touches, so the rest have fewer
            tu, td = u["touches"], d["touches"]
            if len(tu) + len(td) < need:
                break
            if abs(drift(u)) <= tol and abs(drift(d)) <= tol or d["slope"] <= u["slope"]:
                continue                                # both flat, or the lines do not converge
            if max(tu[0], td[0]) > min(tu[-1], td[-1]):    # one line's touches all come before the other's
                continue
            t0 = min(tu[0], td[0])
            key = (len(tu) + len(td), max(tu[-1], td[-1]) - t0, max(tu[-1], td[-1]))
            if best_key is not None and key <= best_key:
                continue
            top, bot = line_at(u, last), line_at(d, last)
            apex = last + (top - bot) / (d["slope"] - u["slope"])   # the lines converge, so this is ahead
            # a live pattern is judged on a candle in early..last; clamped so any break_bars is safe
            early = min(last, max(last - rules["break_bars"] + 1, t0 + 1))
            if apex <= early or (early - t0) / (apex - t0) > w1 or (last - t0) / (apex - t0) < w0:
                continue                                # no such candle can be in the window: skip the break check
            ju, jd = _break_bar(close, atr, u, True, rules), _break_bar(close, atr, d, False, rules)
            j = min((x for x in (ju, jd) if x is not None), default=None)
            at = last if j is None else j               # a breakout is judged on its break candle
            if apex <= at or not w0 <= (at - t0) / (apex - t0) <= w1:
                continue
            if j is None:
                if not bot <= close[last] <= top:
                    continue
                side, state, level, stop = None, "forming", (float(top), float(bot)), None
                now = {"progress": float((last - t0) / (apex - t0))}
            elif j <= last - rules["break_bars"]:       # broke long ago: the pattern is dead
                continue
            else:
                bull = j == ju
                level, opp = (top, bot) if bull else (bot, top)
                if (1 if bull else -1) * (close[last] - level) <= 0:     # closed back inside the broken line
                    continue
                stop = _min_risk(opp - (1 if bull else -1) * rules["stop_atr"] * a, close[last], a, bull, rules)
                side, state, level, stop = ("bullish" if bull else "bearish"), "broke out", float(level), float(stop)
                now = {"break_bar": j}
            best_key = key
            best = (u, d, side, state, level, stop, now)
    if best is None:
        return None
    u, d, side, state, level, stop, now = best
    sub = "ASCENDING" if abs(drift(u)) <= tol else "DESCENDING" if abs(drift(d)) <= tol else "SYMMETRICAL"
    return {"kind": "triangle", "side": side, "state": state, "sub": sub, **_two_lines(df, u, d),
            "pole": None, "break_level": level, "stop_ref": stop, "captured_bar": last, "now": now}


def _two_lines(df, u, d):
    """The lines, anchors and touches of a detection made of an upper line u and a lower line d."""
    last, high, low = len(df) - 1, df["high"].values, df["low"].values
    return {"lines": [(l["touches"][0], float(line_at(l, l["touches"][0])), last, float(line_at(l, last))) for l in (u, d)],
            "anchors": (u["a"], u["b"], d["a"], d["b"]),
            "touches": sorted([(b, float(high[b])) for b in u["touches"]] + [(b, float(low[b])) for b in d["touches"]])}


def _flags(df, fhi, flo, rules):
    """The bull flag and the bear flag standing on df's last candle, at most
    one of each. `fhi` / `flo` are the 2/2 swing highs and lows: a bull pole
    ends on a swing high, a bear pole on a swing low. Poles are tried newest
    first and the first one whose flag passes every rule and is forming or
    just broken out (the last close still beyond the edge) is reported, so
    a dead or failed flag does not hide an older live one. A breakout is judged on its break candle: the flag's
    length runs to it and its volume to the candle before it, so a break on
    the last allowed candle or on heavy volume stays reported. "Down or
    flat" allows flat_atr x ATR per candle. The cheap rules
    (length, pole size, give-back, volume) run before any line is fitted. A
    bear flag is the same picture upside down. A flag's "pole" is (start bar,
    start price, end bar, end price): low then high for a bull flag, high then
    low for a bear flag. "now" is the break candle, or for a forming flag
    the candles since the pole ended."""
    last, bb = len(df) - 1, rules["break_bars"]
    f0, f1 = rules["flag_bars"]
    if not any(f0 <= last - h <= f1 + bb - 1 for h in fhi + flo):
        return []                                       # no pole can end here: skip reading the columns
    high, low, close, atr, vol = (df[k].values for k in ("high", "low", "close", "atr", "volume"))
    a = float(atr[last])
    if not (np.isfinite(a) and a > 0):
        return []
    flat = rules["flat_atr"] * a
    out = []
    for bull, ends, opp in ((True, fhi, flo), (False, flo, fhi)):
        s = 1 if bull else -1
        top, bot = (high, low) if bull else (low, high)
        for h in sorted(ends, reverse=True):
            if not f0 <= last - h <= f1 + bb - 1:       # a live break is at most bb - 1 candles old
                continue
            w = max(0, h - rules["pole_bars"])
            p0 = w + int(np.argmin(bot[w:h + 1]) if bull else np.argmax(bot[w:h + 1]))
            height = s * (top[h] - bot[p0])
            if not (atr[h] > 0 and height >= rules["pole_atr"] * atr[h]):      # False for a NaN ATR too
                continue
            far = bot[h:].min() if bull else bot[h:].max()                      # the flag's lowest low (highest high)
            if not s * (top[h] - far) <= rules["flag_retrace"] * height:
                continue
            # means[k]: mean volume over candles h+1..h+1+k; checked first at every candle the flag can be judged
            # on (the last, or the candle before a live break)
            means = np.cumsum(vol[h + 1:]) / np.arange(1, last - h + 1)
            pole_vol = vol[p0:h + 1].mean()
            if not (means[-bb - 1:] < pole_vol).any():
                continue
            # the edge is broken to go with the pole, the base kills the flag; the base is fitted only for a usable edge
            edges = fit_lines(df, ends, bull, 2, rules, h)
            bases = fit_lines(df, opp, not bull, 2, rules, h) if edges and s * edges[0]["slope"] <= flat else []
            if not bases:
                continue
            edge, base = edges[0], bases[0]
            e, b = edge["slope"], base["slope"]
            if s * b > flat or abs(e - b) > rules["flag_parallel"] * max(abs(e), abs(b), flat):
                continue
            if _break_bar(close, atr, base, not bull, rules) is not None:
                continue
            level, j = line_at(edge, last), _break_bar(close, atr, edge, bull, rules)
            if j is None:
                if s * (close[last] - level) > 0 or s * (close[last] - line_at(base, last)) < 0:
                    continue
                state, at, flag_vol = "forming", last, means[-1]
            elif j <= last - bb:                        # broke out long ago: the flag is dead
                continue
            elif s * (close[last] - level) <= 0:        # closed back inside the broken edge
                continue
            else:
                state, at, flag_vol = "broke out", j, means[j - h - 2]
            if not (f0 <= at - h <= f1 and flag_vol < pole_vol):
                continue
            stop = _min_risk(far - s * rules["stop_atr"] * a, close[last], a, bull, rules)
            u, d = (edge, base) if bull else (base, edge)
            out.append({"kind": "flag", "side": "bullish" if bull else "bearish", "state": state, "sub": None,
                        **_two_lines(df, u, d), "pole": (p0, float(bot[p0]), h, float(top[h])),
                        "break_level": float(level), "stop_ref": float(stop), "captured_bar": last,
                        "now": {"bars": last - h} if state == "forming" else {"break_bar": at}})
            break
    return out


def _retest(df, neck, bull, j, a, rules):
    """True while price is back at a neckline broken at candle j: one of the last hs_retest_bars
    candles came within hs_retest_near_atr x ATR of the line (its low for a break up, a wick through
    counts), after a candle since the break ran hs_retest_run_atr x ATR past it, and no close since
    the break is back through the line by more than hs_retest_fail_atr x ATR."""
    s, bars = (1 if bull else -1), np.arange(j, len(df))
    line = line_at(neck, bars)
    if (s * (df["close"].values[j:] - line) < -rules["hs_retest_fail_atr"] * a).any():
        return False
    run = s * (df["high" if bull else "low"].values[j:] - line)      # how far each candle got past the line
    back = s * (df["low" if bull else "high"].values[j:] - line) <= rules["hs_retest_near_atr"] * a
    ran = np.r_[False, np.maximum.accumulate(run)[:-1] >= rules["hs_retest_run_atr"] * a]    # on an earlier candle
    return bool((back & ran)[-rules["hs_retest_bars"]:].any())


def _neckline(df, neck, bull, extreme, kind, sub, anchors, touches, rules, retest=0):
    """A one-line reversal (double, head and shoulders) on df's last candle, or None. `neck` is
    the neckline, a line dict whose "touches" end on the shape's last swing point, where the
    break search starts; bull: it breaks up. Forming until a close beyond it by touch_atr x ATR;
    broke out while that break is under break_bars candles old and the last close is still
    beyond the line, then dead. `retest` (head and shoulders only): for that many candles after
    the break window the shape comes back as "retest" while _retest() holds.
    The stop sits stop_atr x ATR beyond `extreme`."""
    last, s = len(df) - 1, (1 if bull else -1)
    close, atr = df["close"].values, df["atr"].values
    a, level = float(atr[last]), float(line_at(neck, last))
    j = _break_bar(close, atr, neck, bull, rules)
    if j is None:
        state, now = "forming", {"gap_pct": float(abs(level - close[last]) / close[last] * 100)}
    elif j <= last - rules["break_bars"]:
        if last - j > retest or not _retest(df, neck, bull, j, a, rules):
            return None
        state, now = "retest", {"break_bar": j}
    elif s * (close[last] - level) <= 0:
        return None
    else:
        state, now = "broke out", {"break_bar": j}
    return {"kind": kind, "side": "bullish" if bull else "bearish", "state": state, "sub": sub,
            "lines": [(neck["a"], float(neck["pa"]), last, level)], "anchors": anchors, "touches": touches,
            "pole": None, "break_level": level,
            "stop_ref": float(_min_risk(extreme - s * rules["stop_atr"] * a, close[last], a, bull, rules)),
            "captured_bar": last, "now": now}


def _sides(df, hi, lo):
    """(bull, swing points, x, y) per side, in the bullish picture: for a bottom the swing lows,
    x the lows and y the highs; for a top the swing highs, x the highs and y the lows, negated,
    so one "lowest x" / "highest y" rule serves both."""
    low, high = df["low"].values, df["high"].values
    return ((True, lo, low, high), (False, hi, -high, -low))


def _doubles(df, hi, lo, rules):
    """The double bottom and the double top on df's last candle, at most one of each. A
    bottom is two swing lows dbl_gap candles apart within dbl_tol_atr x ATR of each other, no
    lower low from the first to the last candle, and the highest high between them (the
    neckline) dbl_depth_atr x ATR over the lower low, forming or just broken up, the break (or
    the last candle, while forming) no more than dbl_recent candles after the second low. Among several:
    a breakout first (the most recent), else the earliest second low, so a pair keeps its place
    when a higher low forms before the break; then the nearest first low. A top is the mirror."""
    last = len(df) - 1
    a = float(df["atr"].values[last])
    if not (np.isfinite(a) and a > 0):
        return []
    g0, g1 = rules["dbl_gap"]
    out = []
    for bull, piv, x, y in _sides(df, hi, lo):
        s, best, best_key = (1 if bull else -1), None, None
        for k, p2 in enumerate(piv):
            for p1 in reversed(piv[:k]):
                if p2 - p1 > g1:
                    break
                bottom = min(x[p1], x[p2])
                if p2 - p1 < g0 or abs(x[p1] - x[p2]) > rules["dbl_tol_atr"] * a or x[p1:].min() < bottom:
                    continue
                neck = float(y[p1 + 1:p2].max())
                if neck - bottom < rules["dbl_depth_atr"] * a:
                    continue
                p = _neckline(df, {"a": p1, "pa": s * neck, "slope": 0.0, "touches": [p2]}, bull, s * bottom,
                              "double", "BOTTOM" if bull else "TOP", (p1, p2),
                              [(p1, float(s * x[p1])), (p2, float(s * x[p2]))], rules)
                if p and p["now"].get("break_bar", last) - p2 > rules["dbl_recent"]:   # broke, or still forming, too long after the second low
                    continue
                key = p and (p["now"].get("break_bar", -1), -p2, p1)
                if p and (best_key is None or key > best_key):
                    best, best_key = p, key
        if best:
            out.append(best)
    return out


def _head_shoulders(df, hi, lo, rules):
    """The inverse head and shoulders and the head and shoulders on df's last candle, at most
    one of each. Inverse: three swing lows within hs_span candles, the head
    hs_head_atr x ATR under both shoulders, the shoulders within hs_shoulder_atr x ATR of each
    other, the right leg hs_symmetry times the left in candles, nothing under the head from
    the left shoulder on; the neckline runs through the highest high on each side of the head.
    A choppy shoulder: up to hs_skip swing lows between the head and a shoulder are skipped when
    each is minor, that is no lower than the shoulder and standing out from the highs around it by
    under hs_minor_share of the shoulder-to-neckline height. Per head the outermost shoulders that
    pass are taken, so an early small dip gives way to the real shoulder behind it, while a full
    swing that failed is not skipped (no later low revives it).
    As a trader draws it: the head also shows in the candle bodies by hs_head_body_atr x ATR (a lone
    wick is not a head), the head-to-neckline height is at least hs_height_atr x ATR, each shoulder
    sits at least hs_head_share of that height above the head and the neckline moves at most
    hs_neck_tilt of it between its two points, or the shoulder at least hs_flat_share on a neckline
    moving at most hs_flat_tilt; no close since the right shoulder is more than hs_rs_tol_atr x ATR
    past it (the stop goes under the lowest low since), and the break (or the last candle, while
    forming) comes no more candles after the right shoulder than there are between the shoulders.
    Forming, just broken up, or back at the broken neckline within that many candles of the break
    (retest, see _retest); among several the most recent break, then the latest right shoulder.
    The other is the mirror on the highs."""
    last = len(df) - 1
    a = float(df["atr"].values[last])
    if not (np.isfinite(a) and a > 0):
        return []
    r0, r1 = rules["hs_symmetry"]
    out = []
    close, opn = df["close"].values, df["open"].values
    for bull, piv, x, y in _sides(df, hi, lo):
        s, best, best_key = (1 if bull else -1), None, None
        bx = np.minimum(opn, close) if bull else -np.maximum(opn, close)     # body extremes, in the picture's sign
        body = lambda b: float(bx[max(0, b - 1):b + 2].min())                # the swing candle or a neighbour
        top = lambda i, j: float(y[i:j].max()) if j > i else -np.inf
        px = [float(x[p]) for p in piv]
        for k in range(1, len(piv) - 1):
            h, xh = piv[k], px[k]
            found = None
            for kr in range(min(len(piv) - 1, k + 1 + rules["hs_skip"]), k, -1):     # outermost right shoulder first
                rs, xr = piv[kr], px[kr]
                if xh > xr - rules["hs_head_atr"] * a or min(px[k + 1:kr + 1]) < xr:    # a skipped low is never under its shoulder
                    continue
                if (s * close[rs + 1:] < xr - rules["hs_rs_tol_atr"] * a).any():    # x is in the picture's sign: a close well past the right shoulder ends it
                    continue
                n2 = h + 1 + int(np.argmax(y[h + 1:rs]))
                minor = rules["hs_minor_share"] * (y[n2] - xr)
                if any(min(top(h + 1, q), top(q + 1, rs)) - x[q] >= minor for q in piv[k + 1:kr]):
                    continue
                for kl in range(max(0, k - 1 - rules["hs_skip"]), k):                # outermost left shoulder first
                    ls, xl = piv[kl], px[kl]
                    if (rs - ls > rules["hs_span"] or xh > xl - rules["hs_head_atr"] * a or min(px[kl:k]) < xl
                            or abs(xl - xr) > rules["hs_shoulder_atr"] * a
                            or not r0 <= (rs - h) / (h - ls) <= r1 or x[ls:].min() < xh):
                        continue
                    n1 = ls + 1 + int(np.argmax(y[ls + 1:h]))
                    depth = y[n1] + (y[n2] - y[n1]) * (h - n1) / (n2 - n1) - xh        # head to neckline, under the head
                    if depth < rules["hs_height_atr"] * a:
                        continue
                    share, tilt = (min(xl, xr) - xh) / depth, abs(y[n2] - y[n1]) / depth
                    if (body(h) > min(body(ls), body(rs)) - rules["hs_head_body_atr"] * a
                            or not (share >= rules["hs_head_share"] and tilt <= rules["hs_neck_tilt"]
                                    or share >= rules["hs_flat_share"] and tilt <= rules["hs_flat_tilt"])
                            or any(min(top(ls + 1, q), top(q + 1, h)) - x[q] >= rules["hs_minor_share"] * (y[n1] - xl)
                                   for q in piv[kl + 1:k])):
                        continue
                    neck = {"a": n1, "pa": float(s * y[n1]), "slope": float(s * (y[n2] - y[n1]) / (n2 - n1)), "touches": [rs]}
                    p = _neckline(df, neck, bull, float(s * x[rs:].min()), "head_shoulders", "INVERSE" if bull else None,
                                  (ls, n1, h, n2, rs),
                                  [(b, float(s * (x[b] if b in (ls, h, rs) else y[b]))) for b in (ls, n1, h, n2, rs)],
                                  rules, retest=rs - ls)
                    if p and p["now"].get("break_bar", last) - rs <= rs - ls:    # not broken, or still forming, later than its own width
                        found = p
                        break
                if found:
                    break
            key = found and (found["now"].get("break_bar", -1), found["anchors"][-1])
            if found and (best_key is None or key > best_key):
                best, best_key = found, key
        if best:
            out.append(best)
    return out


def _wedges(df, ups, downs, hi, lo, rules):
    """The falling wedge and the rising wedge on df's last candle, at most one of each. Falling:
    an upper line among `ups` and a lower line among `downs` (fit_lines through the highs and
    the lows) both falling by more than line_flat_atr x ATR from their first touch to the last
    candle, converging, touches overlapping in time, tri_min_touches in all, and the last
    candle (a breakout's break candle) tri_window of the way from the first touch to the apex,
    as for a triangle. Forming, or just broken up with the last close still above the upper
    line; broken down it is not reported. Stop under the lower line (forming) or under the
    last swing low in `lo` before the break (the lower line's last touch if none). Among several: most recent break, most touches, latest last
    touch. A rising wedge is the mirror and breaks down."""
    need = rules["tri_min_touches"]
    if not ups or not downs or len(ups[0]["touches"]) + len(downs[0]["touches"]) < need:
        return []
    last = len(df) - 1
    close, atr, low, high = (df[k].values for k in ("close", "atr", "low", "high"))
    a = float(atr[last])
    if not (np.isfinite(a) and a > 0):
        return []
    tol, (w0, w1), bb = rules["line_flat_atr"] * a, rules["tri_window"], rules["break_bars"]
    drift = lambda l: l["slope"] * (last - l["touches"][0])
    out = []
    for bull in (True, False):
        s, best, best_key = (1 if bull else -1), None, None
        # each line's break computed once, not once per pair
        us = [(u, _break_bar(close, atr, u, True, rules)) for u in ups if -s * drift(u) > tol]
        ds = [(d, _break_bar(close, atr, d, False, rules)) for d in downs if -s * drift(d) > tol]
        for u, ju in us:
            for d, jd in ds:                            # sorted by touches, so the rest have fewer
                tu, td = u["touches"], d["touches"]
                if len(tu) + len(td) < need:
                    break
                if d["slope"] <= u["slope"] or max(tu[0], td[0]) > min(tu[-1], td[-1]):
                    continue                            # not converging, or not overlapping in time
                t0 = min(tu[0], td[0])
                top, bot = line_at(u, last), line_at(d, last)
                apex = last + (top - bot) / (d["slope"] - u["slope"])
                j = min((x for x in (ju, jd) if x is not None), default=None)
                at = last if j is None else j           # a breakout is judged on its break candle
                if apex <= at or not w0 <= (at - t0) / (apex - t0) <= w1:
                    continue
                if j is None:
                    if not bot <= close[last] <= top:
                        continue
                    state, now, ext = "forming", {"progress": float((last - t0) / (apex - t0))}, bot if bull else top
                elif j != (ju if bull else jd) or j <= last - bb or s * (close[last] - (top if bull else bot)) <= 0:
                    continue                            # broken the wrong way, long ago, or closed back inside
                else:
                    p = max((q for q in (lo if bull else hi) if q < j), default=max(t for t in (td if bull else tu) if t < j))
                    state, now, ext = "broke out", {"break_bar": j}, low[p] if bull else high[p]
                key = (-1 if j is None else j, len(tu) + len(td), max(tu[-1], td[-1]))
                if best_key is None or key > best_key:
                    best_key = key
                    best = {"kind": "wedge", "side": "bullish" if bull else "bearish", "state": state,
                            "sub": "FALLING" if bull else "RISING", **_two_lines(df, u, d), "pole": None,
                            "break_level": float(top if bull else bot),
                            "stop_ref": float(_min_risk(ext - s * rules["stop_atr"] * a, close[last], a, bull, rules)),
                            "captured_bar": last, "now": now}
        if best:
            out.append(best)
    return out


def px(v):
    """Round a price to a sensible number of places for its magnitude.

    round(x, 8) on a $73 coin prints 73.11755740 — nine characters of noise
    for a level you have to type into an exchange by hand. Precision scales
    with the price instead, so sub-cent tokens keep their digits and
    four-figure coins do not carry eight of them.
    """
    a = abs(v)
    d = 2 if a >= 1000 else 3 if a >= 100 else 4 if a >= 1 else 6 if a >= 0.01 else 8
    return round(v, d)




# ── Build a signal record ──────────────────────────────────────────────────────
def recent_swing(df, b, signal_bar, side, entry):
    """Bar of the latest swing (STOP_SWING candles each side) from B on, confirmed by the signal bar
    and beyond `entry` (above it for bearish, below for bullish); None if there is none."""
    bull = side == "bullish"
    col = df["low" if bull else "high"].values
    highs, lows = find_pivots(col, STOP_SWING, STOP_SWING)
    ok = [p for p in (lows if bull else highs)
          if b <= p and p + STOP_SWING <= signal_bar and (col[p] < entry if bull else col[p] > entry)]
    return ok[-1] if ok else None


def higher_low(df, d):
    """(hl, hl_ref): does wave B hold above L0, the low the last 1H leg up started from?

    H is the latest 5/5 swing high before A that is higher than the swing high before it; L0 is the
    lowest low between the two. hl_ref is {"price", "ms"} of L0, or None when there was no leg up
    (hl False) or fewer than HL_LOOKBACK candles precede A (hl None). Shorts mirror it."""
    bull, a_p = d["side"] == "bullish", d["a_p"]
    if a_p < HL_LOOKBACK:
        return None, None
    hi, lo = df["high"].values, df["low"].values
    sw, ext = (hi, lo) if bull else (lo, hi)         # swings of the leg, its far end
    pivots = find_pivots(sw, HL_SWING, HL_SWING)[0 if bull else 1]
    pivots = [p for p in pivots if a_p - HL_LOOKBACK <= p < a_p]
    for i in range(len(pivots) - 1, 0, -1):
        if (sw[pivots[i]] > sw[pivots[i - 1]]) == bull and sw[pivots[i]] != sw[pivots[i - 1]]:
            seg = ext[pivots[i - 1]:pivots[i] + 1]
            j = pivots[i - 1] + int(np.argmin(seg) if bull else np.argmax(seg))
            ref = {"price": px(float(ext[j])), "ms": int(df.index[j].timestamp() * 1000)}
            return bool(d["b_price"] > ext[j] if bull else d["b_price"] < ext[j]), ref
    return False, None


def _mk(df, d, cfg, forming=False):
    """Signal record for one detect_wave_divergence() hit `d` on frame `df`.

    The pivot1_* / pivot2_* names are kept from v5: 1 is A, 2 is B.
    """
    side, bull = d["side"], d["side"] == "bullish"
    n, sb, bp = len(df), d["signal_bar"], d["b_p"]
    sp = float(df["close"].iloc[sb])                 # signal price = close of the signal bar
    atrb = float(df["atr"].iloc[bp])
    if not atrb > 0:
        atrb = sp * 0.01
    ext = d["b_price"]
    if cfg is TF_CFG["1h"]:         # a 1H stop sits beyond the most recent 1H swing since B, B if none
        sw = recent_swing(df, bp, sb, side, sp)
        if sw is not None:
            ext = float(df["low" if bull else "high"].iloc[sw])
            atrb = float(df["atr"].iloc[sw])
            if not atrb > 0:
                atrb = sp * 0.01
    stop = px(ext - STOP_ATR * atrb) if bull else px(ext + STOP_ATR * atrb)
    macd = df["macd"].values
    after = macd[sb + 1:]
    zero_cross = bool(len(after) and ((macd[sb] <= 0 and after.max() > 0) if bull
                                      else (macd[sb] >= 0 and after.min() < 0)))
    hl, hl_ref = higher_low(df, d) if cfg is TF_CFG["1h"] else (None, None)
    off = pd.Timedelta(hours=DISPLAY_TZ_OFFSET_H)

    def fmt(i):
        return (df.index[i] + off).strftime("%b %d %Y, %I:%M %p")

    def ms(i):
        return int(df.index[i].timestamp() * 1000)

    return {
        "side": side,
        "pivot1_time": fmt(d["a_p"]), "pivot2_time": fmt(bp), "signal_time": fmt(sb),
        "pivot1_price": px(d["a_price"]), "pivot2_price": px(d["b_price"]),
        "pivot1_macd": round(d["a_macd"], 8), "pivot2_macd": round(d["b_macd"], 8),
        "signal_price": px(sp), "stop_price": stop,
        "signal_risk": max((sp - stop) if bull else (stop - sp), sp * 0.005),
        "structure_target": px(float(df["high" if bull else "low"].iloc[d["bump_bar"]])),
        "bars_ago": n - 1 - sb, "fresh": (n - 1 - sb) * cfg["minutes"] / 60 <= cfg["fresh_h"],
        "forming": forming,
        "b_start_ms": ms(d["b_start"]), "b_ms": ms(bp), "signal_ms": ms(sb),
        # bar opens of wave A's start and of the price / MACD extremes, so a chart can be
        # drawn later on freshly fetched candles (place_signal)
        "a_start_ms": ms(d["a_start"]), "a_ms": ms(d["a_p"]), "a_m_ms": ms(d["a_m"]), "b_m_ms": ms(d["b_m"]),
        "cross_ms": [[ms(b), int(k)] for b, k in d["crosses"]],
        "signal_close_ms": ms(sb) + cfg["minutes"] * 60_000,
        "above_ema200": bool(sp > float(df["ema200"].iloc[sb])),
        "price_atr": round(d["price_atr"], 3), "macd_frac": round(d["macd_frac"], 4),
        "bump_frac": round(d["bump_frac"], 4),
        "zero_ok": d["zero_ok"], "triple": d["triple"], "vol_dry": d["vol_dry"],
        "wick": d["wick"], "zero_cross": zero_cross, "hl": hl, "hl_ref": hl_ref,
        "_b": sb, "_d": d,
    }


# ── Status: what has price done since the pivot (no RSI involved) ─────────────
def evaluate_status(df, sig, live_price):
    """Mechanical, backward-looking state of the setup.

      invalidated  price traded through the stop → the swing broke, it's dead
      ran          price already reached 1R or better (r_reached says how far)
      extended     moved >2% in the signal direction but not yet 1R
      active       still sitting near the signal

    All of it is measured against the ORIGINAL signal-anchored stop and risk,
    so 'ran 2R' means the trade you'd have taken at the signal made 2R — not
    something relative to a re-anchored entry.

    Completed bars decide invalidation (so the verdict never repaints), with
    one exception: if the LIVE price is already through the stop, the setup is
    dead now and saying otherwise would be pedantry.
    """
    b    = sig["_b"]
    side = sig["side"]
    sp   = sig["signal_price"]
    stop = sig["stop_price"]
    risk = sig["signal_risk"]
    after = df.iloc[b + 1:]

    raw_pct = (live_price - sp) / sp * 100          # what price literally did
    pct = raw_pct * (1 if side == "bullish" else -1)  # ...in the signal's favour
    base = {"pct_chg": round(pct, 2), "price_chg_pct": round(raw_pct, 2)}
    dead = (live_price <= stop) if side == "bullish" else (live_price >= stop)

    if len(after) == 0:
        return dict(base, status="invalidated" if dead else "active", r_reached=0.0)

    if side == "bullish":
        if dead or float(after["low"].min()) <= stop:
            return dict(base, status="invalidated", r_reached=0.0)
        mfe = max(float(after["high"].max()), live_price) - sp
    else:
        if dead or float(after["high"].max()) >= stop:
            return dict(base, status="invalidated", r_reached=0.0)
        mfe = sp - min(float(after["low"].min()), live_price)

    r = max(0.0, mfe / risk) if risk > 0 else 0.0

    if r >= 1.0:
        status = "ran"
    elif pct >= MOVED_PCT:
        status = "extended"
    else:
        status = "active"

    return dict(base, status=status, r_reached=round(r, 2))


def build_targets(sig):
    """1R / 2R / 3R and the structure target, from the entry reference.

    The entry reference is the signal price, or the lower-timeframe trigger
    price when the trigger fired before the signal bar closed.
    """
    k = 1 if sig["side"] == "bullish" else -1
    stop = sig["stop_price"]
    early = bool(sig.get("trigger_first"))
    ref = sig["trigger_price"] if early else sig["signal_price"]
    risk = max((ref - stop) * k, ref * 0.005)
    return {"entry_ref_price": px(ref),
            "targets_from": "trigger" if early else "signal",
            "risk_pct": round(risk / ref * 100, 2),
            "targets": {"1r": px(ref + k * risk), "2r": px(ref + 2 * k * risk),
                        "3r": px(ref + 3 * k * risk),
                        "structure": sig["structure_target"]}}


# ── Quality score, regime, tags ────────────────────────────────────────────────
def score_parts(sig, htf_ok=None, oi_chg=None, fund=None, btc_state=None):
    """The score's ten components, in order: seven pattern parts (70 points)
    and three context parts (10 each). Each is {key, group, pts, max, checked}.

    A context input that is None (htf_ok, oi_chg or fund, btc_state) is
    unavailable: its part has checked False and earns nothing. The OI part is
    +10 when OI fell into B with funding not against it, -10 when OI rose more
    than OI_AGAINST_PCT with funding on the crowded side, else 0. score_signal()
    is computed from these, so the page's breakdown cannot drift from the score.
    """
    bull = sig["side"] == "bullish"

    def part(key, group, pts, top, checked=True):
        return {"key": key, "group": group, "pts": pts if checked else 0, "max": top, "checked": checked}

    oi_ok = oi_chg is not None and fund is not None
    f = (fund if bull else -fund) if oi_ok else 0
    oi_pts = (10 if oi_chg < 0 and f <= 0 else -10 if oi_chg > OI_AGAINST_PCT and f > 0 else 0) if oi_ok else 0
    return [part("price_move", "pattern", min(sig["price_atr"], 1.0) * 12, 12),
            part("macd", "pattern", min(sig["macd_frac"] / 0.5, 1.0) * 12, 12),
            part("bump", "pattern", float(np.clip((sig["bump_frac"] - BUMP_MIN) / 0.5, 0, 1)) * 8, 8),
            part("zero", "pattern", 10 * bool(sig["zero_ok"]), 10),
            part("vol_dry", "pattern", 10 * bool(sig["vol_dry"]), 10),
            part("wick", "pattern", 10 * bool(sig["wick"]), 10),
            part("triple", "pattern", 8 * bool(sig["triple"]), 8),
            part("htf", "context", 10 * bool(htf_ok), 10, htf_ok is not None),
            part("oi", "context", oi_pts, 10, oi_ok),
            part("btc", "context", 10 * (btc_state == ("BULL" if bull else "BEAR")), 10, btc_state is not None)]


def score_signal(sig, htf_ok=None, oi_chg=None, fund=None, btc_state=None):
    """(0-100 score, grade, partial). A description of the setup, not a win rate.

    What was earned out of what could be checked (see score_parts), scaled to
    100. `partial` is True when a context part left the denominator.
    """
    parts = [p for p in score_parts(sig, htf_ok, oi_chg, fund, btc_state) if p["checked"]]
    avail = sum(p["max"] for p in parts)
    score = int(max(0, min(100, round(math.fsum(p["pts"] for p in parts) / avail * 100))))
    return score, ("A" if score >= GRADE_A else "B" if score >= GRADE_B else "C"), avail < 100


def btc_state(rsi, close, ema200):
    """BTC 4H: BULL (RSI > 55 and close above the 200 EMA), BEAR (RSI < 45 and
    close below it), else CHOP. None when any input is missing."""
    if any(pd.isna(v) for v in (rsi, close, ema200)):
        return None
    if rsi > 55 and close > ema200:
        return "BULL"
    if rsi < 45 and close < ema200:
        return "BEAR"
    return "CHOP"


def regime_tag(side, above_ema200, state):
    """CHOP when BTC is CHOP; WITH TREND when the BTC state and the coin's 200 EMA
    both agree with the side; else (BTC unknown included) COUNTER TREND."""
    if state == "CHOP":
        return "CHOP"
    bull = side == "bullish"
    ok = state == ("BULL" if bull else "BEAR") and above_ema200 == bull
    return "WITH TREND" if ok else "COUNTER TREND"


def finish_signal(sig, htf_ok=None, oi_chg=None, fund=None, btc_state=None, trigger=None,
                  trigger15=None):
    """Score, grade, regime, trigger, tags and targets.

    Called once without context so a signal is always complete, and again by
    add_context() once the scan has fetched the outside data. `trigger` (the
    lower-timeframe trigger) and `trigger15` (a 4H signal's 15m trigger) are
    (price, close time in ms of the trigger bar) or None; the price comes from
    whichever closed first.
    """
    sig["score"], sig["grade"], sig["partial"] = score_signal(sig, htf_ok, oi_chg, fund, btc_state)
    sig["score_parts"] = score_parts(sig, htf_ok, oi_chg, fund, btc_state)
    sig["htf_ok"] = htf_ok
    sig["oi_chg_pct"] = None if oi_chg is None else round(oi_chg, 1)
    sig["btc_state"] = btc_state
    sig["regime"] = regime_tag(sig["side"], sig["above_ema200"], btc_state)
    first = min((t for t in (trigger, trigger15) if t), key=lambda t: t[1], default=None)
    sig["trigger_price"] = px(first[0]) if first else None
    # "first" = the trigger bar closed before the signal bar did
    sig["trigger_first"] = bool(first and (sig["forming"] or first[1] < sig["signal_close_ms"]))
    sig["tags"] = [t for t, on in (("TRIPLE", sig["triple"]),
                                   ("W-PATTERN", sig["bump_frac"] >= 0.5),
                                   ("LTF TRIGGER", bool(trigger)),
                                   ("15M TRIGGER", bool(trigger15)),
                                   ("ZERO-LINE CROSS", sig["zero_cross"]),
                                   ("PARTIAL DATA", sig["partial"])) if on]
    sig.update(build_targets(sig))
    return sig


# ── Outside context for a signal ───────────────────────────────────────────────
def asof(series, ts):
    """Last value at or before ts, or None."""
    s = series.loc[:ts]
    return float(s.iloc[-1]) if len(s) else None


def htf_agrees(htf, close_ts, htf_minutes, side):
    """Was the higher-timeframe MACD line rising (falling for bearish) on its
    last bar completed by close_ts? Frames are indexed by bar OPEN time, so a
    bar is complete once open + htf_minutes <= close_ts. None (unavailable)
    without a frame or with fewer than 2 completed bars."""
    if htf is None:
        return None
    m = htf["macd"].loc[:close_ts - pd.Timedelta(minutes=htf_minutes)]
    if len(m) < 2:
        return None
    return bool(m.iloc[-1] > m.iloc[-2]) if side == "bullish" else bool(m.iloc[-1] < m.iloc[-2])


def _trend(df, at_ms, hours):
    if df is None:
        return None
    d = df.loc[:pd.Timestamp(at_ms, unit="ms") - pd.Timedelta(hours=hours)]
    if len(d) < MIN_HISTORY or pd.isna(d["ema200"].iloc[-1]):
        return None
    return 1 if d["close"].iloc[-1] > d["ema200"].iloc[-1] else -1


def trend4h(df4, at_ms):
    """+1 / -1: the last 4H candle completed by at_ms closed above / below its
    200 EMA. None without a frame, MIN_HISTORY completed bars, or an EMA."""
    return _trend(df4, at_ms, 4)


def trend_d(d1, at_ms):
    """The same read on daily candles: the last 1D candle completed by at_ms
    against its 200 EMA. None without a frame, MIN_HISTORY completed bars, or an EMA."""
    return _trend(d1, at_ms, 24)


def m15_state(df15, side):
    """15m MACD vs its signal line on the side: "on", "almost" (gap shrinking
    every candle and closing within M15_ALMOST_BARS at the last pace) or
    "against". None without 3 rows."""
    if df15 is None or len(df15) < 3:
        return None
    k = 1 if side == "bullish" else -1
    g = (k * (df15["macd"] - df15["signal"])).iloc[-3:].tolist()
    if g[2] > 0:
        return "on"
    if g[0] < g[1] < g[2] and -g[2] <= M15_ALMOST_BARS * (g[2] - g[1]):
        return "almost"
    return "against"


def entry_context(sig, df4, df15, at_ms, d1=None):
    sig["trend4h"] = trend4h(df4, at_ms)
    sig["trend_d"] = trend_d(d1, at_ms)
    sig["m15"] = m15_state(df15, sig["side"])
    return sig


def ltf_trigger(ltf, side, since_ts, from_ts, ltf_minutes):
    """Early-entry trigger on the lower timeframe (spec Step 8).

    From from_ts (the signal bar's open) onward: the MACD has crossed in the
    signal's direction AND a candle closes beyond the last 3/3 swing high
    (low for bearish) made since since_ts (price extreme B). Returns
    (close of that candle, its close time in ms), or None.
    """
    k = 1 if side == "bullish" else -1
    d = ((ltf["macd"] - ltf["signal"]) * k).values
    close = ltf["close"].values
    src = ltf["high"].values if k > 0 else ltf["low"].values
    highs, lows = find_pivots(src, 3, 3)
    piv = [p for p in (highs if k > 0 else lows) if ltf.index[p] >= since_ts]
    crossed = False
    for i in range(max(1, int(ltf.index.searchsorted(from_ts))), len(ltf)):
        crossed = crossed or (d[i] > 0 and d[i - 1] <= 0)
        known = [p for p in piv if p + 3 < i]          # confirmed by bars before this one
        if crossed and known and k * close[i] > k * src[known[-1]]:
            return float(close[i]), int(ltf.index[i].timestamp() * 1000) + ltf_minutes * 60_000
    return None


def oi_change_pct(hist, t0_ms, t1_ms):
    """% change in open interest between two times, or None when the history
    does not cover both. One unit is used for both points (coin amount when the
    venue reports it, else USD value) so a price move is not read as OI."""
    # shortcut: nearest point at or before each time, so a history coarser than
    # the wave gives None; grade_signals then tries the daily one after the hourly.
    pts = sorted((p for p in (hist or []) if p.get("timestamp")), key=lambda p: p["timestamp"])
    for key in ("openInterestAmount", "openInterestValue"):
        a = [p for p in pts if p["timestamp"] <= t0_ms and p.get(key)]
        b = [p for p in pts if p["timestamp"] <= t1_ms and p.get(key)]
        if a and b and b[-1] is not a[-1]:
            return (float(b[-1][key]) / float(a[-1][key]) - 1) * 100.0
    return None


def btc_state_at(btc, close_ts):
    """BTC state on the last 4H bar completed by close_ts (bars indexed by open
    time), from the fetch_btc() frame. None when there is no frame."""
    if btc is None:
        return None
    t = close_ts - pd.Timedelta(minutes=240)
    return btc_state(*(asof(btc[k], t) for k in ("rsi", "close", "ema200")))


def add_context(sig, htf, ltf, oi_hist, fund, btc, ltf15=None):
    """Re-grade a signal with everything fetched for it. Any argument may be
    None; that component is then unavailable and leaves the score's denominator.
    `ltf15` is the 15m frame for a 4H signal's second trigger (spec Step 8); it
    counts only if it closes within LTF15_WINDOW_H of the 4H close."""
    cfg = TF_CFG[sig["tf"]]
    close_ts = pd.Timestamp(sig["signal_close_ms"], unit="ms")
    since, start = pd.Timestamp(sig["b_ms"], unit="ms"), pd.Timestamp(sig["signal_ms"], unit="ms")
    trig = trig15 = None
    if ltf is not None and sig["fresh"]:
        trig = ltf_trigger(ltf, sig["side"], since, start, cfg["ltf_minutes"])
    if ltf15 is not None and sig["fresh"]:
        trig15 = ltf_trigger(ltf15, sig["side"], since, start, 15)
        if trig15 and trig15[1] > sig["signal_close_ms"] + LTF15_WINDOW_H * 3_600_000:
            trig15 = None
    return finish_signal(sig, htf_agrees(htf, close_ts, cfg["htf_minutes"], sig["side"]),
                         oi_change_pct(oi_hist, sig["b_start_ms"], sig["b_ms"]),
                         fund, btc_state_at(btc, close_ts), trig, trig15)


def grade_signals(sigs, df4, df1, d1, df15, oi_d, oi_h, fund, btc):
    """Give each signal the context that belongs to its timeframe.

    4H signal: higher timeframe = 1D (d1), lower = 1H (df1), plus the 15m trigger (df15).
    1H signal: higher timeframe = 4H (df4), lower = 15m (df15).
    Open interest: hourly history when it covers wave B, else daily.
    Any frame may be None.
    """
    for s in sigs:
        four = s["tf"] == "4h"
        hist = oi_h if oi_change_pct(oi_h, s["b_start_ms"], s["b_ms"]) is not None else oi_d
        add_context(s, d1 if four else df4, df1 if four else df15, hist, fund, btc,
                    df15 if four else None)
    return sigs


def signal_too_old(sig):
    """Live scan only: more than MAX_SIGNAL_AGE_H of completed bars have closed
    after the signal bar (counted in bars like freshness, not by the clock)."""
    return sig["bars_ago"] * TF_CFG[sig["tf"]]["minutes"] / 60 > MAX_SIGNAL_AGE_H


def old_and_dead(sig, graded=True):
    """Live scan only: hide this signal? Only when it is past the age cutoff AND its
    answer is already No (stopped out, replaced, grade C). A setup that is still
    Yes / Not yet / Maybe valid (ran 1R+ or price moved away) stays listed at any age.

    Call mark_replaced() first. `graded=False` is the check before any context is
    fetched: the grade is provisional then, so it uses only what the candles alone
    settle (stop hit, replaced); a grade C, ran or not, is caught by the graded call.
    """
    if not signal_too_old(sig):
        return False
    if graded:
        return entry_verdict(sig)["verdict"] == "skip"      # a macro blocker never makes a No
    return sig["status"] == "invalidated" or bool(sig.get("replaced_by"))


# ── Entry verdict ──────────────────────────────────────────────────────────────
MACRO_WAIT_H = {"1h": 4, "4h": 12}   # a USD blocker due inside this many hours means wait


def _hours_txt(h):
    return f"{h:.0f}h" if h >= 1 else f"{h * 60:.0f}m"


def entry_verdict(sig, blocker=None):
    """Is this setup enterable as of the scan? A CHECKLIST, not a prediction.

    First matching rule wins (spec "Good to enter?"):
      skip   stop hit · replaced by a newer opposite signal on the same timeframe
             (set by mark_replaced) · grade C. Only these are No; they win over ran / moved away
      maybe  "Maybe valid": already ran 1R+ · signal bar past the fresh window with price
             moved away from the signal. Still listed, kept past MAX_SIGNAL_AGE_H
      wait  signal bar past the fresh window but price still at the entry
             (watch only, never a Yes) · 4H signal (side only) · price against its 4H or daily
             200 EMA · 1H structure broken (B past the low the last 1H leg up started from, or
             no such leg in 6 days; mirror for shorts) · 15m MACD against · price ran >MOVED_PCT from the signal ·
             a USD blocker due inside MACRO_WAIT_H or printed in the last
             hour · signal bar still forming with no lower-timeframe trigger
      enter  none of the above: "Yes (early)" on a forming signal bar,
             "Yes (confirmed)" on a closed one

    `blocker` is (hours until it prints, negative once printed, title) from
    macro_window(), or None. `level` is a price the dashboard prints after the
    reason, so it is formatted in one place (sub-cent prices need plain digits).
    """
    cfg = TF_CFG[sig["tf"]]
    def out(verdict, reason, short, level=None, early=False):
        return {"verdict": verdict, "reason": reason, "short": short, "level": level, "early": early}

    k = 1 if sig.get("side") == "bullish" else -1
    t4, m15, td, hl = sig.get("trend4h"), sig.get("m15"), sig.get("trend_d"), sig.get("hl")
    risk = sig.get("risk_pct")
    st = sig["status"]
    if st == "invalidated":
        return out("skip", "No. Price already hit the stop, so this divergence failed.", "No. Stop hit.")
    rep = sig.get("replaced_by")
    if rep:
        way = "long" if rep["side"] == "bullish" else "short"
        return out("skip", f"No. Replaced by the newer {way} "
                           f"divergence on {cfg['label']} (signal {rep['signal_time']} PHT): MACD has "
                           "crossed back the other way, so the momentum this setup needs is gone.",
                   f"No. Replaced by the newer {way} on {cfg['label']}.")
    if sig["grade"] == "C":
        return out("skip", f"No. Weak setup: grade C, score {sig['score']} of 100.",
                   f"No. Grade C ({sig['score']}).")
    # Dead setups are settled above. What follows is not dead, only no longer a clean entry.
    if st == "ran":
        return out("maybe", f"Maybe valid. Price already moved {sig['r_reached']:g}x the risk toward the "
                            "target with the stop untouched. The first move has happened, so entering now "
                            "is chasing it; judge the chart yourself.",
                   f"Maybe valid. Already ran {sig['r_reached']:g}R.")
    if not sig["fresh"]:
        age = (f"{sig['bars_ago']} completed {cfg['label']} bars "
               f"({sig['bars_ago'] * cfg['minutes'] / 60:g}h) have closed after the signal bar")
        n = cfg['fresh_h'] * 60 // cfg['minutes']
        lim = f"{n} bars"
        if st != "active":       # old AND price has left the entry (extended), stop untouched
            return out("maybe", f"Maybe valid. {age}, past the fresh window (the limit on {cfg['label']} is "
                                f"{lim}, {cfg['fresh_h']}h), and price has moved away from the signal. "
                                "The stop is untouched; judge the chart yourself.",
                       f"Maybe valid. {sig['bars_ago']} of {n} bars, price moved away.")
        # Past the window but price still sits at the entry with the stop untouched:
        # kept visible as a watch item. It never becomes a Yes at this age.
        return out("wait", f"Not yet. Watch only: {age}, past the {lim} ({cfg['fresh_h']}h) for a "
                           f"fresh entry on {cfg['label']}. Price is still near the signal price and the "
                           "stop is untouched, so it stays on watch; at this age it does not become a Yes.",
                   f"Not yet. Watch only: {sig['bars_ago']} of {n} bars, past the fresh window.")
    if sig["tf"] == "4h":
        return out("wait", "Not yet. Watch only: 4H sets the direction here; a setup needs a 1H divergence.",
                   "Not yet. 4H sets the side only: watch.")
    below, longs = ("below", "longs") if k == 1 else ("above", "shorts")
    against = [n for n, v in (("4H", t4), ("daily", td)) if v == -k]
    if against:
        emas = " and ".join(against)
        say = "the 4H says" if against == ["4H"] else "the daily says" if against == ["daily"] else "both say"
        return out("wait", f"Not yet. Watch only: price is {below} its {emas} 200 EMA{'s' * (len(against) > 1)}, "
                           f"so {say} no {longs}.",
                   f"Not yet. {below.capitalize()} its {emas} 200 EMA{'s' * (len(against) > 1)}: no {longs}.")
    if hl is False:
        ref = sig.get("hl_ref")
        dirn, brk, lvl, kind = (("up", "below", "low", "lower low") if k == 1 else
                                ("down", "above", "high", "higher high"))
        if ref is None:
            return out("wait", f"Not yet. Watch only: no 1H leg {dirn} in the last 6 days, so the 1H "
                               f"structure is a {'downtrend' if k == 1 else 'uptrend'}.",
                       f"Not yet. No 1H leg {dirn} in 6 days.")
        when = (pd.Timestamp(ref["ms"], unit="ms") + pd.Timedelta(hours=DISPLAY_TZ_OFFSET_H)).strftime("%b %d, %I:%M %p")
        return out("wait", f"Not yet. Watch only: B ({_plain(px(sig['pivot2_price']))}) broke {brk} the 1H {lvl} "
                           f"the last leg {dirn} started from ({_plain(px(ref['price']))} at {when} PHT), so the "
                           f"1H {'uptrend' if k == 1 else 'downtrend'} structure is broken.",
                   f"Not yet. 1H made a {kind}.")
    if st == "extended":
        return out("wait", f"Not yet. Price has already moved {sig['pct_chg']:g}% away from the "
                           "signal. Wait for it to pull back to",
                   f"Not yet. {sig['pct_chg']:g}% past the signal; wait for", sig["signal_price"])
    if blocker and -1 <= blocker[0] <= MACRO_WAIT_H[sig["tf"]]:
        h, title = blocker
        if h > 0:
            return out("wait", f"Not yet. {title} is due in {_hours_txt(h)} and can whip price. "
                               "Wait until it has passed.", f"Not yet. {title} in {_hours_txt(h)}.")
        return out("wait", f"Not yet. {title} printed {_hours_txt(-h)} ago. Give price the "
                           "first hour to settle.", f"Not yet. {title} printed {_hours_txt(-h)} ago.")
    if sig["forming"] and not sig["trigger_first"]:
        return out("wait", "Not yet. The signal bar is still forming and the lower timeframe "
                           "has not triggered. Wait for the bar to close.",
                   "Not yet. Signal bar still forming.")
    if m15 == "against":
        bear = k == 1
        return out("wait", f"Not yet. The 15m MACD is still {'bearish' if bear else 'bullish'}. "
                           "Enter when it turns or is within 3 candles of crossing.",
                   f"Not yet. 15m MACD still {'bearish' if bear else 'bullish'}.")
    if sig["forming"]:
        return out("enter", "Yes (early). The lower timeframe triggered while the signal bar is "
                            f"still forming. Risk {risk}% to the stop at",
                   f"Yes (early). Lower timeframe triggered. Risk {risk}% to",
                   sig["stop_price"], True)
    if m15 == "almost":
        return out("enter", f"Yes (early). The 15m MACD is about to cross your way. Risk {risk}% to the stop at",
                   f"Yes (early). 15m MACD about to cross. Risk {risk}% to", sig["stop_price"], True)
    if t4 == k and td == k and hl and m15 == "on":
        checks = " The 4H and daily trends agree, the 1H low held and the 15m MACD is on your side."
    else:
        checks = (" The 4H trend agrees." if t4 == k else " The 4H trend could not be checked.") + \
                 (" The daily trend agrees." if td == k else " The daily trend could not be checked.") + \
                 (" The 1H low held." if hl else " The 1H structure could not be checked.") + \
                 (" The 15m MACD is on your side." if m15 == "on" else " The 15m could not be checked.")
    un = [n for n, v in (("4H", t4), ("daily", td), ("1H structure", hl), ("15m", m15)) if not v]
    un = ", ".join(un[:-1]) + " and " + un[-1] if len(un) > 1 else "".join(un)
    return out("enter", f"Yes (confirmed). The signal bar has closed, the grade is {sig['grade']} "
                        f"and the stop is untouched.{checks} Risk {risk}% to the stop at",
               f"Yes. All checks pass{', ' + un + ' not checked' if un else ''}. Risk {risk}% to",
               sig["stop_price"])


def macro_window(events, now):
    """(blocker, other), each (hours from now, title) or None.

    blocker: the nearest USD MACRO_BLOCKERS print, including one that printed
    within the last hour (negative hours). other: the nearest remaining curated
    mover due within 24h, which only tags the row."""
    blocker = other = None
    for e in events:
        ts = _cal_parse_ts("iso", e.get("ts"))
        if ts is None:
            continue
        h, title = (ts - now).total_seconds() / 3600.0, e.get("title", "")
        if e.get("currency") == "USD" and any(rx.search(title.strip()) for rx in MACRO_BLOCKERS):
            if h >= -1 and (blocker is None or h < blocker[0]):
                blocker = (h, title)
        elif e.get("mover") and 0 < h <= 24 and (other is None or h < other[0]):
            other = (h, title)
    return blocker, other


def brief_meta(btc, window, now):
    """Scan-meta fields for the page's brief.

    btc: the last completed BTC 4H bar of the fetch_btc() frame as {state, rsi,
    close, ema200}, or None without a frame. blocker / macro: the two halves of
    macro_window() (`window`, taken at `now`) as {ts_ms, title} or None; the
    time is absolute so the page can count down live. `window` None (calendar
    unavailable) leaves both keys out, so the page says nothing about macro."""
    out = {"btc": None}
    if btc is not None and len(btc):
        last = btc.iloc[-1]
        out["btc"] = {"state": btc_state(last["rsi"], last["close"], last["ema200"]),
                      "rsi": round(float(last["rsi"]), 1),
                      "close": px(float(last["close"])), "ema200": px(float(last["ema200"]))}
    if window is not None:
        for key, e in zip(("blocker", "macro"), window):
            out[key] = e and {"ts_ms": int((now.timestamp() + e[0] * 3600) * 1000), "title": e[1]}
    return out


# ── Exchange helpers ───────────────────────────────────────────────────────────
def make_exchange(exid, rate_limit=True):
    """Build a ccxt exchange from an allowlisted id — never getattr on raw user
    input (v2 would instantiate any attribute of the ccxt module you passed in
    the query string)."""
    if exid not in ALLOWED_EXCHANGES:
        raise ValueError(f"exchange must be one of: {', '.join(sorted(ALLOWED_EXCHANGES))}")
    return getattr(ccxt, exid)({
        "enableRateLimit": rate_limit,
        "timeout": 20000,
        "options": {"defaultType": DEFAULT_TYPE[exid]},
    })


def usd_volume(ticker):
    """24h quote (USD) volume from a ccxt ticker, handling per-exchange quirks.

    THE $0 BUG (v2): for OKX derivatives ccxt hardcodes quoteVolume=None
    (okx.parse_ticker: `quoteVolume = ... if spot else None`), so
    `.get("quoteVolume") or 0` returned 0 for every swap, and sorting on
    all-zero keys is stable → the "volume rank" was just OKX listing order.

    For OKX linear swaps, info.volCcy24h is 24h volume in BASE currency →
    × last price = USDT volume. (ccxt's baseVolume for OKX swaps is in
    CONTRACTS, not coins — never multiply that.)

    Returns None when volume is genuinely unknown. Callers must treat None as
    "unknown", never as zero.
    """
    if not ticker:
        return None
    try:
        qv = ticker.get("quoteVolume")
        if qv:
            return float(qv)
        info = ticker.get("info") or {}
        tv = info.get("turnover24h")             # bybit: quote-ccy turnover
        if tv:
            return float(tv)
        last = ticker.get("last") or ticker.get("close")
        vc = info.get("volCcy24h")               # okx derivs: base-ccy amount
        if vc and last:
            return float(vc) * float(last)
    except (TypeError, ValueError):
        return None
    return None


def weekly_usd_volume(df, usd_24h, tf_minutes):
    """Rolling 7-day traded value in USD.

    The honest problem: ccxt's OHLCV `volume` column is in different units per
    exchange and per market type — base coins on some, CONTRACTS on OKX
    derivatives, quote currency on others. Multiplying by contractSize and
    price gets it right only if you guessed the unit correctly, and guessing
    wrong is off by orders of magnitude.

    So this never needs to know the unit. It takes the 24h USD volume from the
    ticker (which usd_volume() already normalises per exchange) and scales it
    by the RATIO of 7-day to 24h traded notional from the candles. Whatever
    constant factor the volume column carries divides straight out of the
    ratio. Falls back to 24h × 7 when there aren't enough candles.
    """
    if not usd_24h:
        return None
    bars_24h = max(1, int(1440 / tf_minutes))
    bars_7d  = bars_24h * 7
    if df is None or len(df) < bars_7d:
        return usd_24h * 7.0
    notional = (df["volume"] * df["close"]).astype(float)
    d = float(notional.iloc[-bars_24h:].sum())
    w = float(notional.iloc[-bars_7d:].sum())
    if d <= 0 or w <= 0:
        return usd_24h * 7.0
    return usd_24h * (w / d)


# ── OI flow helpers ────────────────────────────────────────────────────────────
def fetch_funding_map(ex):
    """symbol → funding rate normalised to % PER DAY, from ONE bulk call.

    Raw funding rates are per-interval, and intervals differ per contract
    (1h / 4h / 8h). A 0.01% hourly rate is 8x the cost of a 0.01% 8-hour rate,
    so comparing raw numbers across pairs is meaningless — everything is
    converted to a daily percentage first. Interval comes from ccxt's parsed
    'interval' where present, else the raw fundingInterval (minutes, bybit),
    else the classic 8h default.
    """
    try:
        rates = ex.fetch_funding_rates()
    except Exception:
        return {}
    out = {}
    for sym, r in rates.items():
        fr = r.get("fundingRate")
        if fr is None:
            continue
        hours = None
        iv = r.get("interval")
        if iv:
            try:
                hours = float(str(iv).lower().rstrip("h"))
            except (TypeError, ValueError):
                hours = None
        if not hours:
            try:
                hours = float((r.get("info") or {}).get("fundingInterval")) / 60.0
            except (TypeError, ValueError):
                hours = 0.0
        if not hours:
            hours = 8.0
        out[sym] = float(fr) * (24.0 / hours) * 100.0
    return out


def oi_point_usd(pt, fallback_price):
    """USD value of one OI history point. Venues disagree on units the same way
    they do for volume: okx reports value, bybit only the coin amount, binance
    both. Value wins when present; amount x price otherwise."""
    try:
        v = pt.get("openInterestValue")
        if v:
            return float(v)
        a = pt.get("openInterestAmount")
        if a and fallback_price:
            return float(a) * float(fallback_price)
    except (TypeError, ValueError):
        pass
    return None


def spread_too_wide(ticker):
    """Top-of-book spread above MAX_SPREAD_PCT of mid. Missing bid/ask: False."""
    try:
        bid, ask = float(ticker["bid"]), float(ticker["ask"])
    except (TypeError, KeyError, ValueError):
        return False
    if not (bid > 0 and ask > 0):
        return False
    return (ask - bid) / ((ask + bid) / 2) * 100 > MAX_SPREAD_PCT


def atr_pct_out_of_range(atr, close):
    """4H ATR as % of price outside ATR_PCT_RANGE. Unknown (not > 0): False."""
    if not (atr > 0 and close > 0):
        return False
    pct = atr / close * 100
    return not ATR_PCT_RANGE[0] <= pct <= ATR_PCT_RANGE[1]


def oi_too_thin(hist, price, floor=MIN_OI_USD):
    """Latest point of an OI history below `floor`. Unknown: False."""
    # shortcut: OKX's OI history is per coin (all its contracts), so there this is coin-wide, not this contract's; filter per contract from fetch_open_interest if a coin with several OKX contracts slips through.
    pts = [p for p in (hist or []) if p.get("timestamp")]
    usd = oi_point_usd(max(pts, key=lambda p: p["timestamp"]), price) if pts else None
    return usd is not None and usd < floor


def coin_venues(perps, vols, primary):
    """Which venue each coin is scanned on.

    perps: {venue: [symbol]}; vols: {(venue, symbol): 24h USD volume or None}.
    Returns ({base: {venue: symbol}} for every venue listing the coin, and
    [(venue, symbol)], one per coin: the primary venue when it lists the coin,
    else whichever other venue has the larger 24h volume (OKX on a tie).
    shortcut: coins match by base name only (1000PEPE on one venue and PEPE on
    another count as two coins); add an alias map if that matters.
    """
    listed = {}
    for v, syms in perps.items():
        for s in syms:
            listed.setdefault(s.split("/")[0], {})[v] = s
    pick = []
    for by in listed.values():
        v = primary if primary in by else max(
            (x for x in VENUE_ORDER if x in by), key=lambda x: vols.get((x, by[x])) or 0)
        pick.append((v, by[v]))
    return listed, pick


def venue_tags(exid, confirmed):
    """Row tags of the all-exchanges scan: NOT ON BINANCE for a coin scanned
    elsewhere, ALSO ON ... naming the venues whose detection confirmed it."""
    tags = [] if exid == PRIMARY_VENUE else [f"NOT ON {PRIMARY_VENUE.upper()}"]
    if confirmed:
        tags.append("ALSO ON " + ", ".join(v.upper() for v in VENUE_ORDER if v in confirmed))
    return tags


def fetch_oi_history(ex, limiter, sym, limit, tf="1d", tries=3):
    """Daily OI history with the same backoff discipline as fetch_ohlcv."""
    for attempt in range(tries):
        try:
            limiter.acquire()
            return ex.fetch_open_interest_history(sym, timeframe=tf, limit=limit)
        except Exception as e:
            msg = str(e)
            if any(t in msg for t in _TRANSIENT) and attempt < tries - 1:
                time.sleep(1.5 * (attempt + 1))
                continue
            return None
    return None


def fetch_funding_history(ex, limiter, sym):
    """The last settled funding payments (200 covers a week even at hourly funding), or None."""
    try:
        limiter.acquire()
        return ex.fetch_funding_rate_history(sym, limit=200)
    except Exception:
        return None


def classify_flow(price_chg, oi_chg, fund_day):
    """Quadrant + health flags — the 'good vs bad' filter.

    Quadrant is just the two signs. The flags are where the judgement lives:
    rising price + rising OI is only the textbook-healthy case when longs are
    NOT paying through the nose for it (spot-led); the same quadrant with rich
    positive funding is latecomer leverage. Price down + OI up + deeply
    negative funding means shorts are crowded and paying — squeeze fuel.
    """
    if oi_chg >= 0:
        quad = "NEW LONGS" if price_chg >= 0 else "NEW SHORTS"
    else:
        quad = "SHORT COVERING" if price_chg >= 0 else "CAPITULATION"
    flags = []
    if fund_day is not None:
        if quad == "NEW LONGS":
            if fund_day <= FUND_SPOT_LED_MAX:
                flags.append("SPOT-LED")
            elif fund_day >= FUND_CROWDED_MIN:
                flags.append("CROWDED LONGS")
        elif quad == "NEW SHORTS" and fund_day <= FUND_SQUEEZE_MAX:
            flags.append("SQUEEZE FUEL")
    return quad, flags


def flow_context(hist, df, live_price, fund_day, wk_vol):
    """OI-flow read for one pair from its daily OI history and daily candles.

    None means "nothing to say": too little history (a fresh listing's OI
    always ramps from zero) or no baseline point near the lookback. OI that
    moved less than OI_MIN_CHANGE_PCT comes back with the change but no tags.
    """
    hist = sorted((p for p in (hist or []) if p.get("timestamp")),
                  key=lambda p: p["timestamp"])
    if len(hist) < OI_MIN_HISTORY:
        return None

    # Baseline = the OI point closest to (now − lookback). Daily points can be
    # sparse on some venues, so "closest" with a ±36h tolerance beats indexing
    # back a fixed count.
    now_ms = hist[-1]["timestamp"]
    target = now_ms - OI_LOOKBACK_D * 86_400_000
    past = min(hist[:-1], key=lambda p: abs(p["timestamp"] - target))
    if abs(past["timestamp"] - target) > 36 * 3_600_000:
        return None

    # price for amount→USD conversion at the baseline: that day's close
    day_close = {int(ts.timestamp() * 1000) // 86_400_000: float(c)
                 for ts, c in df["close"].items()}
    past_px = day_close.get(past["timestamp"] // 86_400_000, live_price)
    oi_now  = oi_point_usd(hist[-1], live_price)
    oi_then = oi_point_usd(past, past_px)
    if not oi_now or not oi_then:
        return None

    oi_chg = (oi_now - oi_then) / oi_then * 100.0
    if abs(oi_chg) < OI_MIN_CHANGE_PCT:    # quiet: a number for the 7d OI column, no tags
        return {"quadrant": None, "flags": [], "oi_chg_pct": round(oi_chg, 1)}
    span = min(OI_LOOKBACK_D + 1, len(df))
    price_chg = (float(df["close"].iloc[-1]) / float(df["close"].iloc[-span]) - 1) * 100.0

    quad, flags = classify_flow(price_chg, oi_chg, fund_day)
    if wk_vol and oi_now / (wk_vol / 7.0) >= OI_VOL_RATIO_HIGH:
        flags.append("HIGH OI/VOL")
    return {"quadrant": quad, "flags": flags,
            "oi_chg_pct": round(oi_chg, 1), "price_chg_pct": round(price_chg, 1),
            "funding_day_pct": round(fund_day, 4) if fund_day is not None else None}


# ── Early tab helpers ──────────────────────────────────────────────────────────
def _ramp(x, span, pts):
    """0 points at span[0], `pts` at span[1], straight in between. Unknown: 0."""
    return 0.0 if x is None else float(np.clip((x - span[0]) / (span[1] - span[0]), 0, 1)) * pts


def early_extended(df4, d1):
    """Why a coin has already run (text), or None. Completed candles only."""
    close = df4["close"]
    chg = (float(close.iloc[-1]) / float(close.iloc[-43]) - 1) * 100
    if chg > EARLY["max_7d"]:
        return f"up {chg:.0f}% in 7 days"
    if d1 is not None and len(d1) >= 21:
        atr = float(_true_range(d1).iloc[-14:].mean())
        if atr > 0 and float(close.iloc[-1]) - float(d1["close"].iloc[-20:].mean()) > EARLY["max_stretch"] * atr:
            return f"more than {EARLY['max_stretch']:g} daily ATR above its 20-day average"
    return None


def _true_range(df):
    pc = df["close"].shift()
    return pd.concat([df["high"] - df["low"], (df["high"] - pc).abs(), (df["low"] - pc).abs()], axis=1).max(axis=1)


def early_base(df4, d1):
    """(points 0-40, facts): 4H Bollinger width near its 20-day low (15), daily range shrinking (10),
    higher swing lows on 4H and 1D (5 + 5), volume rising quietly (5). Without the first two it cannot
    reach the group minimum. A daily fact is None when there are under 26 daily candles."""
    c = df4["close"]
    width = (c.rolling(20).std() / c.rolling(20).mean()).iloc[-EARLY["bb_bars"]:]
    bb = float((width < width.iloc[-1]).mean() * 100)

    def rising(df, lb):
        lows = find_pivots(df["low"].values, lb)[1]
        v = df["low"].values
        return len(lows) >= 2 and v[lows[-2]] < v[lows[-1]] < float(df["close"].iloc[-1])

    f = {"bb_pct": round(bb), "hl_4h": bool(rising(df4, 5)), "atr_ratio": None, "hl_1d": None, "vol3_mult": None}
    if d1 is not None and len(d1) >= 26:
        tr = (_true_range(d1) / d1["close"]).values
        vol = (d1["volume"] * d1["close"]).values
        f.update(atr_ratio=round(float(tr[-5:].mean() / tr[-25:-5].mean()), 2) if tr[-25:-5].mean() > 0 else None,
                 hl_1d=bool(rising(d1, 2)),
                 vol3_mult=round(float(vol[-3:].mean() / vol[-20:].mean()), 2) if vol[-20:].mean() > 0 else None)
    quiet = f["vol3_mult"] if (f["vol3_mult"] or 0) < MOVER_VOL_MULT else None      # a spike is not quiet
    pts = (_ramp(bb, EARLY["bb_pct"], 15) + _ramp(f["atr_ratio"], EARLY["atr_ratio"], 10) +
           5 * f["hl_4h"] + 5 * bool(f["hl_1d"]) + _ramp(quiet, EARLY["vol3"], 5))
    return pts, f


def early_oi(hist, df4, base, usd_24h):
    """(points 0-25, facts) for open interest climbing over 7 days while price stayed flat: the climb (15),
    and its size against market cap or 24h volume, whichever is larger for its scale (10). facts is None
    when the history cannot say. Market cap needs Binance's circulating supply; elsewhere it is None."""
    # Binance / Bybit stamp a midnight UTC snapshot; OKX's points start at 16:00 UTC and the last one is a day
    # still open, so it is dropped: its value can still change.
    now = time.time() * 1000
    pts = sorted((p for p in (hist or []) if p.get("timestamp") and
                  (p["timestamp"] % 86_400_000 == 0 or p["timestamp"] + 86_400_000 <= now)), key=lambda p: p["timestamp"])
    chg = oi_change_pct(pts, pts[-1]["timestamp"] - OI_LOOKBACK_D * 86_400_000, pts[-1]["timestamp"]) if pts else None
    price = float(df4["close"].iloc[-1])
    usd = oi_point_usd(pts[-1], price) if pts else None
    if chg is None or not usd:
        return 0.0, None
    info = pts[-1].get("info")
    try:
        supply = float(info.get("CMCCirculatingSupply")) if isinstance(info, dict) else 0.0
    except (TypeError, ValueError):
        supply = 0.0
    lot = re.match(r"(1000000|10000|1000|1M)(?=[A-Z])", base)      # 1000PEPE is priced per 1000 coins
    mcap = supply * price / ({"1M": 1e6}.get(lot[1]) or float(lot[1]) if lot else 1) or None
    rise = usd - usd / (1 + chg / 100)
    f = {"oi_usd": round(usd), "oi_chg": round(chg, 1),
         "rise_mcap": round(rise / mcap * 100, 2) if mcap else None,
         "rise_vol": round(rise / usd_24h * 100, 1) if usd_24h else None}
    flat = abs(price / float(df4["close"].iloc[-43]) - 1) * 100 <= EARLY["flat_7d"]
    climb = _ramp(chg, EARLY["oi_chg"], 15) if flat else 0.0
    if not climb:
        return 0.0, f
    return climb + max(_ramp(f["rise_mcap"], EARLY["oi_mcap"], 10), _ramp(f["rise_vol"], EARLY["oi_vol"], 10)), f


def early_funding(hist):
    """(points 0-15, facts) from SETTLED funding only: the last 24h in % per day against the days before.
    15 when shorts pay heavily (FUND_SQUEEZE_MAX) or funding just flipped negative, 10 when merely negative."""
    rows = sorted((h["timestamp"], float(h["fundingRate"]) * 100) for h in (hist or [])
                  if h.get("timestamp") and h.get("fundingRate") is not None)
    if not rows:
        return 0.0, None
    cut = rows[-1][0] - 86_400_000 + 60_000        # settlements are stamped a few ms late
    now = sum(r for t, r in rows if t >= cut)
    old = [(t, r) for t, r in rows if t < cut]
    days = (cut - old[0][0]) / 86_400_000 if old else 0
    was = sum(r for _, r in old) / max(days, 1) if old else None
    neg = now <= EARLY["fund_neg"]
    flip = neg and was is not None and was >= 0
    return (15.0 if now <= FUND_SQUEEZE_MAX or flip else 10.0 if neg else 0.0), \
           {"day_pct": round(now, 4), "flipped": flip}


def early_setup(sigs, pats):
    """(points 0-20, names): 15 for a live bullish divergence (its signal bar closed, stop and 1R not reached)
    or a bullish pattern that has not broken out (a retest has); 20 for both. An ascending triangle counts as bullish."""
    div = [f"{TF_CFG[s['tf']]['label']} divergence" for s in sigs
           if s["side"] == "bullish" and not s.get("forming") and s["status"] in ("active", "extended")]
    pat = [f"{p['name']} {p['state']} {TF_CFG[p['tf']]['label']}" for p in pats
           if p["state"] not in ("broke out", "retest") and (p["side"] == "bullish" or p["sub"] == "ASCENDING")]
    return (20.0 if div and pat else 15.0 if div or pat else 0.0), div + pat


def early_score(df4, d1, oi_hist, sigs, pats, base, usd_24h, get_funding):
    """The Early tab's read of one coin: points per group, facts, and whether it is listed. Completed candles
    only. get_funding() is called only when open interest is climbing, so most coins cost no extra call.
    Missing data earns nothing and is named in `unchecked`; the score is never scaled up to make up for it."""
    b, bf = early_base(df4, d1)
    s, of = early_oi(oi_hist, df4, base, usd_24h)
    fund = None
    if s:
        fp, fund = early_funding(get_funding())
        s += fp
    t, names = early_setup(sigs, pats)
    groups = {"squeeze": round(s), "base": round(b), "setup": round(t)}
    hit = [g for g, v in groups.items() if v >= EARLY["group_min"][g]]
    score = sum(groups.values())
    unchecked = [n for n, miss in (("daily candles", bf["atr_ratio"] is None), ("open interest", of is None),
                                   ("market cap", of is not None and of["rise_mcap"] is None),
                                   ("funding", bool(s) and fund is None)) if miss]
    c = df4["close"]
    return {"score": score, "groups": groups, "base_facts": bf, "oi": of, "funding": fund, "setups": names,
            "unchecked": unchecked, "chg_7d": round((float(c.iloc[-1]) / float(c.iloc[-43]) - 1) * 100, 1),
            "listed": score >= EARLY["cutoff"] and len(hit) >= EARLY["min_groups"]}


# ── Daily movers helpers ───────────────────────────────────────────────────────
def analyse_mover(df, live_price):
    """Per-pair daily statistics, from COMPLETED bars only.

    Volume is used ONLY as a ratio against its own 20-day average. The OHLCV
    volume column carries an unknown constant factor per exchange and market
    type (base coins / contracts / quote currency), and that factor divides
    straight out of a self-ratio — the same trick weekly_usd_volume() uses, for
    the same reason. Never read vol_mult as a dollar amount or compare it
    across venues as one.
    """
    need = MOVER_LOOKBACK_D + 2
    if df is None or len(df) < need:
        return None

    high  = df["high"].values.astype(float)
    low   = df["low"].values.astype(float)
    close = df["close"].values.astype(float)

    prev_close, last_close = float(close[-2]), float(close[-1])
    chg_pct = (last_close / prev_close - 1) * 100 if prev_close else 0.0

    # True range per bar (needs the prior close, so the series starts at bar 1),
    # then the last completed day measured against the 20 bars before it.
    pc = close[:-1]
    tr = np.maximum(high[1:] - low[1:],
                    np.maximum(np.abs(high[1:] - pc), np.abs(low[1:] - pc)))
    tr_last  = float(tr[-1])
    base_tr  = tr[-(MOVER_LOOKBACK_D + 1):-1]
    atr_base = float(base_tr.mean()) if len(base_tr) else 0.0
    range_mult = (tr_last / atr_base) if atr_base > 0 else None

    notional = (df["volume"] * df["close"]).astype(float).values
    base_vol = notional[-(MOVER_LOOKBACK_D + 1):-1]
    avg_vol  = float(base_vol.mean()) if len(base_vol) else 0.0
    vol_mult = (float(notional[-1]) / avg_vol) if avg_vol > 0 else None
    # Unlike vol_mult, both windows end on the last completed day.
    avg20     = float(notional[-MOVER_LOOKBACK_D:].mean())
    vol3_mult = (float(notional[-3:].mean()) / avg20) if avg20 > 0 else None

    hi20, lo20 = float(high[-MOVER_LOOKBACK_D:].max()), float(low[-MOVER_LOOKBACK_D:].min())
    pos20 = ((last_close - lo20) / (hi20 - lo20) * 100) if hi20 > lo20 else 50.0

    win  = df.iloc[-MOVER_RANGE_D:]
    r_hi = float(win["high"].max())
    r_lo = float(win["low"].min())
    span = r_hi - r_lo
    pos  = ((live_price - r_lo) / span * 100) if span > 0 else 50.0

    return {
        "chg_1d_pct":   round(chg_pct, 2),
        "chg_live_pct": round((live_price / last_close - 1) * 100, 2) if last_close else 0.0,
        "range_mult":   round(range_mult, 2) if range_mult is not None else None,
        "vol_mult":     round(vol_mult, 2) if vol_mult is not None else None,
        "vol3_mult":    round(vol3_mult, 2) if vol3_mult is not None else None,
        "pos_in_20d":   round(float(np.clip(pos20, 0, 100)), 1),
        "pdh":  px(float(high[-1])), "pdl": px(float(low[-1])),
        "r_hi": px(r_hi),            "r_lo": px(r_lo),
        "pos_in_range": round(float(np.clip(pos, 0, 100)), 1),
        # Negative means price has already traded through that boundary.
        "to_r_hi_pct": round((r_hi - live_price) / live_price * 100, 2) if live_price else None,
        "to_r_lo_pct": round((live_price - r_lo) / live_price * 100, 2) if live_price else None,
    }


def classify_mover(m, thin=False, building_ok=True):
    """(qualifies, flags, score) for one analysed pair.

    The score ranks how UNUSUAL the day was and how close price sits to a
    decision level. It carries NO direction and is NOT a win rate. It is a
    description, not a prediction.

    thin=True is the stricter test for the low-liquidity band: volume spike
    AND range expansion, where a liquid pair needs any one trigger.

    A liquid pair that does NOT qualify may end its flags with one BUILDING
    tag: "BUILDING AT HIGHS" when 3-day volume is MOVER_BUILD_MULT x its 20-day
    average and the close is in the top of its 20-day range (MOVER_BUILD_POS),
    "BUILDING" on the volume alone. qualifies still means "is a mover".
    building_ok=False (a coin below BUILDING_MIN_WEEKLY_VOL, where the odds were
    never measured) leaves the BUILDING tag off and changes nothing else.
    """
    vm  = m.get("vol_mult") or 0.0
    rm  = m.get("range_mult") or 0.0
    chg = abs(m.get("chg_1d_pct") or 0.0)
    hi_d, lo_d = m.get("to_r_hi_pct"), m.get("to_r_lo_pct")

    flags = []
    if vm >= MOVER_VOL_MULT:
        flags.append("VOLUME SPIKE")
    if rm >= MOVER_RANGE_MULT:
        flags.append("RANGE EXPANSION")
    if chg >= MOVER_MIN_CHG_PCT:
        flags.append("BIG MOVE")
    if hi_d is not None and hi_d <= 0:
        flags.append("ABOVE 7D HIGH")
    elif hi_d is not None and hi_d <= MOVER_EDGE_PCT:
        flags.append("AT RANGE HIGH")
    if lo_d is not None and lo_d <= 0:
        flags.append("BELOW 7D LOW")
    elif lo_d is not None and lo_d <= MOVER_EDGE_PCT:
        flags.append("AT RANGE LOW")

    if thin:
        qualifies = vm >= MOVER_VOL_MULT and rm >= MOVER_RANGE_MULT
    else:
        qualifies = (vm >= MOVER_VOL_MULT or rm >= MOVER_RANGE_MULT
                     or chg >= MOVER_MIN_CHG_PCT)
    if building_ok and not thin and not qualifies and (m.get("vol3_mult") or 0) >= MOVER_BUILD_MULT:
        flags.append("BUILDING AT HIGHS" if (m.get("pos_in_20d") or 0) >= MOVER_BUILD_POS
                     else "BUILDING")

    # Distance to the NEARER 7-day boundary. Already through one → 0 → full marks.
    edge = min([d for d in (hi_d, lo_d) if d is not None] or [99.0])
    score  = float(np.clip((vm - 1.0) / 3.0, 0, 1)) * 35            # volume anomaly
    score += float(np.clip((rm - 0.8) / 1.7, 0, 1)) * 30            # range expansion
    score += float(np.clip(1.0 - max(edge, 0.0) / 6.0, 0, 1)) * 20  # near a level
    score += float(np.clip(chg / 12.0, 0, 1)) * 15                  # size of the move
    return qualifies, flags, int(max(0, min(100, round(score))))


def is_building(flags):
    return any(f.startswith("BUILDING") for f in flags)


def save_movers():
    try:
        with _lock:
            rows = list(_movers_state["rows"])
            ts   = _movers_state["ts"]
            meta = dict(_movers_state["meta"])
        with open(MOVERS_STATE_FILE, "w") as f:
            json.dump({"rows": rows, "ts": ts.isoformat() if ts else None,
                       "meta": meta}, f)
    except Exception as e:
        con.line("movers", f"save failed: {e}", "red")


def load_movers():
    try:
        with open(MOVERS_STATE_FILE) as f:
            data = json.load(f)
        ts = data.get("ts")
        with _lock:
            _movers_state["rows"] = data.get("rows", [])
            _movers_state["ts"]   = datetime.datetime.fromisoformat(ts) if ts else None
            _movers_state["meta"] = data.get("meta", {})
        con.line("movers", f"restored {len(_movers_state['rows'])} row(s) from last scan")
    except FileNotFoundError:
        pass
    except Exception as e:
        con.line("movers", f"load failed: {e}", "red")


# ── News calendar ──────────────────────────────────────────────────────────────
def load_dotenv(path=None):
    """Minimal KEY=VALUE loader so the API key can live in a gitignored .env
    without adding python-dotenv. Keys are upper-cased; the real environment
    wins over the file. Returns how many variables were set."""
    path = path or os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
    try:
        with open(path, encoding="utf-8") as f:
            lines = f.read().splitlines()
    except FileNotFoundError:
        return 0
    n = 0
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip().upper()
        if k.startswith("EXPORT "):
            k = k[7:].strip()
        v = v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in ("'", '"'):
            v = v[1:-1]
        if k and k not in os.environ:
            os.environ[k] = v
            n += 1
    return n


def jb_api_key():
    return (os.environ.get(JB_KEY_ENV) or "").strip()


def is_mover(currency, title):
    t = (title or "").strip()
    return any(c == currency and rx.search(t) for c, rx in _CAL_MOVERS_RE)


def _cal_val(v, zero_is_missing=False):
    """Feed values as display strings: ForexFactory sends '0.3%' (or '' when
    unknown); JBlanked sends 0.3, and 0 wherever it has no value."""
    if v is None:
        return ""
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        if zero_is_missing and v == 0:
            return ""
        if float(v).is_integer():
            return str(int(v))
    return str(v).strip()


def _cal_parse_ts(source, raw):
    """JBlanked: '2024.02.08 15:30:00', already shifted to GMT by JB_TIME_OFFSET.
    ForexFactory / stored events: ISO-8601 with an offset or a trailing Z."""
    if not raw or not isinstance(raw, str):
        return None
    raw = raw.strip()
    try:
        if source == "jblanked":
            d = datetime.datetime.strptime(raw, "%Y.%m.%d %H:%M:%S")
            d = d.replace(tzinfo=datetime.timezone.utc)
        else:
            if raw.endswith("Z"):
                raw = raw[:-1] + "+00:00"
            d = datetime.datetime.fromisoformat(raw)
            if d.tzinfo is None:
                d = d.replace(tzinfo=datetime.timezone.utc)
        return d.astimezone(datetime.timezone.utc)
    except ValueError:
        return None


def _iso_z(d):
    return d.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def normalise_events(rows, source):
    """Both feeds -> one shape: UTC ts, currency, impact, title, forecast,
    previous, actual, mover. Sorted by time, deduped, unusable rows dropped."""
    out, seen = [], set()
    for r in rows or []:
        if not isinstance(r, dict):
            continue
        if source == "jblanked":
            title, cur, imp = r.get("Name"), r.get("Currency"), r.get("Impact")
            fc, pv, ac = r.get("Forecast"), r.get("Previous"), r.get("Actual")
            ts = _cal_parse_ts(source, r.get("Date"))
        else:
            title, cur, imp = r.get("title"), r.get("country"), r.get("impact")
            fc, pv, ac = r.get("forecast"), r.get("previous"), r.get("actual")
            ts = _cal_parse_ts(source, r.get("date"))
        if ts is None or not title:
            continue
        title, cur = str(title).strip(), str(cur or "").strip().upper()
        key = (ts, cur, title)
        if key in seen:
            continue
        seen.add(key)
        jb = source == "jblanked"
        out.append({"ts": _iso_z(ts), "currency": cur,
                    "impact": str(imp or "").strip() or "None", "title": title,
                    "forecast": _cal_val(fc, jb), "previous": _cal_val(pv, jb),
                    "actual": _cal_val(ac, jb), "mover": is_mover(cur, title)})
    out.sort(key=lambda e: (e["ts"], e["currency"], e["title"]))
    return out


def _pair_events(events, reference, shift_h=0.0):
    """Match events to reference entries one-to-one on currency + title.

    Closest pairs win first and each side is consumed once, so a title that
    repeats within a day (FOMC speakers, ECB speakers) pairs up in order
    instead of every occurrence collapsing onto whichever one happens to be
    nearest. `shift_h` is subtracted from the event times before measuring, so
    once the clock offset is known the pairing is done on corrected times.
    Returns [(event_index, reference_index, delta_hours), ...]."""
    by_key = {}
    for j, r in enumerate(reference):
        by_key.setdefault((r["currency"], r["title"]), []).append(j)
    ref_ts = [_cal_parse_ts("iso", r["ts"]) for r in reference]
    cands = []
    for i, e in enumerate(events):
        t = _cal_parse_ts("iso", e["ts"]) - datetime.timedelta(hours=shift_h)
        for j in by_key.get((e["currency"], e["title"]), []):
            d = (t - ref_ts[j]).total_seconds() / 3600.0
            if abs(d) <= 24:
                cands.append((abs(d), i, j, d + shift_h))
    cands.sort()
    used_e, used_r, pairs = set(), set(), []
    for _, i, j, d in cands:
        if i in used_e or j in used_r:
            continue
        used_e.add(i)
        used_r.add(j)
        pairs.append((i, j, d))
    return pairs


def calendar_time_check(events, reference):
    """Median hour difference between events present in both lists. None if
    nothing overlaps. Anything but ~0 means JBlanked is on a different clock,
    which merge_calendars then corrects."""
    deltas = [d for _, _, d in _pair_events(events, reference)]
    if not deltas:
        return None
    return round(statistics.median(deltas), 2)


def merge_calendars(ff_events, jb_events):
    """ForexFactory is authoritative for the week it serves: it keeps every
    event JBlanked drops (about a third, High-impact ones included), its times
    carry real UTC offsets and its numbers have units. JBlanked only extends
    the horizon, shifted by the clock difference measured on the shared
    events, and contributes the actual value once a print is out.
    Returns (events, shift_h)."""
    shift = calendar_time_check(jb_events, ff_events)
    # Pair again on clock-corrected times: with the offset removed each
    # occurrence lands on its own counterpart rather than on its neighbour.
    actual_by_ff = {}
    used = set()
    for i, j, _ in _pair_events(jb_events, ff_events, shift or 0.0):
        used.add(i)
        actual_by_ff[j] = jb_events[i]["actual"]
    out = []
    for j, f in enumerate(ff_events):
        e = dict(f)
        if actual_by_ff.get(j) and not e["actual"]:
            e["actual"] = actual_by_ff[j]
        out.append(e)
    delta = datetime.timedelta(hours=shift or 0.0)
    for i, j in enumerate(jb_events):
        if i not in used:
            out.append(dict(j, ts=_iso_z(_cal_parse_ts("iso", j["ts"]) - delta)))
    out.sort(key=lambda e: (e["ts"], e["currency"], e["title"]))
    return out, shift


def _ff_week_end(events):
    """ForexFactory's weekly feed always runs Sunday to Saturday, so its
    coverage reaches that Saturday even when the last event is on Friday."""
    if not events:
        return None
    d = _cal_parse_ts("iso", events[-1]["ts"]).date()
    return (d + datetime.timedelta(days=(5 - d.weekday()) % 7)).isoformat()


def _http_json(url, headers=None, timeout=25):
    h = {"User-Agent": "Mozilla/5.0 (divergence-screener)", "Accept": "application/json"}
    h.update(headers or {})
    req = urllib.request.Request(url, headers=h)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def _jb_error_text(code, body):
    """JBlanked answers 401 both for a bad key and for an account out of
    credits. The distinction matters: one is a setup mistake, the other is a
    working key that simply cannot fetch until credits are topped up."""
    msg = ""
    try:
        msg = (json.loads(body) or {}).get("message", "")
    except Exception:
        msg = (body or "")[:200]
    if "credit" in msg.lower():
        return f"HTTP {code}: {msg.strip()}"
    if code == 401:
        return f"HTTP 401: key rejected ({msg.strip()})" if msg else "HTTP 401: key rejected"
    return f"HTTP {code}: {msg.strip()}" if msg else f"HTTP {code}"


def fetch_jblanked(key):
    today = datetime.datetime.now(datetime.timezone.utc).date()
    url = (f"{JB_CAL_URL}?from={today - datetime.timedelta(days=1)}"
           f"&to={today + datetime.timedelta(days=CAL_DAYS_AHEAD)}&offset={JB_TIME_OFFSET}")
    try:
        data = _http_json(url, {"Authorization": "Api-Key " + key,
                                "Content-Type": "application/json"})
    except urllib.error.HTTPError as e:
        raise RuntimeError(_jb_error_text(e.code, e.read().decode("utf-8", "replace"))) from None
    if isinstance(data, dict):
        if data.get("message") and not data.get("results"):
            raise RuntimeError(str(data["message"]))
        data = data.get("results") or data.get("data") or []
    if not isinstance(data, list):
        raise RuntimeError("unexpected response shape")
    return data


def fetch_ff():
    data = _http_json(FF_CAL_URL)
    if not isinstance(data, list):
        raise RuntimeError("unexpected response shape")
    return data


def refresh_calendar(force=False):
    """Pull the calendar when the cache is stale. A failed fetch never blanks
    the last good list; it lands in meta["error"] and the tab's audit line."""
    now = datetime.datetime.now(datetime.timezone.utc)
    with _lock:
        attempt = _cal_state["attempt"]
        if attempt is not None:
            age = (now - attempt).total_seconds()
            if age < CAL_MIN_REFRESH_S or (not force and age < CAL_REFRESH_MIN * 60):
                return
        _cal_state["attempt"] = now

    key = jb_api_key()
    errors, ff_events = [], []
    # ForexFactory is fetched every time: it is free, authoritative for this
    # week, the clock reference for JBlanked, and the fallback.
    ff_ok = False
    try:
        ff_events = normalise_events(fetch_ff(), "forexfactory")
        ff_ok = True
    except Exception as e:
        errors.append(f"ForexFactory: {e}")

    # JBlanked costs a credit per call, so it keeps its own cache and its own
    # much longer interval; in between, the last pull still extends the horizon.
    jb_fresh = False
    with _lock:
        jb_cache = _cal_state.setdefault("jb", {"events": [], "ts": None, "attempt": None})
        jb_events = list(jb_cache["events"])
        jb_attempt = jb_cache["attempt"]
    if key:
        due = (jb_attempt is None or
               (now - jb_attempt).total_seconds() >= CAL_JB_REFRESH_MIN * 60)
        if due:
            with _lock:
                _cal_state["jb"]["attempt"] = now
            try:
                jb_events = normalise_events(fetch_jblanked(key), "jblanked")
                jb_fresh = True
                with _lock:
                    _cal_state["jb"]["events"] = jb_events
                    _cal_state["jb"]["ts"] = now
            except Exception as e:
                errors.append(f"JBlanked: {e}")   # cached events stay in jb_events

    # Nothing new arrived, so there is nothing better to publish than what is
    # already stored. Rebuilding from the JBlanked cache alone would quietly
    # drop every ForexFactory event from the last good result.
    if not ff_ok and not jb_fresh:
        with _lock:
            meta = dict(_cal_state["meta"])
            meta["error"] = "; ".join(errors) if errors else "no data returned"
            _cal_state["meta"] = meta
        save_calendar()
        return

    with _lock:
        last_shift = (_cal_state["meta"] or {}).get("time_check_h")

    shift, stale_shift = None, False
    jb_end = (datetime.datetime.now(datetime.timezone.utc).date()
              + datetime.timedelta(days=CAL_DAYS_AHEAD)).isoformat()
    if jb_events and ff_events:
        events, shift = merge_calendars(ff_events, jb_events)
        source = "jblanked+forexfactory"
        covered_to = max(jb_end, _ff_week_end(ff_events) or "")
    elif jb_events:
        # No ForexFactory means no clock reference this run. JBlanked's raw
        # times are hours off, so reuse the last measured shift rather than
        # publishing a countdown that is silently wrong.
        shift, stale_shift = last_shift, last_shift is not None
        delta = datetime.timedelta(hours=shift or 0.0)
        events = sorted((dict(e, ts=_iso_z(_cal_parse_ts("iso", e["ts"]) - delta))
                         for e in jb_events),
                        key=lambda e: (e["ts"], e["currency"], e["title"]))
        source, covered_to = "jblanked", jb_end
    elif ff_events:
        events, source = ff_events, "forexfactory"
        covered_to = _ff_week_end(ff_events)
    else:
        events, source, covered_to = [], None, None

    meta = {"source": source, "has_key": bool(key),
            "error": "; ".join(errors) if errors else None,
            "time_check_h": shift, "covered_to": covered_to, "fallback": None}
    if source == "forexfactory":
        meta["fallback"] = ("No JBlanked key set" if not key
                            else "JBlanked failed, using the ForexFactory feed")
    elif source == "jblanked":
        meta["fallback"] = (
            f"ForexFactory is down; JBlanked times were corrected by the last "
            f"measured clock offset ({shift:+g}h)." if stale_shift else
            "ForexFactory is down, so JBlanked's clock could not be checked "
            "against anything. Times may be off by hours.")
    with _lock:
        if events:
            _cal_state["events"] = events
            _cal_state["ts"] = now
            _cal_state["meta"] = meta
        else:
            old = dict(_cal_state["meta"])
            old["error"] = meta["error"] or "no data returned"
            _cal_state["meta"] = old
    save_calendar()


def save_calendar():
    try:
        with _lock:
            jb = _cal_state.get("jb") or {}
            data = {"events": list(_cal_state["events"]),
                    "ts": _cal_state["ts"].isoformat() if _cal_state["ts"] else None,
                    "meta": dict(_cal_state["meta"]),
                    "jb": {"events": list(jb.get("events") or []),
                           "ts": jb["ts"].isoformat() if jb.get("ts") else None}}
        with open(CAL_STATE_FILE, "w") as f:
            json.dump(data, f)
    except Exception as e:
        con.line("calendar", f"save failed: {e}", "red")


def load_calendar():
    try:
        with open(CAL_STATE_FILE) as f:
            data = json.load(f)
        ts = data.get("ts")
        with _lock:
            _cal_state["events"] = data.get("events", [])
            _cal_state["ts"] = datetime.datetime.fromisoformat(ts) if ts else None
            _cal_state["attempt"] = _cal_state["ts"]   # cooldown survives a restart
            _cal_state["meta"] = data.get("meta", {})
            jb = data.get("jb") or {}
            jb_ts = jb.get("ts")
            # The credit already spent on this pull survives a restart too.
            _cal_state["jb"] = {"events": jb.get("events", []),
                                "ts": datetime.datetime.fromisoformat(jb_ts) if jb_ts else None,
                                "attempt": datetime.datetime.fromisoformat(jb_ts) if jb_ts else None}
        con.line("calendar", f"restored {len(_cal_state['events'])} event(s)")
    except FileNotFoundError:
        pass
    except Exception as e:
        con.line("calendar", f"load failed: {e}", "red")


# ── Rate limiting + fetching ───────────────────────────────────────────────────
class RateLimiter:
    """Shared token bucket across worker threads.

    ccxt's own throttle is per-instance, and each worker needs its own instance
    (the sync throttle isn't thread-safe). N instances each pacing themselves at
    the exchange limit would send N× the allowed rate, so instance throttling is
    off and every request passes through this one limiter instead.
    """
    def __init__(self, rps):
        self.interval = 1.0 / max(0.5, float(rps))
        self.lock = threading.Lock()
        self.next_at = time.monotonic()

    def acquire(self):
        with self.lock:
            now = time.monotonic()
            t = max(now, self.next_at)
            self.next_at = t + self.interval
        delay = t - time.monotonic()
        if delay > 0:
            time.sleep(delay)


_TRANSIENT = ("429", "Too Many", "too many", "Too many", "10006", "rate limit",
              "50011", "timeout", "timed out", "Connection", "temporarily",
              "Service", "502", "503", "504",
              # Windows AV/proxy setups intermittently MITM TLS and the whole
              # scan dies as "no data" — these are retryable, not fatal
              "certificate", "SSL", "EOF occurred")


def fetch_ohlcv(ex, limiter, sym, tf, limit=300, params=None, since=None, tries=3):
    """OHLCV fetch with backoff. The old bare `except: return None` silently
    dropped rate-limited pairs mid-scan, which quietly shrinks the universe you
    think you scanned."""
    for attempt in range(tries):
        try:
            limiter.acquire()
            return ex.fetch_ohlcv(sym, timeframe=tf, limit=limit,
                                  since=since, params=params or {})
        except Exception as e:
            msg = str(e)
            if any(t in msg for t in _TRANSIENT) and attempt < tries - 1:
                time.sleep(1.5 * (attempt + 1))
                continue
            return None
    return None


def _to_df(raw):
    if not raw:
        return None
    df = pd.DataFrame(raw, columns=["ts", "open", "high", "low", "close", "volume"])
    df["ts"] = pd.to_datetime(df["ts"], unit="ms")
    return df.drop_duplicates("ts").set_index("ts").sort_index()


def fetch_df_deep(ex, limiter, sym, tf, target_bars):
    """Fetch up to target_bars by paginating BACKWARD from now.

    Why bother: EWM indicators (MACD/ATR) on a 300-bar window have not
    converged near the window start, so the same chart yields different pivot
    MACD values than a full-history calculation. OKX's plain candles endpoint
    caps at ~300 recent bars; passing `after` (an older-than cursor) walks
    further back. Binance/Bybit honour large limits and usually finish in one
    call.
    """
    first = 300 if ex.id == "okx" else min(target_bars, 1000)
    df = _to_df(fetch_ohlcv(ex, limiter, sym, tf, limit=first))
    if df is None or df.empty:
        return df

    tf_ms = ex.parse_timeframe(tf) * 1000
    for _ in range(8):
        if len(df) >= target_bars:
            break
        oldest = int(df.index[0].timestamp() * 1000)
        if ex.id == "okx":
            raw = fetch_ohlcv(ex, limiter, sym, tf, limit=300, params={"after": oldest})
        else:
            raw = fetch_ohlcv(ex, limiter, sym, tf, limit=1000,
                              since=max(oldest - tf_ms * 1000, 0))
        older = _to_df(raw)
        if older is None or older.empty:
            break
        merged = pd.concat([older, df])
        merged = merged[~merged.index.duplicated(keep="last")].sort_index()
        if len(merged) <= len(df):
            break                      # no progress → start of history
        df = merged
    return df


def drop_forming_candle(df, tf_minutes):
    """Remove the candle that is still open.

    ccxt returns the in-progress bar as the last row. Leaving it in means MACD
    and ATR are computed partly from a bar that will change, so a scan run at
    14:05 and one at 15:55 can disagree about the same setup. A signal needs a
    closed cross, so the open bar cannot create one, but it can still shift the
    indicator values.
    """
    if df is None or df.empty:
        return df
    now = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
    if df.index[-1] + pd.Timedelta(minutes=tf_minutes) > pd.Timestamp(now):
        return df.iloc[:-1]
    return df


def with_indicators(df):
    return pd.concat([df, compute_indicators(df)], axis=1).dropna()


def forming_df(raw, closed):
    """The completed candles plus the still-open one, with indicators, or None
    when no candle is open. Only ever used to spot a signal bar that is still
    forming; everything else is computed on completed candles."""
    return with_indicators(raw) if len(raw) == len(closed) + 1 else None


def usdt_perps(mkts):
    """Active linear USDT perps, minus stablecoin bases and TradFi perps."""
    return [s for s in mkts
            if s.endswith("/USDT:USDT") and mkts[s].get("active")
            and s.split("/")[0] not in STABLE_BASES and not is_tradfi(mkts[s])]


def load_venue(exid):
    """Markets, active USDT perps and bulk tickers for one exchange. Raises when
    the exchange id is not allowed or markets / tickers fail to load."""
    ex = make_exchange(exid)
    mkts = ex.load_markets()
    return {"ex": ex, "mkts": mkts, "perps": usdt_perps(mkts), "tickers": ex.fetch_tickers()}


def fetch_btc(ex, limiter, bars=TF_CFG["4h"]["bars"]):
    """BTC 4H RSI 14, close and 200 EMA on completed bars, for the BTC state.
    None when unavailable."""
    df = drop_forming_candle(
        fetch_df_deep(ex, limiter, "BTC/USDT:USDT", "4h", bars), 240)
    if df is None or len(df) < 80:
        return None
    return pd.DataFrame({"rsi": rsi(df["close"]), "close": df["close"],
                         "ema200": ema(df["close"], EMA_TREND)}).dropna()


def pair_context(ex, limiter, sym, live_price, fund_day, wk_vol):
    """Movers + OI-flow context for a pair with a divergence, a breakout or an Early check.

    Returns (mover, flow, error, daily candles, daily OI history). The last two
    are reused to grade the signal. A failure here must never cost the row
    itself, so it comes back as text.
    """
    try:
        df = drop_forming_candle(
            fetch_df_deep(ex, limiter, sym, "1d", HTF_BARS_1D), 1440)
        if df is None or df.empty:
            return None, None, "no daily candles", None, None
        mover = analyse_mover(df, live_price)
        if mover is not None:
            mover["flags"] = classify_mover(
                mover, building_ok=(wk_vol is not None and wk_vol >= BUILDING_MIN_WEEKLY_VOL))[1]
        hist = fetch_oi_history(ex, limiter, sym, OI_LOOKBACK_D + 4)
        return mover, flow_context(hist, df, live_price, fund_day, wk_vol), None, df, hist
    except Exception as e:
        return None, None, str(e), None, None


# ── Dedupe ─────────────────────────────────────────────────────────────────────
def dedupe(sigs):
    """One signal per side per pair.

    Successive divergences of the same side are the same setup seen twice. Keep the
    newest that is still alive; if every one on that side is invalidated, keep
    the newest anyway so the pair still reports what happened rather than going
    silent.
    """
    best = {}
    for s in sigs:
        k = s["side"]
        cur = best.get(k)
        if cur is None:
            best[k] = s
            continue
        live_new = s["status"] != "invalidated"
        live_cur = cur["status"] != "invalidated"
        if live_new != live_cur:
            if live_new:
                best[k] = s
        elif s["bars_ago"] < cur["bars_ago"]:
            best[k] = s
    return sorted(best.values(), key=lambda s: s["bars_ago"])


_VERDICT_RANK = {"enter": 0, "wait": 1, "maybe": 2, "watch": 3, "skip": 4}


def mark_replaced(sigs):
    """Both sides on one timeframe (ONE pair's signals): the newer cross reversed the older
    one's momentum, so the older is replaced. Not by a forming cross (it can still undo) or
    a stopped one (that stop-out is the older side's move resuming)."""
    by_tf = {}
    for s in sigs:
        by_tf.setdefault(s["tf"], {})[s["side"]] = s
    for sides in by_tf.values():
        if len(sides) == 2:
            old, new = sorted(sides.values(), key=lambda s: -s["bars_ago"])
            if old["bars_ago"] > new["bars_ago"] and not new["forming"] and new["status"] != "invalidated":
                old["replaced_by"] = {"side": new["side"], "signal_time": new["signal_time"]}


def build_rows(sigs, mover=None, flow=None, context_error=None, blocker=None, macro=None):
    """One row per side for ONE pair's signals across timeframes.

    The primary signal — the one whose status, levels and entry verdict the
    table shows — is the one with the best entry verdict (enter, then wait,
    then maybe, then skip); on a tie 1H wins (4H never answers Yes).
    `blocker` / `macro` are the two halves of macro_window(): the first feeds
    the verdict, the second only becomes the row's MACRO tag. A blocker due
    within 24h that does not change the primary's answer (outside its wait
    window, or the answer is already No / Not yet for another reason) is the
    MACRO tag too; the sooner of the two is shown.
    """
    order = list(TF_CFG)
    rows = {}
    for s in sorted(sigs, key=lambda s: order.index(s["tf"])):
        r = rows.setdefault(s["side"], {
            "pair": s["pair"], "base": s["base"], "side": s["side"],
            "current_price": s["current_price"], "weekly_volume": s["weekly_volume"],
            "tfs": [], "signals": {},
            "mover": mover, "flow": flow, "context_error": context_error})
        r["tfs"].append(s["tf"])
        r["signals"][s["tf"]] = s
    mark_replaced(sigs)
    for r in rows.values():
        verdicts = {tf: entry_verdict(r["signals"][tf], blocker)
                    for tf in r["tfs"]}
        best = min(reversed(r["tfs"]), key=lambda tf: _VERDICT_RANK[verdicts[tf]["verdict"]])  # tie: 1H
        p = r["signals"][best]
        r["primary_tf"] = best
        r["score"], r["grade"], r["regime"] = p["score"], p["grade"], p["regime"]
        r["fresh"]  = any(s["fresh"] for s in r["signals"].values())
        r["status"] = p["status"]
        r["entry"]  = verdicts[best]
        r["verdicts"] = verdicts        # each timeframe's own answer, for the opened row's tabs
        due = [macro] if macro else []
        if blocker and 0 < blocker[0] <= 24 and verdicts[best] == entry_verdict(p, None):
            due.append(blocker)
        r["macro"] = f"MACRO {min(due)[1]} in {_hours_txt(min(due)[0])}" if due else None
    return list(rows.values())


_M15_WORDS = {"on": "on your side", "almost": "about to cross", "against": "against you"}


def watch_rows(pats, rows, trend, m15, common, trend_d=None):
    """Context-only rows: the newest 1H breakout per side that agrees with the 4H trend
    and, when known, the daily trend, unless a live 1H divergence row (enter / wait) already
    holds that side. A 1H row on a lower low (hl False) is Not yet and holds nothing."""
    if trend is None:
        return []
    out = []
    for side in ("bullish", "bearish"):
        if side != ("bullish" if trend > 0 else "bearish"):
            continue
        if trend_d == (-1 if side == "bullish" else 1):
            continue
        if any(r["side"] == side and "1h" in r["signals"] and r["verdicts"]["1h"]["verdict"] in ("enter", "wait")
               and r["signals"]["1h"].get("hl") is not False for r in rows):
            continue
        mine = [p for p in pats if p["tf"] == "1h" and p["state"] == "broke out" and p["side"] == side]
        if not mine:
            continue
        p = max(mine, key=lambda p: p["captured"])
        way = "up" if side == "bullish" else "down"
        ms = (p.get("now") or {}).get("break_ms") or p["captured"]
        when = (pd.Timestamp(ms, unit="ms") + pd.Timedelta(hours=DISPLAY_TZ_OFFSET_H)).strftime("%b %d, %I:%M %p")
        out.append(dict(common, kind="watch", side=side, tfs=["1h"], primary_tf="1h", signals={}, score=0,
                        trend4h=trend, trend_d=trend_d, m15=m15.get(side),
                        pattern={k: p[k] for k in ("kind", "name", "state", "captured", "tf", "sub", "now")},
                        entry={"verdict": "watch", "short": f"Watch. {p['name']} broke {way}.",
                               "reason": (f"Watch. 1H {p['name']} broke {way} at {when} PHT, with the 4H "
                                          f"{'and daily trend' if trend_d is not None else 'trend (daily not checked)'}. "
                                          "Context only: no entry, stop or target. "
                                          f"15m MACD: {_M15_WORDS.get(m15.get(side), 'not checked')}."),
                               "level": None, "early": False}))
    return out


def mark_plus_pattern(rows, pats):
    """+ PATTERN: a row with a 1H signal whose side also has a 1H breakout."""
    for r in rows:
        r["plus_pattern"] = "1h" in r["signals"] and any(
            p["tf"] == "1h" and p["state"] == "broke out" and p["side"] == r["side"] for p in pats)


def detections(df, forming_df, rules, sides=("bullish", "bearish")):
    """Every detector hit on the completed frame, plus a hit whose signal bar is
    the still-open candle of the forming frame, as (frame, forming, hit)."""
    for src, forming in ((forming_df, True), (df, False)):
        if src is None:
            continue
        for side in sides:
            for d in detect_wave_divergence(src, side, rules):
                if not forming or d["signal_bar"] == len(src) - 1:
                    yield src, forming, d


def venue_confirms(sig, df, forming_df, rules):
    """True when another venue's frames show a signal on the same side whose
    signal bar is within one bar of `sig`'s (the same detection the scan runs)."""
    if df is None or len(df) < 80:
        return False
    bar_ms = TF_CFG[sig["tf"]]["minutes"] * 60_000
    return any(abs(int(src.index[d["signal_bar"]].timestamp() * 1000) - sig["signal_ms"]) <= bar_ms
               for src, _, d in detections(df, forming_df, rules, (sig["side"],)))


def signals_for_tf(df, tf, rules, live_price, sym, wk_vol, forming_df=None):
    """Finished signals for one pair on one timeframe.

    `df` holds completed candles with the indicator columns. `forming_df` is
    the same frame plus the still-open candle (or None); it contributes only a
    signal whose signal bar is that open candle, flagged `forming`. Fewer than
    80 bars is not enough for MACD to have settled.

    Each signal keeps two private keys for the caller: `_df` (the frame it was
    found on) and `_d` (the raw detection), used for the chart.
    """
    if df is None or len(df) < 80:
        return []
    cfg, found = TF_CFG[tf], []
    for src, forming, d in detections(df, forming_df, rules):
        sig = _mk(src, d, cfg, forming)
        sig.update(evaluate_status(src, sig, live_price))
        sig["_df"] = src
        found.append(sig)
    out = []
    for sig in dedupe(found):
        sig.pop("_b")
        sig.update({
            "pair": sym, "base": sym.split("/")[0], "tf": tf,
            "current_price": px(live_price),
            "weekly_volume": round(wk_vol, 2) if wk_vol else None,
        })
        out.append(finish_signal(sig))
    return out


# ── Chart preview ──────────────────────────────────────────────────────────────
def _plain(v):
    """A price as plain digits for a chart label (no exponent on sub-cent coins)."""
    return np.format_float_positional(v, trim="-")


def spread_labels(ys, gap):
    """Label positions for values `ys`, in the same order, moved up where
    needed so that no two are closer than `gap`. The lowest never moves."""
    out, last = list(ys), None
    for i in sorted(range(len(ys)), key=lambda i: ys[i]):
        if last is not None and out[i] - last < gap:
            out[i] = last + gap
        last = out[i]
    return out


CHART_DPI = 180
CHART_INK = ("#0C111B", "#DCE3EE", "#9AA8BD", "#222D40")      # background, text, muted, rule: the page's tokens
CHART_HUES = ("#8FBF9F", "#D99AA0", "#D8BE8A", "#8FB4E8")     # green, red, amber, accent
TF_AMBER = "#F2B84B"      # the timeframe pill, on the page and on the PNGs
CHART_PAT = "#B3A6D6"      # violet (the page's --violet): a chart pattern on a chart that also shows a divergence


def draw_candles(ax, v, x, body, live=False):
    """Candles of frame v at x positions on ax; the last one faded when live. Moved out of
    chart_figure unchanged (the four-mask vlines loop), and called from it."""
    green, red = CHART_HUES[:2]
    up = (v["close"] >= v["open"]).values
    done = np.ones(len(v), bool)
    done[-1] = not live
    for mask, col, alpha in ((up & done, green, None), (~up & done, red, None),
                             (up & ~done, green, 0.4), (~up & ~done, red, 0.4)):      # the open candle is faded
        if not mask.any():
            continue
        ax.vlines(x[mask], v["low"].values[mask], v["high"].values[mask], color=col, lw=max(0.5, body / 3), alpha=alpha)
        ax.vlines(x[mask], v["open"].values[mask], v["close"].values[mask], color=col, lw=body, alpha=alpha)


def pht_tick(ts):
    """A bar's open (UTC, as the frames are indexed) as a two-line axis label
    in Philippine time, 12-hour: 'Nov 21' over '1:00 PM'."""
    t = ts + pd.Timedelta(hours=DISPLAY_TZ_OFFSET_H)
    return f"{t:%b} {t.day}\n{t.hour % 12 or 12}:{t:%M %p}"


def _num(v, digits=3):
    """A small number (a MACD value, an axis tick) to `digits` significant
    digits as plain digits: never an exponent."""
    return _plain(float(f"{v:.{digits}g}") + 0.0)


class ChartError(Exception):
    """A chart or its facts cannot be produced. The message is shown to the user."""


CHART_MAX_BARS = {False: 500, True: 200}     # most bars a Now view shows, wide / phone: beyond it candles are hairlines


def place_signal(df, sig):
    """Bar positions of a saved signal on `df` (any frame indexed by bar open,
    UTC), found by TIME: the frame may have grown or lost old bars since the
    scan. The shape chart_figure() draws from. A bar the frame does not have
    raises ChartError: a marker is never put on a neighbouring bar. The exception is
    "l0", the bar the 1H leg up (down) started from, which only decorates: the bar at or
    before its time, 0 when that is before the frame, None without hl_ref."""
    def at(key, name):
        ts = pd.Timestamp(sig[key], unit="ms")
        i = int(df.index.get_indexer([ts])[0])
        if i < 0:
            when = (ts + pd.Timedelta(hours=DISPLAY_TZ_OFFSET_H)).strftime("%b %d, %I:%M %p")
            raise ChartError(f"The candles fetched now do not include the {name} of this signal ({when} PHT), "
                             "so its chart cannot be drawn. Scan again.")
        return i

    d = {"side": sig["side"], "a_start": at("a_start_ms", "start of wave A"),
         "a_p": at("a_ms", "bar of A"), "a_m": at("a_m_ms", "MACD bar of A"),
         "b_p": at("b_ms", "bar of B"), "b_m": at("b_m_ms", "MACD bar of B"),
         "signal_bar": at("signal_ms", "signal bar"),
         "a_price": sig["pivot1_price"], "b_price": sig["pivot2_price"],
         "a_macd": sig["pivot1_macd"], "b_macd": sig["pivot2_macd"]}
    found = df.index.get_indexer([pd.Timestamp(t, unit="ms") for t, _ in sig.get("cross_ms", [])])
    ref = sig.get("hl_ref")
    d["l0"] = None if not ref else max(0, int(df.index.searchsorted(pd.Timestamp(ref["ms"], unit="ms"), side="right")) - 1)
    d["crosses"] = [(int(i), k) for i, (_, k) in zip(found, sig.get("cross_ms", [])) if i >= 0]
    return d


def chart_span(d, n, view, narrow):
    """(first bar, one past the last bar) a chart of `view` covers on a frame of
    `n` bars, before room is added for labels. Both views start just before
    wave A. "signal" ends on the signal bar; "now" runs to the last bar, capped at CHART_MAX_BARS
    so candles stay readable but never short of the signal bar. `end` is worked out from the start
    just before A; the start then widens left to 5 bars before the leg low `l0` (when it has one)
    only as far as the cap allows, so a far leg low never costs the bars since the signal."""
    cap, start = CHART_MAX_BARS[bool(narrow)], max(0, d["a_start"] - 10)
    end = d["signal_bar"] + 1 if view == "signal" else max(d["signal_bar"] + 1, min(n, start + cap))
    if d.get("l0") is not None:
        start = max(0, min(start, d["l0"] - 5), min(start, end - cap))      # never narrower than before l0
    return start, end


def draw_ab(a, ia, ib, ya, yb, lbl, lo, bull, narrow):
    """The A-to-B line on a panel whose first candle is bar `lo`, each end labelled
    with its value: A's label ends left of A and B's starts right of B, both on the
    side away from the line (below the troughs of a bullish one, above peaks), so
    they can touch neither each other nor the line however close A and B are. On
    `narrow` the values go in the panel's left title and the points carry the letter."""
    bg, fg = CHART_INK[:2]
    a.plot([ia - lo, ib - lo], [ya, yb], color=CHART_HUES[2], lw=1.5, marker="o")
    k, va = (-1, "top") if bull else (1, "bottom")
    if narrow:
        a.set_title(f"A {lbl[0]}  \u2192  B {lbl[1]}", fontsize=10, color=fg, loc="left")
    for txt, i, y, dx, ha in (("A" if narrow else "A " + lbl[0], ia, ya, -6, "right"),
                              ("B" if narrow else "B " + lbl[1], ib, yb, 6, "left")):
        a.annotate(txt, (i - lo, y), xytext=(dx, 8 * k), textcoords="offset points",
                   color=fg, fontsize=10, ha=ha, va=va,
                   bbox={"facecolor": bg, "edgecolor": "none", "pad": 1.5, "alpha": 0.8})      # readable over a level line


def tf_pill(fig, title, tf):
    """The timeframe as an amber pill on the empty first line `title` starts with."""
    fig.add_artist(Annotation(TF_CFG[tf]["label"], (0.5, 1), xycoords=title, xytext=(0, 3), textcoords="offset points", fontsize=13,
                              fontweight="bold", color=CHART_INK[0], ha="center", va="top",
                              bbox={"facecolor": TF_AMBER, "edgecolor": "none", "boxstyle": "round,pad=0.2"}))


def chart_figure(df, d, sig, narrow=False, view="signal", forming=False, pat=None):
    """The A-to-B leg as a figure: candles with the entry, stop and R lines
    (each labelled with its price) over the MACD panel with its trough and
    crossover dots; A and B carry their price and MACD value. `d` holds the bar
    positions in `df` (a detection, or place_signal() on a fresh frame), `sig`
    the finished signal (levels).

    A 1H signal also gets a dashed "leg low" ("leg high" for a bearish one) line at
    sig["hl_ref"] from bar d["l0"] to the right edge, on the price panel, in both views.

    view "signal": up to and including the signal bar, nothing after it.
    view "now": the same start, running to the last bar of `df`. The signal
    bar gets a vertical line, the last price a "Now" line, and when `forming`
    the last candle (still open) is drawn faded with the MACD reaching it dashed.

    Sized for the opened row, which it spans: 10.4in wide and drawn about 958px
    wide on a 1280px window, so 10pt text reads at 12px or more and the image
    is never stretched. `narrow` is the phone render (3.9in for a 344px
    column): the same chart, taller, with the A and B values moved from the
    points into the panel titles and the level lines named without their price
    (the levels strip under the chart has them), which leaves the candles room.
    Times are Philippine time, 12-hour.

    `pat`: a chart pattern of the same coin and timeframe (a detection placed
    on `df`). The "now" view draws its lines and touches in violet, clipped
    to the chart's own window, and names it under the axis; the window, the
    price scale and the levels are the same as without it. The "signal" view
    ignores it: the pattern was captured after the signal bar."""
    start, end = chart_span(d, len(df), view, narrow)
    now = view == "now"
    capped = now and end < len(df)
    live = now and forming and not capped          # the open candle is the last one in view
    price_lbl = [_plain(px(d["a_price"])), _plain(px(d["b_price"]))]
    macd_lbl = [_num(d["a_macd"]), _num(d["b_macd"])]
    # A's label sits left of A and B's right of B, so each needs its own width of view on that side:
    # about 6.5pt a character of a panel some 560pt wide (190pt on a phone, where the label is
    # just the letter). Past the last bar that is empty space.
    panel_pt = 190 if narrow else 560
    chars = 1 if narrow else max(map(len, price_lbl + macd_lbl)) + 2
    need = min(0.32, chars * 6.5 / panel_pt + 0.04)
    left, right = start, end
    for _ in range(8):      # widening the view widens the share each label needs; this converges
        w = need * (right - left)
        left = min(left, min(d["a_p"], d["a_m"]) - w)
        right = max(right, max(d["b_p"], d["b_m"]) + w)
    lo = max(0, int(left))
    v = df.iloc[lo:end]
    x = np.arange(len(v))
    bull = d["side"] == "bullish"
    bg, fg, mut, line = CHART_INK
    green, red, amber, acc = CHART_HUES
    fig = Figure(figsize=(3.9, 5.2) if narrow else (10.4, 5.4), dpi=CHART_DPI, tight_layout=True, facecolor=bg)
    ax, am = fig.subplots(2, 1, sharex=True, gridspec_kw={"height_ratios": [3, 2]})
    for a in (ax, am):
        a.set_facecolor(bg)
        a.tick_params(colors=mut, labelsize=10)
        a.yaxis.set_major_formatter(FuncFormatter(lambda val, _: _num(val, 6)))     # plain digits, no offset text
        for sp in a.spines.values():
            sp.set_color(line)

    ab = lambda a, ia, ib, ya, yb, lbl: draw_ab(a, ia, ib, ya, yb, lbl, lo, bull, narrow)

    def room(a, frac):
        """Grow the panel on the side the A / B labels sit, once all its data is in."""
        y0, y1 = a.get_ylim()
        a.set_ylim(y0 - frac * (y1 - y0) if bull else y0, y1 if bull else y1 + frac * (y1 - y0))

    body = float(np.clip(0.68 * panel_pt / (right - left), 0.7, 5))       # points: the view shares the panel's width
    draw_candles(ax, v, x, body, live)
    ab(ax, d["a_p"], d["b_p"], d["a_price"], d["b_price"], price_lbl)
    t = sig["targets"]
    levels = [(sig["entry_ref_price"], acc, "-", "Entry"), (sig["stop_price"], red, "--", "Stop"),
              (t["1r"], mut, ":", "1R"), (t["2r"], mut, ":", "2R"), (t["3r"], mut, ":", "3R")]
    if now:
        levels.append((px(float(df["close"].iloc[-1])), fg, "-.", "Now"))
    for lvl, col, ls, _ in levels:
        ax.axhline(lvl, color=col, lw=0.8, ls=ls)
    if d.get("l0") is not None:      # where the leg up (down) the higher low is judged from started
        ref = sig["hl_ref"]["price"]
        ax.plot([d["l0"] - lo, right - lo], [ref, ref], color=mut, lw=0.8, ls="--")
        ax.annotate("leg low" if bull else "leg high", (max(d["l0"] - lo, 0), ref), xytext=(4, -4 if bull else 4),
                    textcoords="offset points", color=mut, fontsize=10, va="top" if bull else "bottom",
                    bbox={"facecolor": bg, "edgecolor": "none", "pad": 1.5, "alpha": 0.8})
    room(ax, 0.2)
    y0, y1 = ax.get_ylim()
    # a 10pt label is about a tenth of the price panel's height; the line stays where it is
    for (lvl, col, _, lbl), y in zip(levels, spread_labels([l[0] for l in levels], (y1 - y0) * 0.11)):
        ax.text(1.01, y, lbl if narrow else f"{lbl} {_plain(lvl)}", color=col, fontsize=10, va="center",
                transform=ax.get_yaxis_transform())      # right of the panel, clear of the candles
    head = f"\n{sig['base']} {TF_CFG[sig['tf']]['label']} {d['side']}, grade {sig['grade']} ({sig['score']})"
    if narrow:
        title = fig.suptitle(head, fontsize=11, color=fg)      # the panel's own title carries A and B
    else:
        title = ax.set_title(head, fontsize=11, color=fg)
    tf_pill(fig, title, sig["tf"])

    cut = len(v) - 1 if live else len(v)
    for col, name, lw in ((acc, "macd", 1.2), (mut, "signal", 1)):
        am.plot(x[:cut], v[name].values[:cut], color=col, lw=lw)
        if live and len(v) > 1:      # to the open candle: dashed, it can still change
            am.plot(x[-2:], v[name].values[-2:], color=col, lw=lw, ls="--")
    am.axhline(0, color=line, lw=0.8)
    ab(am, d["a_m"], d["b_m"], d["a_macd"], d["b_macd"], macd_lbl)
    for bar, direction in d["crosses"]:
        am.plot(bar - lo, v["signal"].values[bar - lo], "o", ms=4,
                color=green if direction > 0 else red)
    room(am, 0.32)
    if now:      # the signal bar, named on the side of the panel the A / B labels are not
        for a in (ax, am):
            a.axvline(d["signal_bar"] - lo, color=mut, lw=0.8, ls=":")
        late = (d["signal_bar"] - left) / (right - left) > 0.6      # near the right edge the word goes left of the line,
        ax.annotate("signal", (d["signal_bar"] - lo, 1 if bull else 0), xycoords=("data", "axes fraction"),
                    xytext=(-4 if late else 4, -4 if bull else 4), textcoords="offset points", color=mut, fontsize=10,
                    ha="right" if late else "left", va="top" if bull else "bottom",      # clear of the level names
                    bbox={"facecolor": bg, "edgecolor": "none", "pad": 1.5, "alpha": 0.8})
    # the two lines are named under the axis: a legend box would sit on top of them
    pat = pat if now else None
    notes = (["the last candle is still open (faded)"] if live else []) + \
            ([f"showing the first {end - start} bars: the present is past the right edge"] if capped else []) + \
            ([f"violet: {pattern_title(pat)}"] if pat else [])
    am.set_xlabel("\n".join(["MACD blue, signal line grey", "times in PHT"] + notes) if narrow else
                  "   \u00b7   ".join(["MACD line (blue) and its signal line (grey)", "times are Philippine time (PHT)"] + notes),
                  fontsize=10, color=mut)
    # three date labels on a phone, six on the wide chart: few enough that they never run into each other
    ticks = np.unique(np.linspace(0, len(v) - 1, 3 if narrow else 6).round().astype(int))
    am.set_xticks(ticks)
    am.set_xticklabels([pht_tick(v.index[i]) for i in ticks])
    ax.set_xlim(left - lo, right - lo)
    if pat:      # last, with both limits set: nothing the pattern adds can move them
        ylim = ax.get_ylim()
        draw_pattern(ax, pat, lo, CHART_PAT)
        draw_touches(ax, pat, lo, CHART_PAT)
        ax.set_xlim(left - lo, right - lo)
        ax.set_ylim(ylim)
    return fig


def render_chart(df, d, sig, narrow=False, view="signal", forming=False, pat=None):
    """chart_figure() as PNG bytes."""
    buf = io.BytesIO()
    chart_figure(df, d, sig, narrow, view, forming, pat).savefig(buf, format="png")
    return buf.getvalue()


def pattern_span(pat, divs=()):
    """(first bar, one past the last bar) the chart draws: 15 candles before the earliest
    touch (before the pole's start for a flag), or 10 before wave A of a divergence in
    `divs` ((positions, signal) pairs) when that is earlier, ending on the capture candle."""
    return max(0, min([first_bar(pat) - 15] + [d["a_start"] - 10 for d, _ in divs])), pat["captured_bar"] + 1


def apex_bar(lines):
    """Bar where a detection's upper and lower lines (its "lines", both ending on the capture
    candle) meet, or inf when they do not close in."""
    (a1, p1, b1, q1), (a2, p2, b2, q2) = lines
    s1, s2 = (q1 - p1) / (b1 - a1), (q2 - p2) / (b2 - a2)
    return b1 + (q1 - q2) / (s2 - s1) if s2 > s1 else np.inf


def draw_pattern(ax, pat, start, color):
    """A detection's lines on a price panel whose first candle is bar `start`: solid to
    the capture candle, dashed 8 candles on (a triangle's stop at its apex, where the two
    have crossed), and a flag's pole shaded. Returns the right-most bar drawn."""
    apex = apex_bar(pat["lines"]) if len(pat["lines"]) == 2 else np.inf
    right = pat["captured_bar"]
    for a, p, b, q in pat["lines"]:
        at = lambda bar: p + (q - p) / (b - a) * (bar - a)
        solid, dash = min(b, apex), min(b + 8, apex)
        ax.plot([a - start, solid - start], [p, at(solid)], color=color, lw=1.5)
        if dash > solid:
            ax.plot([solid - start, dash - start], [at(solid), at(dash)], color=color, lw=1.5, ls="--")
        right = max(right, dash)
    if pat["pole"]:
        pb0, from_px, pb1, to_px = pat["pole"]
        ax.fill_between([pb0 - start, pb1 - start], from_px, to_px, color=color, alpha=0.15, lw=0)
    return right


def draw_touches(ax, pat, start, color):
    """A ring on every touch of a detection: the wick shows through. Drawn after the candles."""
    tb, tp = zip(*pat["touches"])
    ax.plot(np.array(tb) - start, tp, "o", ms=8, mfc="none", mec=color, mew=1.2)


def pattern_title(pat):
    """A detection in a chart's words: 'diagonal support, broke out'."""
    name = f"triangle ({str(pat['sub']).lower()})" if pat["kind"] == "triangle" else pattern_name(pat).lower()
    state = pat["state"]
    if pat["kind"] == "triangle" and state == "broke out":
        state += " upward" if pat["side"] == "bullish" else " downward"
    return f"{name}, {state}"


def pattern_figure(df, pat, base, tf, narrow=False, divs=()):
    """A detect_patterns() detection as it stood on its capture candle: candles up to
    and including it and nothing after, even when `df` runs on. The pattern's lines
    are solid to the capture candle and dashed 8 candles on (a triangle's stop at
    its apex), every touch is ringed, a flag's pole shaded, and the break level and
    stop (a forming triangle: its Up and Down levels) are labelled right of the
    panel; on `narrow` that label is the name only and the prices sit under the
    axis. Sizes, colours and the PHT time axis as in chart_figure().

    `divs`: the same coin's divergences on this timeframe, as (positions on `df`, saved
    signal) pairs. Each whose signal bar is not after the capture candle adds the MACD
    panel under the price panel and its A-to-B line on both, as chart_figure() draws
    them, with the pattern in violet so the two are told apart; the chart starts early
    enough to show wave A and still ends on the capture candle. None of the signal's
    levels (entry, stop, targets) is drawn. With no such divergence the chart is the
    one-panel chart with amber lines."""
    divs = [(d, sig) for d, sig in divs if d["signal_bar"] <= pat["captured_bar"]]
    start, end = pattern_span(pat, divs)
    v = df.iloc[start:end]
    x = np.arange(len(v))
    cap = pat["captured_bar"]
    bg, fg, mut, line = CHART_INK
    green, red, amber, acc = CHART_HUES
    fig = Figure(figsize=(3.9, 5.2) if narrow else (10.4, 5.4), dpi=CHART_DPI, tight_layout=True, facecolor=bg)
    ax, am = fig.subplots(2, 1, sharex=True, gridspec_kw={"height_ratios": [3, 2]}) if divs else (fig.subplots(), None)
    for a in filter(None, (ax, am)):
        a.set_facecolor(bg)
        a.tick_params(colors=mut, labelsize=10)
        a.yaxis.set_major_formatter(FuncFormatter(lambda val, _: _num(val, 6)))     # plain digits, no offset text
        for sp in a.spines.values():
            sp.set_color(line)

    right = draw_pattern(ax, pat, start, CHART_PAT if divs else amber)
    draw_candles(ax, v, x, float(np.clip(0.68 * (190 if narrow else 560) / (right - start + 2), 0.7, 5)))
    draw_touches(ax, pat, start, fg)
    if divs:
        for col, name, lw in ((acc, "macd", 1.2), (mut, "signal", 1)):
            am.plot(x, v[name].values, color=col, lw=lw)
        am.axhline(0, color=line, lw=0.8)
        for d, _ in divs:
            bull = d["side"] == "bullish"
            draw_ab(ax, d["a_p"], d["b_p"], d["a_price"], d["b_price"],
                    [_plain(px(d["a_price"])), _plain(px(d["b_price"]))], start, bull, narrow)
            draw_ab(am, d["a_m"], d["b_m"], d["a_macd"], d["b_macd"], [_num(d["a_macd"]), _num(d["b_macd"])], start, bull, narrow)
            for bar, direction in d["crosses"]:
                if start <= bar < end:
                    am.plot(bar - start, v["signal"].values[bar - start], "o", ms=4, color=green if direction > 0 else red)
        for a, frac in ((ax, 0.12), (am, 0.25)):      # room for the A / B labels, above and below
            a0, a1 = a.get_ylim()
            a.set_ylim(a0 - frac * (a1 - a0), a1 + frac * (a1 - a0))

    lvl = pat["break_level"]
    levels = [(lvl[0], green, "Up"), (lvl[1], red, "Down")] if isinstance(lvl, tuple) else [(lvl, acc, "Break")]
    if pat["stop_ref"] is not None:
        levels.append((pat["stop_ref"], red, "Stop"))
    for y, col, _ in levels:
        ax.axhline(y, color=col, lw=0.8, ls=":")
    ax.set_xlim(-1, right - start + 1)
    y0, y1 = ax.get_ylim()
    priced = [f"{lbl} {_plain(px(y))}" for y, _, lbl in levels]
    # one panel, not chart_figure's 3/5: a 10pt label is about a fifteenth of its height (a ninth with the MACD panel)
    for (y, col, lbl), txt, yl in zip(levels, priced, spread_labels([l[0] for l in levels], (y1 - y0) * (0.11 if divs else 0.07))):
        ax.text(1.01, yl, lbl if narrow else txt, color=col, fontsize=10, va="center",
                transform=ax.get_yaxis_transform())      # right of the panel, clear of the candles

    when = (df.index[cap] + pd.Timedelta(minutes=TF_CFG[tf]["minutes"]) +
            pd.Timedelta(hours=DISPLAY_TZ_OFFSET_H)).strftime("%b %d, %I:%M %p")      # the capture candle's close
    sep = "\n" if narrow else " "           # one line does not fit a phone's width
    sides = " and ".join(dict.fromkeys(d["side"] for d, _ in divs))
    head = (f"\n{base} {TF_CFG[tf]['label']} {pattern_title(pat)}," + (f"{sep}{sides} divergence A to B," if divs else "") +
            f"{sep}captured {when} PHT")
    if divs and narrow:
        title = fig.suptitle(head, fontsize=11, color=fg)      # the price panel's own title carries A and B
    else:
        title = ax.set_title(head, fontsize=11, color=fg)
    tf_pill(fig, title, tf)
    low = am or ax                           # the axis under the chart
    # on a phone a sub-cent price on the right would squeeze the panel: the prices go under the axis
    notes = ["   ·   ".join(priced)] if narrow else []
    notes += [("MACD blue, signal line grey" if narrow else "MACD line (blue) and its signal line (grey)")] if divs else []
    low.set_xlabel("\n".join(notes + ["times in PHT"]) if narrow else "   \u00b7   ".join(notes + ["times are Philippine time (PHT)"]),
                   fontsize=10, color=mut)
    ticks = np.unique(np.linspace(0, len(v) - 1, 3 if narrow else 6).round().astype(int))
    low.set_xticks(ticks)
    low.set_xticklabels([pht_tick(v.index[i]) for i in ticks])
    return fig


def render_pattern(df, pat, base, tf, narrow=False, divs=()):
    """pattern_figure() as PNG bytes."""
    buf = io.BytesIO()
    pattern_figure(df, pat, base, tf, narrow, divs).savefig(buf, format="png")
    return buf.getvalue()


def pattern_name(pat):
    """What a detection is called on the page."""
    if pat["kind"] == "flag":
        return ("Bull" if pat["side"] == "bullish" else "Bear") + " flag"
    if pat["kind"] == "triangle":
        return pat["sub"].capitalize() + " triangle"
    if pat["kind"] == "double":
        return "Double " + pat["sub"].lower()
    if pat["kind"] == "head_shoulders":
        return ("Inverse h" if pat["sub"] == "INVERSE" else "H") + "ead and shoulders"
    if pat["kind"] == "wedge":
        return pat["sub"].capitalize() + " wedge"
    return "Diagonal " + pat["kind"]


def pattern_row(df, pat, pair, exchange, tf):
    """A detection on `df` as a JSON-safe row the scan saves: what it is, and in `geom`
    its candles by bar-open time (ms, as signals store theirs), so place_pattern() can
    put it back on a frame fetched later. Context only: no stop. `now` is the
    detection's freshness fact, a break candle as its close time (break_ms)."""
    ms = lambda i: int(df.index[int(i)].timestamp() * 1000)
    cap, lvl, pole, now = pat["captured_bar"], pat["break_level"], pat["pole"], dict(pat["now"])
    if "break_bar" in now:      # the break candle's close, as `captured` is the capture candle's
        now = {"break_ms": ms(now["break_bar"]) + TF_CFG[tf]["minutes"] * 60_000}
    return {"pair": pair, "exchange": exchange, "tf": tf, "kind": pat["kind"], "sub": pat["sub"],
            "side": pat["side"], "state": pat["state"], "name": pattern_name(pat),
            "n_touches": len(pat["touches"]), "captured": ms(cap) + TF_CFG[tf]["minutes"] * 60_000,
            "now": {k: (int(v) if k in ("break_ms", "bars") else float(v)) for k, v in now.items()},
            "geom": {"lines": [[ms(a), float(p), ms(b), float(q)] for a, p, b, q in pat["lines"]],
                     "anchors": [ms(a) for a in pat["anchors"]],
                     "touches": [[ms(b), float(p)] for b, p in pat["touches"]],
                     "pole": [ms(pole[0]), float(pole[1]), ms(pole[2]), float(pole[3])] if pole else None,
                     "break_level": [float(x) for x in lvl] if isinstance(lvl, tuple) else float(lvl), "at": ms(cap)}}


def place_pattern(df, row):
    """A saved pattern_row() as a detect_patterns() detection on `df`, found by TIME like
    place_signal(). stop_ref is None: the chart shows context, not a trade. A candle the
    frame no longer has raises ChartError."""
    g = row["geom"]

    def at(t):
        i = int(df.index.get_indexer([pd.Timestamp(t, unit="ms")])[0])
        if i < 0:
            raise ChartError("This pattern's candles are no longer in the chart's range. Scan again.")
        return i

    lvl, pole = g["break_level"], g["pole"]
    return {"kind": row["kind"], "side": row["side"], "state": row["state"], "sub": row["sub"],
            "lines": [(at(a), p, at(b), q) for a, p, b, q in g["lines"]],
            "anchors": tuple(at(t) for t in g["anchors"]),
            "touches": [(at(b), p) for b, p in g["touches"]],
            "pole": (at(pole[0]), pole[1], at(pole[2]), pole[3]) if pole else None,
            "break_level": tuple(lvl) if isinstance(lvl, list) else lvl,     # pattern_figure tests for a tuple
            "stop_ref": None, "captured_bar": at(g["at"])}


CHART_CONTEXT = 70      # bars shown before wave A, or before a pattern's first touch, when an interactive chart opens


def first_bar(pat):
    """Where a detection starts: a flag's pole, else the earliest touch."""
    return pat["pole"][0] if pat["kind"] == "flag" else pat["touches"][0][0]


def pattern_data(pat):
    """A detection as JSON for the interactive chart, positions as bars of the frame. Each line is
    [from bar, price, solid to, price, dashed to, price] as draw_pattern() draws it, but cut to
    whole bars: a point between two bars has no time to sit on."""
    apex = apex_bar(pat["lines"]) if len(pat["lines"]) == 2 else np.inf
    lines = []
    for a, p, b, q in pat["lines"]:
        at = lambda bar: p + (q - p) / (b - a) * (bar - a)
        solid, dash = (int(min(x, apex)) for x in (b, b + 8))
        lines.append([a, p, solid, at(solid), dash, at(dash)])
    return {"title": pattern_title(pat), "lines": lines, "touches": pat["touches"], "pole": pat["pole"]}


def pattern_levels(pat):
    lvl = pat["break_level"]
    return [["up", "Up", lvl[0]], ["down", "Down", lvl[1]]] if isinstance(lvl, tuple) else [["break", "Break", lvl]]


def chart_data(df, forming, end, first, levels, divs, pat=None, leg=None):
    """What the interactive chart draws, for a divergence and for a pattern: every candle of the frame
    as [open time in UTC seconds, open, high, low, close, MACD, signal line], and the overlays by bar
    position. `end` is the signal or capture bar, `first` the bar the setup starts on, `divs` the
    place_signal() positions to mark, `leg` a [bar, price] the leg-low line starts from."""
    six = lambda col: [float(f"{v:.6g}") for v in df[col]]
    ohlc = [df[k].astype(float).tolist() for k in ("open", "high", "low", "close")]
    return {"bars": [list(b) for b in zip([int(t.timestamp()) for t in df.index], *ohlc, six("macd"), six("signal"))],
            "step": int((df.index[-1] - df.index[-2]).total_seconds()), "forming": bool(forming),
            "end": end, "from": max(0, first - CHART_CONTEXT), "levels": levels, "leg": leg,
            "divs": [{"side": d["side"], "price": [[d["a_p"], d["a_price"]], [d["b_p"], d["b_price"]]],
                      "macd": [[d["a_m"], d["a_macd"]], [d["b_m"], d["b_macd"]]], "crosses": d["crosses"]} for d in divs],
            "pattern": pattern_data(pat) if pat else None}


def chart_facts(df, d, sig, forming, as_of_ms):
    """What price has done since the signal bar, from the frame a Now chart is
    drawn from. R is measured from the entry reference, like the chart's lines.

    The top-level numbers include the last candle whether or not it has closed;
    `closed` holds the same facts for completed bars only, and `forming` /
    `stop_on_live` say when the difference is the candle still open."""
    bull = sig["side"] == "bullish"
    k = 1 if bull else -1
    entry, stop = sig["entry_ref_price"], sig["stop_price"]
    risk = abs(sig["targets"]["1r"] - entry)
    after = df.iloc[d["signal_bar"] + 1:]
    last = float(df["close"].iloc[-1])

    def since(fr):
        if not len(fr):
            return {"bars": 0, "high": None, "low": None, "stop_touched": False, "stop_ms": None, "best_r": 0.0}
        hi, lo = float(fr["high"].max()), float(fr["low"].min())
        hit = fr.index[(fr["low"] <= stop) if bull else (fr["high"] >= stop)]
        best = ((hi - entry) if bull else (entry - lo)) / risk if risk > 0 else 0.0
        return {"bars": len(fr), "high": px(hi), "low": px(lo), "stop_touched": bool(len(hit)),
                "stop_ms": int(hit[0].timestamp() * 1000) if len(hit) else None,
                "best_r": round(max(0.0, best), 2)}

    whole, closed = since(after), since(after.iloc[:-1] if forming else after)
    return {"as_of_ms": as_of_ms, "forming": bool(forming), "last": px(last),
            "chg_pct": round((last / sig["signal_price"] - 1) * 100, 2) if len(after) else 0.0,
            "chg_r": round(k * (last - entry) / risk, 2) if len(after) and risk > 0 else 0.0,
            "high": whole["high"], "low": whole["low"], "stop_touched": whole["stop_touched"],
            "stop_ms": whole["stop_ms"], "stop_on_live": whole["stop_touched"] and not closed["stop_touched"],
            "best_r": whole["best_r"], "bars_since": closed["bars"], "closed": closed}


# Candles for charts are fetched when a chart is asked for, never during a scan.
FRAME_TTL_S = 60            # opening a row, switching views, enlarging and the facts share one fetch
_frames = {}                # (exchange, pair, timeframe) -> (monotonic time, frame with indicators, forming, as-of ms)
_frame_lock = threading.Lock()
_chart_venues = {}          # exchange id -> (ccxt exchange, RateLimiter), built on first use


def _cfg(tf):
    """Bars, minutes and label of a chart timeframe; 15m is only asked for by /m15, so not in TF_CFG."""
    return TF_CFG[tf] if tf in TF_CFG else {"bars": LTF_BARS_15M, "minutes": 15, "label": "15m"}


def _fetch_frame(exid, pair, tf):
    """Raw candles for one pair and timeframe, the still-open one included,
    as deep as the scan reads so MACD has settled. Raises ChartError."""
    what = f"{pair} {_cfg(tf)['label']} candles"
    try:
        if exid not in _chart_venues:
            _chart_venues[exid] = (make_exchange(exid, rate_limit=False), RateLimiter(SPEED["safe"]["rps"][exid]))
        ex, limiter = _chart_venues[exid]
        raw = fetch_df_deep(ex, limiter, pair, tf, _cfg(tf)["bars"])
    except Exception as e:
        raise ChartError(f"{str(exid).upper()} could not be asked for {what}: {e}") from None
    if raw is None or raw.empty:
        raise ChartError(f"{exid.upper()} did not return {what}. Check the connection and try again.")
    return raw


def fresh_frame(exid, pair, tf, refresh=False):
    """(candles with indicators, last candle still forming?, fetched-at ms) for
    a chart, fetched now or reused if fetched under FRAME_TTL_S ago; `refresh`
    always fetches. One fetch at a time: an image and its facts ask together."""
    key = (exid, pair, tf)
    with _frame_lock:
        hit = _frames.get(key)
        if hit and not refresh and time.monotonic() - hit[0] < FRAME_TTL_S:
            return hit[1:]
        raw = _fetch_frame(exid, pair, tf)
        forming = len(drop_forming_candle(raw, _cfg(tf)["minutes"])) < len(raw)
        out = (with_indicators(raw), forming, int(time.time() * 1000))
        for old in [k for k, v in _frames.items() if time.monotonic() - v[0] > 10 * FRAME_TTL_S]:
            del _frames[old]
        _frames[key] = (time.monotonic(),) + out
        return out


# ── Backtest ───────────────────────────────────────────────────────────────────
BT_BARS, BT_HTF_BARS_1D = 1500, 300     # deeper than the live scan, so the replay after MIN_HISTORY is long
BT_SLIP, BT_FEE = 0.0005, 0.001          # slippage against the entry; round-trip fee, both of price
BT_TIME_EXIT = {"4h": 30, "1h": 48}      # bars after entry, then out at the close
BT_IN_SAMPLE = 0.7                       # first 70% of each frame's replayed bars
BT_MIN_N = 30                            # fewer trades than this is "insufficient"
BT_MIN_RISK = 0.005                      # R is never smaller than this share of the entry price


def trade_result(df, i, side, entry, stop, target, max_bars):
    """One exit policy for a trade entered at the close of bar i: +target R at
    the target, -1R at the stop (checked first when one bar touches both), or
    the close max_bars later marked to market. The round-trip fee is taken off
    in R. None when the history ends before any of the three."""
    k = 1 if side == "bullish" else -1
    risk = max((entry - stop) * k, entry * BT_MIN_RISK)
    hi, lo, cl = df["high"].values, df["low"].values, df["close"].values
    mae = 0.0
    for j in range(i + 1, min(i + max_bars + 1, len(df))):
        worst, best = (lo[j], hi[j]) if k > 0 else (hi[j], lo[j])
        mae = max(mae, (entry - worst) * k / risk)
        if (worst - stop) * k <= 0:
            r = -1
        elif (best - entry) * k >= target * risk:
            r = target
        elif j - i == max_bars:
            r = (cl[j] - entry) * k / risk
        else:
            continue
        return {"r": round(float(r - entry * BT_FEE / risk), 3), "bars": j - i,
                "mae_r": round(float(mae), 2)}
    return None


def backtest_pair(df, tf, rules, htf=None, btc=None):
    """Replay one pair bar by bar. Bar i sees df.iloc[:i + 1] and nothing else.

    A signal is taken the first time the detector reports it, at that bar's
    close. Not replayed: open interest (no bar-by-bar history), so that
    component leaves the score's denominator, and the lower-timeframe trigger.

    The first replayed bar is the first one the live scan would analyse
    (MIN_HISTORY completed bars). The last is BT_TIME_EXIT bars before the
    end, so every trade taken resolves under all three exits: a later entry
    would only be kept when it hit the stop or a target early.
    """
    cfg, seen, trades = TF_CFG[tf], set(), []
    close = df["close"].values
    first, last = MIN_HISTORY - 1, len(df) - 1 - BT_TIME_EXIT[tf]
    cut = first + BT_IN_SAMPLE * (last + 1 - first)
    for i in range(first, last + 1):
        view = df.iloc[:i + 1]
        for side in ("bullish", "bearish"):
            k = 1 if side == "bullish" else -1
            for d in detect_wave_divergence(view, side, rules):
                key = (side, d["b_m"])
                if d["signal_bar"] <= i - WHIP_BARS or key in seen:
                    continue                       # old news, or already taken
                seen.add(key)
                sig = _mk(view, d, cfg)
                entry, stop = float(close[i]) * (1 + k * BT_SLIP), sig["stop_price"]
                if (entry - stop) * k <= 0:
                    continue                       # already through the stop when first seen
                # Graded as of the signal bar's close, exactly like add_context.
                close_ts = pd.Timestamp(sig["signal_close_ms"], unit="ms")
                state = btc_state_at(btc, close_ts)
                score, grade, _ = score_signal(sig, htf_agrees(htf, close_ts, cfg["htf_minutes"], side),
                                               btc_state=state)
                res = {n: trade_result(df, i, side, entry, stop, n, BT_TIME_EXIT[tf]) for n in (1, 2, 3)}
                trades.append(dict(
                    {f"r{n}": o and o["r"] for n, o in res.items()},
                    bars=res[2] and res[2]["bars"], mae_r=res[2] and res[2]["mae_r"],
                    tf=tf, side=side, entry=entry, in_sample=i < cut,
                    score=score, grade=grade, time=str(view.index[-1]),
                    regime=regime_tag(side, sig["above_ema200"], state)))
    return trades


def group_stats(trades):
    """Statistics over the trades resolved under the 2R policy (they are then
    resolved under 1R too). Below BT_MIN_N only the count is returned."""
    ts = sorted((t for t in trades if t["r2"] is not None), key=lambda t: t["time"])
    if len(ts) < BT_MIN_N:
        return {"n": len(ts)}
    r1, r2 = [t["r1"] for t in ts], [t["r2"] for t in ts]
    loss = -sum(r for r in r2 if r < 0)
    streak = run = 0
    for r in r2:
        run = run + 1 if r <= 0 else 0
        streak = max(streak, run)
    return {"n": len(ts),
            "win1": round(100 * sum(r > 0 for r in r1) / len(ts), 1),
            "win2": round(100 * sum(r > 0 for r in r2) / len(ts), 1),
            "exp1": round(statistics.mean(r1), 2), "exp2": round(statistics.mean(r2), 2),
            "pf": round(sum(r for r in r2 if r > 0) / loss, 2) if loss else float("inf"),
            "bars": statistics.median(t["bars"] for t in ts),
            "mae": round(statistics.mean(t["mae_r"] for t in ts), 2), "streak": streak}


def tune_cutoff(trades):
    """Grade A cutoff on the 2R policy: the lowest in-sample score whose trades
    at or above it number BT_MIN_N+ with expectancy >= +0.3R, kept only if the
    out-of-sample trades at that cutoff earn > 0 and at least half as much.
    Returns (cutoff or None, the sentence to print)."""
    done = [t for t in trades if t["r2"] is not None]
    ins = [t for t in done if t["in_sample"]]
    for c in sorted({int(t["score"]) for t in ins}):
        a = [t["r2"] for t in ins if t["score"] >= c]
        if len(a) >= BT_MIN_N and statistics.mean(a) >= 0.3:
            break
    else:
        return None, (f"Grade cutoffs: {GRADE_A} / {GRADE_B} kept - no in-sample score has "
                      f"{BT_MIN_N}+ trades at or above it with expectancy >= +0.3R at 2R.")
    ea = statistics.mean(a)
    b = [t["r2"] for t in done if not t["in_sample"] and t["score"] >= c]
    eb = statistics.mean(b) if b else None
    seen = (f"in-sample n={len(a)} {ea:+.2f}R, out-of-sample n={len(b)} "
            + (f"{eb:+.2f}R" if b else "no trades"))
    if b and eb > 0 and eb >= ea / 2:
        return c, (f"Grade cutoffs: recommend grade A at score >= {c} ({seen}). "
                   f"GRADE_A is not changed by the backtest.")
    return None, (f"Grade cutoffs: {GRADE_A} / {GRADE_B} kept - score >= {c} qualified in-sample "
                  f"but did not hold out of sample ({seen}; needs > 0 and >= half the in-sample value).")


def run_backtest(exid="binance", n_pairs=30, symbols=(), strictness="balanced"):
    """Fetch the scan's own history for the most liquid pairs and print the
    statistics per timeframe x grade x regime, in-sample next to out-of-sample,
    then the grade cutoff check and the known gaps."""
    rules = STRICTNESS[strictness]
    ex = make_exchange(exid)
    mkts = ex.load_markets()
    limiter = RateLimiter(SPEED["safe"]["rps"][exid])
    perps = usdt_perps(mkts)
    if symbols:
        pairs = [s for s in perps if s.split("/")[0] in symbols]
        if not pairs:
            print(f"No matching USDT perps on {exid.upper()}.")
            return
    else:
        tickers = ex.fetch_tickers()
        pairs = sorted(perps, key=lambda s: usd_volume(tickers.get(s)) or 0, reverse=True)[:n_pairs]

    def load(sym, tf, bars, minutes):
        df = drop_forming_candle(fetch_df_deep(ex, limiter, sym, tf, bars), minutes)
        return with_indicators(df) if df is not None and len(df) >= 80 else None

    btc = fetch_btc(ex, limiter, BT_BARS)
    trades = []
    for n, sym in enumerate(pairs, 1):
        d4 = load(sym, "4h", BT_BARS, 240)
        d1h = load(sym, "1h", BT_BARS, 60)
        d1d = load(sym, "1d", BT_HTF_BARS_1D, 1440)
        got = (backtest_pair(d4, "4h", rules, d1d, btc) if d4 is not None else []) + \
              (backtest_pair(d1h, "1h", rules, d4, btc) if d1h is not None else [])
        trades += got
        print(f"[{n}/{len(pairs)}] {sym}: {len(got)} signal(s)")

    def half(s):
        if "pf" not in s:
            return f"{s['n']:>4}  insufficient".ljust(55)
        return (f"{s['n']:>4}{s['win1']:>7.1f}{s['win2']:>7.1f}{s['exp1']:>+7.2f}{s['exp2']:>+7.2f}"
                f"{s['pf']:>6.2f}{s['bars']:>6.1f}{s['mae']:>6.2f}{s['streak']:>5}")

    cols = f"{'n':>4}{'win1R':>7}{'win2R':>7}{'exp1R':>7}{'exp2R':>7}{'PF':>6}{'bars':>6}{'MAE':>6}{'lose':>5}"
    print(f"\nREG_DIV, {len(trades)} signals on {len(pairs)} pairs ({exid.upper()}, {strictness})")
    for tf in ("4h", "1h"):
        ts = [t for t in trades if t["tf"] == tf]
        groups = [("ALL", ts)] + [(f"{g} {r}", [t for t in ts if (t["grade"], t["regime"]) == (g, r)])
                                  for g, r in sorted({(t["grade"], t["regime"]) for t in ts})]
        print(f"\n{TF_CFG[tf]['label']:<18}{'in-sample (first 70%)':<55} | out-of-sample (last 30%)")
        print(f"{'grade regime':<18}{cols:<55} | {cols}")
        for label, g in groups:
            print(f"{label:<18}{half(group_stats([t for t in g if t['in_sample']]))} | "
                  f"{half(group_stats([t for t in g if not t['in_sample']]))}")
    print()
    for tf in ("4h", "1h"):        # per timeframe: their in / out-of-sample windows are different dates
        print(f"{TF_CFG[tf]['label']} {tune_cutoff([t for t in trades if t['tf'] == tf])[1]}")
    print(f"""
n = trades resolved under the 2R exit. winNR / expNR = share above zero and average R after
fees when exiting at the stop, at N x risk, or at the close {BT_TIME_EXIT['4h']} bars (4H) /
{BT_TIME_EXIT['1h']} bars (1H) later. PF, bars (median to outcome), MAE (average, in R) and lose
(longest losing streak, by time) use the 2R exit. Entry: the close of the bar the signal first
appears on, {BT_SLIP:.2%} slippage against the trade; fees {BT_FEE:.2%} of price round trip, in R.
A bar touching both the stop and the target counts as the stop. Fewer than {BT_MIN_N} -> insufficient.
Replay: {BT_BARS} bars per timeframe, from the {MIN_HISTORY}th (the live minimum) to {BT_TIME_EXIT['4h']} (4H) /
{BT_TIME_EXIT['1h']} (1H) bars before the end, so every trade resolves under all three exits.

Known gaps: open interest is not replayed (no bar-by-bar history), so that component is dropped
and the score rescaled, as live does when OI is missing. The lower-timeframe triggers are not
replayed, and neither are the scan's pair filters: the weekly volume floor, the 4H ATR% range
and the spread / OI thin-coin filters (pairs are the most liquid now). Funding is not replayed.""")


def building_replay(df, min_weekly=BUILDING_MIN_WEEKLY_VOL):
    """Replay the movers rules on completed daily bars. Day i is classified once,
    from df.iloc[:i + 1] only. A quiet day (not a mover) that passes the weekly
    volume gate is kept with its BUILDING tag, if any, and whether day i + 1 was a
    mover and a strong mover (volume spike and range expansion together)."""
    close = df["close"].values.astype(float)
    days = {}
    for i in range(MOVER_LOOKBACK_D + 1, len(df)):
        view = df.iloc[:i + 1]
        a = analyse_mover(view, close[i])
        q, flags, _ = classify_mover(a)
        # shortcut: candle volume is read as coins, true on Binance and Bybit only; scale by contractSize to add OKX
        gate = float((view["volume"] * view["close"]).iloc[-7:].sum()) >= min_weekly
        days[i] = (q, flags, classify_mover(a, thin=True)[0], gate)
    return [{"time": df.index[i], "flag": flags[-1] if is_building(flags) else None,
             "mover1": days[i + 1][0], "strong1": days[i + 1][2]}
            for i, (q, flags, _, gate) in days.items() if gate and not q and i + 1 in days]


def building_stats(records):
    """Share of records followed by a mover / strong mover day, in %. Below
    BT_MIN_N only the count is returned."""
    n = len(records)
    if n < BT_MIN_N:
        return {"n": n}
    return {"n": n, "mover1": round(100 * sum(r["mover1"] for r in records) / n, 1),
            "strong1": round(100 * sum(r["strong1"] for r in records) / n, 1)}


def run_building_backtest(exid="binance", n_pairs=150, symbols=()):
    """Replay the movers rules day by day on the most liquid pairs and print how
    often quiet, BUILDING and BUILDING AT HIGHS days are followed by a mover day,
    earlier 70% of dates next to the later 30%."""
    if exid == "okx":
        print("--backtest-building runs on Binance and Bybit only: OKX candle volume is in contracts, not coins.")
        return
    ex = make_exchange(exid)
    mkts = ex.load_markets()
    limiter = RateLimiter(SPEED["safe"]["rps"][exid])
    perps = usdt_perps(mkts)
    if symbols:
        pairs = [s for s in perps if s.split("/")[0] in symbols]
        if not pairs:
            print(f"No matching USDT perps on {exid.upper()}.")
            return
    else:
        tickers = ex.fetch_tickers()
        pairs = sorted(perps, key=lambda s: usd_volume(tickers.get(s)) or 0, reverse=True)[:n_pairs]

    recs = []
    for n, sym in enumerate(pairs, 1):
        df = drop_forming_candle(fetch_df_deep(ex, limiter, sym, "1d", 1000), 1440)
        got = building_replay(df) if df is not None and len(df) >= MOVER_LOOKBACK_D + 3 else []
        recs += got
        # Some tickers have non-ASCII names; a redirected Windows console cannot print them.
        print(f"[{n}/{len(pairs)}] {sym.encode('ascii', 'replace').decode()}: {len(got)} day(s)")
    if not recs:
        print("No quiet days to measure.")
        return

    cut = pd.Series([r["time"] for r in recs]).quantile(BT_IN_SAMPLE)   # 70% of quiet-day records, not of dates

    def half(rs):
        s = building_stats(rs)
        if "mover1" not in s:
            return f"{s['n']:>7}  insufficient".ljust(50)
        return f"{s['n']:>7}{s['mover1']:>18.1f}{s['strong1']:>25.1f}"

    cols = f"{'n':>7}{'mover next day %':>18}{'strong mover next day %':>25}"
    print(f"\nBUILDING, {len(recs)} quiet days on {len(pairs)} pairs ({exid.upper()}), split at {cut:%Y-%m-%d}")
    print(f"{'':<24}{'earlier 70% of quiet days':<50} | later 30% of quiet days")
    print(f"{'flag on day D':<24}{cols:<50} | {cols}")
    for label, keep in (("All quiet days", lambda r: True),
                        ("BUILDING (either tag)", lambda r: r["flag"] is not None),
                        ("BUILDING AT HIGHS", lambda r: r["flag"] == "BUILDING AT HIGHS")):
        g = [r for r in recs if keep(r)]
        print(f"{label:<24}{half([r for r in g if r['time'] < cut])} | "
              f"{half([r for r in g if r['time'] >= cut])}")
    print(f"""
A quiet day is a completed daily bar that passes the ${BUILDING_MIN_WEEKLY_VOL / 1e6:.0f}M / 7-day volume gate and is not
a mover. Mover next day = day D+1 qualifies on the Movers tab rules; strong = volume spike
and range expansion on D+1 together. BUILDING: 3-day volume >= {MOVER_BUILD_MULT}x the {MOVER_LOOKBACK_D}-day average;
AT HIGHS: also in the top {100 - MOVER_BUILD_POS}% of the {MOVER_LOOKBACK_D}-day range. Fewer than {BT_MIN_N} -> insufficient.

Known gaps: only coins liquid today (survivorship), the scan's thin-coin filters are not
replayed, and no direction is measured.""")


def min_risk_stop(entry, stop, k):
    """The stop moved out, if needed, to BT_MIN_RISK of the entry away (k = 1 long, -1 short),
    so the stop a replayed trade exits at is the one its R is measured from."""
    return min(stop, entry * (1 - BT_MIN_RISK)) if k > 0 else max(stop, entry * (1 + BT_MIN_RISK))


def trade_cost(entry, stop, k):
    """For a stop from min_risk_stop(): risk_pct, entry to stop as % of the entry, and fee_r,
    the fee trade_result() takes off, in R."""
    risk = (entry - stop) * k
    return {"risk_pct": 100 * risk / entry, "fee_r": entry * BT_FEE / risk}


def resolution(df, i, pat, max_bars, rules=PATTERN):
    """For a forming pattern captured at bar i: the first close within max_bars beyond a line
    (extended at its slope) by more than touch_atr x ATR. "up", "down" or "neither"; "neither"
    too once the lines meet (a triangle's apex), past which upper and lower have swapped. A one-line
    pattern (a double, head and shoulders) goes its expected way on a close beyond its neckline by
    that much, the other way on a close beyond its stop_ref."""
    close, atr = df["close"].values, df["atr"].values
    if len(pat["lines"]) == 1:
        (a, p, b, q), = pat["lines"]
        s = 1 if pat["side"] == "bullish" else -1
        for j in range(i + 1, min(i + max_bars + 1, len(df))):
            if s * (close[j] - (p + (q - p) / (b - a) * (j - a))) > rules["touch_atr"] * atr[j]:
                return "up" if s > 0 else "down"
            if s * (close[j] - pat["stop_ref"]) < 0:
                return "down" if s > 0 else "up"
        return "neither"
    (a1, p1, b1, q1), (a2, p2, b2, q2) = pat["lines"]          # upper line, then lower
    apex = apex_bar(pat["lines"])
    for j in range(i + 1, min(i + max_bars + 1, len(df))):
        if j >= apex:
            return "neither"
        tol = rules["touch_atr"] * atr[j]
        if close[j] - (p1 + (q1 - p1) / (b1 - a1) * (j - a1)) > tol:
            return "up"
        if (p2 + (q2 - p2) / (b2 - a2) * (j - a2)) - close[j] > tol:
            return "down"
    return "neither"


def pattern_replay(df, tf, rules=PATTERN):
    """Replay bar by bar from MIN_HISTORY - 1 to BT_TIME_EXIT[tf] bars before the end.
    One record per pattern, the first bar it appears in a state."""
    hi, lo = swing_points(df, rules["pivot"])
    fhi, flo = swing_points(df, rules["flag_pivot"])
    piv = {"hi": hi, "lo": lo, "fhi": fhi, "flo": flo}   # whole frame: the detector uses only those confirmed by bar i
    close, wait = df["close"].values, BT_TIME_EXIT[tf]
    seen, recs = {}, []                                  # (kind, side, state) -> [(anchors, touch bars)]
    for i in range(MIN_HISTORY - 1, len(df) - wait):
        for p in detect_patterns(df.iloc[:i + 1], rules, piv):
            key, bars = (p["kind"], p["side"], p["state"]), {b for b, _ in p["touches"]}
            if any(anc == p["anchors"] or bars & tb for anc, tb in seen.get(key, ())):
                continue                                 # the same structure, already recorded
            seen.setdefault(key, []).append((p["anchors"], bars))
            res, cost = {n: None for n in (1, 2)}, {"risk_pct": None, "fee_r": None}
            if p["side"]:
                k = 1 if p["side"] == "bullish" else -1
                entry = float(close[i]) * (1 + k * BT_SLIP)
                stop = min_risk_stop(entry, p["stop_ref"], k)
                res = {n: trade_result(df, i, p["side"], entry, stop, n, wait) for n in (1, 2)}
                cost = trade_cost(entry, stop, k)
            recs.append({"kind": p["kind"], "side": p["side"], "state": p["state"], "sub": p["sub"],
                         "tf": tf, "bar": i, "time": df.index[i], "r1": res[1] and res[1]["r"],
                         "r2": res[2] and res[2]["r"], **cost,
                         "resolved": resolution(df, i, p, wait, rules) if p["state"] == "forming" else None, "pat": p})
    return recs


def baseline_replay(df, tf, every=20):
    """The same trade test entered long and short on every 20th replayed bar with a 1 x ATR stop."""
    close, atr, wait = df["close"].values, df["atr"].values, BT_TIME_EXIT[tf]
    recs = []
    for i in range(MIN_HISTORY - 1, len(df) - wait, every):
        for side, k in (("bullish", 1), ("bearish", -1)):
            entry = float(close[i]) * (1 + k * BT_SLIP)
            stop = min_risk_stop(entry, float(close[i] - k * atr[i]), k)
            res = {n: trade_result(df, i, side, entry, stop, n, wait) for n in (1, 2)}
            recs.append({"kind": "baseline", "state": "every 20th bar", "side": side, "tf": tf,
                         "time": df.index[i], "r1": res[1] and res[1]["r"], "r2": res[2] and res[2]["r"],
                         **trade_cost(entry, stop, k)})
    return recs


def pattern_stats(records):
    """{"n"} below BT_MIN_N resolved trades, else n, win1, win2 (% of trades above zero),
    exp1, exp2 (mean R), gross2 (mean R at 2R before fees) and risk (mean stop distance,
    % of price), over records whose r2 is not None."""
    ts = [r for r in records if r["r2"] is not None]
    if len(ts) < BT_MIN_N:
        return {"n": len(ts)}
    r1, r2 = [t["r1"] for t in ts], [t["r2"] for t in ts]
    return {"n": len(ts), "win1": round(100 * sum(r > 0 for r in r1) / len(ts), 1),
            "win2": round(100 * sum(r > 0 for r in r2) / len(ts), 1),
            "exp1": round(statistics.mean(r1), 2), "exp2": round(statistics.mean(r2), 2),
            "gross2": round(statistics.mean(t["r2"] + t["fee_r"] for t in ts), 2),
            "risk": round(statistics.mean(t["risk_pct"] for t in ts), 2)}


def sample_name(rec, n, pair, tf):
    """File name of a sample chart, ASCII only (some bases are not), no spaces: kind, sub
    (triangles), state, side ("noside" for a forming triangle), n, base, timeframe."""
    base = pair.split("/")[0].encode("ascii", "replace").decode().replace("?", "_")
    sub = f"_{rec['sub'].lower()}" if rec["sub"] else ""
    return f"{rec['kind']}{sub}_{rec['state']}_{rec['side'] or 'noside'}_{n}_{base}_{tf}.png".replace(" ", "-")


def pattern_label(r):
    """A table row's name in plain words, e.g. "bull flag, broke out"."""
    if r["kind"] == "baseline":
        return f"random entry, {'long' if r['side'] == 'bullish' else 'short'}"
    if r["kind"] in ("flag", "double", "head_shoulders", "wedge"):     # the name says the side
        return f"{pattern_name(r).lower()}, {r['state']}"
    name = f"{str(r['sub']).lower()} triangle" if r["kind"] == "triangle" else f"{r['kind']} line"
    return f"{name}, {r['state']}" + (f", {'long' if r['side'] == 'bullish' else 'short'}" if r["side"] else "")


def run_pattern_backtest(exid="binance", n_pairs=150, symbols=(), samples=0, skip=0, out_dir="pattern_samples"):
    """Replay the pattern rules bar by bar on the most liquid pairs and print, per
    pattern and state, the trade results next to a random-entry baseline, earlier
    70% of records beside the later 30%. samples > 0 also writes example charts."""
    ex = make_exchange(exid)
    mkts = ex.load_markets()
    limiter = RateLimiter(SPEED["safe"]["rps"][exid])
    perps = usdt_perps(mkts)
    if symbols:
        pairs = [s for s in perps if s.split("/")[0] in symbols]
        if not pairs:
            print(f"No matching USDT perps on {exid.upper()}.")
            return
    else:
        tickers = ex.fetch_tickers()
        pairs = sorted(perps, key=lambda s: usd_volume(tickers.get(s)) or 0, reverse=True)[skip:skip + n_pairs]

    recs, base, frames = [], [], {}
    for n, sym in enumerate(pairs, 1):
        got, fetched = 0, 0
        for tf, minutes in (("4h", 240), ("1h", 60)):
            df = drop_forming_candle(fetch_df_deep(ex, limiter, sym, tf, BT_BARS), minutes)
            if df is None or len(df) < 80:
                continue
            fetched += 1
            df = with_indicators(df).iloc[-BT_BARS:]     # Binance pages give ~2000 bars; ATR settled on all of them
            rs = pattern_replay(df, tf)
            for r in rs:
                r["pair"] = sym
            recs += rs
            base += baseline_replay(df, tf)
            got += len(rs)
            if samples:
                frames[sym, tf] = df                   # shortcut: every frame is kept; ~50 MB at 150 pairs
        print(f"[{n}/{len(pairs)}] {sym.encode('ascii', 'replace').decode()}: "
              + (f"{got} pattern(s)" if fetched else "skipped (no data)"))

    W = 57                                               # width of one half of the main table

    def half(rs):
        s = pattern_stats(rs)
        if "exp2" not in s:
            return f"{s['n']:>5}  insufficient".ljust(W)
        return (f"{s['n']:>5}{s['win1']:>8.1f}{s['win2']:>8.1f}{s['exp1']:>+9.2f}{s['exp2']:>+9.2f}"
                f"{s['gross2']:>+10.2f}{s['risk']:>7.2f}").ljust(W)

    def shares(rs, ways):
        if len(rs) < BT_MIN_N:
            return f"{len(rs):>5}  insufficient".ljust(41)
        return f"{len(rs):>5}" + "".join(f"{100 * sum(r['resolved'] == w for r in rs) / len(rs):>12.1f}" for w in ways)

    row = lambda r: (r["kind"], r["sub"] or "", r["state"], r["side"] or "")     # one table row
    cols = f"{'n':>5}{'win1R%':>8}{'win2R%':>8}{'avg1R':>9}{'avg2R':>9}{'nofee2R':>10}{'stop%':>7}"
    print(f"\nCHART PATTERNS, {len(recs)} patterns on {len(pairs)} pairs ({exid.upper()})")
    for tf in ("4h", "1h"):
        ps, bs = [r for r in recs if r["tf"] == tf], [r for r in base if r["tf"] == tf]
        times = [r["time"] for r in ps] or [r["time"] for r in bs]
        if not times:
            continue
        cut = pd.Series(times).quantile(BT_IN_SAMPLE)    # 70% of pattern records, not of dates
        early = lambda g: [r for r in g if r["time"] < cut]
        late = lambda g: [r for r in g if r["time"] >= cut]
        groups = {}
        for r in ps:
            groups.setdefault(row(r), []).append(r)
        print(f"\n{TF_CFG[tf]['label']}, split at {cut:%Y-%m-%d %H:%M}")
        print(f"{'':<42}{'earlier 70% of patterns':<{W}} | later 30% of patterns")
        print(f"{'pattern, state':<42}{cols:<{W}} | {cols}")
        for side in ("bullish", "bearish"):
            g = [r for r in bs if r["side"] == side]
            print(f"{pattern_label(g[0]) if g else '':<42}{half(early(g))} | {half(late(g))}")
        for key in sorted(groups):
            g = groups[key]
            if g[0]["side"] is None:
                print(f"{pattern_label(g[0]):<42}{'no trade: see where it went below':<{W}} | ")
            else:
                print(f"{pattern_label(g[0]):<42}{half(early(g))} | {half(late(g))}")
        head = None
        for key in (k for k in sorted(groups) if k[2] == "forming"):
            g = groups[key]
            names = ("expected", "other way", "neither") if key[3] else ("up", "down", "neither")   # a triangle has no side
            if key[0] != head:
                head = key[0]
                rcols = f"{'n':>5}" + "".join(f"{c + ' %':>12}" for c in names)
                title = {"head_shoulders": "H&S"}.get(key[0], key[0] + "s")    # fits the 42-wide column
                print(f"\n{'forming ' + title + ': where price went next':<42}{rcols:<42} | {rcols}")
            ways = ("down", "up", "neither") if key[3] == "bearish" else ("up", "down", "neither")
            print(f"{pattern_label(g[0]):<42}{shares(early(g), ways):<42} | {shares(late(g), ways)}")
    print(f"""
Each row is one pattern in one state. A pattern is counted once, on the first candle it
appears in that state (the same lines seen again on later candles are not counted again).
Rows can share candles (a triangle's top line with three touches is also a diagonal resistance),
so rows must not be added together.
A diagonal line can appear once in each of its states: near the line (the close within {PATTERN['watch_atr']} ATR of it,
on its unbroken side), at the line (within {PATTERN['near_atr']} ATR) and broke out. Near the line and at the line
are traded alike: short under a resistance line, long over a support line, stop {PATTERN['near_atr']} ATR beyond it.
n = trades that finished. win1R% / win2R% = share of trades that ended above zero, and
avg1R / avg2R = average result in R (R = the distance from entry to the stop actually used), when
taking profit at 1 x or 2 x that distance, after fees. nofee2R = avg2R before fees. stop% = how far
the stop was from the entry on average, as % of price. Entry: the close of the candle the pattern appears on,
{BT_SLIP:.2%} slippage against the trade; stop: the pattern's own stop, but a stop closer than
{BT_MIN_RISK:.1%} of price is moved out to {BT_MIN_RISK:.1%}, for patterns and random entries alike; fees {BT_FEE:.2%} of price round trip,
in R; a trade still open {BT_TIME_EXIT['4h']} candles (4H) / {BT_TIME_EXIT['1h']} candles (1H) later is closed at that
candle's close. A candle touching both the stop and the target counts as the stop. Fewer than
{BT_MIN_N} finished trades -> insufficient.
Random entry rows: the same trade test entered long and short on every 20th candle with a stop
1 ATR away. A pattern is worth having only if it beats the random entry on the same side, and
not merely zero: a row near the random entry's numbers is a coin toss. Fees weigh more on a tight
stop (they are the same share of price, so more R when R is small), so to judge whether a pattern
has an edge compare its before-fee average (nofee2R) with the random entry's nofee2R on the same
side; the after-fee avg2R is what would have been kept.
Forming rows (patterns not yet broken) also show where price went next: up = a close
above the upper line by {PATTERN['touch_atr']} ATR, down = below the lower line, within the same {BT_TIME_EXIT['4h']} / {BT_TIME_EXIT['1h']}
candles; neither = it did not break out either way in time, or a triangle or wedge reached its tip first.
Flags, doubles, head and shoulders and wedges show expected (the way the pattern points), the other
way, or neither; a double or head and shoulders goes the other way on a close beyond its stop.
A head and shoulders also has a retest row: after the break price ran {PATTERN['hs_retest_run_atr']} ATR past the neckline and
came back within {PATTERN['hs_retest_near_atr']} ATR of it; entered on that candle's close, stop beyond the right shoulder.
A forming triangle has no side, so no trade.
Earlier / later: records split at the date 70% of each timeframe's patterns had appeared; the
random entry rows are split at that same date, so earlier is compared with earlier and later with later.

Known gaps: only coins liquid today (survivorship); the scan's thin-coin and volume filters
are not replayed; the pattern rule numbers are untuned starting values.""")

    if samples:
        os.makedirs(out_dir, exist_ok=True)
        rng, kinds = random.Random(7), {}
        for r in recs:
            kinds.setdefault(row(r), []).append(r)
        for key in sorted(kinds):
            for n, r in enumerate(rng.sample(kinds[key], min(samples, len(kinds[key]))), 1):
                png = render_pattern(frames[r["pair"], r["tf"]], r["pat"], r["pair"].split("/")[0], r["tf"])
                with open(os.path.join(out_dir, sample_name(r, n, r["pair"], r["tf"])), "wb") as f:
                    f.write(png)
        print(f"\nSample charts written to {out_dir}/.")


# ── State persistence ──────────────────────────────────────────────────────────
def save_state():
    try:
        with _lock:
            data = {"results": list(_state["results"]),
                    "ts": _state["ts"].isoformat() if _state["ts"] else None,
                    "meta": dict(_state["meta"]), "patterns": list(_state["patterns"]),
                    "early": list(_state["early"])}
        with open(STATE_FILE, "w") as f:
            json.dump(data, f)
    except Exception as e:
        con.line("state", f"save failed: {e}", "red")


def load_state():
    try:
        with open(STATE_FILE) as f:
            data = json.load(f)
        meta = data.get("meta", {})
        if meta.get("v") != STATE_VERSION:
            # Written with an older row shape. The page cannot draw it, so
            # start empty rather than broken.
            con.line("state", "last scan is from an older version - ignored")
            return
        with _lock:
            _state["results"] = data.get("results", [])
            ts = data.get("ts")
            _state["ts"] = datetime.datetime.fromisoformat(ts) if ts else None
            _state["meta"] = meta
            _state["patterns"] = data.get("patterns", [])     # a file from before patterns has none
            _state["early"] = data.get("early", [])           # nor early rows
        con.line("state", f"restored {len(_state['results'])} row(s) from last scan")
    except FileNotFoundError:
        pass
    except Exception as e:
        con.line("state", f"load failed: {e}", "red")


def sse(event, data):
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


# ── Routes ─────────────────────────────────────────────────────────────────────
@app.after_request
def add_no_cache_headers(resp):
    resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    resp.headers["Pragma"] = "no-cache"
    resp.headers["Expires"] = "0"
    return resp


@app.route("/")
def index():
    # Thresholds are templated in so the dashboard's highlights and tooltips
    # cannot drift from the constants the scans actually use.
    tmpl = {
        "__TF_CFG_JSON__": json.dumps({k: {"label": v["label"], "minutes": v["minutes"],
                                           "htf": "1D" if v["htf_minutes"] == 1440 else "4H",
                                           "fresh_h": v["fresh_h"], "macro_h": MACRO_WAIT_H[k]}
                                       for k, v in TF_CFG.items()}),
        "__TF_AMBER__": TF_AMBER,
        "__DEFAULT_VOL_M__": str(int(DEFAULT_MIN_WEEKLY_VOL / 1e6)),
        "__DEFAULT_MAX_PAIRS__": str(DEFAULT_MAX_PAIRS),
        "__MOVER_CHG__":   format(MOVER_MIN_CHG_PCT, "g"),
        "__MOVER_VOL__":   format(MOVER_VOL_MULT, "g"),
        "__MOVER_RNG__":   format(MOVER_RANGE_MULT, "g"),
        "__MOVER_EDGE__":  format(MOVER_EDGE_PCT, "g"),
        "__MOVER_THIN_M__": str(int(MOVER_THIN_MIN_WEEKLY_VOL / 1e6)),
        "__MOVER_BUILD__": format(MOVER_BUILD_MULT, "g"),
        "__MOVER_BUILD_POS__": format(MOVER_BUILD_POS, "g"),
        "__MAX_AGE_H__": format(MAX_SIGNAL_AGE_H, "g"),
        "__MAX_AGE_D__": format(MAX_SIGNAL_AGE_H / 24, "g"),
        "__OI_VOL__":      format(OI_VOL_RATIO_HIGH, "g"),
        "__FUND_SPOT__":   format(FUND_SPOT_LED_MAX, "g"),
        "__FUND_CROWD__":  format(FUND_CROWDED_MIN, "g"),
        "__FUND_SQUEEZE__": format(FUND_SQUEEZE_MAX, "g"),
        "__EARLY_CUT__":   str(EARLY["cutoff"]),
        "__EARLY_7D__":    format(EARLY["max_7d"], "g"),
        "__EARLY_FLAT__":  format(EARLY["flat_7d"], "g"),
        "__EARLY_ATR__":   format(EARLY["max_stretch"], "g"),
        "__EARLY_OI_M__":  format(EARLY["min_oi"] / 1e6, "g"),
    }
    html = HTML
    for k, v in tmpl.items():
        html = html.replace(k, v)
    return html


@app.route("/signals")
def signals_route():
    with _lock:
        return jsonify({"rows": list(_state["results"]),
                        "meta": dict(_state["meta"]),
                        "ts": _state["ts"].isoformat() if _state["ts"] else None})


def _chart_reply(make):
    """Find the row and timeframe the request names in the last scan, fetch its
    candles (fresh_frame), place the saved signal on them and hand
    (frame, positions, signal, forming, as-of ms) to `make`. Any failure is a
    JSON {"error": ...} the page can show; it never reaches the scan or the page."""
    pair, side, tf = (request.args.get(k, "") for k in ("pair", "side", "tf"))
    with _lock:
        row = next((r for r in _state["results"] if r.get("pair") == pair and r.get("side") == side), None)
    sig = ((row or {}).get("signals") or {}).get(tf)
    if sig is None:
        return jsonify({"error": "This row is not in the last scan any more. Scan again."}), 404
    try:
        df, forming, as_of = fresh_frame(row["exchange"], pair, tf, refresh=request.args.get("refresh") == "1")
        return make(df, place_signal(df, sig), sig, forming, as_of)
    except ChartError as e:
        return jsonify({"error": str(e)}), 502
    except Exception as e:
        return jsonify({"error": f"The chart could not be made: {e}"}), 500


@app.route("/chart")
def chart_route():
    """PNG of one row's leg, drawn now from freshly fetched candles.
    view=signal ends on the signal bar; view=now (the default) runs to the present."""
    view, narrow = ("signal" if request.args.get("view") == "signal" else "now"), request.args.get("w") == "narrow"
    return _chart_reply(lambda df, d, sig, forming, as_of:
                        Response(render_chart(df, d, sig, narrow, view, forming, _row_pattern(df)), mimetype="image/png"))


def _row_pattern(df):
    """The chart pattern a /chart request names (pat = its id, pcap = its capture time),
    placed on `df`, or None: it must still be in the last scan and on the row's own coin,
    exchange and timeframe, and its candles must be in `df`. The chart is drawn without a
    pattern that fails any of that; it never fails over one."""
    i, pair, side, tf = (request.args.get(k, "") for k in ("pat", "pair", "side", "tf"))
    with _lock:
        row = next((r for r in _state["results"] if r.get("pair") == pair and r.get("side") == side), None)
        pats = _state["patterns"]
        pat = pats[int(i)] if i.isascii() and i.isdigit() and int(i) < len(pats) else None
    if not row or not pat or (pat.get("pair"), pat.get("exchange"), pat.get("tf"), str(pat.get("captured"))) != \
            (pair, row.get("exchange"), tf, request.args.get("pcap")):
        return None
    try:
        return place_pattern(df, pat)
    except ChartError:
        return None


@app.route("/chart_data")
def chart_data_route():
    """The candles and marks of one row's chart as JSON, for the interactive view; asked for as /chart is."""
    def make(df, d, sig, forming, as_of):
        t = sig["targets"]
        levels = [["entry", "Entry", sig["entry_ref_price"]], ["stop", "Stop", sig["stop_price"]]] + \
                 [["target", k.upper(), t[k]] for k in ("1r", "2r", "3r")]
        leg = [d["l0"], sig["hl_ref"]["price"]] if d["l0"] is not None else None
        return jsonify(chart_data(df, forming, d["signal_bar"], d["a_start"], levels, [d], _row_pattern(df), leg))
    return _chart_reply(make)


@app.route("/chart_facts")
def chart_facts_route():
    """What price has done since the signal bar, from the same candles as the chart."""
    return _chart_reply(lambda df, d, sig, forming, as_of: jsonify(chart_facts(df, d, sig, forming, as_of)))


@app.route("/m15")
def m15_route():
    """The 15m MACD state now for a row of the last scan, from completed 15m candles."""
    pair, side, exid = (request.args.get(k, "") for k in ("pair", "side", "exchange"))
    with _lock:
        row = next((r for r in _state["results"] if (r.get("pair"), r.get("side"), r.get("exchange")) == (pair, side, exid)), None)
    if row is None:
        return jsonify({"error": "This row is not in the last scan any more. Scan again."}), 404
    try:
        df, forming, as_of = fresh_frame(exid, pair, "15m")
        return jsonify({"state": m15_state(df.iloc[:-1] if forming else df, side), "as_of": as_of})
    except ChartError as e:
        return jsonify({"error": str(e)}), 502
    except Exception as e:
        return jsonify({"error": f"The 15m state could not be read: {e}"}), 500


@app.route("/patterns")
def patterns_route():
    """The last scan's chart patterns, without the geometry their charts are drawn from."""
    with _lock:
        return jsonify({"rows": [{k: v for k, v in r.items() if k != "geom"} for r in _state["patterns"]],
                        "ts": _state["ts"].isoformat() if _state["ts"] else None})


@app.route("/early")
def early_route():
    """The last scan's Early list, highest score first; context only, no entry or stop."""
    with _lock:
        meta = _state["meta"]
        return jsonify({"rows": sorted(_state["early"], key=lambda r: -r["score"]),
                        "meta": {k: meta.get(k) for k in ("scanned", "early_extended", "early_thin", "early_errors", "complete")},
                        "ts": _state["ts"].isoformat() if _state["ts"] else None})


def _pattern_divs(df, row):
    """The last scan's divergences on a pattern row's coin, exchange and timeframe, each
    as (positions on `df`, saved signal). One whose bars `df` no longer has is left out:
    the pattern's chart never fails over a divergence."""
    with _lock:
        sigs = [(r.get("signals") or {}).get(row["tf"]) for r in _state["results"]
                if r.get("pair") == row["pair"] and r.get("exchange") == row["exchange"]]
    out = []
    for sig in filter(None, sigs):
        try:
            out.append((place_signal(df, sig), sig))
        except ChartError:
            pass
    return out


def _pattern_reply(make):
    """Find the saved pattern a request names, place it by time on freshly fetched candles and hand
    (frame, detection, saved row, forming) to `make`. Errors as _chart_reply gives them. Ids are list
    positions, so the row must also match the page's pair, tf, kind and captured: a newer scan renumbers."""
    i, pair = request.args.get("id", ""), request.args.get("pair", "")
    with _lock:
        pats = _state["patterns"]
        row = pats[int(i)] if i.isascii() and i.isdigit() and int(i) < len(pats) else None   # "²" isdigit()
    if row is None or any(str(row.get(k)) != request.args.get(k) for k in ("pair", "tf", "kind", "captured")):
        return jsonify({"error": "This pattern is not in the last scan any more. Scan again."}), 404
    try:
        df, forming, _ = fresh_frame(row["exchange"], pair, row["tf"])
        return make(df, place_pattern(df, row), row, forming)
    except ChartError as e:
        return jsonify({"error": str(e)}), 502
    except Exception as e:
        return jsonify({"error": f"The chart could not be made: {e}"}), 500


@app.route("/pattern_chart")
def pattern_chart_route():
    """PNG of one saved pattern, ending on its capture candle."""
    return _pattern_reply(lambda df, pat, row, forming: Response(
        render_pattern(df, pat, row["pair"].split("/")[0], row["tf"], request.args.get("w") == "narrow",
                       _pattern_divs(df, row)), mimetype="image/png"))


@app.route("/pattern_chart_data")
def pattern_chart_data_route():
    """The candles and marks of one saved pattern as JSON, the bars after its capture included."""
    def make(df, pat, row, forming):
        divs = [d for d, _ in _pattern_divs(df, row) if d["signal_bar"] <= pat["captured_bar"]]      # as pattern_figure()
        return jsonify(chart_data(df, forming, pat["captured_bar"], min([first_bar(pat)] + [d["a_start"] for d in divs]),
                                  pattern_levels(pat), divs, pat))
    return _pattern_reply(make)


@app.route("/universe")
def universe_route():
    """How big the tradable universe is at a given weekly-volume floor, without
    running a scan. One bulk ticker call — cheap enough to poke at while
    choosing a floor."""
    exid = request.args.get("exchange", "all")
    floor = float(request.args.get("min_weekly_vol", DEFAULT_MIN_WEEKLY_VOL))
    V = {}
    for v in ([PRIMARY_VENUE, "okx", "bybit"] if exid == "all" else [exid]):
        try:
            V[v] = load_venue(v)
        except Exception as e:
            if not V:      # the primary venue is required
                return jsonify({"error": str(e)}), 500

    vols = {(v, s): usd_volume(V[v]["tickers"].get(s)) for v in V for s in V[v]["perps"]}
    rows = []
    for v, sym in coin_venues({v: d["perps"] for v, d in V.items()}, vols,
                              PRIMARY_VENUE if exid == "all" else exid)[1]:
        if vols[(v, sym)]:
            rows.append({"base": sym.split("/")[0], "sym": sym, "venue": v,
                         "wk": vols[(v, sym)] * 7.0})

    rows.sort(key=lambda r: r["wk"], reverse=True)
    passed = [r for r in rows if r["wk"] >= floor]
    return jsonify({
        "exchange": exid,
        "venues": list(V),
        "total_perps": len(rows),
        "passing": len(passed),
        "floor": floor,
        "top": passed[:60],
        "note": "Weekly figure here is 24h x 7 (a fast estimate). The scan "
                "measures true rolling 7-day volume from the candles.",
    })


@app.route("/scan")
def scan_route():
    exid       = request.args.get("exchange", "all")
    strictness = request.args.get("strictness", "balanced")
    speed      = request.args.get("speed", "normal")
    min_vol    = float(request.args.get("min_weekly_vol", DEFAULT_MIN_WEEKLY_VOL))
    max_pairs  = int(request.args.get("max_pairs", DEFAULT_MAX_PAIRS))
    only_syms  = [s.strip().upper() for s in request.args.get("symbols", "").split(",") if s.strip()]

    if strictness not in STRICTNESS:
        strictness = "balanced"
    if speed not in SPEED:
        speed = "normal"

    rules = STRICTNESS[strictness]
    merged = exid == "all"
    primary = PRIMARY_VENUE if merged else exid

    def generate():
        spd = SPEED[speed]
        # Each venue: markets, bulk tickers, funding and its own rate limiter.
        V = {}
        for v in ([PRIMARY_VENUE, "okx", "bybit"] if merged else [exid]):
            yield sse("log", {"msg": f"Loading markets and 24h volumes on {v.upper()}..."})
            try:
                V[v] = d = load_venue(v)
            except Exception as e:
                if v == primary:
                    yield sse("error", {"msg": f"{v.upper()} markets / volumes failed: {e}"}); return
                yield sse("log", {"msg": f"{v.upper()} unavailable, scanning without it: {e}"})
                continue
            if not any(t.get("bid") for t in d["tickers"].values()) and d["ex"].has.get("fetchBidsAsks"):
                # Binance futures tickers carry no top of book: one more bulk call
                # for the spread filter. A failure only leaves the spread unknown.
                try:
                    for s, b in d["ex"].fetch_bids_asks().items():
                        if s in d["tickers"]:
                            d["tickers"][s].update(bid=b.get("bid"), ask=b.get("ask"))
                except Exception:
                    pass
            d["funding"] = fetch_funding_map(d["ex"])
            d["limiter"] = RateLimiter(spd["rps"].get(v, 8))
            yield sse("log", {"msg": f"{len(d['perps'])} active linear USDT perps on {v.upper()}"})
            if not d["funding"]:
                yield sse("log", {"msg": f"No bulk funding data on {v.upper()} — "
                                         "OI-flow health flags will be blank there"})
        main_ex = V[primary]["ex"]
        venues_txt = "/".join(v.upper() for v in V)

        # Nearest USD blocker (for the entry verdict) and nearest other mover
        # (a row tag). A calendar failure must not stop a scan; the verdict
        # then simply ignores the calendar.
        blocker = macro = window = None
        cal_now = datetime.datetime.now(datetime.timezone.utc)
        try:
            refresh_calendar()
            with _lock:
                events = list(_cal_state["events"])
            window = blocker, macro = macro_window(events, cal_now)
        except Exception as e:
            yield sse("log", {"msg": f"Calendar unavailable for the entry verdict: {e}"})

        # Cheap pre-gate on the ticker's 24h volume. It exists only to avoid
        # fetching 700 bars for obviously dead coins — the REAL gate is the
        # 7-day measurement from the candles further down. PREGATE_SLACK is
        # deliberately loose (a third of the daily-average equivalent) because
        # a coin can trade most of its week in one day: a listing that did
        # $190M five days ago and $2M since has a genuinely large 7-day volume
        # and would be thrown away by a tight 24h proxy.
        # Work items are (venue, symbol): one per coin, on the venue coin_venues picks.
        vol24 = {(v, s): usd_volume(V[v]["tickers"].get(s)) for v in V for s in V[v]["perps"]}
        listed, perps = coin_venues({v: d["perps"] for v, d in V.items()}, vol24, primary)
        if merged:
            off = sum(1 for v, _ in perps if v != PRIMARY_VENUE)
            yield sse("log", {"msg": f"{len(perps)} coins across {venues_txt} · {off} not on "
                                     f"{PRIMARY_VENUE.upper()}, scanned on OKX / Bybit"})
        no_ticker = sum(1 for p in perps if not vol24[p])
        if no_ticker:
            yield sse("log", {"msg": f"{no_ticker} perp(s) report no usable 24h volume — not scanned"})

        pre_floor = (min_vol / 7.0) * PREGATE_SLACK
        pairs = [p for p in perps if vol24[p] and vol24[p] >= pre_floor]
        pairs.sort(key=lambda p: vol24[p], reverse=True)
        spread_reject = 0

        if only_syms:
            wanted = {s.split("/")[0].split(":")[0] for s in only_syms}
            pairs = [p for p in perps if p[1].split("/")[0] in wanted]
            found = {p[1].split("/")[0] for p in pairs}
            missing = sorted(wanted - found)
            msg = f"Symbol override: scanning {len(pairs)} pair(s)"
            if missing:
                # Silently ignoring a typo'd or delisted ticker is the worst
                # outcome here — the user reads an empty table as "no setup".
                msg += f" · NOT LISTED on {venues_txt}: {', '.join(missing)}"
            yield sse("log", {"msg": msg})
            if not pairs:
                yield sse("error", {"msg": f"None of those symbols are listed as USDT perps "
                                           f"on {venues_txt}: {', '.join(sorted(wanted))}"})
                return
        else:
            dropped = sum(1 for p in perps if vol24[p]) - len(pairs)
            kept = [p for p in pairs if not spread_too_wide(V[p[0]]["tickers"].get(p[1]))]
            spread_reject, pairs = len(pairs) - len(kept), kept
            if spread_reject:
                yield sse("log", {"msg": f"{spread_reject} pair(s) skipped: spread wider than "
                                         f"{MAX_SPREAD_PCT:g}%"})
            if len(pairs) > max_pairs:
                yield sse("log", {"msg": f"{len(pairs)} pairs cleared the pre-filter — "
                                         f"capping at the {max_pairs} most liquid by 24h volume"})
                pairs = pairs[:max_pairs]
            yield sse("log", {"msg": f"{len(pairs)} candidates · {dropped} too illiquid to be worth "
                                     f"fetching · 7-day volume checked per pair next"})

        btc = fetch_btc(main_ex, V[primary]["limiter"])
        if btc is None:
            yield sse("log", {"msg": "BTC 4H candles unavailable: every setup is tagged COUNTER TREND "
                                     "and scored without the BTC component (PARTIAL DATA)"})
        workers = spd["workers"]
        by_venue = " · ".join(f"{v.upper()} {sum(1 for p in pairs if p[0] == v)}" for v in V)
        yield sse("log", {"msg": f"Scanning {len(pairs)} pairs on 4H + 1H · "
                                 f"{strictness} · {workers} workers" +
                                 (f" ({by_venue})" if merged else "")})
        yield sse("total", {"total": len(pairs)})

        tls = threading.local()

        def worker_ex(v):
            # one ccxt instance per thread per venue (the sync throttle is not thread-safe)
            exs = tls.__dict__.setdefault("exs", {})
            if v not in exs:
                exs[v] = make_exchange(v, rate_limit=False)
                exs[v].set_markets(V[v]["mkts"])     # reuse markets — no extra API call
            return exs[v]

        q = queue.Queue()
        counter = {"n": 0, "analysed": 0, "vol_reject": 0, "no_data": 0, "errors": 0,
                   "no_1h": 0, "atr_reject": 0, "short_history": 0, "oi_reject": 0, "old_hidden": 0,
                   "early_extended": 0, "early_thin": 0, "early_errors": 0}
        clock = threading.Lock()
        hist_min = 80 if only_syms else MIN_HISTORY

        def confirm(v, base, rows):
            """Venues (other than v) where the same side fires within one bar of
            each row's primary signal. A venue that fails to fetch confirms nothing."""
            ok = {id(r): [] for r in rows}
            for o, osym in listed[base].items():
                if o == v:
                    continue
                for tf in {r["primary_tf"] for r in rows}:
                    try:
                        raw = fetch_df_deep(worker_ex(o), V[o]["limiter"], osym, tf, TF_CFG[tf]["bars"])
                        if raw is None or len(raw) < 80:
                            continue
                        df = drop_forming_candle(raw, _cfg(tf)["minutes"])
                        fdf, df = forming_df(raw, df), with_indicators(df)
                        for r in rows:
                            if r["primary_tf"] == tf and venue_confirms(r["signals"][tf], df, fdf, rules):
                                ok[id(r)].append(o)
                    except Exception:
                        continue
            return ok

        def early_pair(v, sym, df4, d1, oi_d, sigs, pats, wk_vol, live_price):
            """Queue the coin's Early row if it is listed. Its own guard: a failure here never
            costs the coin its divergence rows."""
            base = sym.split("/")[0]
            try:
                gone = early_extended(df4, d1)
                thin = not only_syms and oi_too_thin(oi_d, live_price, EARLY["min_oi"])
                if gone or thin:
                    with clock:
                        counter["early_extended" if gone else "early_thin"] += 1
                    return
                r = early_score(df4, d1, oi_d, sigs, pats, base, vol24.get((v, sym)),
                                lambda: fetch_funding_history(worker_ex(v), V[v]["limiter"], sym))
                if r.pop("listed"):
                    last = float(df4["close"].iloc[-1])
                    q.put(("early", dict(r, pair=sym, base=base, exchange=v, close=px(last), current_price=px(live_price),
                                         live_pct=round((live_price / last - 1) * 100, 1), weekly_volume=wk_vol)))
            except Exception as e:
                with clock:
                    counter["early_errors"] += 1
                q.put(("log", {"msg": f"[{base}] early check skipped: {e}"}))

        def drop_old(sigs, graded=True):
            kept = [s for s in sigs if not old_and_dead(s, graded)]
            if len(kept) < len(sigs):
                with clock:
                    counter["old_hidden"] += len(sigs) - len(kept)
            return kept

        def scan_pair(item):
            v, sym = item
            base = sym.split("/")[0]
            limiter, funding = V[v]["limiter"], V[v]["funding"]
            try:
                ex = worker_ex(v)
                raw = fetch_df_deep(ex, limiter, sym, "4h", TF_CFG["4h"]["bars"])
                if raw is None or len(raw) < 80:
                    with clock:
                        counter["no_data"] += 1
                    return
                live_price = float(raw["close"].iloc[-1])

                # Drop the open candle BEFORE measuring volume: weekly_usd_volume
                # divides 7-day notional by the last 24h of notional, and a
                # still-forming bar in that denominator inflates the ratio.
                df4 = drop_forming_candle(raw, TF_CFG["4h"]["minutes"])
                if df4 is None or len(df4) < 80:
                    with clock:
                        counter["no_data"] += 1
                    return

                # The volume gate runs on 4H alone, so a pair that fails it
                # never costs a 1H fetch.
                wk_vol = weekly_usd_volume(df4, vol24.get(item), TF_CFG["4h"]["minutes"])
                if not only_syms and (wk_vol is None or wk_vol < min_vol):
                    with clock:
                        counter["vol_reject"] += 1
                    return

                f4 = forming_df(raw, df4)
                df4 = with_indicators(df4)
                if len(df4) < 80:
                    with clock:
                        counter["no_data"] += 1
                    return
                if not only_syms and atr_pct_out_of_range(float(df4["atr"].iloc[-1]),
                                                          float(df4["close"].iloc[-1])):
                    with clock:
                        counter["atr_reject"] += 1
                    return

                df1 = f1 = None
                raw1 = fetch_df_deep(ex, limiter, sym, "1h", TF_CFG["1h"]["bars"])
                if raw1 is not None and len(raw1) >= 80:
                    live_price = float(raw1["close"].iloc[-1])    # the newer tick
                    df1 = drop_forming_candle(raw1, TF_CFG["1h"]["minutes"])
                    if df1 is not None:
                        f1 = forming_df(raw1, df1)
                        df1 = with_indicators(df1)
                if df1 is None or len(df1) < 80:
                    with clock:
                        counter["no_1h"] += 1

                # History: a timeframe under hist_min completed bars is not analysed
                # (its frame still serves as the other timeframe's HTF / trigger).
                usable = [d for d in (df4, df1) if d is not None and len(d) >= 80]
                deep = [d for d in usable if len(d) >= hist_min]
                if len(deep) < len(usable):
                    with clock:
                        counter["short_history"] += len(usable) - len(deep)
                if not deep:
                    return
                with clock:
                    counter["analysed"] += 1
                pats1h, pats = [], []
                try:        # its own guard: a pattern failure never costs the coin its divergence rows
                    for frame, tf in ((df4, "4h"), (df1, "1h")):
                        if frame is not None and len(frame) >= hist_min:
                            for pat in detect_patterns(frame):
                                prow = pattern_row(frame, pat, sym, v, tf)
                                q.put(("pattern", prow))
                                pats.append(prow)
                                if tf == "1h":
                                    pats1h.append(prow)
                except Exception as e:
                    q.put(("log", {"msg": f"[{base}] patterns skipped: {e}"}))

                sigs = (signals_for_tf(df4 if len(df4) >= hist_min else None, "4h", rules,
                                       live_price, sym, wk_vol, f4) +
                        signals_for_tf(df1 if df1 is not None and len(df1) >= hist_min else None,
                                       "1h", rules, live_price, sym, wk_vol, f1))
                # Signals past the age cutoff whose answer is already No are counted and dropped
                # (Maybe valid ones, ran 1R+ or moved away, stay and are graded):
                # here, before any context is fetched, the stopped and replaced ones (replaced
                # is marked first, while the older opposite side is still in the list), and after
                # grading the ones that turn out grade C. A still-valid old setup stays.
                mark_replaced(sigs)
                sigs = drop_old(sigs, graded=False)
                now_ms = int(time.time() * 1000)
                trend = trend4h(df4, now_ms)
                cand = trend is not None and any(
                    p["state"] == "broke out" and p["side"] == ("bullish" if trend > 0 else "bearish")
                    for p in pats1h)
                early = len(df4) >= hist_min
                if early and early_extended(df4, None):     # already ran on 4H alone: no fetch for it
                    early = False
                    with clock:
                        counter["early_extended"] += 1
                if not sigs and not cand and not early:
                    return
                mover, flow, cerr, d1, oi_d = pair_context(ex, limiter, sym, live_price,
                                                           funding.get(sym), wk_vol)
                if early:
                    early_pair(v, sym, df4, d1, oi_d, sigs, pats, wk_vol, live_price)
                # Everything below is fetched only for pairs worth a row on the Scan tab.
                if not sigs and not cand:
                    return
                if not only_syms and oi_too_thin(oi_d, live_price):
                    with clock:
                        counter["oi_reject"] += 1
                    return
                d1 = with_indicators(d1) if d1 is not None else None
                # Hourly OI for every listed signal: the daily history cannot see a wave B
                # shorter than a day, and the grade is shown on No rows too.
                oi_h, df15 = fetch_oi_history(ex, limiter, sym, OI_H_POINTS, tf="1h"), None
                if cand or any(s["fresh"] for s in sigs):       # the 15m trigger only matters while fresh
                    df15 = drop_forming_candle(
                        fetch_df_deep(ex, limiter, sym, "15m", LTF_BARS_15M), 15)
                    df15 = with_indicators(df15) if df15 is not None and len(df15) >= 80 else None
                sigs = drop_old(grade_signals(sigs, df4, df1, d1, df15, oi_d, oi_h, funding.get(sym), btc))
                for s in sigs:       # the frame and the raw detection stay behind: a chart is drawn later from
                    s.pop("_df")     # candles fetched when it is asked for, placed by the times the signal carries
                    s.pop("_d")
                    entry_context(s, df4, df15, now_ms, d1)
                rows = build_rows(sigs, mover, flow, cerr, blocker, macro)
                for r in rows:
                    r["kind"] = "divergence"
                mark_plus_pattern(rows, pats1h)
                ok = confirm(v, base, rows) if merged and rows else {}
                for row in rows:
                    row["exchange"] = v
                    row["venue_tags"] = venue_tags(v, ok[id(row)]) if merged else []
                    q.put(("result", row))
                common = {"pair": sym, "base": base, "exchange": v, "current_price": px(live_price),
                          "weekly_volume": round(wk_vol, 2) if wk_vol else None, "mover": mover, "flow": flow,
                          "context_error": cerr, "venue_tags": venue_tags(v, []) if merged else []}
                m15 = {sd: m15_state(df15, sd) for sd in ("bullish", "bearish")}
                for row in watch_rows(pats1h, rows, trend, m15, common, trend_d(d1, now_ms)):
                    q.put(("result", row))
            except Exception as e:
                with clock:
                    counter["errors"] += 1
                q.put(("log", {"msg": f"[{base}] skipped: {e}"}))
            finally:
                with clock:
                    counter["n"] += 1
                    n_now = counter["n"]
                q.put(("progress", {"current": n_now, "pair": sym}))

        done = threading.Event()

        def runner():
            try:
                with ThreadPoolExecutor(max_workers=workers) as pool:
                    list(pool.map(scan_pair, pairs))
            finally:
                done.set()

        threading.Thread(target=runner, daemon=True).start()

        results, patterns, early_rows = [], [], []

        def persist():
            # `scanned` used to be len(pairs) — the number DISPATCHED. Pairs
            # that failed the weekly-volume gate, came back with no candles or
            # threw were all counted as scanned, so the headline could be
            # nearly double the number of coins actually analysed. It now
            # reports what reached the detector, and every other bucket
            # is reported alongside it instead of disappearing.
            with clock:
                c = dict(counter)
            meta = {"v": STATE_VERSION, "exchange": exid, "tfs": list(TF_CFG), "strictness": strictness,
                    "min_weekly_vol": min_vol, "universe": len(perps),
                    "dispatched": len(pairs), "scanned": c["analysed"],
                    "vol_rejected": c["vol_reject"], "no_data": c["no_data"],
                    "errors": c["errors"], "no_1h": c["no_1h"], "no_ticker": no_ticker,
                    "venues": list(V), "spread_rejected": spread_reject,
                    "atr_rejected": c["atr_reject"], "short_history": c["short_history"],
                    "oi_rejected": c["oi_reject"], "old_hidden": c["old_hidden"],
                    "early": len(early_rows), "early_extended": c["early_extended"],
                    "early_thin": c["early_thin"], "early_errors": c["early_errors"],
                    "complete": done.is_set() and q.empty(),
                    **brief_meta(btc, window, cal_now)}
            with _lock:
                _state["results"] = results
                _state["patterns"] = patterns
                _state["early"] = early_rows
                _state["ts"] = datetime.datetime.now(datetime.timezone.utc)
                _state["meta"] = meta
            save_state()
            return meta

        # The finally clause matters: if the browser tab closes mid-scan the
        # generator is torn down at the yield, and v3 lost every result found
        # up to that point. Whatever has been collected gets saved either way.
        try:
            while not (done.is_set() and q.empty()):
                try:
                    kind, payload = q.get(timeout=0.2)
                except queue.Empty:
                    continue
                if kind == "pattern":       # kept for the Patterns tab, not streamed to the page
                    patterns.append(dict(payload, id=len(patterns)))
                    continue
                if kind == "early":         # likewise, for the Early tab
                    early_rows.append(payload)
                    continue
                if kind == "result":
                    results.append(payload)
                yield sse(kind, payload)
        finally:
            meta = persist()

        yield sse("done", {"hits": len(results), "meta": meta})

    return Response(generate(), mimetype="text/event-stream",
                    headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.route("/mover_signals")
def mover_signals_route():
    with _lock:
        s = _movers_state
        return jsonify({"rows": list(s["rows"]), "meta": dict(s["meta"]),
                        "ts": s["ts"].isoformat() if s["ts"] else None})


@app.route("/calendar")
def calendar_route():
    refresh_calendar(force=request.args.get("refresh") == "1")
    with _lock:
        return jsonify({"events": list(_cal_state["events"]),
                        "meta": dict(_cal_state["meta"]),
                        "ts": _cal_state["ts"].isoformat() if _cal_state["ts"] else None,
                        "now": _iso_z(datetime.datetime.now(datetime.timezone.utc))})


@app.route("/daily_brief")
def daily_brief_route():
    """The News tab. Reads the calendar as it is saved: it never triggers a calendar fetch."""
    now = datetime.datetime.now(datetime.timezone.utc)
    with _lock:
        events, covered_to = list(_cal_state["events"]), _cal_state["meta"].get("covered_to")
        ts = _movers_state["ts"]
        movers = list(_movers_state["rows"]) if ts and now - ts < datetime.timedelta(hours=24) else []
    return jsonify(daily_brief.get_brief(BRIEF_STATE_FILE, request.args.get("refresh") == "1",
                                         events, covered_to, movers, now))


@app.route("/movers")
def movers_route():
    """Daily movers scan — one SSE stream, ~1 API call per pair.

    Crypto only: is_tradfi() keeps stock / ETF / commodity perps out of the
    universe entirely. A watchlist built at the weekend that quietly includes an
    equity perp is quoting levels on an instrument whose underlying market is
    shut — thin book, funding-driven drift, and a gap at the Monday cash open.
    """
    exid      = request.args.get("exchange", "okx")
    speed     = request.args.get("speed", "normal")
    min_vol   = float(request.args.get("min_weekly_vol", DEFAULT_MIN_WEEKLY_VOL))
    max_pairs = int(request.args.get("max_pairs", DEFAULT_MAX_PAIRS))
    thin      = request.args.get("thin") == "1"
    # Never above the main floor: lowering the floor below $20M already lets
    # those pairs in as ordinary rows, and the band is then simply empty.
    thin_floor = min(MOVER_THIN_MIN_WEEKLY_VOL, min_vol)
    if speed not in SPEED:
        speed = "normal"

    def generate():
        try:
            main_ex = make_exchange(exid)
        except ValueError as e:
            yield sse("error", {"msg": str(e)}); return

        yield sse("log", {"msg": "Loading markets..."})
        try:
            mkts = main_ex.load_markets()
        except Exception as e:
            yield sse("error", {"msg": f"load_markets failed: {e}"}); return

        all_perps = [s for s in mkts
                     if s.endswith("/USDT:USDT") and mkts[s].get("active")
                     and s.split("/")[0] not in STABLE_BASES]
        perps = [s for s in all_perps if not is_tradfi(mkts[s])]
        skipped_tradfi = len(all_perps) - len(perps)
        yield sse("log", {"msg": f"{len(perps)} crypto perps on {exid.upper()} · "
                                 f"{skipped_tradfi} stock/ETF/commodity perp(s) excluded"})

        yield sse("log", {"msg": "Fetching 24h volumes (one bulk call)..."})
        try:
            tickers = main_ex.fetch_tickers()
        except Exception as e:
            yield sse("error", {"msg": f"volume fetch failed: {e}"}); return

        vol24 = {}
        for s in perps:
            v = usd_volume(tickers.get(s))
            if v:
                vol24[s] = v
        pre_floor = ((thin_floor if thin else min_vol) / 7.0) * PREGATE_SLACK
        # Sorted most-liquid first, so the max_pairs cap can only ever cut
        # into the thin end of the list, never the main one.
        pairs = sorted([s for s in vol24 if vol24[s] >= pre_floor],
                       key=lambda s: vol24[s], reverse=True)[:max_pairs]
        yield sse("log", {"msg": f"{len(pairs)} candidates - measuring "
                                 f"{MOVER_LOOKBACK_D}-day volume and range baselines"})

        spd = SPEED[speed]
        limiter = RateLimiter(spd["rps"].get(exid, 8))
        yield sse("total", {"total": len(pairs)})

        tls = threading.local()

        def worker_ex():
            ex = getattr(tls, "ex", None)
            if ex is None:
                ex = make_exchange(exid, rate_limit=False)
                ex.set_markets(mkts)
                tls.ex = ex
            return ex

        q = queue.Queue()
        counter = {"n": 0, "analysed": 0, "vol_reject": 0, "no_data": 0,
                   "quiet": 0, "errors": 0, "thin_analysed": 0, "thin_quiet": 0,
                   "building": 0}
        clock = threading.Lock()

        def scan_pair(sym):
            base = sym.split("/")[0]
            try:
                ex = worker_ex()
                raw = _to_df(fetch_ohlcv(ex, limiter, sym, "1d",
                                         limit=MOVER_LOOKBACK_D + 12))
                if raw is None or raw.empty:
                    with clock:
                        counter["no_data"] += 1
                    return
                live_price = float(raw["close"].iloc[-1])

                # Same ordering trap as the divergence scan: drop the open bar
                # BEFORE any volume measurement. The still-forming day compared
                # against full days makes every pair look quiet.
                df = drop_forming_candle(raw, 1440)
                if df is None or len(df) < MOVER_LOOKBACK_D + 2:
                    with clock:
                        counter["no_data"] += 1
                    return

                wk_vol = weekly_usd_volume(df, vol24.get(sym), 1440)
                tier = "core"
                if wk_vol is None or wk_vol < min_vol:
                    if not (thin and wk_vol is not None and wk_vol >= thin_floor):
                        with clock:
                            counter["vol_reject"] += 1
                        return
                    tier = "thin"

                m = analyse_mover(df, live_price)
                if m is None:
                    with clock:
                        counter["no_data"] += 1
                    return

                with clock:
                    counter["thin_analysed" if tier == "thin" else "analysed"] += 1

                qualifies, flags, score = classify_mover(
                    m, thin=(tier == "thin"),
                    building_ok=(wk_vol is not None and wk_vol >= BUILDING_MIN_WEEKLY_VOL))
                if not qualifies:
                    building = is_building(flags)
                    with clock:
                        counter["building" if building
                                else "thin_quiet" if tier == "thin" else "quiet"] += 1
                    if not building:
                        return

                m.update({
                    "pair": sym, "base": base,
                    "direction": "UP" if m["chg_1d_pct"] >= 0 else "DOWN",
                    "flags": flags, "score": score,
                    "building": is_building(flags),
                    "weekly_volume": round(wk_vol, 2),
                    "daily_volume": round(wk_vol / 7.0, 2),
                    "tier": tier,
                    "current_price": px(live_price),
                })
                q.put(("result", m))
            except Exception as e:
                with clock:
                    counter["errors"] += 1
                q.put(("log", {"msg": f"[{base}] skipped: {e}"}))
            finally:
                with clock:
                    counter["n"] += 1
                    n_now = counter["n"]
                q.put(("progress", {"current": n_now, "pair": sym}))

        done = threading.Event()

        def runner():
            try:
                with ThreadPoolExecutor(max_workers=spd["workers"]) as pool:
                    list(pool.map(scan_pair, pairs))
            finally:
                done.set()

        threading.Thread(target=runner, daemon=True).start()

        rows = []

        def persist():
            with clock:
                c = dict(counter)
            meta = {"exchange": exid, "lookback_d": MOVER_LOOKBACK_D,
                    "range_d": MOVER_RANGE_D, "min_weekly_vol": min_vol,
                    "dispatched": len(pairs), "analysed": c["analysed"],
                    "vol_rejected": c["vol_reject"], "no_data": c["no_data"],
                    "quiet": c["quiet"], "errors": c["errors"],
                    "tradfi_excluded": skipped_tradfi,
                    "thin": thin, "thin_floor": thin_floor if thin else None,
                    "thin_analysed": c["thin_analysed"],
                    "thin_quiet": c["thin_quiet"],
                    "building": c["building"],
                    "complete": done.is_set() and q.empty()}
            with _lock:
                _movers_state["rows"] = rows
                _movers_state["ts"] = datetime.datetime.now(datetime.timezone.utc)
                _movers_state["meta"] = meta
            save_movers()
            return meta

        # Same discipline as the other two scans: if the browser tab closes
        # mid-scan, whatever was collected is still saved — and flagged
        # incomplete, because a partial result read as "quiet market" is the
        # failure mode that matters.
        try:
            while not (done.is_set() and q.empty()):
                try:
                    kind, payload = q.get(timeout=0.2)
                except queue.Empty:
                    continue
                if kind == "result":
                    rows.append(payload)
                yield sse(kind, payload)
        finally:
            meta = persist()

        yield sse("done", {"hits": sum(not r["building"] for r in rows), "meta": meta})

    return Response(generate(), mimetype="text/event-stream",
                    headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# ── UI ─────────────────────────────────────────────────────────────────────────
# NOTE: this is a RAW string (r"""). v3 used a normal triple-quoted string, and
# any backslash escape in the JavaScript — \x27, \d in a regex, ’ — got
# eaten by Python before the browser ever saw it. That exact bug shipped once
# and killed the whole script. Raw string, no more class of bug.
HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Divergence Screener</title>
<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 64 64'%3E%3Crect x='2' y='2' width='60' height='60' rx='14' fill='%23121926' stroke='%232C3A52'/%3E%3Cg stroke-width='5' stroke-linecap='round'%3E%3Cpath d='M16 20L48 32' stroke='%23D99AA0'/%3E%3Cpath d='M16 46L48 38' stroke='%238FBF9F'/%3E%3C/g%3E%3Cg fill='%23D99AA0'%3E%3Ccircle cx='16' cy='20' r='4.5'/%3E%3Ccircle cx='48' cy='32' r='4.5'/%3E%3C/g%3E%3Cg fill='%238FBF9F'%3E%3Ccircle cx='16' cy='46' r='4.5'/%3E%3Ccircle cx='48' cy='38' r='4.5'/%3E%3C/g%3E%3C/svg%3E">
<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600&family=JetBrains+Mono:wght@400;500;600&display=swap');
/* One calm column: brief first, short table second, everything else on click. Inter for words, mono only for numbers. */
*,*::before,*::after{box-sizing:border-box;margin:0;padding:0}
:root{
  color-scheme:dark;
  --bg:#0C111B;--sf:#121926;--sf2:#182132;--line:#222D40;
  --tx:#DCE3EE;--tx2:#9AA8BD;--tx3:#6E7D94;
  --acc:#8FB4E8;--acc-ink:#0C111B;
  --yes:#8FBF9F;--yes-bg:#1B2A24;
  --wait:#D8BE8A;--wait-bg:#2B2619;--tf:__TF_AMBER__;
  --no:#C9A0A5;--no-bg:#2A2023;--maybe:#D9A27E;--maybe-bg:#2E2219;
  --short:#D99AA0;--short-bg:#2E1F23;
  --blue:#9DB7DA;--blue-bg:#1C2636;--violet:#B3A6D6;--violet-bg:#252238;--teal:#8CC2C0;--teal-bg:#18292B;
  --sans:'Inter',system-ui,sans-serif;--mono:'JetBrains Mono',ui-monospace,monospace;
}
body{background:var(--bg);color:var(--tx);font-family:var(--sans);font-size:15px;line-height:1.55;padding:0 24px 64px}
.shell{max-width:1440px;margin:0 auto}   /* wide screens get the room; prose stays at 68ch */
button,select,input{font:inherit;color:inherit}
button{cursor:pointer}
:focus-visible{outline:2px solid var(--acc);outline-offset:2px;border-radius:4px}
.num{font-family:var(--mono);font-variant-numeric:tabular-nums}
.lbl,.fl,.dash-sec-ttl,.lp-lbl,.cal-next-lbl,.cal-dow{font-size:12px;font-weight:500;letter-spacing:.08em;text-transform:uppercase;color:var(--tx3)}
.calm,.note,.audit,.hint,.wprog,.sig-sub,.learn-sub{font-size:13px;color:var(--tx3)}
.calm,.note,.prose{max-width:68ch}
.prose{color:var(--tx2)}
.prose b,.rule-b b{color:var(--tx);font-weight:500}

/* the floating bar: stays 12px under the top edge while the page scrolls under it */
.topbar{position:sticky;top:12px;z-index:20;display:flex;flex-wrap:wrap;align-items:center;gap:8px 18px;margin:12px 0 28px;padding:8px 10px 8px 18px;background:rgba(18,25,38,.78);-webkit-backdrop-filter:blur(12px);backdrop-filter:blur(12px);border:1px solid var(--line);border-radius:14px;box-shadow:0 8px 24px rgba(0,0,0,.35)}
.t-logo{font-weight:600;letter-spacing:.02em}
.nav{display:flex;gap:2px;overflow-x:auto;background:var(--bg);border:1px solid var(--line);border-radius:10px;padding:3px}
.nav-btn{background:none;border:0;padding:6px 14px;border-radius:8px;color:var(--tx2);white-space:nowrap}
.nav-btn:hover{color:var(--tx)}
.nav-btn.active{background:var(--sf2);color:var(--tx);font-weight:500}
.t-right{margin-left:auto;display:flex;align-items:center;gap:8px 12px}
.t-right .rbtn{padding:7px 16px;font-size:14px}
@media (max-width:640px){.topbar{padding:10px} .nav{order:3;flex-basis:100%} .t-right .slbl{display:none}}
.sdot{width:7px;height:7px;border-radius:50%;background:var(--tx3)}
.sdot.live{background:var(--acc);animation:blink 2s ease-in-out infinite}
@keyframes blink{0%,100%{opacity:1}50%{opacity:.35}}
.slbl{font-size:13px;color:var(--tx3);transition:opacity .2s}
.slbl.fd{opacity:.3}
.page{display:none}
.page.active{display:flex;flex-direction:column;gap:28px}

/* ── Brief ── */
.brief{display:flex;flex-direction:column;gap:18px}
.brief h1{font-size:26px;font-weight:600;line-height:1.25;text-wrap:balance}
.brief p{max-width:68ch;color:var(--tx2)}
.brief p b{color:var(--tx);font-weight:500}
.state{display:flex;flex-direction:column;gap:8px;align-items:flex-start}
.picks{display:flex;flex-direction:column;gap:10px}
.pick{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:4px 16px;align-items:center;width:100%;text-align:left;
  background:var(--sf);border:1px solid var(--line);border-radius:10px;padding:14px 16px;transition:border-color .15s}
.pick:hover{border-color:var(--acc)}
.pick .head{display:flex;flex-wrap:wrap;align-items:baseline;gap:6px 12px}
.pick .coin{font-size:17px;font-weight:600}
.pick .old{color:var(--tx3);font-size:13px}
.pick .why{grid-column:1/-1;color:var(--tx2);font-size:14px}
.pick .lv{grid-column:1/-1;font-size:13px;color:var(--tx2)}
.pick .lv span{color:var(--tx)}
.side-long,.side-short{display:inline-block;padding:1px 9px;border-radius:20px;font-size:13px}
.side-long{color:var(--yes);background:var(--yes-bg)}
.side-short{color:var(--short);background:var(--short-bg)}
.gr{display:inline-block;padding:1px 8px;border-radius:6px;font-family:var(--mono);font-size:13px;white-space:nowrap}
.gr-A{color:var(--yes);background:var(--yes-bg)}
.gr-B{color:var(--blue);background:var(--blue-bg)}
.gr-C{color:var(--tx2);background:var(--sf2)}
/* one line: BTC 4H, the next USD print, the rule; only the BTC state carries colour, as a pill */
.brief p.bline{display:flex;flex-wrap:wrap;gap:8px 24px;max-width:none;font-size:14px}
.brief .mkt b{display:inline-block;padding:1px 10px;border-radius:20px}
.brief .mkt-bear b{color:var(--short);background:var(--short-bg)}
.brief .mkt-bull b{color:var(--yes);background:var(--yes-bg)}
.brief .mkt-chop b{color:var(--wait);background:var(--wait-bg)}
.oi-up{color:var(--yes)}
.oi-dn{color:var(--short)}
.ans{display:inline-block;padding:3px 10px;border-radius:20px;font-size:13px;font-weight:500;white-space:nowrap}
.ans.enter{background:var(--yes-bg);color:var(--yes)}.ans.wait{background:var(--wait-bg);color:var(--wait)}.ans.skip{background:var(--no-bg);color:var(--no)}
.ans.watch{background:var(--violet-bg);color:var(--violet)}.ans.maybe{background:var(--maybe-bg);color:var(--maybe)}
/* the 4H trend and 15m MACD marks */
.mk{white-space:nowrap}.mk.ok{color:var(--yes)}.mk.w{color:var(--wait)}.mk.x{color:var(--short)}.mk.n{color:var(--tx3)}
table.stale .ans{opacity:.45}

/* ── Scan bar, settings, progress ── */
.scan-sec{display:flex;flex-direction:column;gap:14px}
.bar,.wbar{display:flex;flex-wrap:wrap;align-items:center;gap:10px 16px}
.rbtn{background:var(--acc);color:var(--acc-ink);border:0;border-radius:8px;padding:9px 22px;font-weight:600;transition:opacity .15s}
.rbtn:hover:not(:disabled){opacity:.88}
.rbtn:disabled,.gbtn:disabled{opacity:.4;cursor:not-allowed}
.gbtn{background:none;color:var(--tx2);border:1px solid var(--line);border-radius:8px;padding:7px 14px;font-size:14px}
.gbtn:hover:not(:disabled){border-color:var(--acc);color:var(--tx)}
.audit.warn{color:var(--wait);background:var(--wait-bg);border-radius:8px;padding:9px 12px}
details.set{margin-left:auto}
details.set summary{cursor:pointer;color:var(--tx2);font-size:14px;padding:6px 4px}
.setbody[hidden]{display:none}
.setbody{flex-basis:100%;display:grid;grid-template-columns:repeat(auto-fit,minmax(270px,1fr));gap:20px 28px;background:var(--sf);border:1px solid var(--line);border-radius:10px;padding:18px}
.fl{margin-bottom:7px}
.hint{margin-top:7px}
select,input[type=text]{width:100%;background:var(--sf2);border:1px solid var(--line);font-size:14px;padding:8px 10px;border-radius:6px;appearance:none;transition:border-color .2s}
select:focus,input[type=text]:focus{border-color:var(--acc)}
input[type=number]{-moz-appearance:textfield}
input[type=number]::-webkit-inner-spin-button,input[type=number]::-webkit-outer-spin-button{-webkit-appearance:none}
.nw{display:flex;align-items:center;background:var(--sf2);border:1px solid var(--line);border-radius:6px;overflow:hidden}
.nw:focus-within{border-color:var(--acc)}
.nw input[type=number]{flex:1;min-width:0;background:transparent;border:none;border-left:1px solid var(--line);border-right:1px solid var(--line);text-align:center;padding:8px 4px;font-family:var(--mono);font-size:14px}
.nb{width:38px;height:38px;background:transparent;border:none;color:var(--tx2);font-size:17px}
.nb:hover{background:var(--line);color:var(--tx)}
.trow{display:flex;gap:4px}
.tbtn{flex:1;padding:7px 0;background:var(--sf2);border:1px solid var(--line);color:var(--tx2);font-size:14px;border-radius:6px;transition:color .15s,background .15s}
.tbtn:hover{color:var(--tx)}
.tbtn.active{background:var(--acc);border-color:var(--acc);color:var(--acc-ink);font-weight:600}
.prog{display:flex;flex-direction:column;gap:8px}
.pb-bg{height:3px;background:var(--sf2);border-radius:2px;overflow:hidden}
.pb-fill{height:100%;background:var(--acc);border-radius:2px;width:0%;transition:width 1.4s cubic-bezier(0,.55,.45,1)}
.pb-lbl{font-size:13px;color:var(--tx3);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.lc{display:flex;flex-direction:column;gap:5px}
.lcard{display:flex;justify-content:space-between;gap:12px;border-left:2px solid var(--line);padding:3px 10px;font-size:13px;transition:opacity .35s,max-height .4s;max-height:60px;overflow:hidden}
.lcard.ce,.lcard.cx{opacity:0}
.lcard.cx{max-height:0;padding-block:0}
.lcard.in{border-left-color:var(--acc)}.lcard.er{border-left-color:var(--short)}.lcard.ol{opacity:.5}
.lcard-m{color:var(--tx2);min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.lcard.in .lcard-m,.lcard.dn .lcard-m{color:var(--tx)}
.lcard-t{font-family:var(--mono);font-size:12px;color:var(--tx3);flex-shrink:0}
.sl{display:none;position:relative;height:240px;flex-direction:column;align-items:center;justify-content:center;gap:12px;border:1px solid var(--line);border-radius:10px;overflow:hidden;transition:opacity .35s ease}
.sl.vis{display:flex}.sl.diss{opacity:0}
.sbg{position:absolute;inset:0;overflow:hidden;pointer-events:none}
.sbg-feed{position:absolute;inset:0;display:flex;flex-direction:column;justify-content:flex-end;padding:16px 20px;overflow:hidden}
.bgl{font-family:var(--mono);font-size:12px;line-height:1.7;color:var(--tx3);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;flex-shrink:0;opacity:0;transition:opacity .4s ease}
.bgl.sh{opacity:.25}.bgl.sh.hit{opacity:.8;color:var(--tx2)}
.lring{position:relative;width:72px;height:72px}
.lring svg{width:72px;height:72px;transform:rotate(-90deg)}
.rtrack{fill:none;stroke:var(--line);stroke-width:2.5}
.rfill{fill:none;stroke:var(--acc);stroke-width:2.5;stroke-linecap:round;stroke-dasharray:201;stroke-dashoffset:201;transition:stroke-dashoffset 1.4s cubic-bezier(0,.55,.45,1)}
.rpct{position:absolute;inset:0;display:flex;align-items:center;justify-content:center;font-family:var(--mono);font-size:14px;font-weight:600}
.lpair{position:relative;font-size:14px;color:var(--tx2);max-width:220px;text-align:center;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.llbl{position:relative;font-size:12px;color:var(--tx3);letter-spacing:.08em;text-transform:uppercase}
.rbar{display:flex;align-items:center;gap:8px 14px;flex-wrap:wrap}
.spill{font-size:13px;color:var(--tx2);display:none}
.spill.vis{display:inline}
.fbar,.sig-filters{display:flex;gap:6px;flex-wrap:wrap}
.fbar{margin-left:auto}
.ftab,.sig-ftab{padding:5px 12px;background:none;border:1px solid var(--line);color:var(--tx2);font-size:13px;border-radius:6px;transition:color .15s,border-color .15s,background .15s}
.ftab:hover,.sig-ftab:hover{color:var(--tx)}
.ftab.active,.sig-ftab.active{background:var(--sf2);color:var(--tx);border-color:var(--tx3)}

/* ── Tables ── */
.tw{overflow-x:auto;border:1px solid var(--line);border-radius:10px}
table{width:100%;border-collapse:collapse;min-width:700px}
th{text-align:left;font-size:12px;font-weight:500;letter-spacing:.06em;text-transform:uppercase;color:var(--tx3);padding:12px 16px;border-bottom:1px solid var(--line);white-space:nowrap}
th.sortable{cursor:pointer;user-select:none}
th.sortable:hover{color:var(--tx2)}
th.sorted{color:var(--acc)}
td{padding:14px 16px;border-bottom:1px solid var(--line);vertical-align:top}
tbody tr:last-child td{border-bottom:0}
tr.row{cursor:pointer}
tr.row:hover td{background:var(--sf)}
td .sub{display:block;font-size:13px;color:var(--tx3)}
td.none{color:var(--tx3);cursor:default}
td.why{min-width:200px}
#resT th,#resT td{padding-inline:18px}
@media (max-width:1200px){#resT th,#resT td{padding-inline:10px}}
#resT tr.row td{padding-block:16px}
.tf{font-size:12px;color:var(--tx3);margin-left:6px}
.tf.on{color:var(--tx2)}
.tag,.bdg,.thin-badge,.cal-imp{display:inline-block;font-size:12px;color:var(--tx2);border:1px solid var(--line);border-radius:5px;padding:1px 7px;margin:4px 4px 0 0;white-space:nowrap}
/* tags by family: pattern, open interest and funding, daily mover, caution, venue confirmation */
.tag.t-pattern{color:var(--blue);background:var(--blue-bg);border-color:transparent}
.tag.t-flow{color:var(--violet);background:var(--violet-bg);border-color:transparent}
.tag.t-mover{color:var(--teal);background:var(--teal-bg);border-color:transparent}
.tag.t-caution{color:var(--wait);background:var(--wait-bg);border-color:transparent}
.tag.t-venue{color:var(--yes);background:var(--yes-bg);border-color:transparent}
/* links between the Scan and Patterns tabs: tags that are buttons */
.tag.pchip,.tag.pdiv{font-family:inherit;cursor:pointer;background:none}   /* none: not the browser's grey button face */
.tag.pchip{color:var(--violet);background:var(--violet-bg);border-color:transparent}
.tag.pchip:hover,.tag.pdiv:hover{color:var(--tx)}
tr.det td{background:var(--sf);padding:18px 16px}
/* the table scrolls sideways on a narrow screen; the opened row stays as wide as the screen */
.detw{position:sticky;left:16px;max-width:calc(100vw - 66px);display:flex;flex-direction:column;gap:16px}
.sr{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap}
.tfsw,.vsw{display:flex;gap:4px;align-self:flex-start;background:var(--bg);border:1px solid var(--line);border-radius:8px;padding:3px}
.vsw{background:var(--sf)}
.tfsw button,.vsw button{background:none;border:0;border-radius:6px;padding:5px 14px;color:var(--tx2);font-size:14px}
.tfsw button[aria-pressed="true"]{background:var(--sf2);color:var(--tx);font-weight:600}
.vsw button[aria-pressed="true"]{background:var(--sf2);color:var(--tx);font-weight:600}
/* the 4H | 1H switch stands where the chart header's timeframe badge would; the pressed tab wears the badge's colours */
.chead .tfsw{align-self:center;background:var(--sf)}
.chead .tfsw button{min-width:44px;padding:5px 12px}
.chead .tfsw button[aria-pressed="true"]{background:var(--tf);color:var(--acc-ink);font-weight:700}
/* the answer strip is a neutral card: only the pill carries colour */
.verdict{display:flex;flex-direction:column;gap:10px;background:var(--bg);border:1px solid var(--line);border-radius:10px;padding:14px 16px}
.vline{display:flex;flex-wrap:wrap;align-items:baseline;gap:6px 12px}
.chips{display:flex;flex-wrap:wrap;gap:6px}
.chip{display:inline-flex;align-items:center;gap:6px;font-size:13px;padding:3px 10px;border-radius:20px;background:var(--sf);border:1px solid var(--line)}
.chip i{font-style:normal;font-weight:600}
.chip.ok i{color:var(--yes)}
.chip.w i{color:var(--wait)}
.chip.x i{color:var(--short)}
.m15now{display:flex;flex-wrap:wrap;align-items:center;gap:6px 14px;font-size:14px;background:var(--sf2);border-radius:8px;padding:8px 12px}
.m15now b{color:var(--acc);font-weight:600}
.m15now .calm{color:var(--tx3)}
.plain{font-size:14px;color:var(--tx);background:var(--sf2);border-radius:8px;padding:8px 12px}
.plain b{font-weight:600;color:var(--acc);margin-right:6px}
.alone{font-size:14px;color:var(--tx2);border:1px dashed var(--line);border-radius:8px;padding:8px 12px}
.alone b{color:var(--tx);font-weight:600}
.chartbig{background:var(--bg);border:1px solid var(--line);border-radius:10px;padding:14px;display:flex;flex-direction:column;gap:12px}
.chead{display:flex;flex-wrap:wrap;align-items:center;gap:8px 14px}
.asof{font-size:13px;color:var(--tx3);margin-left:auto}
.chead .gbtn{padding:5px 14px}
.cname{display:inline-flex;align-items:center;gap:8px;font-size:16px}
.cname b{font-weight:600}
.tfb{display:inline-block;flex:none;padding:3px 10px;border-radius:999px;background:var(--tf);color:var(--acc-ink);font:700 15px/1.2 var(--sans);white-space:nowrap}
.tfb[hidden]{display:none}
/* the chart's space is held at the image's own shape while the candles are fetched, so nothing jumps */
.cbox{position:relative;aspect-ratio:104/54;border-radius:8px;background:var(--sf);overflow:hidden}
.cbox.narrow{aspect-ratio:39/60}
.cbox.failed{aspect-ratio:auto;background:none;overflow:visible}
.cbox a{position:absolute;inset:0;display:block}
img.chart{display:block;width:100%;height:100%;object-fit:contain;border-radius:8px;cursor:zoom-in}
.lw{position:absolute;inset:0;display:flex;flex-direction:column;background:var(--bg)}
.lwbar{display:flex;flex-wrap:wrap;align-items:center;gap:6px;padding:0 0 8px}
.lwbar .gbtn{padding:5px 12px;font-size:13px}
.lwbar .gbtn[aria-pressed="true"]{background:var(--sf2);color:var(--tx);border-color:var(--acc)}
.lwbar .vsw{margin-right:auto}
.lwread{font-size:12px;color:var(--tx2);min-height:18px;margin-bottom:4px}
.lwread b{color:var(--tx);font-weight:500}
.lwread span{display:inline-block;margin-right:10px}
.lwc{flex:1;min-height:0;position:relative}
/* over the price pane's top left corner; the chart under it keeps every click, drag and hover */
.lwtag{position:absolute;z-index:3;top:4px;left:4px;padding:2px 8px;border-radius:6px;background:rgba(12,17,27,.78);color:var(--tx);font-size:12px;line-height:20px;white-space:nowrap;pointer-events:none}
.lwtag .tfb{padding:1px 7px;font-size:12px}
/* the library lays its panes out in a table; the page's own table rules (rows stack on a phone) must not reach it */
.lwc table{display:table!important;min-width:0!important}
.lwc tbody{display:table-row-group!important}
.lwc tr{display:table-row!important}
.lwc td{display:table-cell!important;padding:0!important;border:0!important}
.narrow .lwbar{gap:4px}
.narrow .lwbar .gbtn,.narrow .lwbar .vsw button{padding:5px 8px;font-size:12px}
.cload{position:absolute;inset:0;display:flex;align-items:center;justify-content:center;text-align:center;padding:12px;color:var(--tx3);font-size:14px}
.cfail,p.stale{display:flex;flex-wrap:wrap;align-items:center;gap:8px 14px;border-radius:8px;padding:10px 14px;font-size:14px}
.cfail{border:1px dashed var(--line);color:var(--tx2)}
p.stale{background:var(--wait-bg);color:var(--tx)}
p.stale b{color:var(--wait);font-weight:600}
.cfail button,p.stale button{background:var(--sf2);border:1px solid var(--line);border-radius:8px;padding:5px 14px;margin-left:auto}
#chSay{display:flex;flex-direction:column;gap:8px}
#chSay:empty{display:none}
.how{font-size:14px;color:var(--tx2)}
.how b{color:var(--tx);font-weight:500}
.levels{display:grid;grid-template-columns:repeat(7,minmax(0,1fr));gap:1px;background:var(--line);border:1px solid var(--line);border-radius:10px;overflow:hidden}
.levels div{background:var(--bg);padding:10px 12px;display:flex;flex-direction:column;gap:1px;min-width:0;overflow-wrap:anywhere}
.levels .n{font-size:12px;color:var(--tx3);letter-spacing:.06em;text-transform:uppercase}
.levels .p{font-size:13px;color:var(--tx3)}
.levels .stop .n,.levels .stop .p{color:var(--short)}
.levels .entry .n{color:var(--acc)}
.levels .now .n{color:var(--wait)}
.sec{display:flex;flex-wrap:wrap;align-items:baseline;gap:4px 10px}
.sec b{font-size:16px;font-weight:600}
.sec span{color:var(--tx3);font-size:13px}
.four{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:16px;align-items:stretch}
.three{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:16px;align-items:start}
.card{background:var(--bg);border:1px solid var(--line);border-radius:10px;padding:14px 16px;display:flex;flex-direction:column;gap:10px;min-width:0}
.card .hl{font-size:16px;font-weight:600}
.four .card .plain{margin-top:auto}
.kv{display:grid;grid-template-columns:auto minmax(0,1fr);gap:5px 14px;font-size:14px}
.kv dt{color:var(--tx3)}
.kv dd{overflow-wrap:break-word}
.four .kv{grid-template-columns:minmax(0,1fr) minmax(0,1fr)}
.rng{height:6px;background:var(--sf2);border-radius:3px;position:relative;margin:6px 0 4px}
.rng i{position:absolute;top:-4px;width:4px;height:14px;border-radius:2px;background:var(--wait);transform:translateX(-2px)}
.rngl{display:flex;justify-content:space-between;gap:8px;font-size:12px;color:var(--tx3)}
.step{display:grid;grid-template-columns:26px minmax(0,1fr);gap:2px 10px}
.step .k{width:26px;height:26px;border-radius:50%;background:var(--wait-bg);color:var(--wait);display:flex;align-items:center;justify-content:center;font-size:13px;font-weight:600}
.step .t{font-size:13px;color:var(--tx3)}
.step .v{grid-column:2}
.say{font-size:14px;color:var(--tx2);border-top:1px solid var(--line);padding-top:10px}
.say b{color:var(--tx);font-weight:500}
.sbar{height:8px;border-radius:4px;background:var(--sf2);overflow:hidden}
.sbar span{display:block;height:100%;background:var(--blue);border-radius:4px}
.barrow{display:grid;grid-template-columns:70px minmax(0,1fr) 58px;gap:10px;align-items:center;font-size:13px;color:var(--tx2)}
.barrow .num{text-align:right;color:var(--tx)}
.parts{display:flex;flex-direction:column;gap:5px;font-size:14px}
.part{display:grid;grid-template-columns:16px minmax(0,1fr) auto;gap:8px;align-items:baseline}
.part i{font-style:normal;font-weight:600;color:var(--yes)}
.part.miss i,.part.miss span{color:var(--tx3)}
.part.neg i,.part.neg .num{color:var(--short)}
.part .num{font-size:13px;color:var(--tx3)}
.tagl{display:flex;flex-direction:column;gap:8px}
.tagl div{display:flex;flex-direction:column;gap:2px;align-items:flex-start}
.tagl .tag{margin:0;white-space:normal}
.tagl .m{font-size:13px;color:var(--tx2)}
details.words{background:var(--bg);border:1px solid var(--line);border-radius:10px;padding:12px 16px}
details.words summary{cursor:pointer;color:var(--tx2)}
details.words dl{display:grid;grid-template-columns:auto minmax(0,1fr);gap:6px 16px;margin-top:12px;font-size:14px}
details.words dt{color:var(--tx);font-weight:500}
details.words dd{color:var(--tx2)}
@media (max-width:1000px){.four{grid-template-columns:repeat(2,minmax(0,1fr))}}
@media (max-width:820px){.three{grid-template-columns:minmax(0,1fr)} .levels{grid-template-columns:repeat(4,minmax(0,1fr))} .levels .struct{grid-column:span 2}}
@media (max-width:560px){.four{grid-template-columns:minmax(0,1fr)} .levels{grid-template-columns:repeat(2,minmax(0,1fr))} details.words dl{grid-template-columns:minmax(0,1fr)}}
/* margin:auto is restated because the page reset zeroes it, which pinned the dialog to the top-left corner */
dialog.zoom{margin:auto;padding:0;border:1px solid var(--line);border-radius:12px;background:var(--sf);color:var(--tx);
  max-width:min(96vw,1500px);max-height:92vh;overflow:hidden;outline:none;box-shadow:0 24px 80px rgba(0,0,0,.55)}
dialog.zoom[open]{display:flex;flex-direction:column;animation:zoomIn .16s ease-out}
dialog.zoom::backdrop{background:rgba(5,8,14,.78);backdrop-filter:blur(3px)}
@keyframes zoomIn{from{opacity:0;transform:scale(.97)}to{opacity:1;transform:none}}
.zhead{display:flex;align-items:center;gap:12px;padding:12px 14px 12px 18px;border-bottom:1px solid var(--line)}
.zhead b{font-weight:600} .zhead .zhint{color:var(--tx3);font-size:13px} .zhead #zoomTv{margin-right:auto}
.zhead button{background:var(--sf2);border:1px solid var(--line);border-radius:8px;color:var(--tx2);padding:5px 14px;cursor:pointer}
.zhead button:hover{color:var(--tx)}
.zbody{overflow:auto;padding:14px;background:var(--bg)}
.zbody img{display:block;max-width:100%;height:auto;max-height:calc(92vh - 90px);margin:0 auto;border-radius:8px;cursor:zoom-out}
@media (max-width:640px){.zbody img{max-width:none;max-height:none;width:680px}}
@media (prefers-reduced-motion:reduce){dialog.zoom[open]{animation:none}}
.fold{background:none;border:0;border-top:1px solid var(--line);color:var(--tx2);padding:12px 16px;width:100%;text-align:left;font-size:14px}
.fold:hover{color:var(--tx)}
.no-sig{color:var(--tx3);padding:20px;text-align:center}

/* ── Movers ── */
.sig-ttl{font-size:20px;font-weight:600}
.wbar select{width:150px}
.mv-thin{display:flex;align-items:center;gap:6px;font-size:13px;color:var(--tx2);cursor:pointer;user-select:none}
.mv-thin input{accent-color:var(--acc)}
.mv-sep td{background:var(--wait-bg);color:var(--wait);font-size:13px;padding:8px 16px}
.mv-note td{background:var(--sf2);color:var(--tx2);font-size:13px;padding:8px 16px}
.thin-badge{color:var(--wait);background:var(--wait-bg);border-color:transparent}
.mrank{display:inline-flex;align-items:center;justify-content:center;width:24px;height:24px;border-radius:5px;background:var(--sf2);font-family:var(--mono);font-size:12px;color:var(--tx2)}
.mrank.top{background:var(--acc);color:var(--acc-ink);font-weight:600}
.mpos{position:relative;width:88px;height:5px;background:var(--sf2);border-radius:3px;margin-top:8px}
.mpos i{position:absolute;top:-3px;width:3px;height:11px;border-radius:2px;background:var(--tx);transform:translateX(-1px)}
.mlv{font-family:var(--mono);font-size:13px;color:var(--tx2);white-space:nowrap}
/* nine columns in the same 1020px column: tighter cells, wrapping headers */
#mvT th,#mvT td{padding:12px 9px}
#mvT th{white-space:normal}
#mvT .sub,td.num .sub{white-space:nowrap}
.mlv small{font-family:var(--sans);color:var(--tx3);font-size:12px}
@media (max-width:640px){
  #mvT{min-width:0}
  #mvT tbody,#mvT tr.mv-note,#mvT tr.mv-sep,#mvT tr.mv-note td,#mvT tr.mv-sep td{display:block}
  #mvT thead{display:none}
  #mvT tr.mvr{display:flex;flex-wrap:wrap;align-items:flex-start;gap:10px 12px;padding:14px 12px;border-bottom:1px solid var(--line)}
  #mvT tr.mvr td{display:block;padding:0;border:0}
  #mvT td.mvc{flex:1 1 40%}
  #mvT td[data-l]{flex:1 1 28%}
  #mvT td.mvw{flex:1 1 100%}
  #mvT td[data-l]::before{content:attr(data-l);display:block;font-family:var(--sans);font-size:12px;letter-spacing:.06em;text-transform:uppercase;color:var(--tx3)}
}
.qc{display:flex;flex-direction:column;gap:4px;min-width:56px}
.qbar{height:3px;background:var(--sf2);border-radius:2px;overflow:hidden}
.qfill{height:100%;border-radius:2px;background:var(--tx3)}
.up{color:var(--yes)}
.dn{color:var(--short)}
.hit{color:var(--wait);font-weight:600}
.lo{color:var(--tx2)}

/* ── Patterns: seven short columns; on a phone each row stacks, as the Scan table's do, so the chart gets the full width ── */
#ptT{min-width:0}
@media (max-width:640px){
  #ptT,#ptT tbody,#ptT tr.det,#ptT tr.det td{display:block}
  #ptT thead{display:none}
  #ptT tr.row{display:flex;flex-wrap:wrap;align-items:baseline;gap:8px 12px;padding:14px 12px;border-bottom:1px solid var(--line)}
  #ptT tr.row td{display:block;padding:0;border:0}
  #ptT td.ptc{flex:1 1 100%}
  #ptT td.ptc div{display:inline-block;margin-left:10px}
  #ptT td.pn{flex:1 1 50%}
  #ptT td[data-l]{flex:1 1 26%}
  #ptT td[data-l]::before{content:attr(data-l);display:block;font-family:var(--sans);font-size:12px;letter-spacing:.06em;text-transform:uppercase;color:var(--tx3)}
  #ptT tr.row:hover td{background:none}
  #ptT tr.det td{padding:12px}
}

#erT{min-width:0}
#erT td{vertical-align:top}
#erT tr.row{cursor:default}
#erT .erg .sub{white-space:normal}
@media (max-width:640px){
  #erT,#erT tbody{display:block}
  #erT thead{display:none}
  #erT tr.row{display:flex;flex-wrap:wrap;align-items:baseline;gap:8px 12px;padding:14px 12px;border-bottom:1px solid var(--line)}
  #erT tr.row td{display:block;padding:0;border:0}
  #erT td.pn{flex:1 1 50%}
  #erT td[data-l]{flex:1 1 26%}
  #erT td.erg{flex:1 1 100%}
  #erT td[data-l]::before{content:attr(data-l);display:block;font-family:var(--sans);font-size:12px;letter-spacing:.06em;text-transform:uppercase;color:var(--tx3)}
}

/* ── TradingView controls: on every coin row and in the chart headers ── */
.tvc{display:inline-flex;gap:4px;margin-top:6px;vertical-align:middle;cursor:default}
.tvc .tvb{min-width:34px;height:26px;padding:0 7px;background:var(--sf2);border:1px solid var(--line);border-radius:6px;color:var(--tx2);font:500 12px var(--sans);white-space:nowrap}
.tvc .tvb:hover{border-color:var(--acc);color:var(--tx)}
.tvc .tvcopy{min-width:58px}      /* room for "Copied" */
.tvc .tvtick{color:var(--tx3)}
.tvc .tvtick[aria-pressed="true"]{background:var(--yes-bg);border-color:var(--yes);color:var(--yes)}
.tvc textarea,.tvx textarea{position:fixed;top:0;left:0;width:1px;height:1px;opacity:0}
.chead .tvc,.zhead .tvc{margin:0}
tr.charted>td{opacity:.6}
.cht,.tvx{display:inline-flex;align-items:center;gap:6px;font-size:13px;color:var(--tx2);white-space:nowrap}
.tvx{gap:8px;flex-wrap:wrap;white-space:normal}
.sig-filters .cht{align-self:center}
.page>.cht{align-self:flex-start}
.cht[hidden]{display:none}
.cht .gbtn,.tvx .gbtn{padding:3px 10px;font-size:13px}
@media (max-width:640px){.tvc{gap:6px} .tvc .tvb{height:34px;min-width:40px} .zhead{flex-wrap:wrap} .zhead .zhint{display:none} .zhead #zoomCap{flex:1 1 calc(100% - 80px)} .cname .tfb,.zhead .tfb{padding:2px 9px;font-size:14px}}

/* ── Calendar ── */
.cal-next,.cal-strip{display:flex;align-items:center;gap:8px 18px;flex-wrap:wrap;background:var(--sf);border:1px solid var(--line);border-radius:10px;padding:14px 18px}
.cal-next.soon,.cal-strip.soon,.cal-day.soon{background:var(--wait-bg)}
.cal-next-lbl{width:100%}
.cal-next-ttl{font-size:17px;font-weight:600}
.cal-next-in,.cal-strip .in{font-family:var(--mono);font-weight:600;color:var(--tx)}
.cal-next.soon .cal-next-in,.cal-strip.soon .in{color:var(--wait)}
.cal-next-meta{font-size:13px;color:var(--tx2)}
.cal-next-meta b,.cal-strip b{color:var(--tx);font-weight:600}
.cal-strip{font-size:14px;color:var(--tx2);padding:10px 16px}
.cal-strip a,.cal-out{color:var(--tx2);font-size:13px;text-decoration:none;cursor:pointer;white-space:nowrap}
.cal-strip a{margin-left:auto}
.cal-strip a:hover,.cal-out:hover{color:var(--acc)}
.cal-grid{display:grid;grid-template-columns:repeat(7,minmax(0,1fr));gap:8px}
.cal-day{background:var(--sf);border:1px solid var(--line);border-radius:8px;padding:10px;min-height:110px;cursor:pointer;display:flex;flex-direction:column;gap:6px;transition:border-color .15s}
.cal-day:hover{border-color:var(--tx3)}
.cal-day.past{opacity:.4}
.cal-day.today{border-color:var(--acc)}
.cal-day.sel{background:var(--sf2);border-color:var(--tx3)}
.cal-dh{display:flex;justify-content:space-between;align-items:baseline}
.cal-dn{font-family:var(--mono);font-size:14px;font-weight:600}
.cal-day.today .cal-dn{color:var(--acc)}
.cal-ev{font-size:12px;line-height:1.35;background:var(--sf2);border-left:2px solid var(--line);border-radius:4px;padding:5px 7px;overflow-wrap:anywhere}
.cal-ev.mv{border-left-color:var(--acc)}
.cal-ev.done{opacity:.5}
.cal-ev-t{font-family:var(--mono);color:var(--tx2);margin-right:5px}
.cal-ev-c{color:var(--tx3);margin-left:4px}
.cal-quiet{font-size:12px;color:var(--tx3);margin-top:auto}
.cal-imp{margin:0}
.cal-imp.hi{color:var(--tx);border-color:var(--tx3)}
.cal-day-hdr{display:flex;align-items:baseline;gap:14px;flex-wrap:wrap;margin-bottom:12px}

/* ── News ── */
.news{background:var(--sf);border:1px solid var(--line);border-radius:14px;padding:32px 36px;max-width:920px;width:100%;margin:0 auto}
.news-top{display:flex;flex-wrap:wrap;align-items:center;gap:8px 14px;margin-bottom:22px}
.news-date{font-size:16px;font-weight:600;margin-right:auto}
.news-cap{text-transform:uppercase;letter-spacing:.04em}
.news-hl{font-size:23px;font-weight:600;line-height:1.3;text-transform:uppercase;text-wrap:balance;margin-bottom:18px;overflow-wrap:anywhere}
.news-mkt{display:flex;flex-wrap:wrap;gap:4px 22px;font-size:14px;color:var(--tx2);margin-bottom:18px}
.news-mkt b{font-family:var(--mono);font-weight:500;color:var(--tx)}
.news ul{padding-left:26px;display:flex;flex-direction:column;gap:10px;overflow-wrap:anywhere}
.news li::marker{color:var(--tx3)}
.news li b{font-weight:600}
.news-src{font-size:13px;color:var(--tx3);text-decoration:none;white-space:nowrap;margin-left:4px}
a.news-src:hover{color:var(--acc);text-decoration:underline}
.news-sent{border-top:1px solid var(--line);margin-top:28px;padding-top:24px}
.news-sent h4{font-size:16px;font-weight:600;margin-bottom:14px}
.news-sent ul{list-style:none;padding-left:0}
.news-sent li{display:grid;grid-template-columns:22px minmax(0,1fr);gap:8px;color:var(--tx2)}
.news-sent li b{color:var(--tx)}
.news .audit{margin-top:20px}
.news.busy #newsBody{opacity:.45}
@media (max-width:640px){.news{padding:20px 16px} .news-date{flex-basis:100%;font-size:14px} .news-top .wprog{margin-right:auto} .news-hl{font-size:19px} .news ul{padding-left:20px} .news .news-sent ul{padding-left:0}}

/* ── Tags and Method ── */
.dash-sec{display:flex;flex-direction:column;gap:12px}
#tagsBody{display:flex;flex-direction:column;gap:28px}
.learn-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:14px}
.learn-card{background:var(--sf);border:1px solid var(--line);border-radius:10px;padding:16px}
.learn-card.lc-bull{border-left:3px solid var(--yes)}
.learn-card.lc-bear{border-left:3px solid var(--short)}
.learn-card-hdr{display:flex;align-items:center;gap:8px;margin-bottom:12px}
.learn-card-hdr .bdg{margin:0}
.bb{color:var(--yes);background:var(--yes-bg);border-color:transparent}
.br{color:var(--short);background:var(--short-bg);border-color:transparent}
.learn-panels{display:grid;grid-template-columns:1fr 1fr;gap:8px}
.lp-lbl{text-align:center;margin-bottom:4px}
.lp-svg{width:100%;display:block;background:var(--sf2);border-radius:5px}
.lp-line{fill:none;stroke:var(--tx3);stroke-width:1.5;stroke-linecap:round;stroke-linejoin:round}
.lp-zero{stroke:var(--line);stroke-width:0.5;stroke-dasharray:2 2}
.lp-dot-A{fill:var(--sf2);stroke:var(--tx2);stroke-width:1.5}
.lp-dot-B{fill:var(--sf2);stroke:var(--acc);stroke-width:1.5}
/* SVG user units: the 150-wide drawings render at 1.5x or more, so 8 is 12px on screen */
.lp-txt{font-family:var(--mono);font-size:8px;fill:var(--tx2);text-anchor:middle}
.lp-connect-bull{stroke:var(--yes);stroke-width:1.2;stroke-dasharray:3 2}
.lp-connect-bear{stroke:var(--short);stroke-width:1.2;stroke-dasharray:3 2}
.lp-cap{font-family:var(--sans);font-size:8px;text-anchor:middle}
.lp-cap-bull{fill:var(--yes)}
.lp-cap-bear{fill:var(--short)}
.rules{max-width:780px}
.rule{display:flex;gap:14px;padding:12px 0;border-bottom:1px solid var(--line)}
.rule:last-child{border-bottom:none}
.rule-n{font-family:var(--mono);font-size:12px;color:var(--tx3);flex-shrink:0;width:22px;padding-top:3px}
.rule-k{flex-shrink:0;width:170px}
.rule-b{font-size:14px;color:var(--tx2)}
/* Tags page: an example chart right of the text; the text keeps its 68ch measure */
#tagsBody .rules{max-width:1120px}
#tagsBody .rule-b{max-width:68ch}
.rule-s{flex:0 0 320px;margin-left:auto}
.rule-s svg{display:block;width:100%;height:auto;background:var(--sf2);border-radius:5px}
.rule-s text{font-family:var(--sans);font-size:12px}
.rule-cap{font-size:12px;color:var(--tx3);margin-top:4px}
/* Tablet: no room for text and sample side by side, so the sample drops under the text */
@media (min-width:641px) and (max-width:1000px){
  #tagsBody .rule{flex-wrap:wrap}
  #tagsBody .rule-b{flex:1 1 calc(100% - 184px)}
  .rule-s{margin-left:184px}
}
/* Phone: each scan row stacks (coin and tags, then side / grade / answer, then entry / stop / 7d OI with
   their labels) and the two sortable headers stay as a sort bar. Nothing on any page scrolls the body sideways. */
@media (max-width:640px){
  #resT{display:block;min-width:0}
  #resT thead,#resT tbody,#resT tr.det,#resT tr.det td,#resT td.none{display:block}
  #resT thead tr{display:flex;align-items:center;gap:4px;padding:4px 12px;border-bottom:1px solid var(--line)}
  #resT thead tr::before{content:"Sort by";font-size:12px;color:var(--tx3);margin-right:8px}
  #resT th{display:none;border:0;padding:8px}
  #resT th.sortable{display:block}
  #resT tr.row{display:flex;flex-wrap:wrap;align-items:flex-start;gap:8px 12px;padding:14px 12px;border-bottom:1px solid var(--line)}
  #resT tr.row td{display:block;padding:0;border:0}
  #resT tr.row td.coin{flex:0 0 100%;white-space:normal}
  #resT tr.row td.why{flex:1 1 50%;min-width:0}      /* wide enough to push entry / stop / OI to their own line */
  #resT tr.row td[data-l]{flex:1 1 28%}
  #resT td[data-l]::before{content:attr(data-l);display:block;font-family:var(--sans);font-size:12px;letter-spacing:.06em;text-transform:uppercase;color:var(--tx3)}
  #resT tr.row:hover td{background:none}
  #resT tr.det td{padding:16px 12px}
  .detw{position:static;max-width:none}
  .chartbig{padding:8px}
  .cal-grid{grid-template-columns:repeat(2,minmax(0,1fr))}
  .rule{flex-wrap:wrap}
  .rule-b{flex:1 1 240px}
  .rule-s{flex:1 1 100%;max-width:400px;margin-left:0}
  .learn-panels{grid-template-columns:1fr}
  .cal-out{margin-left:0!important}
}
/* ── Phones (640px and narrower): a readability pass and the floating tab bar. <body> always carries .mnav; every rule here sits in a phone media query. ── */
.mnav-tog,.dtog,.ohead{display:none}
@media (max-width:640px){
  /* ── common readability pass ── */
  .mnav{font-size:16px;line-height:1.6;padding:0 12px calc(112px + env(safe-area-inset-bottom));-webkit-text-size-adjust:100%;--tx3:#8A98AE}   /* bottom: room for the floating tab bar. --tx3: 6.0:1 on cards, 5.5:1 on --sf2 */
  .mnav .topbar{top:8px;margin:8px 0 18px;padding:8px;gap:8px}
  .mnav .t-logo{flex:1 1 0;min-width:0;padding-left:6px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
  .mnav .t-right{flex:none}
  .mnav .t-right .rbtn{min-height:40px;padding:0 14px;white-space:nowrap}
  .mnav .page.active{gap:22px}
  .mnav .brief h1{font-size:22px}
  html{scroll-padding-top:76px}   /* whatever is scrolled to (a row, the chart's header) lands under the sticky bar, not behind it */
  .mnav :is(.lbl,.fl,.dash-sec-ttl,.lp-lbl,.cal-next-lbl,.cal-dow,th,.tf,.tag,.bdg,.thin-badge,.cal-imp,.lcard-t,.levels .n,.rngl,.mlv small,.tvc .tvb,.cal-ev,.cal-quiet,.rule-n,.rule-cap,.lwread,.mrank,.llbl,.bgl){font-size:13px}
  .mnav :is(#resT,#mvT,#ptT,#erT) td[data-l]::before,.mnav #resT thead tr::before{font-size:13px}
  .mnav :is(.calm,.note,.audit,.hint,.wprog,.sig-sub,.learn-sub,.pick .old,.pick .lv,.side-long,.side-short,.gr,.ans,.pb-lbl,.lcard,.spill,td .sub,.chip,.asof,.levels .p,.sec span,.step .t,.barrow,.part .num,.tagl .m,.mv-thin,.mv-sep td,.mv-note td,.mlv,.cht,.tvx,.cal-next-meta,.cal-strip a,.cal-out,.news-src){font-size:14px}
  .mnav td.num{font-size:15px}
  .mnav td .sub{font-family:var(--sans)}
  .mnav select,.mnav input[type=text],.mnav .nw input[type=number]{font-size:16px}   /* iOS zooms the page on focus under 16px */
  /* tap targets: 40px and up */
  .mnav :is(.nav-btn,.ftab,.sig-ftab,.gbtn,.tbtn,.tfsw button,.vsw button,.zhead button,.cfail button,p.stale button,.mv-thin){min-height:40px}
  .mnav :is(.ftab,.sig-ftab,.gbtn){padding-inline:14px;font-size:14px}
  .mnav .tvc .tvb{height:40px;min-width:44px;padding:0 10px}
  .mnav .nb{width:40px;height:40px}
  .mnav details.set summary{padding:10px 4px}
  .mnav #resT th.sortable{padding:10px}
  .mnav .fbar{margin-left:0}
  .mnav :is(a.news-src,.cal-strip a,.cal-out){position:relative}   /* small links: a 40px touch area, same look */
  .mnav a.news-src::after,.mnav .cal-strip a::after,.mnav .cal-out::after{content:"";position:absolute;inset:-10px -4px}
  /* not the tag buttons inside a row: their invisible area lay over the coin's name, and a tap on the name opened the pattern instead of the row (see chipHit) */
  /* row cards: one grid, the labelled values in even columns under a hairline */
  .mnav :is(#resT,#erT,#mvT) :is(tr.row,tr.mvr){display:grid;grid-template-columns:repeat(auto-fit,minmax(96px,1fr));gap:12px 0;padding:16px 14px;align-items:start}
  .mnav #ptT tr.row{display:grid;grid-template-columns:auto repeat(2,minmax(0,1fr));gap:12px 0;padding:16px 14px;align-items:start}
  .mnav :is(#resT,#erT,#mvT,#ptT) td[data-l]{order:2;border-top:1px solid var(--line);padding:10px 10px 0 0;min-width:0;overflow-wrap:anywhere}
  .mnav :is(#resT,#erT,#mvT,#ptT) td[data-l]::before{margin-bottom:2px}
  .mnav #resT tr.row :is(td.coin,td.why),.mnav #erT :is(td.pn,td.erg),.mnav #mvT td.mvw,.mnav #ptT :is(td.ptc,td[data-l="Now"],td[data-l="Divergence"]){grid-column:1/-1}
  .mnav #resT tr.row td.why{order:1}
  .mnav :is(#erT,#mvT) :is(tr.row,tr.mvr){grid-template-columns:repeat(2,minmax(0,1fr))}
  .mnav #erT td[data-l="Not checked"],.mnav #mvT td[data-l="In 7d range"]{grid-column:1/-1}
  .mnav #erT td.erg,.mnav #mvT td.mvw{order:3}
  .mnav #mvT tr.mvr{position:relative}
  .mnav #mvT tr.mvr td:first-child{position:absolute;top:16px;left:14px}      /* the rank sits left of the coin */
  .mnav #mvT td.mvc{grid-column:1/-1;padding-left:36px}
  .mnav #ptT tr.row td:nth-child(2){padding-right:10px}                        /* the timeframe, left of the pattern's name */
  .mnav #ptT td.pn{grid-column:2/-1}
  .mnav #ptT td[data-l="State"]{grid-column:1/3}
  .mnav #ptT td[data-l="Touches"]{order:1}   /* State and Touches share a line; Now and Divergence get the full width */
  .mnav #ptT td[data-l="State"]{order:1}
  .mnav #ptT td:is([data-l="Now"],[data-l="Divergence"]){order:2}
  .mnav :is(#resT,#ptT) tr.det td{padding:12px 8px}
  /* chart header: name and TradingView buttons / the two switches / as-of and Refresh */
  .mnav .chead{gap:4px 8px}
  .mnav .chead .cname{display:contents}
  .mnav .chead .cname b{font-size:17px}
  .mnav .chead:has(.vsw)::before,.mnav .chead:has(.vsw)::after{content:"";flex-basis:100%}
  .mnav .chead::before{order:1}
  .mnav .chead :is(.tfsw,.vsw){order:2}
  .mnav .chead::after{order:3}
  .mnav .chead :is(.asof,.gbtn){order:4}
  .mnav .chead .asof{margin:0 auto 0 0;font-size:13px}
  .mnav .chead .gbtn{padding-inline:10px}
  .mnav .chead .tvc{gap:4px;margin-left:auto}
  .mnav .chead .tvc .tvb{min-width:40px;padding:0 8px}
  .mnav .chead .tvc .tvcopy{min-width:56px}
  .mnav .chead .tfsw button{min-width:40px;padding:0 8px}
  .mnav .chead .vsw button{padding:0 9px;font-size:13px}
  .mnav .lwbar .gbtn,.mnav .lwbar .vsw button{padding:0 9px;font-size:13px}
  .mnav .cbox.narrow:not(.failed){aspect-ratio:auto;height:500px}   /* room for the candles and the level names under the taller controls */
  /* the chart's name tag gets its own strip above the price pane: on a 320px phone it reached over the level names */
  .mnav .narrow .lwc{margin-top:26px}
  .mnav .narrow .lwtag{top:-26px;left:0;padding-left:0;background:none}
  .mnav .learn-grid{grid-template-columns:minmax(0,1fr)}             /* the 300px card minimum overflowed a 320px phone */

  /* ── declutter: the coin, its numbers and the chart stay; the explanations wait behind one Details button per page and one in the opened row.
        .dopen is set on the page, or on the table body of an opened row, by the button. A line that carries a warning is never hidden. ── */
  .mnav .dtog{display:inline-flex;align-items:center;gap:6px;align-self:flex-start;flex:none;min-height:40px;padding:0 14px;background:none;border:1px solid var(--line);border-radius:8px;color:var(--tx2);font-size:14px}
  .mnav .dtog::after{content:"\25BE";color:var(--tx3)}
  .mnav .dtog[aria-expanded="true"]{color:var(--tx);border-color:var(--acc)}
  .mnav .dtog[aria-expanded="true"]::after{content:"\25B4"}
  .mnav .page:not(.dopen) :is(.sig-hdr > div > .sig-sub,p.note,.brule,.pick .why,#resT td.why .sub,#erT .erg:not([data-l="Setup"]) .sub,.mv-note,#pg-tags .dash-sec > .prose,
    :is(#scan-audit,#er-audit,#mv-audit,#cal-audit):not(.warn,:has(.warn,b))){display:none}
  .mnav #pg-early:not(.dopen) #erT td.erg:not([data-l="Setup"]){grid-column:auto}      /* Squeeze and Base: the two scores side by side */
  .mnav tbody:not(.dopen) .detw :is(.vline,.chips,.plain,.alone,.how,.sec,.four,.three,details.words){display:none}
  .mnav tbody:not(.dopen) .verdict{padding:0;border:0;background:none}      /* only the 15m line is left in it */
  /* a Scan row's tags: one line of whole chips; fitTags() folds the ones that do not fit into the "+N" (the opened row's Details lists them all) */
  .mnav #resT td.coin .sub{display:flex;flex-wrap:wrap;gap:4px;margin-top:4px}
  .mnav #resT td.coin .sub .tag{flex:none;margin:0;max-width:100%;overflow:hidden;text-overflow:ellipsis}
  .mnav #resT td.coin .sub .tcut{display:none}

  /* ── the opened row: one accent-bordered card, and its own header that stays under the top bar until the detail ends ── */
  .mnav .tw:has(#resT,#ptT){overflow:visible}      /* a scrolling wrapper would hold the sticky header; these two tables are stacked cards, never wider than the page */
  .mnav :is(#resT,#ptT) tr.row[aria-expanded="true"]{border:2px solid var(--acc);border-bottom:0;border-radius:12px 12px 0 0;background:rgba(143,180,232,.08)}
  .mnav :is(#resT,#ptT) tr.det{border:2px solid var(--acc);border-top:0;border-radius:0 0 12px 12px;box-shadow:0 14px 30px -8px rgba(143,180,232,.35)}
  .mnav :is(#resT,#ptT) tr.det td{border-radius:0 0 10px 10px}
  .mnav .ohead{display:flex;align-items:center;gap:8px;position:sticky;top:66px;z-index:5;margin:-12px -8px 0;padding:6px 8px;background:#1B2A44;border-block:1px solid var(--acc);box-shadow:0 8px 14px rgba(0,0,0,.4)}
  .mnav .oname{flex:1 1 0;min-width:0;display:flex;flex-wrap:wrap;align-items:center;gap:2px 6px;min-height:40px;padding:0;background:none;border:0;color:var(--tx);font-size:14px;text-align:left}
  .mnav .oname b{font-size:17px;font-weight:600}
  .mnav .oname .tf{margin-left:0}
  .mnav .oname .ans{padding:2px 8px}
  .mnav .ohead .dtog{padding:0 8px;gap:4px}
  .mnav .detw > .ohead{order:-2}
  .mnav .detw > .chartbig{order:-1}      /* the chart and its levels come straight after the header; the 15m line and the explanations follow */

  /* ── floating glass tab bar. Four pages and More; More opens the other four as a sheet above the tabs. ── */
  .mnav .topbar{-webkit-backdrop-filter:none;backdrop-filter:none;background:var(--sf)}   /* a backdrop-filter would make the bar the containing block of the fixed nav */
  .mnav .nav{position:fixed;z-index:30;left:12px;right:12px;bottom:calc(12px + env(safe-area-inset-bottom));display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:2px;padding:5px;overflow:visible;
    background:rgba(28,38,58,.55);-webkit-backdrop-filter:blur(22px) saturate(170%);backdrop-filter:blur(22px) saturate(170%);
    border:1px solid rgba(255,255,255,.14);border-radius:29px;box-shadow:0 12px 32px rgba(0,0,0,.5),inset 0 1px 0 rgba(255,255,255,.16)}
  .mnav .nav-btn,.mnav .mnav-tog{display:block;min-height:46px;padding:0;border:0;border-radius:23px;background:none;color:var(--tx);font-size:13px;white-space:nowrap}
  .mnav .nav-btn.active,.mnav .mnav-tog.active{background:rgba(143,180,232,.22);color:#fff;font-weight:600;box-shadow:inset 0 0 0 1px rgba(255,255,255,.12)}
  .mnav .mnav-tog::before{content:"More"}
  .mnav .nav-btn:nth-child(n+5){display:none;order:-1;grid-column:1/-1;padding:0 18px;text-align:left;font-size:16px}
  .mnav-open .nav-btn:nth-child(n+5){display:block}
  .mnav-open .nav-btn:nth-child(8){margin-bottom:5px}
}
/* the smallest phones: the bar's full name fits beside the Scan button */
@media (max-width:340px){
  .mnav .t-logo{font-size:14px;letter-spacing:0;padding-left:4px}
  .mnav .t-right .rbtn{padding:0 10px}
}
@media (prefers-reduced-motion:reduce){*{transition:none!important;animation:none!important}}
</style>
</head>
<body class="mnav">
<div class="shell">

<header class="topbar">
  <span class="t-logo">Divergence Screener</span>
  <nav class="nav">
    <button class="nav-btn active" data-pg="scan">Scan</button>
    <button class="nav-btn" data-pg="early">Early</button>
    <button class="nav-btn" data-pg="movers">Movers</button>
    <button class="nav-btn" data-pg="patterns">Patterns</button>
    <button class="nav-btn" data-pg="calendar">Calendar</button>
    <button class="nav-btn" data-pg="news">News</button>
    <button class="nav-btn" data-pg="tags">Tags</button>
    <button class="nav-btn" data-pg="learn">Method</button>
    <button class="mnav-tog" id="mnavTog" type="button" aria-label="More pages" aria-expanded="false"></button>
  </nav>
  <div class="t-right">
    <div class="sdot" id="sdot"></div>
    <span class="slbl" id="slbl">Ready</span>
    <button class="rbtn" id="barRun" type="button" onclick="showPg('scan'); startScan()">Run Scan</button>
  </div>
</header>

<div id="pg-scan" class="page active">
  <section class="brief">
    <h1 id="briefH"></h1>
    <div class="state" id="briefState"></div>
    <button class="dtog" type="button" aria-expanded="false">Details</button>
    <div class="picks" id="briefPicks" style="display:none">
      <span class="lbl" id="briefLbl"></span>
      <div class="picks" id="picks"></div>
    </div>
  </section>
  <section class="scan-sec">
    <div class="bar">
      <button class="rbtn" id="runBtn" onclick="startScan()">Run Scan</button>
      <span id="scan-age" class="audit"></span>
      <details class="set" id="scanSet" ontoggle="document.getElementById('scanSetBody').hidden = !this.open"><summary>Scan settings</summary></details>
        <div class="setbody" id="scanSetBody" hidden>
          <div class="ss"><div class="fl">Exchange</div>
            <select id="exchange"><option value="all" selected>All (Binance first)</option><option value="okx">OKX</option><option value="binance">Binance</option><option value="bybit">Bybit</option></select>
            <div class="hint">All: Binance data, OKX / Bybit for coins Binance does not list, and each setup checked on the other venues (ALSO ON).</div></div>

          <div class="ss"><div class="fl">Minimum weekly volume ($M)</div>
            <div class="nw"><button class="nb" onclick="stepVol(-10)" aria-label="Lower the volume floor">-</button><input type="number" id="minVol" value="__DEFAULT_VOL_M__" min="5" max="2000" step="10"><button class="nb" onclick="stepVol(10)" aria-label="Raise the volume floor">+</button></div>
            <div class="hint">Rolling 7-day traded value. $20M/week is about $3M/day.</div>
            <button class="gbtn" id="uniBtn" style="margin-top:8px" onclick="checkUniverse()">How many coins pass?</button>
            <div id="uniOut" class="hint"></div></div>

          <div class="ss"><div class="fl">Detection strictness</div>
            <div class="trow" id="strG">
              <button class="tbtn active" data-val="balanced">Balanced</button>
              <button class="tbtn" data-val="strict">Strict</button>
            </div>
            <div class="hint" id="strHint">Two MACD waves with a real bump between them; the price and MACD differences must clear a minimum size.</div></div>

          <div class="ss"><div class="fl">Max pairs to scan</div>
            <div class="nw"><button class="nb" onclick="stepPairs(-25)" aria-label="Fewer pairs">-</button><input type="number" id="maxPairs" value="__DEFAULT_MAX_PAIRS__" min="10" max="1000" step="25"><button class="nb" onclick="stepPairs(25)" aria-label="More pairs">+</button></div>
            <div class="hint">Most liquid first. Raise it to reach deeper into the tail.</div></div>

          <div class="ss"><div class="fl">Scan speed</div>
            <div class="trow" id="spdG">
              <button class="tbtn" data-val="safe">Safe</button>
              <button class="tbtn active" data-val="normal">Normal</button>
              <button class="tbtn" data-val="fast">Fast</button>
            </div>
            <div class="hint">Fast uses more parallel requests. Drop to Safe if the exchange starts rate-limiting.</div></div>

          <div class="ss"><div class="fl">Specific coins (optional)</div>
            <input type="text" id="symOverride" placeholder="ENS, SOL, TAO">
            <div class="hint">Comma-separated. Overrides the volume and thin-coin filters entirely &mdash; scans exactly these.</div></div>
        </div>
    </div>

    <div class="prog" id="pgSec" style="display:none">
      <div class="sl" id="sl">
        <div class="sbg"><div class="sbg-feed" id="sbgFeed"></div></div>
        <div class="lring">
          <svg viewBox="0 0 72 72"><circle class="rtrack" cx="36" cy="36" r="32"/><circle class="rfill" id="rfill" cx="36" cy="36" r="32"/></svg>
          <div class="rpct" id="rpct">0%</div>
        </div>
        <div class="lpair" id="lpair">Loading markets...</div>
        <div class="llbl">Scanning for divergences</div>
      </div>
      <div class="pb-bg"><div class="pb-fill" id="pbFill"></div></div>
      <div class="pb-lbl" id="pbLbl">-</div>
      <div class="lc" id="lc"></div>
    </div>

    <div id="resWrap" style="display:none" class="scan-sec">
      <div class="rbar">
        <span class="spill" id="stBull"><span class="num" id="cBull">0</span> long</span>
        <span class="spill" id="stBear"><span class="num" id="cBear">0</span> short</span>
        <span class="spill" id="stEnter"><span class="num" id="cEnter">0</span> Yes</span>
        <span class="cht" data-tb="resB" hidden onclick="tvHold(event)">Charted <b class="num"></b> <button type="button" class="gbtn" onclick="tvReset(this)" title="Untick the coins listed here">Reset</button></span>
        <span class="tvx"><button type="button" class="gbtn" id="tvExp" onclick="tvExport(this)" disabled title="Download the coins listed here as a TradingView watchlist (.txt) and copy them. In TradingView: Watchlist, Import list.">Export to TradingView (0)</button><span id="tvExpHint" role="status"></span></span>
        <div class="fbar">
          <button class="ftab" data-f="live" onclick="setF(this)" title="Everything still listed as alive: answer Yes, Not yet, Maybe valid (already ran 1R or price moved away, stop untouched) or Watch.">Live</button>
          <button class="ftab" data-f="enter" onclick="setF(this)" title="Only rows whose answer is Yes.">Enter now</button>
          <button class="ftab" data-f="bull" onclick="setF(this)" title="The long side: bullish divergences answering Yes, Not yet or Maybe valid, and bullish Watch rows.">Bullish</button>
          <button class="ftab" data-f="bear" onclick="setF(this)" title="The short side: bearish divergences answering Yes, Not yet or Maybe valid, and bearish Watch rows.">Bearish</button>
          <button class="ftab" data-f="any4h" onclick="setF(this)" title="Every row with a 4H divergence, whether 1H diverges too or not, and whatever the answer: Yes, Not yet, Maybe valid or No. It is 4H+1H and 4H only together, plus their No rows; the button under the table folds the No rows away.">All 4H</button>
          <button class="ftab" data-f="both" onclick="setF(this)" title="Rows that diverge on both 4H and 1H (the same side on each), answering Yes, Not yet or Maybe valid: not only the ones good to enter now. Their No rows are under All 4H and All.">4H+1H</button>
          <button class="ftab" data-f="h4" onclick="setF(this)" title="Rows that diverge on 4H only, not on 1H, answering Not yet or Maybe valid: a 4H divergence alone sets the side and never answers Yes, so none of these is under Enter now. Their No rows are under All 4H and All.">4H only</button>
          <button class="ftab" data-f="h1" onclick="setF(this)" title="Rows that diverge on 1H only, not on 4H, answering Yes, Not yet or Maybe valid.">1H only</button>
          <button class="ftab" data-f="pat" onclick="setF(this)" title="Only the Watch rows: 1H pattern breakouts that agree with the 4H and daily trend. Context only: no entry, stop or target.">Patterns</button>
          <button class="ftab active" data-f="all" onclick="setF(this)" title="Every divergence listed, including the No rows: stopped out, replaced by a newer opposite signal, or grade C. A No whose signal bar closed more than __MAX_AGE_H__ hours ago is not listed at all; the audit line under the table counts those. An older setup that is still valid (Yes / Not yet) stays listed, and so does a Maybe valid one (already ran 1R or price moved away). The button under the table folds the No rows away.">All</button>
        </div>
      </div>
      <div class="tw">
        <table id="resT">
          <thead><tr>
            <th title="The coin, then at most two of its tags and +N for the rest. Open the row for every tag; hover a tag for its definition, or open the Tags page for the full list.">Coin</th>
            <th title="long: a regular bullish divergence. Across two MACD troughs, price makes a lower low while the MACD line makes a higher trough. short: a regular bearish divergence, the mirror on two peaks. Then the timeframes that diverge; the brighter one supplies the answer and the levels.">Side and TF</th>
            <th class="sortable" data-sort="age" title="When the signal bar of the timeframe that gives the answer closed: how long before the scan, and the time in PHT. forming: the signal bar is the candle still open. Click to sort, newest first.">Signal</th>
            <th title="Grade and quality score 0-100: A is 70 or more, B is 55-69, C is below 55. Pattern points (up to 70) plus context points (higher timeframe, OI with funding, BTC state: 10 each). Context the data cannot check is left out and the score is rescaled to 100 (tag PARTIAL DATA). It describes the setup; it is not a win rate. Run the backtest to see how each grade has done.">Grade</th>
            <th class="sortable sorted" data-sort="score" title="A checklist, not a prediction. First matching rule wins. No: the stop was hit, a newer completed signal on the other side of the same timeframe replaced it, or the grade is C. Maybe valid: none of those, but price already ran 1R, or more than 12 completed 4H bars (48h) / 12 completed 1H bars (12h) have closed after the signal bar and price has moved away from the signal; it stays listed at any age for you to judge. Not yet, watch only: past that window with price still at the signal and the stop untouched, any 4H signal (4H sets the side only), or a signal against the 4H or daily trend (the coin's last completed 4H and daily closes against their 200 EMA: above = longs only, below = shorts only), or on 1H a lower low (wave B broke the low the last 1H leg up started from; mirror for shorts) or no 1H leg in 6 days; unknown never blocks. Not yet: price more than 2% past the signal price, a USD CPI / PCE / PPI / jobs / FOMC / Fed Chair print due within 12h (4H) or 4h (1H) or printed in the last hour, a signal bar still forming with no lower-timeframe trigger, or the 15m MACD against the side. Yes (early): a forming bar with the trigger, or the 15m MACD almost crossing your way (gap closed two candles running, crosses within 3 candles at that pace). Otherwise Yes. Under the answer: one short line; hover the answer for the full reason. Watch: a 1H pattern breakout with the 4H and daily trend, context only; the Patterns filter lists only these. Default order: Yes, then Not yet, then Maybe valid, then Watch, then No; highest score first, Maybe valid, Watch and No rows newest first. Click to return to it.">Answer</th>
            <th title="The coin's last completed 4H and daily candles against their 200 EMA. ✓ agrees with the row's side, × against it (a divergence against either answers Not yet, watch only), – not checked (too little history: 300 candles).">Trend</th>
            <th title="The 15m MACD line against its signal line on completed 15m candles, at the scan. ✓ On side: crossed your way. … Almost: still against you but closing, within 3 candles at its pace (Yes, early). × Against: Not yet. – not checked, or a 4H row (4H never gives the entry). Open the row to check it again now.">15m MACD</th>
            <th title="The entry reference: the signal price (the close of the MACD cross that ends the second wave), or the lower-timeframe trigger price when that fired first. 1R / 2R / 3R are measured from it; open the row to see them.">Entry</th>
            <th title="1H: beyond the most recent 1H swing high (short) or low (long) at or after B, confirmed by the signal bar and beyond the signal price, by 0.25 ATR; if there is none, beyond price extreme B. 4H: beyond B. Also shows the distance from the entry as a percentage. Price trading through it means the divergence has failed.">Stop</th>
            <th class="sortable" data-sort="oi" title="Change in this coin's open interest (in dollars) over the last 7 days. Context only: it never changes the answer or the score. n/a means the exchange has too little OI history for this contract. On OKX it covers all of the coin's contracts, not just this one. Click to sort, biggest build-up first.">7d OI</th>
          </tr></thead>
          <tbody id="resB"></tbody>
        </table>
        <button class="fold" id="fold" aria-expanded="false" style="display:none"></button>
      </div>
      <p class="note">Click a row for its answer in plain words, its chart and levels, what is going on around it, and how it scored. Each row shows two tags at most; the rest are inside. The chart is fetched from the exchange when you open the row, so it shows what happened after the scan too. Times are Philippine time (PHT).</p>
      <div id="scan-audit" class="audit"></div>
    </div>
  </section>
  <div class="cal-strip" id="dash-cal" style="display:none"></div>
</div>

<div id="pg-early" class="page">
  <div class="sig-hdr">
    <div><div class="sig-ttl">Early &mdash; coins that may be loading up before a move</div>
    <div class="sig-sub">Context only, not entry signals. Filled by Run Scan, highest score first. Longs only. A coin needs __EARLY_CUT__ points and clues from at least two groups; coins already up more than __EARLY_7D__% in 7 days are left out.</div>
    <button class="dtog" type="button" aria-expanded="false">Details</button></div>
    <div class="sig-sub" id="erWhen"></div>
  </div>
  <div id="er-audit" class="audit"></div>
  <span class="cht" data-tb="erB" hidden onclick="tvHold(event)">Charted <b class="num"></b> <button type="button" class="gbtn" onclick="tvReset(this)" title="Untick the coins listed here">Reset</button></span>
  <div class="tw">
    <table id="erT" style="display:none">
      <thead><tr>
        <th title="The price is from scan time; the small figure is the move since the last completed 4H candle, which is what the score was read on.">Coin</th>
        <th title="0-100: Squeeze (40) + Base (40) + Setup (20). Listed from __EARLY_CUT__ with two groups or more. Not a win rate.">Score</th>
        <th title="Up to 40. Open interest rising over 7 days while price stayed within __EARLY_FLAT__% (15), how big that rise is against market cap or 24h volume (10), and settled funding negative or just flipped negative (15).">Squeeze</th>
        <th title="Up to 40. 4H Bollinger Bands near their tightest in 20 days (15), daily range shrinking against the 20 days before (10), higher lows on 4H and 1D (5 each), volume rising quietly (5).">Base</th>
        <th title="Up to 20. A live bullish divergence, or a bullish pattern that has not broken out yet (15); both (20).">Setup</th>
        <th title="Last completed 4H close against 7 days earlier.">7d price</th>
        <th title="Data the exchange did not supply. It earned no points, so the score may be lower than it should be.">Not checked</th>
      </tr></thead>
      <tbody id="erB"></tbody>
    </table>
    <div class="no-sig" id="erEmpty">Loading&hellip;</div>
  </div>
</div>

<div id="pg-movers" class="page">
  <div class="sig-hdr">
    <div><div class="sig-ttl">Movers &mdash; daily watchlist</div>
    <div class="sig-sub" id="mv-sub">Unusual volume, unusual range, or a big day &mdash; measured on completed daily bars. Crypto perps only. Uses the volume floor, speed and max pairs from Scan settings on the Scan page.</div>
    <button class="dtog" type="button" aria-expanded="false">Details</button></div>
  </div>
  <div class="wbar">
    <select id="mvExchange"><option value="okx">OKX</option><option value="binance">Binance</option><option value="bybit">Bybit</option></select>
    <button class="rbtn" id="mvRunBtn" onclick="startMovers()">Scan Movers</button>
    <label class="mv-thin" title="Also measure coins trading $__MOVER_THIN_M__M a week up to the volume floor. They are listed in their own section and need a volume spike AND range expansion together, since on a thin coin one big order is a volume spike by itself. Expect worse fills, slippage through stops, and wicks that clear stops and snap back: size down. At a $__MOVER_THIN_M__M floor or lower this adds nothing: every $__MOVER_THIN_M__M+ coin is already in the main list."><input type="checkbox" id="mvThin" onchange="mvThinPref()"> Include thin coins ($__MOVER_THIN_M__M+/wk)</label>
    <span class="wprog" id="mvProg"></span>
    <span class="cht" data-tb="mvB" hidden onclick="tvHold(event)">Charted <b class="num"></b> <button type="button" class="gbtn" onclick="tvReset(this)" title="Untick the coins listed here">Reset</button></span>
  </div>
  <div class="sig-filters">
    <button class="sig-ftab active" data-mf="all" onclick="setMF(this)">All</button>
    <button class="sig-ftab" data-mf="top" onclick="setMF(this)">Top 4</button>
    <button class="sig-ftab" data-mf="vol" onclick="setMF(this)">Volume spike</button>
    <button class="sig-ftab" data-mf="rng" onclick="setMF(this)">Range expansion</button>
    <button class="sig-ftab" data-mf="hi" onclick="setMF(this)">At range high</button>
    <button class="sig-ftab" data-mf="lo" onclick="setMF(this)">At range low</button>
    <button class="sig-ftab" data-mf="build" onclick="setMF(this)" title="Quiet coins whose 3-day volume is already rising. They have not moved yet and are not movers. No direction, not an entry signal.">Building</button>
  </div>
  <div id="mv-audit" class="audit"></div>
  <div class="tw">
    <table id="mvT" style="display:none">
      <thead><tr>
        <th>#</th><th>Coin</th>
        <th title="How unusual the day was, 0-100: volume anomaly (35) + range expansion (30) + proximity to a 7-day boundary (20) + size of the move (15). Has no direction. Not a win rate, not backtested.">Standout</th>
        <th title="Last completed daily bar, close to close. Highlighted at __MOVER_CHG__%+, which is one of the three triggers. The small figure underneath is the live move since that close.">&Delta;1d</th>
        <th title="Traded value of the last completed day as a multiple of this coin's own 20-day average. __MOVER_VOL__x+ is a trigger. A self-ratio only, never a dollar figure.">Vol vs 20d</th>
        <th title="True range of the last completed day as a multiple of this coin's own 20-day ATR. __MOVER_RNG__x+ is a trigger.">Range vs ATR20</th>
        <th title="Where the live price sits between the 7-day low (0%) and the 7-day high (100%).">Position in 7d range</th>
        <th title="PDH / PDL: prior-day high and low. 7D: the 7-day range boundaries. The levels to plan around, and the point where you are wrong.">Levels</th>
        <th title="Why this coin is on the list. Any one trigger qualifies. Hover a tag for its definition and threshold.">Read</th>
      </tr></thead>
      <tbody id="mvB"></tbody>
    </table>
    <div class="no-sig" id="mvEmpty">No movers scan yet &mdash; hit Scan Movers.</div>
  </div>
</div>

<div id="pg-patterns" class="page">
  <div class="sig-hdr">
    <div><div class="sig-ttl">Patterns &mdash; chart setups in the last scan</div>
    <div class="sig-sub">Context only, not entry signals. Ordered by what happened most recently. In the backtest the short setups beat random shorts on 1H but not on 4H, on about 60 days of 1H history: a lead, not a rule. See Tags for what each pattern looks like.</div>
    <button class="dtog" type="button" aria-expanded="false">Details</button></div>
    <div class="sig-sub" id="ptWhen"></div>
  </div>
  <div class="sig-filters">
    <button class="sig-ftab active" data-pf="all" onclick="setPF(this)">All</button>
    <button class="sig-ftab" data-pf="flag" onclick="setPF(this)">Flags</button>
    <button class="sig-ftab" data-pf="triangle" onclick="setPF(this)">Triangles</button>
    <button class="sig-ftab" data-pf="line" onclick="setPF(this)" title="Diagonal resistance and diagonal support.">Lines</button>
    <button class="sig-ftab" data-pf="double" onclick="setPF(this)" title="Double top and double bottom.">Doubles</button>
    <button class="sig-ftab" data-pf="head_shoulders" onclick="setPF(this)" title="Head and shoulders and inverse head and shoulders.">H&amp;S</button>
    <button class="sig-ftab" data-pf="wedge" onclick="setPF(this)" title="Rising wedge and falling wedge.">Wedges</button>
    <span class="cht" data-tb="ptB" hidden onclick="tvHold(event)">Charted <b class="num"></b> <button type="button" class="gbtn" onclick="tvReset(this)" title="Untick the coins listed here">Reset</button></span>
  </div>
  <div class="tw">
    <table id="ptT" style="display:none">
      <thead><tr>
        <th>Coin</th><th>TF</th><th>Pattern</th>
        <th title="broke out: a candle closed beyond a line in the last 3 candles and price is still beyond it. retest (head and shoulders only): the neckline broke, price ran 2 ATR past it and one of the last 3 candles came back within 1 ATR of it, with no close back through it by more than 0.3 ATR. at the line: the last close is within 0.5 ATR of a diagonal. near the line: within 1.5 ATR of it, on its unbroken side. forming: price is still inside the flag, triangle or wedge, or has not yet closed beyond a double's or head and shoulders' neckline.">State</th>
        <th title="What orders the list. broke out and retest: how many candles ago the break candle closed, and when (PHT). at the line and near the line: how far the last close is from the line, as % of price. forming triangle: how far along it is to the point where its lines meet. forming wedge: how far along it is. forming double or head and shoulders: how far the last close is from the neckline, as % of price. forming flag: how many candles the flag has lasted.">Now</th>
        <th title="The divergences the same scan found on this coin, this pattern's timeframe first, each with the Scan tab's own answer for it. Click one to open its row on the Scan tab. A dash: none.">Divergence</th>
        <th title="Swing highs and lows on the lines.">Touches</th>
      </tr></thead>
      <tbody id="ptB"></tbody>
    </table>
    <button class="fold" id="ptFold" aria-expanded="false" style="display:none"></button>
    <div class="no-sig" id="ptEmpty">Loading&hellip;</div>
  </div>
  <p class="note">Click a row for its chart. It opens as it stood on the candle the pattern was found on; Now adds what price did after. Drag to pan, scroll or pinch to zoom. Times are Philippine time (PHT).</p>
</div>

<div id="pg-calendar" class="page">
  <div class="sig-hdr">
    <div><div class="sig-ttl">Calendar &mdash; scheduled market movers</div>
    <div class="sig-sub">US inflation, jobs, Fed and growth prints, plus the BoJ, ECB and BoE rate decisions. Everything else on the schedule is hidden unless you switch to All high-impact. Times are Philippine time (PHT); hover a chip for UTC.</div>
    <button class="dtog" type="button" aria-expanded="false">Details</button></div>
  </div>
  <div class="cal-next" id="cal-next"><span class="cal-next-meta">Loading calendar...</span></div>
  <div class="wbar">
    <div class="sig-filters">
      <button class="sig-ftab active" data-cf="movers" onclick="setCF(this)" title="Only the curated list: CPI, PCE, PPI, the jobs report, FOMC, Powell, GDP, retail sales, ISM, and the BoJ / ECB / BoE rate decisions.">Market movers</button>
      <button class="sig-ftab" data-cf="high" onclick="setCF(this)" title="Everything ForexFactory rates High impact, all currencies.">All high-impact</button>
    </div>
    <button class="rbtn" id="calRefreshBtn" onclick="refreshCalendar()">Refresh</button>
    <span class="wprog" id="cal-meta"></span>
    <a class="cal-out" style="margin-left:auto" href="https://www.forexfactory.com/calendar" target="_blank" rel="noopener"
       title="Open ForexFactory's calendar in a new tab. The feed carries no actual values, so this is where you check what a print came in at.">ForexFactory &#8599;</a>
  </div>
  <div id="cal-audit" class="audit"></div>
  <div class="cal-grid" id="cal-grid"></div>
  <div class="dash-sec">
    <div class="cal-day-hdr">
      <div class="dash-sec-ttl" id="cal-day-ttl">Select a day</div>
      <a class="cal-out" id="cal-ff-day" href="https://www.forexfactory.com/calendar" target="_blank" rel="noopener"
         title="Open this day on ForexFactory, where the actual values appear once a print lands.">Open this day on ForexFactory &#8599;</a>
    </div>
    <div class="tw">
      <table id="calT" style="display:none">
        <thead><tr>
          <th>Time (PHT)</th><th>Cur</th><th>Event</th><th>Impact</th><th>Forecast</th><th>Previous</th><th>Actual</th>
        </tr></thead>
        <tbody id="calB"></tbody>
      </table>
      <div class="no-sig" id="calEmpty">Nothing scheduled.</div>
    </div>
  </div>
</div>

<div id="pg-news" class="page">
  <article class="news" id="newsCard" aria-live="polite">
    <header class="news-top">
      <h2 class="news-date"><span aria-hidden="true">&#128680;</span> <span class="news-cap">Crypto news</span> <span id="newsDate"></span></h2>
      <span class="wprog" id="newsUpd"></span>
      <button class="gbtn" id="newsBtn" type="button" onclick="loadNews(true)">Refresh</button>
    </header>
    <div id="newsBody"></div>
  </article>
</div>

<div id="pg-tags" class="page">
  <div class="dash-sec">
    <div class="dash-sec-ttl">What every tag means</div>
    <button class="dtog" type="button" aria-expanded="false">Details</button>
    <div class="prose">
      Each tag as it appears on the Scan page, with the same wording as its hover text. A row shows
      two of its tags and +N; open the row for all of them, each with the first sentence of its meaning, and for
      the regime, which heads its Trend card. The regime tags are context only (the Trend column sets the side), TRIPLE and PARTIAL DATA change the
      score, and LTF / 15M TRIGGER allow Yes (early) on 1H rows only; every other tag, MACRO included, is context
      for you to weigh.
      <br><b>Watch</b> (violet pill): a 1H pattern breakout with the 4H and daily trend, listed after Not yet. Context only: no grade, entry, stop or target, never Yes.
      <br><b>Trend</b> column: 4H and D marks. &#10003; = the coin's last completed 4H / daily close is on the row's side of its 200 EMA; &times; = against it (watch only); &ndash; = unknown (never blocks).
      <br><b>15m MACD</b> column: &#10003; On side = crossed your way; &hellip; Almost = closing, crosses within 3 candles (Yes, early); &times; Against = Not yet; &ndash; = unknown or a 4H row.
    </div>
  </div>
  <div id="tagsBody"></div>
</div>

<div id="pg-learn" class="page">
  <div class="dash-sec">
    <div class="dash-sec-ttl">What this screener looks for</div>
    <div class="prose">
      Regular divergence only &mdash; price and momentum disagreeing at a trend extreme, which is the
      classic <b>reversal</b> signature. Hidden (continuation) divergences are
      not scanned. It is read the way you would on a chart: the MACD/signal crossovers split the MACD line into waves, each wave below the signal line is one trough, and two neighbouring troughs A and B are compared with the price lows inside those same waves. Price lower, MACD trough higher: that mismatch is the whole signal.
    </div>
  </div>

  <div class="learn-grid">
    <div class="learn-card lc-bull">
      <div class="learn-card-hdr"><span class="bdg bb">REGULAR BULLISH</span><span class="learn-sub">Potential reversal UP</span></div>
      <div class="learn-panels">
        <div><div class="lp-lbl">Price</div>
          <svg viewBox="0 0 150 82" class="lp-svg">
            <polyline points="8,18 22,28 32,22 45,37 60,28 78,48 92,40 110,60 126,52 142,68" class="lp-line"/>
            <circle cx="45" cy="37" r="4" class="lp-dot-A"/><text x="45" y="27" class="lp-txt">A</text>
            <circle cx="110" cy="60" r="4" class="lp-dot-B"/><text x="110" y="50" class="lp-txt">B</text>
            <line x1="45" y1="37" x2="110" y2="60" class="lp-connect-bear"/>
            <text x="77" y="79" class="lp-cap lp-cap-bear">Lower low</text>
          </svg></div>
        <div><div class="lp-lbl">MACD</div>
          <svg viewBox="0 0 150 82" class="lp-svg">
            <line x1="5" y1="42" x2="145" y2="42" class="lp-zero"/>
            <polyline points="8,50 22,60 32,52 45,68 60,60 78,54 92,50 110,50 126,46 142,40" class="lp-line"/>
            <circle cx="45" cy="68" r="4" class="lp-dot-A"/><text x="36" y="79" class="lp-txt">A</text>
            <circle cx="110" cy="50" r="4" class="lp-dot-B"/><text x="119" y="42" class="lp-txt">B</text>
            <line x1="45" y1="68" x2="110" y2="50" class="lp-connect-bull"/>
            <text x="77" y="13" class="lp-cap lp-cap-bull">Higher low</text>
          </svg></div>
      </div>
    </div>

    <div class="learn-card lc-bear">
      <div class="learn-card-hdr"><span class="bdg br">REGULAR BEARISH</span><span class="learn-sub">Potential reversal DOWN</span></div>
      <div class="learn-panels">
        <div><div class="lp-lbl">Price</div>
          <svg viewBox="0 0 150 82" class="lp-svg">
            <polyline points="8,68 22,58 32,64 45,52 58,62 76,44 90,50 110,30 126,42 142,20" class="lp-line"/>
            <circle cx="45" cy="52" r="4" class="lp-dot-A"/><text x="45" y="44" class="lp-txt">A</text>
            <circle cx="110" cy="30" r="4" class="lp-dot-B"/><text x="110" y="22" class="lp-txt">B</text>
            <line x1="45" y1="52" x2="110" y2="30" class="lp-connect-bull"/>
            <text x="77" y="13" class="lp-cap lp-cap-bull">Higher high</text>
          </svg></div>
        <div><div class="lp-lbl">MACD</div>
          <svg viewBox="0 0 150 82" class="lp-svg">
            <line x1="5" y1="42" x2="145" y2="42" class="lp-zero"/>
            <polyline points="8,48 22,38 32,44 45,30 60,38 78,36 92,42 110,48 126,44 142,50" class="lp-line"/>
            <circle cx="45" cy="30" r="4" class="lp-dot-A"/><text x="45" y="22" class="lp-txt">A</text>
            <circle cx="110" cy="48" r="4" class="lp-dot-B"/><text x="119" y="60" class="lp-txt">B</text>
            <line x1="45" y1="30" x2="110" y2="48" class="lp-connect-bear"/>
            <text x="77" y="79" class="lp-cap lp-cap-bear">Lower high</text>
          </svg></div>
      </div>
    </div>
  </div>

  <div class="dash-sec">
    <div class="dash-sec-ttl">The rules a signal has to pass (Balanced)</div>
    <div class="rules">
      <div class="rule"><div class="rule-n">01</div><div class="rule-b"><b>Completed candles only.</b> The still-forming bar is dropped before anything is calculated, so two scans inside the same bar agree. The one exception is a row whose signal bar is still forming (its answer and its opened row say so): it is provisional and can disappear.</div></div>
      <div class="rule"><div class="rule-n">02</div><div class="rule-b"><b>Waves come from the crossovers.</b> A bear wave runs from a bearish MACD/signal cross to the next bullish cross, a bull wave the other way. A cross only counts once the two lines separate by 5% of the recent MACD range. If that happens within 3 bars, the cross bar itself counts; a slower cross counts on the first later bar where the gap is real, provided the line has not crossed back. A wave shorter than 3 bars is merged into its neighbours, so a tiny double dot cannot split one trough into two.</div></div>
      <div class="rule"><div class="rule-n">03</div><div class="rule-b"><b>One trough per wave.</b> The MACD trough is the lowest MACD-line value in the wave. The price low is the lowest wick from the start of the wave to 2 bars after it ends, because price often bottoms just after momentum turns.</div></div>
      <div class="rule"><div class="rule-n">04</div><div class="rule-b"><b>A then B, with a real bump between.</b> Two neighbouring troughs, 8 to 80 bars apart. The MACD peak between them must rise at least 25% of the leg's MACD range above the higher trough: that is the middle of the W.</div></div>
      <div class="rule"><div class="rule-n">05</div><div class="rule-b"><b>Minimum size.</b> The price difference must clear both a fixed floor and a fraction of ATR, and the MACD difference must be at least 15% of the leg's MACD range. This is what kills micro-divergences.</div></div>
      <div class="rule"><div class="rule-n">06</div><div class="rule-b"><b>Reported only when wave B is closed.</b> The cross that ends wave B is the signal bar and its close is the signal price. Before that cross there is no signal.</div></div>
      <div class="rule"><div class="rule-n">07</div><div class="rule-b"><b>Liquidity gate.</b> Rolling 7-day traded value must clear the floor you set. Measured from the candles as a ratio against the exchange's own 24h figure, so it does not depend on guessing whether a venue reports volume in coins, contracts or dollars. Thin coins are left out too: a top-of-book spread above 0.1%, a 4H ATR outside 0.6% to 8% of price, or (for a coin with a setup) open interest under $5M. On OKX that open interest is the whole coin's, across all its contracts. A timeframe with fewer than 300 completed bars is not analysed, so the 200 EMA has settled. Unknown spread or OI never excludes a coin, and a symbol override skips all of these. The audit line under the table counts each.</div></div>
      <div class="rule"><div class="rule-n">09</div><div class="rule-b"><b>Three days, then gone, if it is already a No.</b> A signal whose signal bar closed more than __MAX_AGE_H__ hours ago (counted in completed bars, like freshness: 18 on 4H, 72 on 1H) is hidden by the live scan only when its answer is already No: stopped out, replaced by a newer opposite signal, or grade C. An older setup that is still valid (price still near the signal, stop untouched) stays listed with its age, as Not yet (watch only; past the fresh window it does not become a Yes), and one that already ran 1R or whose price moved away stays listed as Maybe valid, until one of those happens or it leaves the fetched candles. A row disappears when none of its timeframes has a signal left. The audit line under the table says how many were hidden. The backtest still replays every signal.</div></div>
      <div class="rule"><div class="rule-n">08</div><div class="rule-b"><b>One row per coin, Binance first.</b> The All exchange setting reads Binance; a coin Binance does not list is read on whichever of OKX / Bybit trades more of it and tagged NOT ON BINANCE. For each row the same detection then runs on the other venues listing the coin, and the row is tagged ALSO ON with those where the same side fires within one bar. A tag, never points. Picking one exchange scans only that one, with no venue tags.</div></div>
    </div>
  </div>

  <div class="dash-sec">
    <div class="dash-sec-ttl">The answer &mdash; a checklist, not a prediction</div>
    <div class="rules">
      <div class="rule"><div class="rule-n">01</div><div class="rule-b"><b>No comes first, then Maybe valid.</b> No: the stop was hit, a newer completed signal on the other side of the same timeframe replaced it, or the grade is C. Maybe valid: none of those, but price already made 1R or more, or more than 12 completed 4H bars (48h) / 12 completed 1H bars (12h) have closed after the signal bar (counted to the last completed bar, not the clock) and price has moved away from the signal. Not a clean entry any more, not dead either: it stays listed, also past __MAX_AGE_H__ hours, for you to judge.</div></div>
      <div class="rule"><div class="rule-n">02</div><div class="rule-b"><b>Not yet names the one thing missing.</b> A setup past its fresh window whose price is still at the signal with the stop untouched (watch only: at that age it never becomes a Yes), any 4H signal (4H sets the side only), a signal against the 4H or daily trend (the coin's last completed 4H and daily closes against their 200 EMA: above = longs only, below = shorts only), on 1H a lower low (wave B broke the low the last 1H leg up started from; mirror for shorts) or no 1H leg in 6 days, unknown never blocks, the 15m MACD against the side, a pullback to the signal price after price ran more than 2%, a high-impact USD print (CPI, Core PCE, PPI, non-farm payrolls, unemployment rate, FOMC rate / statement / press conference, Fed Chair speech or testimony) due within 12 hours for a 4H signal or 4 hours for a 1H signal, or printed in the last hour, or a signal bar that has not closed and has no lower-timeframe trigger. BoJ / ECB / BoE rate decisions and the rest of the market movers never block; one due within 24 hours shows as a MACRO tag, and so does a USD print above that the answer does not name (e.g. CPI in 6 hours on a 1H row).</div></div>
      <div class="rule"><div class="rule-n">03</div><div class="rule-b"><b>Yes (confirmed) and Yes (early).</b> Confirmed means the signal bar has closed and nothing above applies. Early (1H only) means the signal bar is still forming but the lower timeframe (15m) has already crossed its MACD and closed beyond its last swing since B, or the 15m MACD is almost crossing your way. Only a 1H signal can be Yes (early); a 4H signal always answers Not yet (it sets the side only).</div></div>
      <div class="rule"><div class="rule-n">04</div><div class="rule-b"><b>The BTC regime is a tag, never a rule.</b> BTC 4H is BULL (RSI above 55 and close above its 200 EMA), BEAR (RSI below 45 and close below it) or CHOP (anything else). WITH TREND means the BTC state and the coin's own 200 EMA both agree with the signal; anything else, missing BTC data included, is COUNTER TREND. Neither changes the answer. What does: the coin's own 4H and daily trend (rule 02). In the test, 1H divergences with the 4H trend won 56.1% at 1R against 47.6% against it.</div></div>
      <div class="rule"><div class="rule-n">05</div><div class="rule-b"><b>The answer ages.</b> It uses the live price at the moment of the scan. Once the scan is more than an hour old the answers dim and the page asks for a re-run. The brief on top of the Scan page is built from the same rows: BTC's state and the nearest USD print come from the scan, and only the print's countdown keeps running.</div></div>
      <div class="rule"><div class="rule-n">06</div><div class="rule-b"><b>One row per coin and side.</b> When 4H and 1H diverge the same way the row shows both timeframes and takes its answer, grade and levels from the better one (Yes beats Not yet beats Maybe valid beats No; on a tie 1H gives the answer, and a 4H signal never answers Yes); the brighter one shows which. Open the row and use its 4H | 1H switch for each timeframe's chart, levels, setup and score; the answer strip on top stays the row's, and the other tab says what that timeframe alone would answer. The chart is not a picture kept from the scan: it is fetched from the exchange when you open the row and has two views. <b>At the signal</b> ends on the signal bar, as the setup stood when it was found. <b>Now</b> runs to the present, with the candle that is still open drawn faded, a line at the current price, and a sentence on what price has done since the signal; if that contradicts a Yes or Not yet from the scan (the stop was hit, or 1R was reached), the row says the answer is out of date. Refresh fetches the candles again. The All 4H filter lists every row with a 4H divergence, with or without 1H and whatever the answer, No included. The 4H+1H, 4H only and 1H only filters pick rows by which timeframes diverge and leave the No rows out. A coin with a long and a short row is tagged BOTH SIDES; when the two are on the same timeframe, the newer completed signal replaces the older one, which answers No (its MACD has crossed back the other way). The Signal column says when each row's signal bar closed; click it to sort newest first.</div></div>
    </div>
  </div>

  <div class="dash-sec">
    <div class="dash-sec-ttl">Context tags &mdash; what else is true about this coin</div>
    <div class="rules">
      <div class="rule"><div class="rule-n">01</div><div class="rule-b"><b>Movers and OI-flow tags never change the answer.</b> They are fetched only for coins that already have a divergence, and they are yours to weigh. The grade does use some of the same data: the higher timeframe's MACD and the change in open interest into B are score components.</div></div>
      <div class="rule"><div class="rule-n">02</div><div class="rule-b"><b>Movers tags describe the last completed day.</b> VOLUME SPIKE and RANGE EXPANSION are measured against the coin's own 20-day baseline, BIG MOVE is a 5%+ day, and the range tags say price is at or through its 7-day high or low. A bearish divergence AT RANGE HIGH is the textbook fade; the same divergence mid-range is weaker. BUILDING and BUILDING AT HIGHS mark coins that have not moved yet but have what comes before a mover day more often than for other quiet coins: volume already rising (3-day volume at __MOVER_BUILD__x+ the 20-day average) and, for AT HIGHS, price near its 20-day high. In the backtest a little over a third of BUILDING coins and a little under half of AT HIGHS coins were movers the next day; neither tag gives a direction, and neither is ever an entry signal.</div></div>
      <div class="rule"><div class="rule-n">03</div><div class="rule-b"><b>OI tags describe 7-day positioning.</b> Price and open interest together give the quadrant: NEW LONGS, NEW SHORTS, SHORT COVERING, CAPITULATION. Funding refines it: SPOT-LED is the healthy version of new longs, CROWDED LONGS is leverage arriving late, SQUEEZE FUEL is shorts crowded and paying. No OI tag means open interest moved less than 5% or the contract is too new to judge.</div></div>
      <div class="rule"><div class="rule-n">04</div><div class="rule-b"><b>HIGH OI/VOL is a crowding warning, not a direction.</b> Open interest above about 1.5x average daily volume means positions cannot exit without moving the price. Size down.</div></div>
    </div>
  </div>

  <div class="dash-sec">
    <div class="dash-sec-ttl">Early &mdash; coins that have not run yet</div>
    <div class="rules">
      <div class="rule"><div class="rule-n">01</div><div class="rule-b"><b>Three groups of clues, 100 points.</b> Squeeze (40): open interest rising over 7 days while price stays within __EARLY_FLAT__%, sized against market cap and 24h volume, with funding negative or just flipped negative. Base (40): 4H bands and daily range tightening, higher lows, volume rising quietly. Setup (20): a live bullish divergence, or a bullish pattern that has not broken out.</div></div>
      <div class="rule"><div class="rule-n">02</div><div class="rule-b"><b>__EARLY_CUT__ points and at least two groups.</b> A strong base with a setup can qualify without a squeeze. One group alone never can, however strong.</div></div>
      <div class="rule"><div class="rule-n">03</div><div class="rule-b"><b>Coins that already ran are left out.</b> Up more than __EARLY_7D__% in 7 days, or more than __EARLY_ATR__ daily ATR above the 20-day average.</div></div>
      <div class="rule"><div class="rule-n">04</div><div class="rule-b"><b>Completed candles and settled funding only.</b> The clues do not change while a candle is open. The one live check is on a divergence: it stops counting once price hits its stop or 1R.</div></div>
      <div class="rule"><div class="rule-n">05</div><div class="rule-b"><b>Smaller coins than the Scan tab.</b> Open interest from $__EARLY_OI_M__M here, $5M there. Expect thinner books: size down. Nothing on this tab changes an answer or a grade on the Scan tab.</div></div>
    </div>
  </div>

  <div class="dash-sec">
    <div class="dash-sec-ttl">Movers &mdash; what a daily watchlist is actually screening for</div>
    <div class="rules">
      <div class="rule"><div class="rule-n">01</div><div class="rule-b"><b>Three triggers, any one qualifies.</b> A 1-day move of 5%+, <i>or</i> the day's traded value at 2x its own 20-day average, <i>or</i> the day's true range at 1.5x ATR20. A coin only has to be unusual in one way to be worth a look.</div></div>
      <div class="rule"><div class="rule-n">02</div><div class="rule-b"><b>Volume and range beat raw % change.</b> Sorting the market by 24h gainers is the lazy version of this screen: it surfaces whatever already moved and misses a dormant coin waking up on 3x volume. Both ratios are measured against each coin's <b>own</b> 20-day baseline, so a quiet large-cap and a volatile micro-cap are judged on the same scale.</div></div>
      <div class="rule"><div class="rule-n">03</div><div class="rule-b"><b>Volume is only ever a self-ratio.</b> The OHLCV volume column means different things per exchange &mdash; coins, contracts, or quote currency. Comparing one coin's day against its own average divides that unknown factor out; comparing dollar amounts across venues would not.</div></div>
      <div class="rule"><div class="rule-n">04</div><div class="rule-b"><b>Every row arrives with levels.</b> Prior-day high and low, the 7-day range boundaries, and where price sits inside that range right now. A watchlist without a level and a point where you are wrong is a list of names, not a plan &mdash; and that is the part these posts usually leave out.</div></div>
      <div class="rule"><div class="rule-n">05</div><div class="rule-b"><b>Completed bars only.</b> The scan describes the last <b>closed</b> day, so it reads the same at 02:00 and at 22:00. It tells you what happened yesterday so you can plan today; it is not a live intraday tape.</div></div>
      <div class="rule"><div class="rule-n">06</div><div class="rule-b"><b>No stocks, ETFs or commodities.</b> Those perps are excluded from the universe entirely. Their underlying market closes at the weekend, leaving a thin book, funding-driven drift and a gap at the Monday cash open &mdash; quoting a weekend level on one is quoting a level on nothing.</div></div>
      <div class="rule"><div class="rule-n">07</div><div class="rule-b"><b>The standout score is a description, not an edge.</b> Volume anomaly (35), range expansion (30), proximity to a 7-day boundary (20), size of the move (15). It has no direction and has not been backtested &mdash; it is not a win rate.</div></div>
    </div>
  </div>

  <div class="dash-sec">
    <div class="dash-sec-ttl">Quality score and grade</div>
    <div class="prose">
      0 to 100, graded <b>A</b> (70+), <b>B</b> (55-69) or
      <b>C</b> (below 55). Pattern points, up to 70: the price difference A to B in ATR
      (12), the MACD trough improvement (12), the height of the bump (8), both troughs on the classic side of
      zero (10), volume drying up in wave B (10), a rejection wick at B (10), a triple divergence (8). Context
      points, 10 each: the higher timeframe's MACD agreeing, open interest falling into B with funding not
      against it, and the BTC 4H state on the signal's side (BULL for bullish, BEAR for bearish; CHOP earns
      nothing). Open interest rising more than 5% against the signal costs 10.
      <br><br>
      A context item the data cannot check (no higher-timeframe candles, no OI history or funding, no BTC
      candles) is left out rather than scored as a miss: the score is what was earned out of what could be
      checked, scaled to 100, and the signal is tagged <b>PARTIAL DATA</b>.
      <br><br>
      The grade describes the setup. It is not a win rate. To see how each grade and regime has actually done on
      the stored candles, run <b>python macd_divergence_screener_v5.py --backtest</b>.
    </div>
  </div>
</div>

</div>

<script>
var TFM = __TF_CFG_JSON__;

var SC = {active:'at the signal', extended:'extended', ran:'ran', invalidated:'invalidated'};

function qcell(q){
  return '<div class="qc"><span class="num">' + q + ' <span class="lo">' + (q >= 70 ? 'HIGH' : q >= 50 ? 'MED' : 'LOW') +
    '</span></span><div class="qbar"><div class="qfill" style="width:' + q + '%"></div></div></div>';
}
function gradeCell(p){ return '<span class="gr gr-' + p.grade + '">' + p.grade + ' ' + p.score + '</span>'; }
// Sub-cent tokens round to values like 9.8e-06, and JS stringifies anything
// below 1e-6 with an exponent — an unusable price level. Force plain digits.
function fmtPx(v){
  if(v === null || v === undefined) return '-';
  if(v !== 0 && Math.abs(v) < 1e-4) return v.toFixed(12).replace(/0+$/, '');
  return String(v);
}
function fmtVol(v){
  if(v == null) return '&mdash;';
  if(v >= 1e9) return '$' + (v/1e9).toFixed(2) + 'B';
  if(v >= 1e6) return '$' + (v/1e6).toFixed(0) + 'M';
  return '$' + Math.round(v).toLocaleString();
}
function b2t(bars, tf){
  var m = bars * ((TFM[tf] && TFM[tf].minutes) || 240);
  if(m < 60) return m + 'm ago';
  if(m < 1440) return Math.round(m/60) + 'h ago';
  var d = Math.round(m/1440);
  return d + (d === 1 ? ' day' : ' days') + ' ago';
}

var ANS = {enter:'Yes', wait:'Not yet', maybe:'Maybe valid', watch:'Watch', skip:'No'};
var EV_RANK = {enter:0, wait:1, maybe:2, watch:3, skip:4};
function evRank(r){ var k = EV_RANK[verdict(r)]; return k == null ? EV_RANK.skip : k; }   /* an unknown verdict sorts with No */
function verdict(r){ return (r.entry && r.entry.verdict) || 'skip'; }
function primaryTf(r){ return r.primary_tf || r.tfs[0]; }
/* A Watch row has no signals: its primary() is undefined, so callers read it through (primary(r) || {}). */
function primary(r){ return r.signals[primaryTf(r)]; }
/* A Watch row: a 1H pattern breakout with the 4H and daily trend, context only. */
function isWatch(r){ return r.kind === 'watch'; }
/* A Watch row can share its coin and side with a 4H or No divergence row, so its key says watch. */
function rowKey(r){ return r.pair + '|' + r.side + (isWatch(r) ? '|watch' : ''); }

function matches(r, f){
  var v = verdict(r), w = isWatch(r);
  if(f === 'all')   return true;
  if(f === 'live')  return v !== 'skip';
  if(f === 'enter') return v === 'enter';
  if(f === 'bull')  return r.side === 'bullish' && v !== 'skip';
  if(f === 'bear')  return r.side === 'bearish' && v !== 'skip';
  if(f === 'pat')   return w;
  if(f === 'any4h') return !w && r.tfs.indexOf('4h') >= 0;        /* any answer, No included */
  if(f === 'both')  return !w && r.tfs.length > 1 && v !== 'skip';
  if(f === 'h4')    return !w && r.tfs.length === 1 && r.tfs[0] === '4h' && v !== 'skip';
  if(f === 'h1')    return !w && r.tfs.length === 1 && r.tfs[0] === '1h' && v !== 'skip';
  return true;
}
/* The full reason. It can carry a calendar event title from an outside feed. */
function reasonOf(e){ return calEsc(e.reason) + (e.level != null ? ' ' + fmtPx(e.level) : ''); }
function reason(r){ return reasonOf(r.entry || {}); }
/* The one-line answer without the leading Yes / Not yet / Maybe valid / No / Watch the pill already says; a row saved
   without it gets the first sentence of the reason. */
function shortWhy(r){
  var e = r.entry || {};
  if(e.short) return unprefixed(reasonOf({reason: e.short, level: e.level})).replace(/\.$/, '');
  return unprefixed(reason(r)).split('. ')[0].replace(/\.$/, '');
}
function unprefixed(t){ return t.replace(/^(No|Not yet|Maybe valid|Watch|Yes[^.]*)\.\s*/, ''); }
/* Yes (early): the 15m is about to cross, or the lower timeframe triggered on a signal bar still forming. The full reason on hover. */
function pillWord(r){ var v = verdict(r); return v === 'enter' && ((r.entry || {}).early || (primary(r) || {}).forming) ? 'Yes (early)' : ANS[v]; }
function ansPill(r){ return '<span class="ans ' + verdict(r) + '" title="' + reason(r) + '">' + pillWord(r) + '</span>'; }
/* The 4H trend and the 15m state at the scan: a Watch row carries them, a divergence row's signal does. */
function rowTrend(r){ return isWatch(r) ? r.trend4h : (primary(r) || {}).trend4h; }
function rowTrendD(r){ var t = isWatch(r) ? r.trend_d : (primary(r) || {}).trend_d; return t == null ? null : t; }
function rowHl(r){ var h = isWatch(r) ? null : (primary(r) || {}).hl; return h == null ? null : h; }
function rowM15(r){ return isWatch(r) ? r.m15 : primaryTf(r) === '1h' ? (primary(r) || {}).m15 : null; }   /* 4H never gives the entry */
function mark(c, t){ return '<span class="mk ' + c + '">' + t + '</span>'; }
function trendMark(t, r, w){
  if(t == null) return mark('n', '\u2013 ' + w);
  var ok = t === (r.side === 'bullish' ? 1 : -1);
  return mark(ok ? 'ok' : 'x', (ok ? '\u2713 ' : '\u00d7 ') + w);
}
function trendCell(r){ return trendMark(rowTrend(r), r, '4H') + ' ' + trendMark(rowTrendD(r), r, 'D'); }
var M15_MARK = {on: ['ok', '\u2713 On side'], almost: ['w', '\u2026 Almost'], against: ['x', '\u00d7 Against']};
function m15Cell(r){ var m = M15_MARK[rowM15(r)] || ['n', '\u2013']; return mark(m[0], m[1]); }
function evCell(r){ return ansPill(r) + '<span class="sub">' + shortWhy(r) + '</span>'; }
function sideHtml(r){
  var s = r.side === 'bullish' ? 'long' : 'short';
  return '<span class="side-' + s + '">' + s + '</span>' + r.tfs.map(function(t){
    return '<span class="tf' + (t === primaryTf(r) ? ' on' : '') + '">' + tfLabel(t) + '</span>'; }).join('');
}
/* k is the tag's name in TIP / TAG_GROUPS (tooltip and colour family); txt is what it says when that differs */
function tag(k, txt){ return '<span class="tag' + (FAM[k] ? ' t-' + FAM[k] : '') + '"' + tip(k) + '>' + (txt || k) + '</span>'; }
/* Every tag of a row, pattern tags first. The Coin cell shows two; the opened row shows all. */
function rowTags(r){      /* [name in TIP, text shown] */
  var t = ((primary(r) || {}).tags || []).map(function(f){ return [f, f]; });
  if(otherSide(r)) t.unshift(['BOTH SIDES', 'BOTH SIDES']);   /* first, so the Coin cell always shows it */
  if(r.plus_pattern) t.unshift(['+ PATTERN', '+ PATTERN']);   /* before even BOTH SIDES */
  (r.venue_tags || []).forEach(function(f){ t.push([f.indexOf('ALSO ON') === 0 ? 'ALSO ON' : f, f]); });
  if(r.macro) t.push(['MACRO', calEsc(r.macro)]);
  ((r.mover || {}).flags || []).forEach(function(f){ t.push([f, f]); });
  if(r.flow && r.flow.quadrant){
    t.push([r.flow.quadrant, r.flow.quadrant]);
    (r.flow.flags || []).forEach(function(f){ t.push([f, f]); });
  }
  return t;
}
function tagChips(r){ return rowTags(r).map(function(x){ return tag(x[0], x[1]); }); }
function tfLabel(tf){ return (TFM[tf] && TFM[tf].label) || tf.replace(/[hd]$/, function(c){ return c.toUpperCase(); }); }
function tfBadge(tf){ return '<span class="tfb">' + calEsc(tfLabel(tf)) + '</span>'; }
/* A chart header's start: the coin and the chart's timeframe */
function chartName(r, tf){ return '<span class="cname"><b>' + calEsc(ptBase(r)) + '</b>' + tfBadge(tf) + '</span>'; }
/* The label on the interactive chart, escaped for the image link's data-tag, which carries it to drawLive() */
function chartTag(r, tf){
  return calEsc(calEsc(r.pair.split(':')[0]) + ' &middot; ' + tfBadge(tf) + ' &middot; ' + calEsc(tvSymbol(r.exchange || scanMeta.exchange, r.pair).split(':')[0]));
}

/* Every coin the scan did not actually analyse gets named here. The point is
   that "3 live setups" must never be readable as "the market is quiet" when
   40 coins silently failed to fetch or the scan was cut off half way. */
function auditLine(m){
  if(!m || !m.dispatched) return '';
  var bits = [];
  bits.push(m.scanned + ' of ' + m.dispatched + ' candidate pairs analysed');
  if(m.vol_rejected) bits.push(m.vol_rejected + ' below the 7-day volume floor');
  if(m.spread_rejected) bits.push(m.spread_rejected + ' spread above 0.1%');
  if(m.atr_rejected)    bits.push(m.atr_rejected + ' 4H ATR outside 0.6-8% of price');
  if(m.short_history)   bits.push(m.short_history + ' timeframe(s) skipped: under 300 completed bars');
  if(m.oi_rejected)     bits.push(m.oi_rejected + ' with a setup dropped: open interest under $5M');
  if(m.old_hidden)      bits.push(m.old_hidden + ' signal' + (m.old_hidden === 1 ? '' : 's') + ' older than __MAX_AGE_D__ days and already No hidden (stopped, replaced or grade C; Maybe valid stays)');
  if(m.no_data)      bits.push(m.no_data + ' returned no usable candles');
  if(m.no_1h)        bits.push(m.no_1h + ' analysed on 4H only (no usable 1H candles)');
  if(m.errors)       bits.push(m.errors + ' errored');
  if(m.no_ticker)    bits.push(m.no_ticker + ' had no 24h volume to pre-filter on');
  var txt = bits.join(' · ');
  if(m.complete === false){
    return '<div class="audit warn">&#9888; This scan did not finish - it was interrupted, so the ' +
           'coins after the cut-off were never looked at. Re-run before trusting an empty result.<br>' + txt + '</div>';
  }
  return txt;
}

/* phones: More opens the last four pages as a sheet above the tab bar; any other click (a page, outside) or Esc closes it */
function mnavOpen(on){
  document.body.classList.toggle('mnav-open', on);
  document.getElementById('mnavTog').setAttribute('aria-expanded', on);
}
document.addEventListener('click', function(e){
  mnavOpen(!!e.target.closest('#mnavTog') && !document.body.classList.contains('mnav-open'));
}, true);      /* capture: some controls stop their clicks from bubbling */
document.addEventListener('keydown', function(e){ if(e.key === 'Escape') mnavOpen(false); });
/* phones: a Details button shows the explanations of its page, or of the opened Scan row when it sits in one. The row is redrawn, so its state is kept here. */
var rowDxOn = false;
function rowDx(on){ rowDxOn = on; document.getElementById('resB').classList.toggle('dopen', on); }
document.addEventListener('click', function(e){
  var b = e.target.closest('.dtog'); if(!b) return;
  if(b.closest('tbody')) rowDx(!rowDxOn);
  b.setAttribute('aria-expanded', b.closest('tbody') ? rowDxOn : b.closest('.page').classList.toggle('dopen'));
});
/* phones: the opened row's own header, the first thing in its detail. Tapping the name closes the row; `dx` adds the Details button. */
function openHead(name, dx){
  return '<div class="ohead"><button type="button" class="oname" aria-expanded="true" title="Close">' + name + '</button>' +
    (dx ? '<button class="dtog" type="button" aria-expanded="' + rowDxOn + '">Details</button>' : '') + '</div>';
}
/* The row a click in a table body toggles: the row itself, or the one whose opened header was tapped. */
function tapRow(e){ var o = e.target.closest('.oname'); return o ? o.closest('tr').previousElementSibling : e.target.closest('tr.row'); }
/* phones: the browser hands a touch that lands near a button to that button, so a tap on a coin's name opened the pattern chip under it.
   The tag button under a click, only when the finger itself was on it (4px of slack); a mouse or keyboard click always counts. */
var tapAt = null;
document.addEventListener('touchend', function(e){ var t = e.changedTouches[0]; tapAt = [t.clientX, t.clientY, e.timeStamp]; }, true);
function chipHit(e, sel){
  var c = e.target.closest(sel); if(!c || !tapAt || e.timeStamp - tapAt[2] > 500) return c;
  var b = c.getBoundingClientRect(), x = tapAt[0], y = tapAt[1];
  return x > b.left - 4 && x < b.right + 4 && y > b.top - 4 && y < b.bottom + 4 ? c : null;
}
/* phones: the opened row's header lands just under the top bar with the chart below it; a row closed from further down comes back into view.
   Says whether it did the scrolling. */
function showOpen(row){
  if(!row || !matchMedia('(max-width:640px)').matches) return false;
  var open = row.getAttribute('aria-expanded') === 'true' && row.nextElementSibling;
  (open || row).scrollIntoView({block: open ? 'start' : 'nearest'});
  return true;
}

/* phones: a Scan row shows the tags that fit on one line, whole; the rest are counted into its "+N".
   shortcut: fitted when the table is drawn or the page shown, not on rotate or resize; the next redraw refits. */
function fitTags(){
  if(!matchMedia('(max-width:640px)').matches) return;
  document.querySelectorAll('#resB td.coin .sub').forEach(function(s){
    var c = s.querySelectorAll('.tag:not(.tcut)'), m = s.lastElementChild, i = c.length;
    if(!m || !c[0].offsetParent) return;      /* no tags, or the page is not shown: nothing to measure */
    if(/^\+\d+$/.test(m.textContent)) i--; else m = null;
    while(i > 1 && s.lastElementChild.offsetTop > c[0].offsetTop){
      if(!m){ m = document.createElement('span'); m.className = 'tag'; s.appendChild(m); }
      c[--i].classList.add('tcut');
      m.textContent = '+' + ((parseInt(m.textContent, 10) || 0) + (/^\+\d+$/.test(c[i].textContent) ? parseInt(c[i].textContent, 10) : 1));      /* a folded "+2 patterns" counts as 2 */
    }
  });
}
if(document.fonts && document.fonts.ready) document.fonts.ready.then(fitTags);      /* the web font is wider than the fallback */

var curPg = 'scan';
function showPg(name){
  curPg = name;
  document.querySelectorAll('.page').forEach(function(p){ p.classList.remove('active'); });
  document.getElementById('pg-' + name).classList.add('active');
  document.querySelectorAll('.nav-btn').forEach(function(b, i){
    b.classList.toggle('active', b.dataset.pg === name);
    if(b.dataset.pg === name) document.getElementById('mnavTog').classList.toggle('active', i > 3);      /* phones: More is lit for the pages in its sheet */
  });
  if(name === 'scan') fitTags();
  if(name === 'early') loadEarly();
  if(name === 'movers') loadMovers();
  if(name === 'patterns') loadPatterns();
  if(name === 'calendar') loadCalendar();
  if(name === 'news') loadNews();
}
document.querySelectorAll('.nav-btn').forEach(function(b){
  b.addEventListener('click', function(){ showPg(b.dataset.pg); });
});

var TH = {chg:__MOVER_CHG__, vol:__MOVER_VOL__, rng:__MOVER_RNG__, edge:__MOVER_EDGE__, thinM:__MOVER_THIN_M__,
          build:__MOVER_BUILD__, buildPos:__MOVER_BUILD_POS__,
          oiVol:__OI_VOL__, fundSpot:__FUND_SPOT__, fundCrowd:__FUND_CROWD__, fundSqueeze:__FUND_SQUEEZE__};
var PT_ONLY = ' Context only, not an entry signal.';
var PT_DIAG = ' On the Patterns tab it is at the line (the last close within 0.5 ATR of it), near the line (the last close within 1.5 ATR of it, on its unbroken side) or broke out (a close beyond it in the last 3 candles, and still beyond it).' + PT_ONLY;
var TIP = {
  'NEW LONGS':       'Price up + OI up: new money opening longs. A real trend if funding is not rich.',
  'NEW SHORTS':      'Price down + OI up: new money opening shorts. A real downtrend, or a squeeze being loaded.',
  'SHORT COVERING':  'Price up + OI down: shorts closing, not buyers arriving. Movement without new conviction.',
  'CAPITULATION':    'Price down + OI down: longs closing. Movement without new conviction.',
  'SPOT-LED':        'New longs with funding at or below ' + TH.fundSpot + '%/day: buyers are in spot while shorts fight it. The healthy version.',
  'CROWDED LONGS':   'New longs with funding at or above ' + TH.fundCrowd + '%/day: leverage arriving late and paying for it.',
  'SQUEEZE FUEL':    'New shorts with funding at or below ' + TH.fundSqueeze + '%/day: shorts are crowded and paying. Fuel for a squeeze.',
  'HIGH OI/VOL':     'Open interest above ' + TH.oiVol + 'x average daily volume: positions cannot exit without moving price. A crowding warning, no direction.',
  'VOLUME SPIKE':    'Traded value at ' + TH.vol + 'x+ this coin\'s own 20-day average. Trigger.',
  'RANGE EXPANSION': 'True range at ' + TH.rng + 'x+ this coin\'s own 20-day ATR. Trigger.',
  'BIG MOVE':        'Close-to-close move of ' + TH.chg + '%+ on the last completed day. Trigger.',
  'AT RANGE HIGH':   'Within ' + TH.edge + '% of the 7-day high.',
  'ABOVE 7D HIGH':   'Price has traded through the 7-day high.',
  'AT RANGE LOW':    'Within ' + TH.edge + '% of the 7-day low.',
  'BELOW 7D LOW':    'Price has traded through the 7-day low.',
  'BUILDING':        'Not a mover yet, and no direction: the last 3 days\' traded value is at ' + TH.build + 'x+ this coin\'s own 20-day average, which comes before a mover day more often than for other quiet coins. In the backtest 36-37% were movers the next day (any quiet coin: 22-28%), so most were not. Context only: no direction, not an entry signal.',
  'BUILDING AT HIGHS': 'Not a mover yet, and no direction: volume is building (3-day traded value at ' + TH.build + 'x+ the 20-day average) and price is in the top ' + (100 - TH.buildPos) + '% of its 20-day range, which comes before a mover day more often than for other quiet coins. In the backtest 42-45% were movers the next day (any quiet coin: 22-28%), so more than half were not. Context only: no direction, not an entry signal.',
  'TRIPLE':          'The trough before A also diverges from A: three troughs in a row, price lower each time, MACD higher each time.',
  'W-PATTERN':       'The bump between A and B is at least half the MACD range of the leg: a clear W (M for bearish).',
  'LTF TRIGGER':     'The lower timeframe (1H for a 4H signal, 15m for a 1H signal) has crossed its MACD and closed beyond its last swing since B.',
  '15M TRIGGER':     '4H signals only: the 15m chart has crossed its MACD and closed beyond its last swing since B, within 8 hours of the 4H close. Context only: a 4H row never answers Yes.',
  'MACRO':           'A calendar print due within 24 hours that this row\'s answer does not name: a curated market mover that never blocks (BoJ / ECB / BoE rates, GDP, retail sales, ISM, FOMC minutes, ...), or a USD print that can block (CPI, PCE, PPI, jobs, FOMC rate, Fed Chair) but is outside this timeframe\'s wait window (12h on 4H, 4h on 1H) or the answer is already No / Not yet for another reason. The sooner one is shown. Context only.',
  '7d OI':           'Change in the coin\'s open interest over the last 7 days. Rising = positions being opened, falling = positions being closed. Read it with price: the four positioning tags below are exactly that combination. n/a = too little OI history. On OKX it covers all of the coin\'s contracts, not just this one.',
  'ZERO-LINE CROSS': 'The MACD line has already crossed zero since the signal bar.',
  '+ PATTERN':       'A 1H divergence on a coin that also has a 1H chart pattern breakout (flag, triangle, diagonal line) on the same side. Listed first within its answer. Context only.',
  'WITH TREND':      'The BTC 4H state agrees with the signal (BULL: RSI above 55 and close above its 200 EMA; BEAR: RSI below 45 and close below it) and so does the coin\'s own 200 EMA. A tag only.',
  'COUNTER TREND':   'BTC (BULL or BEAR) or the coin\'s 200 EMA disagrees with the signal, or BTC data is missing. A tag only: it does not change the answer.',
  'CHOP':            'BTC 4H is neither BULL nor BEAR: RSI between 45 and 55, or RSI and the 200 EMA disagree. The BTC score points are not earned.',
  'PARTIAL DATA':    'Some score context could not be checked (higher timeframe, open interest or funding, or BTC). It is left out and the score is what was earned out of what could be checked, scaled to 100. In practice it is the open interest change into B: unreadable when price extreme B falls on the first bar of wave B (there is no interval to measure), when the exchange has no hourly OI history that far back, or when the venue reports no funding.',
  'NOT ON BINANCE':  'All-exchanges scan only. Binance does not list this coin, so its data comes from whichever of OKX / Bybit trades more of it (the venue is Data from on the Market card of the opened row).',
  'BOTH SIDES':      'This coin has a long and a short row in the same scan (a divergence or a Watch pattern). On the same timeframe the newer completed signal replaces the older one, which answers No. On different timeframes (say a 4H short and a 1H long) both stay: separate trades, often a bounce inside a bigger move. Open the row to see the other side.',
  'ALSO ON':         'All-exchanges scan only. The same divergence, same side and timeframe, also fires on the named venue(s) within one bar of this one. Confirmation only: it adds no points. A venue that could not be fetched is simply not named.',
  'FLAG':            'A sharp move of 3 ATR within 10 candles (the pole), then 5 to 30 candles drifting against it or sideways between two near-parallel lines, giving back under half of the move, on lower average volume than the pole (counted up to the candle before any break). A bull flag follows a rise, a bear flag a fall. On the Patterns tab it is forming (price inside the flag) or broke out (a close above a bull flag\'s top line or below a bear flag\'s bottom line in the last 3 candles, and still beyond it).' + PT_ONLY,
  'TRIANGLE':        'Two lines closing in, with 5 touches or more between them, shown from halfway to nine tenths of the way to the point where they meet. A flat top makes it ascending, a flat bottom descending, neither symmetrical. On the Patterns tab it is forming (price inside the triangle) or broke out (a close beyond either line in the last 3 candles, and still beyond it).' + PT_ONLY,
  'DIAGONAL RESISTANCE': 'A line through 3 swing highs or more, falling by more than 1 ATR from its first touch to the last candle, at least 30 candles apart end to end, with no close more than 0.3 ATR beyond it between its first and last touch.' + PT_DIAG,
  'DOUBLE TOP / BOTTOM': 'Two swing highs (a top) or lows (a bottom) 10 to 100 candles apart and level with each other (within 0.3 ATR), with a reversal of at least 2.5 ATR between them; the neckline is the opposite extreme between them. It is listed for 30 candles after the second high or low; a break after that does not count. On the Patterns tab it is forming (price has not closed beyond the neckline) or broke out (a close beyond it by more than 0.3 ATR in the last 3 candles, and still beyond it). The mirror image exists: a double top is bearish, a double bottom bullish.' + PT_ONLY,
  'HEAD AND SHOULDERS': 'Three swing highs (or lows, inverse) across at most 120 candles: a head at least 1 ATR beyond both shoulders in the wicks and 0.5 ATR in the candle bodies, the shoulders within 1.5 ATR of each other, and the right leg 0.4 to 2.5 times the left in candles, joined by a neckline through the two swings between them, at least 3 ATR from the head. It need not be perfect. A choppy shoulder is allowed: up to 2 small swings between the head and a shoulder are skipped (each no further out than the shoulder, and under half the shoulder-to-neckline height in size), so the shoulder is the outermost one that fits. The head stands out: each shoulder sits at least 55% of the head-to-neckline height away from the head, on a neckline that moves at most 40% of that height; or at least 30% on a flatter neckline (at most 20%). It ends if a close after the right shoulder goes more than 0.5 ATR past that shoulder, and it must break within its own width (no more candles after the right shoulder than between the shoulders). On the Patterns tab it is forming, broke out (a close beyond the neckline by more than 0.3 ATR in the last 3 candles, and still beyond it) or retest: for as many candles after the break as the pattern is wide, when price ran at least 2 ATR past the neckline and one of the last 3 candles came back within 1 ATR of it (a wick through it counts), unless a close went back through it by more than 0.3 ATR. The inverse is the bullish mirror.' + PT_ONLY,
  'WEDGE':           'Two lines closing in and both sloping the same way by more than 1 ATR, with 5 touches or more, shown from halfway to nine tenths of the way to the point where they meet. A rising wedge is bearish, a falling wedge bullish. On the Patterns tab it is forming or broke out (a close in the last 3 candles beyond the upper line of a falling wedge or the lower line of a rising one, and still beyond it).' + PT_ONLY,
  'DIAGONAL SUPPORT':    'A line through 3 swing lows or more, rising by more than 1 ATR from its first touch to the last candle, at least 30 candles apart end to end, with no close more than 0.3 ATR beyond it between its first and last touch.' + PT_DIAG
};
function tip(k){ return TIP[k] ? ' title="' + TIP[k] + '"' : ''; }

/* ── Tags page: built from TIP so it cannot drift from the hover text ─────── */
/* [heading, colour family ('' = plain), tags] */
var TAG_GROUPS = [
  ['Pattern tags (about the divergence itself)', 'pattern', ['TRIPLE','W-PATTERN','LTF TRIGGER','15M TRIGGER','ZERO-LINE CROSS']],
  ['Regime (BTC 4H; a tag only)', '', ['WITH TREND','CHOP','COUNTER TREND']],
  ['Chart pattern on the same side (listed first)', 'flow', ['+ PATTERN']],
  ['Score', 'caution', ['PARTIAL DATA']],
  ['Exchanges (All scan only, e.g. ALSO ON OKX, BYBIT)', 'caution', ['NOT ON BINANCE','ALSO ON']],
  ['Direction', 'caution', ['BOTH SIDES']],
  ['Calendar (shown with the print and its countdown, e.g. MACRO BOJ Policy Rate in 6h)', 'caution', ['MACRO']],
  ['Open interest: 7-day positioning', 'flow', ['7d OI','NEW LONGS','NEW SHORTS','SHORT COVERING','CAPITULATION']],
  ['Open interest: funding and crowding', 'flow', ['SPOT-LED','CROWDED LONGS','SQUEEZE FUEL','HIGH OI/VOL']],
  ['Daily movers (the last completed day) and quiet coins with volume building', 'mover', ['VOLUME SPIKE','RANGE EXPANSION','BIG MOVE','AT RANGE HIGH','ABOVE 7D HIGH','AT RANGE LOW','BELOW 7D LOW','BUILDING','BUILDING AT HIGHS']],
  ['Chart patterns (the Patterns tab, 4H and 1H; context only, not entry signals)', '', ['FLAG','TRIANGLE','DIAGONAL RESISTANCE','DIAGONAL SUPPORT','DOUBLE TOP / BOTTOM','HEAD AND SHOULDERS','WEDGE']]
];
var FAM = {};
TAG_GROUPS.forEach(function(g){ g[2].forEach(function(k){ FAM[k] = g[1]; }); });
FAM['ALSO ON'] = 'venue';     /* a confirmation, unlike its group-mate NOT ON BINANCE */

/* ── Tags page samples: fixed made-up numbers that meet the tag's real thresholds (TH) ── */
/* Mover tags: p = waypoints [day, close] for 24 daily candles; vols are traded value (volume x close,
   analyse_mover's notional), quiet except the last `hot` days; f = the facts the tag tests.
   Divergence tags: price over MACD, marks = the troughs. OI tags: 7 daily price and OI points. */
var SAMPLES = {
  'VOLUME SPIKE':    {p: [[0,100],[9,104],[17,99],[23,102]], hot: [2.6], f: ['vol_mult'],
                      alt: 'Daily candles over daily volume: the last volume bar is far above the 20-day average and the ' + TH.vol + 'x line'},
  'RANGE EXPANSION': {p: [[0,101],[10,98],[18,102],[23,100]], wide: 0.02, f: ['range_mult'],
                      alt: 'Daily candles: the last one spans a far wider high-to-low range than the days before it'},
  'BIG MOVE':        {p: [[0,99],[10,102],[22,100],[23,107]], f: ['chg_pct'],
                      alt: 'Daily candles: the last close is far above the close of the day before'},
  'AT RANGE HIGH':   {p: [[0,96],[10,99],[16,98],[21,104],[22,102.5],[23,103.4]], f: ['to_r_hi_pct'],
                      alt: 'Daily candles: the last close sits just under the highest high of the last 7 days'},
  'ABOVE 7D HIGH':   {p: [[0,98],[12,101],[17,99],[22,101],[23,104]], top: 1, f: ['to_r_hi_pct'],
                      alt: 'Daily candles: the last one closes on its high, above every high of the 6 days before'},
  'AT RANGE LOW':    {p: [[0,104],[10,101],[16,102],[21,96],[22,97.5],[23,96.6]], f: ['to_r_lo_pct'],
                      alt: 'Daily candles: the last close sits just above the lowest low of the last 7 days'},
  'BELOW 7D LOW':    {p: [[0,102],[12,99],[17,101],[22,99],[23,96]], bottom: 1, f: ['to_r_lo_pct'],
                      alt: 'Daily candles: the last one closes on its low, below every low of the 6 days before'},
  'BUILDING':        {p: [[0,100],[5,106],[11,96],[17,103],[20,99],[23,100.5]], hot: [1.6,1.75,1.9], f: ['vol3_mult','pos_in_20d'],
                      alt: 'Daily candles in the middle of their 20-day range, with the last three volume bars above the average'},
  'BUILDING AT HIGHS': {p: [[0,100],[5,97],[10,104],[14,100],[20,105],[23,107]], hot: [1.6,1.75,1.9], f: ['vol3_mult','pos_in_20d'],
                      alt: 'Daily candles near the top of their 20-day range, with the last three volume bars above the average'},
  'TRIPLE':          {price: [9.6,9,8.5,8,8.5,8.9,9.2,9,8.7,8.3,7.9,7.6,7.4,7.8,8.2,8.5,8.3,8,7.6,7.2,6.95,6.8,7.2,7.6,7.9],
                      macd: [-1,-1.8,-2.5,-3,-2.4,-1.7,-1.2,-1.1,-1.4,-1.7,-2,-2.15,-2.2,-1.8,-1.3,-1,-1,-1.1,-1.2,-1.3,-1.35,-1.4,-1,-0.6,-0.3], marks: [3,12,21],
                      alt: 'Price over MACD: three price lows, each lower, against three MACD lows, each higher, ringed and joined'},
  'W-PATTERN':       {price: [9.4,9,8.6,8.2,8,8.3,8.7,9,9.1,8.9,8.6,8.2,7.9,7.6,7.4,7.3,7.2,7.5,7.9,8.2,8.4,8.5],
                      macd: [-1.2,-1.8,-2.4,-2.8,-3,-2.3,-1.4,-0.7,-0.4,-0.5,-0.8,-1.1,-1.4,-1.6,-1.7,-1.78,-1.8,-1.4,-0.9,-0.6,-0.4,-0.3], marks: [4,16],
                      alt: 'Price over MACD: a lower price low against a higher MACD low, with a tall MACD bump between them, a W'},
  'ZERO-LINE CROSS': {price: [9.4,9,8.6,8.2,7.9,8.3,8.7,8.9,8.7,8.4,8.1,7.8,7.6,7.5,7.4,7.7,8.1,8.5,8.8,9,9.2,9.3],
                      macd: [-0.8,-1.4,-2,-2.5,-2.8,-2.2,-1.5,-1.1,-1.2,-1.4,-1.6,-1.7,-1.8,-1.85,-1.9,-1.4,-0.9,-0.4,0.1,0.6,1,1.2], marks: [4,14],
                      alt: 'Price over MACD: a lower price low against a higher MACD low, then the MACD line rises through zero'},
  'NEW LONGS':       {price: [100,101,99.5,102,103.5,103,105], oi: [50,51,53,52,55,57,58], alt: 'Seven days of price rising over open interest rising'},
  'NEW SHORTS':      {price: [105,104,104.5,102,101,101.5,99], oi: [50,51,53,52,55,57,58], alt: 'Seven days of price falling over open interest rising'},
  'SHORT COVERING':  {price: [100,101,99.5,102,103.5,103,105], oi: [58,57,55,56,53,51,50], alt: 'Seven days of price rising over open interest falling'},
  'CAPITULATION':    {price: [105,104,104.5,102,101,101.5,99], oi: [58,57,55,56,53,51,50], alt: 'Seven days of price falling over open interest falling'},
  /* Chart patterns: w = waypoints [bar, price, 'h' a high | 'l' a low | ''] the candles pass through; lines = [bar, price,
     bar, price, 'h' over the highs | 'l' under the lows] through the first and last touch; brk = the first candle let past them. */
  'FLAG':            {w: [[0,100,''],[8,101,''],[14,99.5,''],[20,100,'l'],[28,112,'h'],[31,108.6,'l'],[34,111.2,'h'],[37,107.8,'l'],[40,110.4,'h'],[43,107,'l'],[44,108.2,'']],
                      lines: [[28,112,40,110.4,'h'],[31,108.6,43,107,'l']], pole: [20,100,28,112], amp: 0.5, names: ['upper','lower'], say: 'forming',
                      alt: 'Candles: a sharp rise shaded as the pole, then a slow drift down between two parallel lines, each touch ringed'},
  'TRIANGLE':        {w: [[0,100,''],[10,110,'h'],[18,96,'l'],[26,107,'h'],[34,98.5,'l'],[42,104,'h'],[46,101.5,'']],
                      lines: [[10,110,42,104,'h'],[18,96,34,98.5,'l']], amp: 0.7, names: ['upper','lower'], say: 'forming',
                      alt: 'Candles: lower highs and higher lows between a falling and a rising line that close in, five touches ringed'},
  'DIAGONAL RESISTANCE': {w: [[0,114,''],[8,120,'h'],[16,108,'l'],[26,115,'h'],[35,104,'l'],[44,110,'h'],[49,103.5,'l'],[51,107,''],[52,110.5,'']],
                      lines: [[8,120,44,110,'h']], brk: 52, amp: 0.7, names: ['resistance'], say: 'broke out',
                      alt: 'Candles: a falling line across three swing highs, ringed, and the last candle closing above it'},
  'DIAGONAL SUPPORT': {w: [[0,97,''],[6,95,'l'],[15,104,'h'],[24,99.5,'l'],[33,109,'h'],[42,104,'l'],[47,110,'h'],[50,106.6,'']],
                      lines: [[6,95,42,104,'l']], amp: 0.7, names: ['support'], say: 'at the line',
                      alt: 'Candles: a rising line under three swing lows, ringed, with price back down at it'},
  /* ring = extra touches off the lines (the lows of a bottom): [bar] of a waypoint */
  'DOUBLE TOP / BOTTOM': {w: [[0,110,''],[15,100,'l'],[30,106,''],[45,100.1,'l'],[55,104,'']],
                      lines: [[15,106,55,106,'h']], ring: [15,45], amp: 0.7, names: ['neckline'], say: 'forming',
                      alt: 'Candles: two lows at the same level with a rally between them, a flat neckline from the first low across the rally high to the last candle, only the two lows ringed; a double top is the upside-down version'},
  'HEAD AND SHOULDERS': {w: [[0,110,''],[15,101,'l'],[25,105.2,'h'],[35,94,'l'],[45,105.7,'h'],[55,101.3,'l'],[65,103.5,'']],
                      lines: [[25,105.2,45,105.7,'h']], ring: [15,35,55], amp: 0.7, names: ['neckline'], say: 'forming',
                      alt: 'Candles: three lows, the middle one the lowest, joined by a neckline over the two rallies, all five touches ringed; the upside-down version is a head and shoulders top'},
  'WEDGE':           {w: [[0,112,''],[10,120,'h'],[20,106.4,'l'],[30,114,'h'],[40,103.2,'l'],[50,108,'h'],[60,100,'l'],[70,101,'']],
                      lines: [[10,120,50,108,'h'],[20,106.4,60,100,'l']], amp: 0.7, names: ['upper','lower'], say: 'forming',
                      alt: 'Candles: lower highs and lower lows between two falling lines that close in, six touches ringed; a rising wedge is the upside-down version'}
};
var TAG_SAMPLES = Object.keys(SAMPLES);
function mean(a){ return a.reduce(function(s, x){ return s + x; }, 0) / a.length; }
/* The numbers analyse_mover measures, computed the same way (live price = the last close). */
function moverFacts(cs, v){
  var n = cs.length, last = cs[n - 1].c;
  var tr = cs.map(function(k, i){ return i ? Math.max(k.h - k.l, Math.abs(k.h - cs[i - 1].c), Math.abs(k.l - cs[i - 1].c)) : 0; });
  var hi = function(a){ return Math.max.apply(null, a.map(function(k){ return k.h; })); };
  var lo = function(a){ return Math.min.apply(null, a.map(function(k){ return k.l; })); };
  var m = {avg_prev: mean(v.slice(-21, -1)), avg20: mean(v.slice(-20)),
           hi20: hi(cs.slice(-20)), lo20: lo(cs.slice(-20)), r_hi: hi(cs.slice(-7)), r_lo: lo(cs.slice(-7))};
  m.vol_mult = v[n - 1] / m.avg_prev;
  m.vol3_mult = mean(v.slice(-3)) / m.avg20;
  m.range_mult = tr[n - 1] / mean(tr.slice(-21, -1));
  m.chg_pct = Math.abs(last / cs[n - 2].c - 1) * 100;
  m.pos_in_20d = (last - m.lo20) / (m.hi20 - m.lo20) * 100;
  m.to_r_hi_pct = (m.r_hi - last) / last * 100;
  m.to_r_lo_pct = (last - m.r_lo) / last * 100;
  return m;
}
function lineAt(L, i){ return L[1] + (L[3] - L[1]) * (i - L[0]) / (L[2] - L[0]); }
/* A pattern sample's candles: through the waypoints, wicks touching the lines exactly at the touches and kept
   inside them everywhere else (up to brk), so no close is beyond a line before the break. */
function patSampleData(s){
  var w = s.w, n = w[w.length - 1][0] + 1, d = s.amp * 0.5, g = d * 0.3, end = s.brk ? s.brk - 1 : n - 1, cs = [];
  var adj = function(p){ return p[2] === 'h' ? p[1] - d : p[2] === 'l' ? p[1] + d : p[1]; };
  for(var i = 0, j = 0; i < n; i++){
    while(w[j + 1][0] < i) j++;
    var a = w[j], b = w[j + 1], at = i === a[0] ? a : i === b[0] ? b : null;
    var c = at ? adj(at) : adj(a) + (adj(b) - adj(a)) * (i - a[0]) / (b[0] - a[0]) + d * Math.sin(i * 2.3);
    var o = i ? cs[i - 1].c : c - d;
    var h = Math.max(o, c) + d * (0.3 + 0.5 * Math.abs(Math.sin(i * 1.3))), l = Math.min(o, c) - d * (0.3 + 0.5 * Math.abs(Math.cos(i * 1.7)));
    if(at && at[2] === 'h'){ h = at[1]; o = Math.min(o, h - g); }
    if(at && at[2] === 'l'){ l = at[1]; o = Math.max(o, l + g); }
    s.lines.forEach(function(L){
      if(i < L[0] || i > end) return;
      var v = lineAt(L, i);
      if(L[4] === 'h'){ h = Math.min(h, v); o = Math.min(o, v - g); c = Math.min(c, v - g); }
      else { l = Math.max(l, v); o = Math.max(o, v + g); c = Math.max(c, v + g); }
    });
    cs.push({o: o, h: Math.max(h, o, c), l: Math.min(l, o, c), c: c});
  }
  var rings = w.filter(function(p){ return p[2] && s.lines.some(function(L){ return L[4] === p[2] && L[0] <= p[0] && p[0] <= L[2]; }); })
               .map(function(p){ return [p[0], p[1]]; });
  (s.ring || []).forEach(function(b){ w.forEach(function(p){ if(p[0] === b) rings.push([p[0], p[1]]); }); });
  return {candles: cs, lines: s.lines, rings: rings, pole: s.pole || null};
}
function tagSampleData(k){
  var s = SAMPLES[k];
  if(!s) return null;
  if(s.lines) return patSampleData(s);
  if(!s.p) return s;
  var cs = [], vols = [];
  for(var i = 0, j = 0; i < 24; i++){
    while(s.p[j + 1][0] < i) j++;
    var a = s.p[j], b = s.p[j + 1], at = i === a[0] || i === b[0];
    var c = (a[1] + (b[1] - a[1]) * (i - a[0]) / (b[0] - a[0])) * (at ? 1 : 1 + 0.008 * Math.sin(i * 2.3));
    var o = i ? cs[i - 1].c : c * 0.995, w = 0.005 + 0.004 * Math.abs(Math.sin(i * 1.3));
    cs.push({o: o, h: Math.max(o, c) * (1 + w), l: Math.min(o, c) * (1 - w), c: c});
    vols.push(1 + 0.15 * Math.sin(i * 1.9) + 0.1 * Math.cos(i * 0.7));
  }
  var z = cs[23], hot = s.hot || [];
  if(s.wide){ z.h *= 1 + s.wide; z.l *= 1 - s.wide; }
  if(s.top) z.h = z.c;
  if(s.bottom) z.l = z.c;
  vols.splice(24 - hot.length, hot.length);
  vols = vols.concat(hot);
  var m = moverFacts(cs, vols), facts = {};
  s.f.forEach(function(x){ facts[x] = Math.round(m[x] * 100) / 100; });
  return {candles: cs, vols: vols, facts: facts};
}
function r1(x){ return Math.round(x * 10) / 10; }
function svgLine(x1, y1, x2, y2, col, extra){
  return '<line x1="' + r1(x1) + '" y1="' + r1(y1) + '" x2="' + r1(x2) + '" y2="' + r1(y2) + '" style="stroke:var(--' + col + ')"' + (extra || '') + '/>';
}
function svgRing(x, y){ return '<circle cx="' + r1(x) + '" cy="' + r1(y) + '" r="4.5" fill="none" stroke-width="1.6" style="stroke:var(--wait)"/>'; }
function svgPath(pts, col, extra){ return '<polyline points="' + pts.map(function(p){ return r1(p[0]) + ',' + r1(p[1]); }).join(' ') + '" fill="none" stroke-width="1.5" style="stroke:var(--' + col + ')"' + (extra || '') + '/>'; }
/* labs: [y, text, colour] in the right margin, nudged apart so none overlap */
function svgWrap(k, body, labs){
  labs.sort(function(a, b){ return a[0] - b[0]; });
  labs.forEach(function(l, i){ l[0] = Math.max(l[0], i ? labs[i - 1][0] + 15 : 8); });
  for(var i = labs.length - 1; i >= 0; i--) labs[i][0] = Math.min(labs[i][0], i < labs.length - 1 ? labs[i + 1][0] - 15 : 143);
  return '<svg viewBox="0 0 320 150" role="img" aria-label="' + SAMPLES[k].alt + '">' + body + labs.map(function(l){
    return '<text x="256" y="' + r1(l[0] + 4) + '" style="fill:var(--' + l[2] + ')">' + l[1] + '</text>'; }).join('') + '</svg>';
}
function moverSvg(k, d){
  var cs = d.candles, v = d.vols, n = cs.length, m = moverFacts(cs, v), f = SAMPLES[k].f[0];
  var spike = f === 'vol_mult', build = f === 'vol3_mult', slot = 244 / n, bw = slot * 0.6, s = '', labs = [];
  var hi = Math.max.apply(null, cs.map(function(c){ return c.h; })), lo = Math.min.apply(null, cs.map(function(c){ return c.l; }));
  var pad = (hi - lo) * 0.08; hi += pad; lo -= pad;
  var X = function(i){ return 4 + (i + 0.5) * slot; }, Y = function(p){ return 8 + (hi - p) / (hi - lo) * 72; };
  var avg = spike ? m.avg_prev : m.avg20, thr = spike ? TH.vol : TH.build, hot = spike ? 1 : build ? 3 : 0;
  var vmax = Math.max(Math.max.apply(null, v), hot ? avg * thr : 0) * 1.1, V = function(x){ return 146 - x / vmax * 54; };
  var lvl = function(p, x0, txt, col, dash){ s += svgLine(x0, p, 248, p, col, ' stroke-dasharray="' + dash + '"'); labs.push([p, txt, col]); };
  if(build){
    var top = m.lo20 + TH.buildPos / 100 * (m.hi20 - m.lo20), x0 = X(n - 20) - bw;
    s += '<rect x="' + r1(x0) + '" y="' + r1(Y(m.hi20)) + '" width="' + r1(248 - x0) + '" height="' + r1(Y(top) - Y(m.hi20)) + '" style="fill:var(--yes)" opacity="0.13"/>';
    lvl(Y(m.hi20), x0, '20d high', 'tx2', '2 3');
    lvl(Y(top), x0, 'top ' + (100 - TH.buildPos) + '%', 'tx2', '2 3');
    lvl(Y(m.lo20), x0, '20d low', 'tx2', '2 3');
  }
  if(f === 'to_r_hi_pct' || f === 'to_r_lo_pct'){
    lvl(Y(m.r_hi), X(n - 7) - bw, '7d high', 'tx2', '2 3');
    lvl(Y(m.r_lo), X(n - 7) - bw, '7d low', 'tx2', '2 3');
  }
  if(f === 'chg_pct') lvl(Y(cs[n - 2].c), 4, 'prev close', 'tx2', '2 3');
  cs.forEach(function(c, i){
    var col = f === 'range_mult' && i === n - 1 ? 'wait' : c.c >= c.o ? 'yes' : 'short';
    s += svgLine(X(i), Y(c.h), X(i), Y(c.l), col) +
         '<rect x="' + r1(X(i) - bw / 2) + '" y="' + r1(Y(Math.max(c.o, c.c))) + '" width="' + r1(bw) + '" height="' + r1(Math.max(1, Math.abs(Y(c.o) - Y(c.c)))) + '" style="fill:var(--' + col + ')"/>' +
         '<rect x="' + r1(X(i) - bw / 2) + '" y="' + r1(V(v[i])) + '" width="' + r1(bw) + '" height="' + r1(146 - V(v[i])) + '" style="fill:var(--' + (i >= n - hot ? 'wait' : 'tx3') + ')"' + (i >= n - hot ? '' : ' opacity="0.5"') + '/>';
  });
  if(hot){
    lvl(V(avg), 4, '20d avg', 'tx2', '5 3');
    lvl(V(avg * thr), 4, thr + 'x avg', 'wait', '5 3');
  }
  if(f === 'range_mult') labs.push([Y((cs[n - 1].h + cs[n - 1].l) / 2), r1(m.range_mult) + 'x ATR', 'wait']);
  if(f !== 'vol_mult' && f !== 'range_mult') s += svgRing(X(n - 1), Y(cs[n - 1].c));
  if(f === 'chg_pct') labs.push([Y(cs[n - 1].c), '+' + r1(m.chg_pct) + '%', 'wait']);
  return svgWrap(k, s, labs);
}
/* Two stacked lines (price on top, y 8-66 and 84-142); draw(points, panel index) adds the marks. */
function twoLines(k, a, b, names, cols, draw){
  var s = '', labs = [];
  [a, b].forEach(function(vals, j){
    var t = j ? 84 : 8, h = 58, hi = Math.max.apply(null, vals), lo = Math.min.apply(null, vals);
    var pts = vals.map(function(x, i){ return [6 + i * 242 / (vals.length - 1), t + (hi - x) / (hi - lo) * h]; });
    if(lo < 0 && hi > 0){ var z = t + hi / (hi - lo) * h; s += svgLine(6, z, 248, z, 'tx3', ' stroke-dasharray="2 3"'); labs.push([z, 'zero', 'tx3']); }
    s += svgPath(pts, cols[j]) + (draw ? draw(pts, j) : '');
    labs.push([pts[pts.length - 1][1], names[j], cols[j]]);
  });
  return svgWrap(k, s, labs);
}
/* Candles, the lines solid to the last candle and dashed 8 candles on (as the pattern chart draws them),
   rings on the touches, a flag's pole shaded. */
function patternSvg(k, d){
  var s = SAMPLES[k], cs = d.candles, last = cs.length - 1, ext = 8, slot = 244 / (last + 1 + ext), bw = slot * 0.6, out = '', labs = [];
  var ys = [];
  cs.forEach(function(c){ ys.push(c.h, c.l); });
  d.lines.forEach(function(L){ ys.push(lineAt(L, last + ext)); });
  var hi = Math.max.apply(null, ys), lo = Math.min.apply(null, ys), pad = (hi - lo) * 0.06; hi += pad; lo -= pad;
  var X = function(i){ return 4 + (i + 0.5) * slot; }, Y = function(p){ return 8 + (hi - p) / (hi - lo) * 134; };
  if(d.pole){
    var p = d.pole;
    out += '<rect x="' + r1(X(p[0]) - bw / 2) + '" y="' + r1(Y(p[3])) + '" width="' + r1(X(p[2]) - X(p[0]) + bw) + '" height="' + r1(Y(p[1]) - Y(p[3])) + '" style="fill:var(--wait)" opacity="0.15"/>';
  }
  cs.forEach(function(c, i){
    var col = c.c >= c.o ? 'yes' : 'short';
    out += svgLine(X(i), Y(c.h), X(i), Y(c.l), col) +
           '<rect x="' + r1(X(i) - bw / 2) + '" y="' + r1(Y(Math.max(c.o, c.c))) + '" width="' + r1(bw) + '" height="' + r1(Math.max(1, Math.abs(Y(c.o) - Y(c.c)))) + '" style="fill:var(--' + col + ')"/>';
  });
  d.lines.forEach(function(L, j){
    out += svgLine(X(L[0]), Y(L[1]), X(last), Y(lineAt(L, last)), 'wait', ' stroke-width="1.5"') +
           svgLine(X(last), Y(lineAt(L, last)), X(last + ext), Y(lineAt(L, last + ext)), 'wait', ' stroke-width="1.5" stroke-dasharray="4 3"');
    labs.push([Y(lineAt(L, last + ext)), s.names[j], 'wait']);
  });
  out += d.rings.map(function(r){ return svgRing(X(r[0]), Y(r[1])); }).join('');
  labs.push([Y(cs[last].c), s.say, 'tx2']);
  return svgWrap(k, out, labs);
}
function tagSample(k){
  var d = tagSampleData(k);
  if(!d) return '';
  if(d.lines) return patternSvg(k, d);
  if(d.candles) return moverSvg(k, d);
  if(d.oi){
    var dir = function(a){ return a[a.length - 1] >= a[0] ? ['up', 'yes'] : ['down', 'short']; }, p = dir(d.price), o = dir(d.oi);
    return twoLines(k, d.price, d.oi, ['price ' + p[0], 'OI ' + o[0]], [p[1], o[1]]);
  }
  return twoLines(k, d.price, d.macd, ['price', 'MACD'], ['tx2', 'tx2'], function(pts, j){
    var at = d.marks.map(function(i){ return pts[i]; });
    return svgPath(at, j ? 'yes' : 'short', ' stroke-dasharray="4 3"') + at.map(function(p){ return svgRing(p[0], p[1]); }).join('');
  });
}

document.getElementById('tagsBody').innerHTML = TAG_GROUPS.map(function(g){
  return '<div class="dash-sec"><div class="dash-sec-ttl">' + g[0] + '</div><div class="rules">' +
    g[2].map(function(k){
      var ex = tagSample(k);
      return '<div class="rule"><div class="rule-k">' + tag(k) + '</div><div class="rule-b">' + TIP[k] + '</div>' +
        (ex ? '<div class="rule-s">' + ex + '<div class="rule-cap">Example, made-up data</div></div>' : '') + '</div>';
    }).join('') + '</div></div>';
}).join('');
function oiVal(r){ return r.flow && r.flow.oi_chg_pct != null ? r.flow.oi_chg_pct : null; }
function oiCell(r){
  var v = oiVal(r);
  return v == null ? 'n/a' : (v > 0 ? '+' : '') + v + '%';
}

function fmtPct(v){
  if(v === null || v === undefined) return '&mdash;';
  return (v >= 0 ? '+' : '') + v + '%';
}
/* ── TradingView: open, copy and tick off a coin ──
   Ticks live in localStorage under the Philippine date, as "EXCHANGE:COINUSDT.P", so a coin is ticked on every tab at once. */
/* 'BTC/USDT:USDT', 'BTC/USDT', 'BTC-USDT-SWAP', 'BTCUSDT' or 'BTC' -> 'BINANCE:BTCUSDT.P'; All, or no exchange, means Binance */
function tvSymbol(ex, sym){
  return (!ex || ex === 'all' ? 'binance' : ex).toUpperCase() + ':' + sym.toUpperCase().replace(/[\/-]?USDT(:USDT|-SWAP)?$/, '') + 'USDT.P';
}
/* On the group around the buttons: a click must not open the row under it or close the enlarged chart. */
function tvHold(e){ e.stopPropagation(); }
function tvCtl(r, ex){
  var s = calEsc(tvSymbol(r.exchange || ex, r.pair || r.base));
  return '<span class="tvc" data-tv="' + s + '" onclick="tvHold(event)">' +
    '<button type="button" class="tvb" onclick="tvOpen(this)" title="Open ' + s + ' on TradingView">TradingView</button>' +
    '<button type="button" class="tvb tvcopy" onclick="tvCopy(this)" title="Copy ' + s + '" aria-live="polite">Copy</button>' +
    '<button type="button" class="tvb tvtick" onclick="tvTick(this)" aria-pressed="false" aria-label="Charted today" title="Charted today">&#10003;</button></span>';
}
function tvOf(b){ return b.closest('.tvc').dataset.tv; }
function tvOpen(b){ window.open('https://www.tradingview.com/chart/?symbol=' + encodeURIComponent(tvOf(b)), 'screener_tv'); }
function tvCopy(b){
  return tvClip(tvOf(b), b, function(ok){ b.textContent = ok ? 'Copied' : 'Failed'; setTimeout(function(){ b.textContent = 'Copy'; }, 1200); });
}
/* Copy `sym` from button `b`, then say(ok) */
function tvClip(sym, b, say){
  var old = function(){      /* plain HTTP on the LAN has no navigator.clipboard */
    var t = document.createElement('textarea');
    t.value = sym; t.setAttribute('readonly', '');
    b.parentNode.appendChild(t);      /* not body: an open dialog makes the rest of the page unselectable */
    t.select();
    var ok = document.execCommand('copy');
    t.remove(); b.focus({preventScroll: true});
    say(ok);
  };
  if(!navigator.clipboard) return old();
  return navigator.clipboard.writeText(sym).then(function(){ say(true); }, old);
}
function tvKey(){ return 'charted:' + new Date(Date.now() + 8 * 3600000).toISOString().slice(0, 10); }
function tvTicked(){
  try { var a = JSON.parse(localStorage.getItem(tvKey())); return Array.isArray(a) ? a : []; } catch(x){ return []; }
}
function tvSave(a){
  try {
    Object.keys(localStorage).forEach(function(k){ if(k.indexOf('charted:') === 0 && k !== tvKey()) localStorage.removeItem(k); });
    localStorage.setItem(tvKey(), JSON.stringify(a));
  } catch(x){}
  tvPaint();
}
function tvTick(b){
  var s = tvOf(b), a = tvTicked();
  tvSave(a.indexOf(s) < 0 ? a.concat(s) : a.filter(function(x){ return x !== s; }));
}
/* The coins a table lists, once each */
function tvListed(tb){
  return Array.from(new Set(Array.from(document.querySelectorAll('#' + tb + ' .tvc')).map(function(el){ return el.dataset.tv; })));
}
function tvReset(b){
  var here = tvListed(b.closest('.cht').dataset.tb);
  tvSave(tvTicked().filter(function(s){ return here.indexOf(s) < 0; }));
}
/* Show today's ticks on whatever is on the page: the buttons, the dimmed rows, each tab's count */
function tvPaint(){
  var a = tvTicked(), has = function(s){ return a.indexOf(s) >= 0; };
  document.querySelectorAll('.tvc').forEach(function(el){
    var on = has(el.dataset.tv), tr = el.closest('tr.row,tr.mvr');
    el.querySelector('.tvtick').setAttribute('aria-pressed', on);
    if(tr) tr.classList.toggle('charted', on);
  });
  document.querySelectorAll('.cht').forEach(function(c){
    var here = tvListed(c.dataset.tb);
    c.hidden = !here.length;
    c.querySelector('b').textContent = here.filter(has).length + '/' + here.length;
  });
  var x = document.getElementById('tvExp'), n = tvListed('resB').length;      /* only the rows the filter and the fold leave in the table */
  x.textContent = 'Export to TradingView (' + n + ')';
  x.disabled = !n;
}
/* ── Export the listed scan coins as a TradingView watchlist ──
   One line of comma-separated EXCHANGE:SYMBOL, each coin once, in table order: the format TradingView itself writes on
   Export list and reads on Watchlist -> Import list, and the same text pastes straight into a watchlist from the clipboard.
   No ### sections: the table can be sorted by age or OI, which mixes the answers, and sections would break its order. */
function tvWatchlist(syms){ return Array.from(new Set(syms)).join(','); }
function tvFile(){ return 'tradingview-watchlist-' + tvKey().slice(8) + '.txt'; }      /* the Philippine date, as the ticks */
function tvExport(b){
  var txt = tvWatchlist(tvListed('resB')), n = txt ? txt.split(',').length : 0, hint = document.getElementById('tvExpHint');
  if(!n) return;
  var say = function(ok){
    hint.textContent = 'Downloaded ' + n + ' symbol' + (n === 1 ? '' : 's') + ' (.txt)' + (ok ? ' and copied' : '') + ' \u2013 in TradingView: Watchlist \u2192 Import list';
  };
  var a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob([txt], {type: 'text/plain'}));
  a.download = tvFile();
  a.click();
  setTimeout(function(){ URL.revokeObjectURL(a.href); }, 1000);
  say(false);      /* the file is out whatever the clipboard does next */
  setTimeout(function(){ hint.textContent = ''; }, 8000);
  try { return tvClip(txt, b, say); } catch(x){}
}
setInterval(tvPaint, 60000);      /* a new day starts unticked, on an open page too */

/* ── Early (coins that have not run yet; found by the normal scan) ─────────── */
function erSqueeze(r){
  var o = r.oi, f = r.funding, b = [];
  if(!o) return '\u2014';
  b.push('OI ' + fmtPct(o.oi_chg) + ' in 7d, ' + fmtVol(o.oi_usd));
  if(o.oi_chg > 0){
    if(o.rise_mcap != null) b.push('rise is ' + o.rise_mcap + '% of market cap');
    if(o.rise_vol != null) b.push((o.rise_mcap != null ? '' : 'rise is ') + o.rise_vol + '% of 24h volume');
  }
  if(f) b.push('funding ' + fmtPct(f.day_pct) + '/day' + (f.flipped ? ', just flipped negative' : ''));
  return b.join(' · ');
}
function erBase(r){
  var f = r.base_facts, b = [f.bb_pct <= 50 ? '4H bands tighter than ' + (100 - f.bb_pct) + '% of the last 20 days' : '4H bands not tight'];
  if(f.atr_ratio != null) b.push('daily range ' + f.atr_ratio + 'x normal');
  var hl = [f.hl_4h && '4H', f.hl_1d && '1D'].filter(Boolean);
  if(hl.length) b.push('higher lows on ' + hl.join(' and '));
  if(f.vol3_mult != null) b.push('3-day volume ' + f.vol3_mult + 'x');
  return b.join(' · ');
}
function erRow(r){
  var g = function(k, max, txt){ return '<td class="erg" data-l="' + k + '"><b class="num">' + r.groups[k.toLowerCase()] + '</b><span class="lo">/' + max + '</span>' +
    '<span class="sub">' + calEsc(txt) + '</span></td>'; };
  return '<tr class="row"><td class="pn"><b>' + calEsc(r.base) + '</b> <span class="lo">' + calEsc(r.exchange.toUpperCase()) + '</span>' +
    '<span class="sub num">' + fmtPx(r.current_price) + ' (' + fmtPct(r.live_pct) + ')</span>' + tvCtl(r) + '</td>' +
    '<td class="num" data-l="Score"><b>' + r.score + '</b></td>' +
    g('Squeeze', 40, erSqueeze(r)) + g('Base', 40, erBase(r)) + g('Setup', 20, r.setups.join(' · ') || '\u2014') +
    '<td class="num" data-l="7d price">' + fmtPct(r.chg_7d) + '</td>' +
    '<td data-l="Not checked">' + calEsc(r.unchecked.join(', ') || '\u2014') + '</td></tr>';
}
function renderEarly(d){
  var rows = d.rows || [], m = d.meta || {}, e = document.getElementById('erEmpty');
  document.getElementById('erWhen').textContent = d.ts ? 'Scanned ' + phtWhen(Date.parse(d.ts)) : '';
  document.getElementById('er-audit').innerHTML = m.early_extended == null ? '' :
    (m.complete === false ? '<b>&#9888; This scan did not finish, so some coins were never looked at.</b> ' : '') +
    [rows.length + ' listed of ' + m.scanned + ' analysed', m.early_extended + ' left out: already ran',
     m.early_thin + ' left out: open interest under $__EARLY_OI_M__M'].concat(m.early_errors ? [m.early_errors + ' could not be checked'] : []).join(' · ');
  document.getElementById('erT').style.display = rows.length ? 'table' : 'none';
  e.style.display = rows.length ? 'none' : '';
  e.textContent = !d.ts ? 'No scan yet. Run a scan on the Scan tab; this list is filled in the same pass.'
    : m.early_extended == null ? 'The last scan is from before this tab existed. Run a new scan to fill it.'
    : 'No coin cleared the bar in the last scan.';
  document.getElementById('erB').innerHTML = rows.map(erRow).join('');
  tvPaint();
}
function loadEarly(){
  fetch('/early').then(function(r){ return r.json(); }).then(renderEarly)
    .catch(function(){ document.getElementById('erEmpty').textContent = 'The list could not be loaded. Is the app still running?'; });
}

/* ── Movers (daily watchlist) ─────────────────────────────────────────────── */
var _mf = 'all', _mrows = [], mes = null, mvExch = null;      /* mvExch = the exchange the rows came from */

function mMatches(r, f){
  if(f === 'build') return !!r.building;
  if(r.building) return false;        /* not movers: only the Building tab lists them */
  var fl = r.flags || [];
  if(f === 'vol') return fl.indexOf('VOLUME SPIKE') >= 0;
  if(f === 'rng') return fl.indexOf('RANGE EXPANSION') >= 0;
  if(f === 'hi')  return fl.indexOf('AT RANGE HIGH') >= 0 || fl.indexOf('ABOVE 7D HIGH') >= 0;
  if(f === 'lo')  return fl.indexOf('AT RANGE LOW') >= 0 || fl.indexOf('BELOW 7D LOW') >= 0;
  return true;
}
/* Pure: the rows a filter shows, in order, core and thin together (Top 4 is cut in renderMovers). */
function mvPick(rows, f){
  var hi = function(r){ return (r.flags || []).indexOf('BUILDING AT HIGHS') >= 0 ? 1 : 0; };
  return rows.filter(function(r){ return mMatches(r, f); }).sort(f === 'build'
    ? function(a, b){ return hi(b) - hi(a) || (b.vol3_mult || 0) - (a.vol3_mult || 0); }
    : function(a, b){ return b.score - a.score; });
}
function setMF(btn){
  document.querySelectorAll('.sig-ftab[data-mf]').forEach(function(b){ b.classList.remove('active'); });
  btn.classList.add('active'); _mf = btn.dataset.mf; renderMovers();
}
function fmtX(v){ return (v === null || v === undefined) ? '&mdash;' : v.toFixed(2) + 'x'; }

/* Same contract as the other two audit lines: every pair the scan did not
   actually measure gets named, so a short list can never be misread as a
   quiet market. */
function moversAudit(m){
  if(!m || !m.dispatched) return '';
  var bits = [m.analysed + ' of ' + m.dispatched + ' pairs measured',
              (m.quiet || 0) + ' unremarkable (no trigger hit)'];
  if(m.building)        bits.push(m.building + ' building (not movers yet)');
  if(m.vol_rejected)    bits.push(m.vol_rejected + ' below the volume floor');
  if(m.no_data)         bits.push(m.no_data + ' had too little daily history');
  if(m.errors)          bits.push(m.errors + ' errored');
  if(m.tradfi_excluded) bits.push(m.tradfi_excluded + ' stock/ETF/commodity perp(s) excluded by design');
  if(m.thin) bits.push((m.thin_analysed || 0) + ' thin pair(s) measured, ' + (m.thin_quiet || 0) +
                       ' without volume spike + range expansion together');
  var txt = bits.join(' · ');
  if(m.complete === false){
    return '<div class="audit warn">&#9888; This movers scan did not finish &mdash; re-run before trusting it.<br>' + txt + '</div>';
  }
  return txt;
}
function mvRow(r, i, thin){
  var flags = (r.flags || []).map(function(f){ return tag(f); }).join('') || '&mdash;';
  var hit = function(on, other){ return on ? 'hit' : other; };
  var badge = thin ? '<span class="thin-badge" title="Below the volume floor. Thin book: expect worse fills and slippage through stops. Size down.">THIN &middot; ' +
                     fmtVol(r.daily_volume) + '/day</span>' : '';
  var tr = document.createElement('tr');
  tr.className = 'mvr';
  tr.innerHTML =
    '<td><span class="mrank' + (!thin && !r.building && i < 4 ? ' top' : '') + '">' + (i + 1) + '</span></td>' +
    '<td class="mvc"><b>' + r.base + '</b><span class="sub num">' + fmtPx(r.current_price) + '</span>' + badge + '<div>' + tvCtl(r, mvExch) + '</div></td>' +
    '<td data-l="Standout">' + qcell(r.score) + '</td>' +
    '<td class="num" data-l="1 day"><span class="' + hit(Math.abs(r.chg_1d_pct || 0) >= TH.chg, r.chg_1d_pct >= 0 ? 'up' : 'dn') + '">' + fmtPct(r.chg_1d_pct) + '</span>' +
      '<span class="sub">today ' + fmtPct(r.chg_live_pct) + '</span></td>' +
    '<td class="num ' + hit((r.vol_mult || 0) >= TH.vol, 'lo') + '" data-l="Vol vs 20d">' + fmtX(r.vol_mult) +
      (r.building && r.vol3_mult != null ? '<span class="sub">3-day ' + r.vol3_mult + 'x</span>' : '') + '</td>' +
    '<td class="num ' + hit((r.range_mult || 0) >= TH.rng, 'lo') + '" data-l="Range vs ATR20">' + fmtX(r.range_mult) + '</td>' +
    '<td data-l="In 7d range"><div class="mpos"><i style="left:' + r.pos_in_range + '%"></i></div>' +
      '<span class="sub num">' + r.pos_in_range + '% of range</span>' +
      (r.building && r.pos_in_20d != null ? '<span class="sub num">20-day ' + r.pos_in_20d + '%</span>' : '') + '</td>' +
    '<td class="mvw" data-l="Levels"><div class="mlv"><small>PDH</small> ' + fmtPx(r.pdh) + '</div><div class="mlv"><small>PDL</small> ' + fmtPx(r.pdl) + '</div>' +
      '<div class="mlv"><small>7D</small> ' + fmtPx(r.r_lo) + ' &ndash; ' + fmtPx(r.r_hi) + '</div></td>' +
    '<td class="mvw">' + flags + '</td>';
  return tr;
}
/* Thin rows never share a ranking with the main list: a $3M/day coin with a
   whale print would otherwise top it on score alone. Top 4 is main-list only. */
function renderMovers(){
  var rows = mvPick(_mrows, _mf);
  var core = rows.filter(function(r){ return r.tier !== 'thin'; });
  var thin = _mf === 'top' ? [] : rows.filter(function(r){ return r.tier === 'thin'; });
  if(_mf === 'top') core = core.slice(0, 4);
  var tb = document.getElementById('mvB'); tb.innerHTML = '';
  if(core.length + thin.length === 0){
    document.getElementById('mvT').style.display = 'none';
    var e = document.getElementById('mvEmpty');
    e.style.display = '';
    var nb = mvBuilding();
    tvPaint();
    e.textContent = !_mrows.length ? 'No movers scan yet - hit Scan Movers.'
      : _mf !== 'build' && nb ? 'No movers match. ' + nb + ' coin(s) are under the Building tab.'
      : 'No pairs match this filter.';
    return;
  }
  document.getElementById('mvEmpty').style.display = 'none';
  document.getElementById('mvT').style.display = 'table';
  if(_mf === 'build'){
    var note = document.createElement('tr');
    note.className = 'mv-note';
    note.innerHTML = '<td colspan="9">NOT MOVED YET &middot; 3-day volume at ' + TH.build + 'x+ the 20-day average. ' +
      'In the backtest 36-37% were movers the next day (any quiet coin: 22-28%); at highs (top ' + (100 - TH.buildPos) +
      '% of the 20-day range) 42-45%. No direction. Not an entry signal. The 7D column gives the levels to watch.</td>';
    tb.appendChild(note);
  }
  core.forEach(function(r, i){ tb.appendChild(mvRow(r, i, false)); });
  if(thin.length){
    var sep = document.createElement('tr');
    sep.className = 'mv-sep';
    sep.innerHTML = '<td colspan="9">&#9888; LOW LIQUIDITY &mdash; $' + TH.thinM + 'M/week up to the floor &middot; ' +
      'listed only on volume spike AND range expansion together &middot; thin book, wider fills, size down</td>';
    tb.appendChild(sep);
    thin.forEach(function(r, i){ tb.appendChild(mvRow(r, i, true)); });
  }
  tvPaint();
}
function mvBuilding(){ return _mrows.filter(function(r){ return r.building; }).length; }
function mvCount(n){ var b = mvBuilding(); return n + ' movers' + (b ? ', ' + b + ' building' : ''); }
function mvThinPref(){
  try { localStorage.setItem('mvThin', document.getElementById('mvThin').checked ? '1' : '0'); } catch(x){}
}
function loadMovers(){
  fetch('/mover_signals').then(function(r){ return r.json(); }).then(function(d){
    _mrows = d.rows || [];
    var m = d.meta || {};
    mvExch = m.exchange;
    if(d.ts){
      var ma = Math.round((Date.now() - new Date(d.ts)) / 60000);
      document.getElementById('mv-sub').textContent =
        mvCount(_mrows.length - mvBuilding()) + ' on ' + (m.exchange || '').toUpperCase() +
        ' · last completed daily bar vs its ' + (m.lookback_d || 20) +
        '-day baseline · scanned ' + ma + ' min ago';
      if(m.exchange) document.getElementById('mvExchange').value = m.exchange;
    }
    var pref = null;
    try { pref = localStorage.getItem('mvThin'); } catch(x){}
    document.getElementById('mvThin').checked = pref !== null ? pref === '1' : !!m.thin;
    document.getElementById('mv-audit').innerHTML = moversAudit(m);
    renderMovers();
  }).catch(function(){});
}
function startMovers(){
  if(mes){ mes.close(); mes = null; }
  var ex  = document.getElementById('mvExchange').value;
  var vol = (parseInt(document.getElementById('minVol').value) || __DEFAULT_VOL_M__) * 1e6;
  var spd = document.querySelector('#spdG .tbtn.active').dataset.val;
  var mp  = parseInt(document.getElementById('maxPairs').value) || __DEFAULT_MAX_PAIRS__;
  var btn = document.getElementById('mvRunBtn');
  btn.disabled = true;
  _mrows = []; mvExch = ex;
  renderMovers();
  document.getElementById('mv-audit').innerHTML = '';
  var mtot = 0, prog = document.getElementById('mvProg');
  prog.textContent = 'Loading markets...';

  var thin = document.getElementById('mvThin').checked ? '1' : '0';
  mes = new EventSource('/movers?exchange=' + ex + '&min_weekly_vol=' + vol +
                        '&speed=' + spd + '&max_pairs=' + mp + '&thin=' + thin);
  mes.addEventListener('log', function(e){ prog.textContent = JSON.parse(e.data).msg; });
  mes.addEventListener('total', function(e){ mtot = JSON.parse(e.data).total; });
  mes.addEventListener('progress', function(e){
    var d = JSON.parse(e.data);
    prog.textContent = d.current + '/' + mtot + ' - ' + d.pair.replace('/USDT:USDT','');
  });
  mes.addEventListener('result', function(e){
    _mrows.push(JSON.parse(e.data));
    renderMovers();
  });
  mes.addEventListener('done', function(e){
    var d = JSON.parse(e.data);
    mes.close(); btn.disabled = false;
    prog.textContent = 'Done - ' + d.hits + ' mover(s)';
    var m = d.meta || {};
    document.getElementById('mv-audit').innerHTML = moversAudit(m);
    document.getElementById('mv-sub').textContent =
      mvCount(d.hits) + ' on ' + (m.exchange || '').toUpperCase() +
      ' · last completed daily bar vs its ' + (m.lookback_d || 20) + '-day baseline · just now';
  });
  mes.addEventListener('error', function(e){
    if(!e.data) return;
    var msg = 'Scan error';
    try { msg = JSON.parse(e.data).msg; } catch(x){}
    prog.textContent = msg; mes.close(); btn.disabled = false;
  });
  mes.onerror = function(){
    if(mes.readyState === EventSource.CLOSED) return;
    // Same reasoning as the other two scans: an EventSource reconnect silently
    // launches a SECOND full scan against the same exchange quota. Close it and
    // let the user decide to re-run.
    mes.close(); btn.disabled = false;
    prog.textContent = 'Connection lost - scan stopped.';
  };
}

/* ── Scan settings ─────────────────────────────────────────────────────── */
var STR_HINTS = {
  balanced: 'Two MACD waves with a real bump between them; the price and MACD differences must clear a minimum size.',
  strict:   'Larger minimum size, and both troughs must sit below the zero line (both peaks above it for bearish).'
};
['strG','spdG'].forEach(function(g){
  document.querySelectorAll('#' + g + ' .tbtn').forEach(function(b){
    b.addEventListener('click', function(){
      document.querySelectorAll('#' + g + ' .tbtn').forEach(function(x){ x.classList.remove('active'); });
      b.classList.add('active');
      if(g === 'strG') document.getElementById('strHint').textContent = STR_HINTS[b.dataset.val];
    });
  });
});
function stepVol(d){
  var i = document.getElementById('minVol');
  i.value = Math.max(5, Math.min(2000, (parseInt(i.value) || __DEFAULT_VOL_M__) + d));
}
function stepPairs(d){
  var i = document.getElementById('maxPairs');
  i.value = Math.max(10, Math.min(1000, (parseInt(i.value) || __DEFAULT_MAX_PAIRS__) + d));
}
function checkUniverse(){
  var btn = document.getElementById('uniBtn'), out = document.getElementById('uniOut');
  var ex = document.getElementById('exchange').value;
  var vol = (parseInt(document.getElementById('minVol').value) || __DEFAULT_VOL_M__) * 1e6;
  btn.disabled = true; btn.textContent = 'Checking...';
  out.textContent = '';
  fetch('/universe?exchange=' + ex + '&min_weekly_vol=' + vol)
    .then(function(r){ return r.json(); })
    .then(function(d){
      btn.disabled = false; btn.textContent = 'How many coins pass?';
      if(d.error){ out.textContent = 'Error: ' + d.error; return; }
      out.innerHTML = '<b>' + d.passing + '</b> of ' + d.total_perps +
        ' perps clear this floor on ' + (d.venues || [d.exchange]).join(' / ').toUpperCase() + '.';
    })
    .catch(function(){ btn.disabled = false; btn.textContent = 'How many coins pass?'; out.textContent = 'Failed.'; });
}

/* ── Scanner ──────────────────────────────────────────────────────────────── */
var cb = 0, cr = 0, cf = 0;
function bump(el, v){ el.textContent = v; }
function updStats(side, isEnter){
  if(side === 'bullish'){ cb++; bump(document.getElementById('cBull'), cb); document.getElementById('stBull').classList.add('vis'); }
  else { cr++; bump(document.getElementById('cBear'), cr); document.getElementById('stBear').classList.add('vis'); }
  if(isEnter){ cf++; bump(document.getElementById('cEnter'), cf); document.getElementById('stEnter').classList.add('vis'); }
}
function resetStats(){
  cb = cr = cf = 0;
  ['stBull','stBear','stEnter'].forEach(function(i){ document.getElementById(i).classList.remove('vis'); });
  ['cBull','cBear','cEnter'].forEach(function(i){ document.getElementById(i).textContent = '0'; });
}

var af = 'all', sortKey = 'score', pendR = [], hasScanned = false, seenSig = {};
function setTab(f){
  af = f;
  document.querySelectorAll('.ftab').forEach(function(b){ b.classList.toggle('active', b.dataset.f === f); });
}
function setF(btn){
  setTab(btn.dataset.f);
  showNo = af === 'all' || af === 'any4h';   // picking All or All 4H asks for the No rows too
  if(hasScanned) renderAll(pendR);   // before a scan, leave the welcome alone
}
document.querySelectorAll('th.sortable').forEach(function(th){
  th.addEventListener('click', function(){
    sortKey = th.dataset.sort;
    document.querySelectorAll('th.sortable').forEach(function(x){ x.classList.remove('sorted'); });
    th.classList.add('sorted');
    if(hasScanned) renderAll(pendR);
  });
});

var tot = 0, pRaf = null, pPend = null, RC = 201;
function setRing(pct, pair){
  document.getElementById('rfill').style.strokeDashoffset = RC * (1 - pct/100);
  document.getElementById('rpct').textContent = Math.round(pct) + '%';
  if(pair) document.getElementById('lpair').textContent = pair.replace('/USDT:USDT','').replace('/USDT','');
}
function setProgress(cur, t, pair){
  pPend = {cur:cur, t:t, pair:pair};
  if(pRaf) return;
  pRaf = requestAnimationFrame(function(){
    pRaf = null; var p = pPend; var pct = p.t > 0 ? (p.cur / p.t * 100) : 0;
    document.getElementById('pbFill').style.width = pct.toFixed(1) + '%';
    document.getElementById('pbLbl').textContent = p.cur + '/' + p.t + ' - ' + p.pair.replace('/USDT:USDT','').replace('/USDT','');
    if(p.t > 0) setRing(pct, p.pair);
  });
}
var sRaf = null, sPend = null;
/* The Scan page's button and the bar's do the same thing, so they are disabled and named together. */
function setRunBtns(k, v){ ['runBtn', 'barRun'].forEach(function(id){ document.getElementById(id)[k] = v; }); }
function setStatus(lbl, live){
  sPend = {lbl:lbl, live:live};
  if(sRaf) return;
  sRaf = requestAnimationFrame(function(){
    sRaf = null; var s = sPend, el = document.getElementById('slbl');
    el.classList.add('fd');
    setTimeout(function(){ el.textContent = s.lbl; el.classList.remove('fd'); }, 120);
    document.getElementById('sdot').className = 'sdot' + (s.live ? ' live' : '');
  });
}

var LM = 4;
function pushLog(msg, cls){
  cls = cls || 'in';
  var c = document.getElementById('lc');
  var t = phtTime(new Date(), true) + ' PHT';
  c.querySelectorAll('.lcard').forEach(function(x){ x.classList.remove('in','dn','er'); x.classList.add('ol'); });
  var d = document.createElement('div');
  d.className = 'lcard ' + cls + ' ce';
  d.innerHTML = '<span class="lcard-m">' + msg + '</span><span class="lcard-t">' + t + '</span>';
  c.insertBefore(d, c.firstChild);
  requestAnimationFrame(function(){ requestAnimationFrame(function(){ d.classList.remove('ce'); }); });
  var all = c.querySelectorAll('.lcard');
  if(all.length > LM){
    var old = all[all.length - 1];
    old.classList.add('cx');
    setTimeout(function(){ if(old.parentNode) old.parentNode.removeChild(old); }, 420);
  }
}

function showLoader(){
  setRing(0, '');
  document.getElementById('lpair').textContent = 'Loading markets...';
  document.getElementById('sl').classList.add('vis');
  document.getElementById('sl').classList.remove('diss');
}
function dissolve(){
  var e = document.getElementById('sl');
  e.classList.add('diss');
  setTimeout(function(){ e.classList.remove('vis','diss'); }, 400);
}

var BM = 60, BOPS = ['pivot_detect','macd_align','swing_check','line_clean','atr_gate','candle_fetch','vol_ratio','diverge_scan'];
function rhex(n){ var s = '0x', h = '0123456789abcdef'; for(var i = 0; i < n; i++) s += h[Math.floor(Math.random()*16)]; return s; }
function pushBg(pair, isHit){
  var f = document.getElementById('sbgFeed'); if(!f) return;
  var t = phtTime(new Date(), true);
  var b = pair ? pair.replace('/USDT:USDT','').replace('/USDT','') : '';
  var op = BOPS[Math.floor(Math.random()*BOPS.length)];
  var txt = isHit ? ('[' + t + '] >>> HIT  ' + b.padEnd(10) + ' DIVERGENCE CONFIRMED  ' + rhex(4))
                  : ('[' + t + '] >   SCAN ' + b.padEnd(10) + ' ' + op + '  ' + rhex(4) + '  ' + rhex(4));
  if(f.children.length >= BM) f.removeChild(f.firstChild);
  var d = document.createElement('div');
  d.className = 'bgl' + (isHit ? ' hit' : '');
  d.textContent = txt;
  f.appendChild(d);
  requestAnimationFrame(function(){ requestAnimationFrame(function(){ d.classList.add('sh'); }); });
}
function resetBg(){ var f = document.getElementById('sbgFeed'); if(f) f.innerHTML = ''; }

/* ── The opened row ───────────────────────────────────────────────────────────
   Top to bottom: the answer strip, the chart with its levels, four context cards,
   three pattern cards, a glossary. A row that diverges on both timeframes gets a
   4H | 1H switch: the answer strip is the row's and stays put; the chart, levels,
   setup, score and the Trend card follow the tab. */
function kv(k, v){ return '<dt>' + k + '</dt><dd>' + v + '</dd>'; }
function kvl(a){ return '<dl class="kv">' + a.filter(Boolean).map(function(x){ return kv(x[0], x[1]); }).join('') + '</dl>'; }
function num(t){ return '<span class="num">' + t + '</span>'; }
function cap(t){ return t.charAt(0) + t.slice(1).toLowerCase(); }
function sgn(v, unit){ return v == null ? 'n/a' : (v > 0 ? '+' : '') + v + (unit || '%'); }
/* three significant digits as plain digits (MACD values are tiny) */
function sig3(v){ return v == null ? 'n/a' : fmtPx(Number(Number(v).toPrecision(3))); }
function firstSentence(t){ var m = String(t).match(/^.*?[.!?](\s|$)/); return m ? m[0].trim() : String(t); }
function plain(t){ return '<p class="plain"><b>In plain words</b>' + t + '</p>'; }

/* The 4H trend and 15m chips: [class, text]. */
function trendChip(r){
  var t = rowTrend(r);
  return t == null ? ['w', '4H: not checked'] : [t === (r.side === 'bullish' ? 1 : -1) ? '' : 'x', '4H: ' + (t > 0 ? 'above' : 'below') + ' 200 EMA'];
}
function trendDChip(r){
  var t = rowTrendD(r);
  return t == null ? ['w', 'Daily: not checked'] : [t === (r.side === 'bullish' ? 1 : -1) ? '' : 'x', 'Daily: ' + (t > 0 ? 'above' : 'below') + ' 200 EMA'];
}
/* 1H divergence rows only: B holds above (below) the low (high) the last 1H leg started from. */
function hlChip(r){
  var h = rowHl(r), ref = (primary(r) || {}).hl_ref, bull = r.side === 'bullish';
  if(h == null) return ['w', '1H structure: not checked'];
  if(h && ref) return ['', '1H: ' + (bull ? 'higher low above ' : 'lower high below ') + fmtPx(ref.price)];
  return ['x', ref ? '1H: ' + (bull ? 'lower low, broke ' : 'higher high, broke ') + fmtPx(ref.price)
                   : '1H: no leg ' + (bull ? 'up' : 'down') + ' in 6 days'];
}
var M15_CHIP = {on: ['', '15m: on side'], almost: ['', '15m: almost'], against: ['w', '15m: against']};
function m15Chip(r){ return M15_CHIP[rowM15(r)] || ['w', '15m: not checked']; }
/* One chip per rule of the answer, for the timeframe that supplies it: [class, text] with
   '' = passed, 'w' = waiting on it, 'x' = failed. The answer itself comes from the scan. */
function checks(r){
  if(isWatch(r)) return [trendChip(r), trendDChip(r), m15Chip(r)];
  var p = primary(r), tf = primaryTf(r), cfg = TFM[tf] || {}, a = [], lim = cfg.fresh_h * 60 / cfg.minutes;
  if(p.replaced_by) a.push(['x', 'Replaced by the newer ' + (p.replaced_by.side === 'bullish' ? 'long' : 'short') + ' on ' + tfLabel(tf)]);
  a.push(p.forming ? (p.trigger_first ? ['', 'Signal bar still forming, lower timeframe already triggered']
                                      : ['w', 'Signal bar still forming, no lower-timeframe trigger yet'])
       : p.fresh ? ['', 'Fresh: ' + p.bars_ago + ' of ' + lim + ' bars used']
       : p.status === 'active' && p.grade !== 'C' ? ['w', 'Past the fresh window: ' + p.bars_ago + ' ' + tfLabel(tf) + ' bars (limit ' + lim + '), watch only']
       : p.status !== 'invalidated' && p.grade !== 'C' && !p.replaced_by ? ['w', 'Past the fresh window: ' + p.bars_ago + ' ' + tfLabel(tf) + ' bars (limit ' + lim + ')']
                 : ['x', 'Too old: ' + p.bars_ago + ' ' + tfLabel(tf) + ' bars (limit ' + lim + ')']);
  a.push(p.grade === 'C' ? ['x', 'Grade C, needs B or better'] : ['', 'Grade ' + p.grade]);
  a.push(trendChip(r));
  a.push(trendDChip(r));
  if(tf === '1h') a.push(hlChip(r));
  a.push(tf === '1h' ? m15Chip(r) : ['w', '4H signal: sets the side, needs a 1H divergence']);
  a.push(p.status === 'invalidated' ? ['x', 'Stop was hit']
       : p.status === 'ran' ? ['w', 'Already ran ' + p.r_reached + 'R']
       : p.status === 'extended' ? ['w', 'Price moved ' + Math.abs(p.pct_chg) + '% from the signal']
       : ['', 'Price near the signal']);
  var b = scanMeta.blocker;          /* undefined: a scan saved before the brief existed */
  if(b === null) a.push(['', 'No US release due']);
  else if(b && scanTs){
    var h = (b.ts_ms - scanTs) / 3600000;
    a.push(h >= -1 && h <= cfg.macro_h
      ? ['w', calEsc(b.title) + (h > 0 ? ' was ' + calUntil(h * 3600000) + ' away at the scan' : ' had just printed at the scan')]
      : ['', 'No US release inside ' + cfg.macro_h + 'h']);
  }
  return a;
}
/* The pill and the short line (a Watch row: its whole reason), the chips, then the 15m now, which loadM15() fills. */
function verdictStrip(r){
  var ic = {'': '✓', w: '…', x: '×'}, wd = {'': 'passed', w: 'waiting', x: 'failed'};
  return '<div class="verdict"><div class="vline">' + ansPill(r) + '<span>' + (isWatch(r) ? unprefixed(reason(r)) : shortWhy(r)) + '</span></div>' +
    '<div class="chips">' + checks(r).map(function(c){
      return '<span class="chip ' + (c[0] || 'ok') + '"><i aria-hidden="true">' + ic[c[0]] + '</i><span class="sr">' + wd[c[0]] + ': </span>' + c[1] + '</span>';
    }).join('') + '</div>' +
    '<div class="m15now" id="m15Now" role="status"><b>15m now</b><span>checking&hellip;</span></div></div>';
}
/* The 15m MACD now, from /m15, next to what the scan saw. The pill stays the scan's. */
var m15Seq = 0, M15_SAY = {on: 'on side', almost: 'almost', against: 'against'};
function m15Say(r, j){
  if(j.error) return '<b>15m now</b><span>' + calEsc(j.error) + '</span>';
  var was = rowM15(r);
  return '<b>15m now</b><span>' + (M15_SAY[j.state] || 'not readable') + ' \u00b7 checked ' + phtTime(j.as_of) + ' PHT</span><span class="calm">' +
    (was == null ? 'Not checked by the scan' : was === j.state ? 'Same as the scan' : 'Changed since the scan: it was ' + M15_SAY[was]) + '</span>' +
    '<button type="button" class="gbtn" onclick="loadM15()">Check again</button>';
}
function loadM15(){
  var el = document.getElementById('m15Now'), r = pendR.filter(function(x){ return rowKey(x) === openKey; })[0];
  if(!el || !r) return;
  var seq = ++m15Seq;
  fetch('/m15?pair=' + encodeURIComponent(r.pair) + '&side=' + r.side + '&exchange=' + encodeURIComponent(r.exchange || ''))
    .then(function(res){ return res.json(); })
    .catch(function(){ return {error: 'The app did not answer. Is it still running?'}; })
    .then(function(j){
      var now = document.getElementById('m15Now');
      if(seq !== m15Seq || !now) return;           /* the row closed or changed meanwhile */
      now.innerHTML = m15Say(r, j);
    });
}

/* The chart enlarges over the page (click or Esc closes it) instead of leaving for a new tab. */
function zoomChart(src, cap){
  var d = document.getElementById('zoom'), img = document.getElementById('zoomImg');
  document.getElementById('zoomCap').textContent = cap || 'Chart';
  var tf = /[?&]tf=(\w+)/.exec(src), pill = document.getElementById('zoomTf');      /* the image's own address says which */
  pill.textContent = tf ? tfLabel(tf[1]) : '';
  pill.hidden = !tf;
  img.alt = (cap || 'Chart') + ', enlarged';
  img.src = src;
  var open = document.querySelector('#pg-' + curPg + ' .chartbig .tvc');      /* the open row's, whose chart this is */
  document.getElementById('zoomTv').innerHTML = open ? open.outerHTML : '';
  d.showModal();
  return false;
}
function levelsStrip(r, s, tf){
  var t = s.targets || {}, e = s.entry_ref_price, up = r.side === 'bullish', trig = s.targets_from === 'trigger';
  var pct = function(v){ if(v == null || !e) return 'n/a'; var p = (v / e - 1) * 100; return (p > 0 ? '+' : '') + p.toFixed(1) + '%'; };
  var cell = function(c, n, v, sub, hint){      /* the hint is the cell's tooltip */
    return '<div class="' + c + '" title="' + hint + '"><span class="n">' + n + '</span><span class="num">' + fmtPx(v) + '</span><span class="p num">' + sub + '</span></div>'; };
  return '<div class="levels">' + cell('stop', 'Stop', s.stop_price, pct(s.stop_price), 'get out here if wrong') +
      cell('entry', 'Entry', e, trig ? 'trigger price' : 'signal price', 'where you would get in') +
      '<div class="now" id="lvNow" title="price at the scan">' + nowCell(s, r.current_price) + '</div>' +      /* showChart() puts the fresh price here */
      cell('', '1R', t['1r'], pct(t['1r']), 'gain = what you risk') + cell('', '2R', t['2r'], pct(t['2r']), 'gain = 2x the risk') +
      cell('', '3R', t['3r'], pct(t['3r']), 'gain = 3x the risk') +
      cell('struct', 'Structure', t.structure, pct(t.structure), up ? 'top of the bump between A and B' : 'bottom of the dip between A and B') + '</div>' +
    '<p class="how">Risk to the stop is <b>' + s.risk_pct + '%</b>. ' +
      (s.forming ? 'The signal bar is still forming.' : 'The signal bar closed <b>' + b2t(s.bars_ago, tf) + '</b>.') +
      ' Since then price has gone at most <b>' + s.r_reached + 'R</b> toward the targets' +
      (s.trigger_price != null && !trig ? '; the lower timeframe triggered at <b>' + fmtPx(s.trigger_price) + '</b>' : '') + '.</p>';
}
/* The inside of the levels strip's Now cell: the scan's price until the chart's facts bring a fresh one. */
function nowCell(s, v){
  var e = s.entry_ref_price, p = v == null || !e ? null : (v / e - 1) * 100;
  return '<span class="n">Now</span><span class="num">' + fmtPx(v) + '</span><span class="p num">' +
    (p == null ? 'n/a' : (p > 0 ? '+' : '') + p.toFixed(1) + '%') + '</span>';
}

/* ── The chart: two views, drawn by the app from candles it fetches when asked ──
   "At the signal" ends on the signal bar; "Now" runs to the present, open candle included. The row opens on
   Now. /chart_facts is asked first: it triggers the fetch, says how fresh the candles are and what price has
   done since the signal; the chart that follows is drawn from the same candles (the app keeps them a minute). */
var openView = 'now', chartSeq = 0;
function phtWhen(ms){
  return new Date(ms).toLocaleString('en-US', {timeZone: 'Asia/Manila', month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit'}) + ' PHT';
}
/* v = when the candles were fetched: the address must differ per fetch, or the browser keeps showing the first image */
function chartSrc(r, tf, view, v, narrow){
  var p = view === 'now' ? ptFor(r, tf)[0] : null;      /* the coin's pattern on this timeframe, drawn on the Now view */
  return '/chart?pair=' + encodeURIComponent(r.pair) + '&side=' + r.side + '&tf=' + tf + '&view=' + view + (narrow ? '&w=narrow' : '') + '&v=' + v +
    (p ? '&pat=' + p.id + '&pcap=' + p.captured : '');
}
function chartLoading(r){ return '<p class="cload" role="status">Fetching candles from ' + calEsc((r.exchange || 'the exchange').toUpperCase()) + '&hellip;</p>'; }
var SIGNAL_VIEW_SAY = 'This is the chart as it stood when the signal bar closed: nothing after it is drawn. Switch to Now to see what price has done since.';
function chartBlock(r, tf, note){
  var s = r.signals[tf], up = r.side === 'bullish';
  /* a row with two timeframes gets the switch in place of the badge: it is in view whenever the chart is */
  return '<div class="chartbig"><div class="chead">' + (r.tfs.length > 1 ? '<span class="cname"><b>' + calEsc(ptBase(r)) + '</b>' + tfSwitch(r, tf) + '</span>' : chartName(r, tf)) +
      '<div class="vsw" role="group" aria-label="Chart shown">' +
      [['signal', 'At the signal'], ['now', 'Now']].map(function(v){
        return '<button type="button" data-view="' + v[0] + '" aria-pressed="' + (openView === v[0]) + '">' + v[1] + '</button>'; }).join('') + '</div>' +
      tvCtl(r, scanMeta.exchange) +
      '<span class="asof" id="chAsOf" role="status"></span>' +
      (openView === 'now' ? '<button type="button" class="gbtn" onclick="loadChart(true)">Refresh</button>' : '') + '</div>' +
    (note || '') +       /* under the header, so the switch does not move from under the finger when the note comes and goes */
    /* A phone gets the narrow render, readable at its width; chosen when the row opens */
    '<div class="cbox' + (matchMedia('(max-width:640px)').matches ? ' narrow' : '') + '" id="chBox" data-chart-tf="' + tf + '">' + chartLoading(r) + '</div>' +
    '<div id="chSay">' + (openView === 'signal' ? plain(SIGNAL_VIEW_SAY) : '') + '</div>' +
    '<p class="how"><b>How to read it.</b> Candles are price. <b>A</b> and <b>B</b> are the two ' + (up ? 'lows' : 'highs') +
      ' being compared. The solid line is the entry, the dashed line is the stop, the dotted lines are profit targets. The lower panel is MACD, a measure of how strong the move is; its two ' +
      (up ? 'troughs' : 'peaks') + ' at A and B are what the screener compares.' +
      (openView === 'now' ? ' The shaded column is the signal bar, the dotted line marked Now is the last price, and a faded last candle is one that has not closed yet.' : '') +
      ' Drag to pan, scroll or pinch to zoom, and point at a candle (hold it on a phone) to read its numbers. Times are Philippine time (PHT).</p>' +
    levelsStrip(r, s, tf) + '</div>';
}
/* ── The interactive chart (TradingView lightweight-charts), for a divergence and for a pattern ──
   Drawn from /chart_data or /pattern_chart_data. When the library cannot be loaded (offline, CDN blocked)
   or fails to draw, the app's own PNG takes its place. */
var LWC = {src: 'https://cdn.jsdelivr.net/npm/lightweight-charts@5.4.0/dist/lightweight-charts.standalone.production.js',
           sri: 'sha384-oqMcaI4Wk8y8LxBb5ZeIshGgv++WObZxJFlX2Q4YR6G15wDLNptTLuNelkiGmQzX'};
var PHT_S = 8 * 3600, liveCharts = [], fitTargets = false, lwcLoad = null;
function loadLwc(){
  return lwcLoad || (lwcLoad = new Promise(function(ok){
    var s = document.createElement('script'), fail = function(){ lwcLoad = null; ok(); };      /* asked again next time */
    s.src = LWC.src; s.integrity = LWC.sri; s.crossOrigin = 'anonymous';
    s.onload = ok; s.onerror = fail;
    setTimeout(function(){ if(!globalThis.LightweightCharts) fail(); }, 8000);
    document.head.appendChild(s);
  }));
}
/* Decimals that show a value of this size to six significant digits */
function decimals(v){ return v ? Math.max(0, Math.min(12, 5 - Math.floor(Math.log10(Math.abs(v))))) : 5; }
/* A bar position as chart time. The library only knows UTC, so times are moved to PHT; a bar past the last candle gets the time it will have. */
function barTime(d, i){
  var n = d.bars.length;
  return PHT_S + (i < n ? d.bars[i][0] : d.bars[n - 1][0] + (i - n + 1) * d.step);
}
/* png = the image link shown instead when the chart cannot be drawn; views = put the capture | now switch on the chart */
function liveChart(box, src, png, frozen, views, fail){
  var my = box._seq = (box._seq || 0) + 1, gone = function(){ return box._seq !== my || !box.isConnected; };      /* the row closed or changed meanwhile */
  fetch(src).then(function(res){ return res.json().then(function(j){ return {ok: res.ok, j: j}; }); })
    .then(function(x){
      if(gone()) return;
      if(!x.ok) return fail(x.j.error);
      return loadLwc().then(function(){
        if(gone()) return;
        try { drawLive(box, x.j, png, frozen, views); }
        catch(e){ console.error(e); box.innerHTML = png; }
      });
    })
    .catch(function(){ if(!gone()) fail('The app did not answer. Is it still running?'); });
}
function drawLive(box, d, png, frozen, views){
  var L = LightweightCharts, n = frozen ? d.end + 1 : d.bars.length, bars = d.bars.slice(0, n), narrow = box.classList.contains('narrow');
  var css = getComputedStyle(document.documentElement), hue = function(k){ return css.getPropertyValue('--' + k).trim(); };
  var up = hue('yes'), dn = hue('short'), acc = hue('acc'), mut = hue('tx2'), line = hue('line'), ab = hue('wait');
  var T = function(i){ return barTime(d, i); }, real = function(t){ return (t - PHT_S) * 1000; };
  liveCharts = liveCharts.filter(function(c){      /* free the charts of closed rows, and this box's last one */
    if(c.box !== box && c.box.isConnected) return true;
    c.chart.remove(); return false;
  });
  var tpl = document.createElement('template');
  tpl.innerHTML = png;
  var a = tpl.content.querySelector('a'), cap = a.dataset.cap;
  var btn = function(k, label, title, on){ return '<button type="button" class="gbtn" data-do="' + k + '" title="' + title + '"' +
    (on == null ? '' : ' aria-pressed="' + on + '"') + '>' + label + '</button>'; };
  var hasTargets = d.levels.some(function(l){ return l[0] === 'target'; });
  box.innerHTML = '<div class="lw"><div class="lwbar">' +
      (views ? '<div class="vsw" role="group" aria-label="Candles shown">' + [['frozen', 'At capture', frozen], ['now', 'Now', !frozen]].map(function(v){
        return '<button type="button" data-do="' + v[0] + '" aria-pressed="' + v[2] + '">' + v[1] + '</button>'; }).join('') + '</div>' : '') +
      btn('reset', 'Fit / Reset', 'Back to the opening zoom') +
      (hasTargets ? btn('targets', 'Fit targets', 'Stretch the price axis so every target is in view', fitTargets) : '') +
      btn('png', 'Image', 'The chart as a picture, to save or share') + '</div>' +
    '<div class="lwread num"></div><div class="lwc" role="img"><div class="lwtag">' + a.dataset.tag + '</div></div></div>';
  var el = box.querySelector('.lwc'), read = box.querySelector('.lwread');
  el.setAttribute('aria-label', cap + ': interactive price and MACD chart');

  var chart = L.createChart(el, {
    autoSize: true,
    layout: {background: {color: hue('bg')}, textColor: mut, fontSize: 12, fontFamily: getComputedStyle(document.body).fontFamily,
             panes: {separatorColor: line, separatorHoverColor: line}},
    grid: {vertLines: {color: line + '55'}, horzLines: {color: line + '55'}},
    crosshair: {mode: L.CrosshairMode.Normal},
    rightPriceScale: {borderColor: line, scaleMargins: {top: 0.12, bottom: 0.12}},
    handleScroll: {vertTouchDrag: false},      /* a finger moving up or down scrolls the page, not the chart */
    localization: {timeFormatter: function(t){ return phtWhen(real(t)); }},
    timeScale: {borderColor: line, timeVisible: true, minBarSpacing: 0.3, tickMarkFormatter: function(t, type){
      return type >= 3 ? phtTime(real(t)) : new Date(real(t)).toLocaleDateString('en-US', type === 0
        ? {timeZone: 'Asia/Manila', year: 'numeric'} : {timeZone: 'Asia/Manila', month: 'short', day: 'numeric'}); }}
  });
  liveCharts.push({box: box, chart: chart});
  var fmt = function(v){ var k = decimals(v); return {type: 'price', precision: k, minMove: Math.pow(10, -k)}; };
  var pxFmt = fmt(bars[n - 1][4]), mFmt = fmt(100 * Math.max.apply(null, bars.map(function(b){ return Math.abs(b[5]); })));
  var quiet = {lastValueVisible: false, priceLineVisible: false, crosshairMarkerVisible: false};
  var off = Object.assign({autoscaleInfoProvider: function(){ return null; }}, quiet);      /* only candles and MACD set the scales */
  /* a line through [bar, value] points; positions must rise */
  var draw = function(pane, pts, color, style, width){
    var s = chart.addSeries(L.LineSeries, Object.assign({color: color, lineStyle: style || 0, lineWidth: width || 2, priceFormat: pane ? mFmt : pxFmt}, off), pane);
    s.setData(pts.filter(function(p, i){ return !i || p[0] > pts[i - 1][0]; }).map(function(p){ return {time: T(p[0]), value: p[1]}; }));
    return s;
  };

  [0, 1].forEach(function(pane){      /* the signal (capture) bar: a full-height column behind both panes */
    chart.addSeries(L.HistogramSeries, Object.assign({color: acc + '40', priceScaleId: 'mark'}, quiet), pane).setData([{time: T(d.end), value: 1}]);
    chart.priceScale('mark', pane).applyOptions({scaleMargins: {top: 0, bottom: 0}});
  });
  var candles = chart.addSeries(L.CandlestickSeries, {
    upColor: up, downColor: dn, wickUpColor: up, wickDownColor: dn, borderVisible: false, priceFormat: pxFmt,
    title: frozen ? '' : 'Now', lastValueVisible: !frozen, priceLineVisible: !frozen, priceLineColor: hue('tx'), priceLineStyle: L.LineStyle.Dotted,
    autoscaleInfoProvider: function(base){
      var r = base();
      if(!r || !r.priceRange || !fitTargets) return r;
      d.levels.forEach(function(l){ r.priceRange.minValue = Math.min(r.priceRange.minValue, l[2]); r.priceRange.maxValue = Math.max(r.priceRange.maxValue, l[2]); });
      return r;
    }
  });
  var data = bars.map(function(b, i){
    var c = {time: T(i), open: b[1], high: b[2], low: b[3], close: b[4]};
    if(d.forming && i === d.bars.length - 1) c.color = c.wickColor = (b[4] >= b[1] ? up : dn) + '66';      /* still open: faded */
    return c;
  });
  for(var i = n; i < n + 12; i++) data.push({time: T(i)});      /* empty room on the right: labels, and lines drawn ahead */
  candles.setData(data);

  var hist = chart.addSeries(L.HistogramSeries, Object.assign({priceFormat: mFmt}, quiet), 1);
  hist.setData(bars.map(function(b, i){ var h = b[5] - b[6]; return {time: T(i), value: h, color: (h >= 0 ? up : dn) + '80'}; }));
  var macd = [[5, acc], [6, mut]].map(function(k){
    var s = chart.addSeries(L.LineSeries, Object.assign({color: k[1], lineWidth: k[0] === 5 ? 2 : 1, priceFormat: mFmt}, quiet), 1);
    s.setData(bars.map(function(b, i){ return {time: T(i), value: b[k[0]]}; }));
    return s;
  });

  var style = {entry: [acc, 0], stop: [dn, 2], target: [mut, 1], up: [up, 1], down: [dn, 1], 'break': [acc, 1]};
  var lines = d.levels.map(function(l){
    return candles.createPriceLine({price: l[2], title: l[1], color: style[l[0]][0], lineStyle: style[l[0]][1], lineWidth: 1, axisLabelVisible: true});
  });
  if(d.leg) draw(0, [d.leg, [n + 7, d.leg[1]]], mut, 2, 1).applyOptions({title: d.divs[0].side === 'bullish' ? 'leg low' : 'leg high', lastValueVisible: true});

  var p = frozen && !views ? null : d.pattern;      /* a divergence's pattern was found after the signal bar */
  if(p){
    var col = d.divs.length ? hue('violet') : ab;
    p.lines.forEach(function(l){
      draw(0, [[l[0], l[1]], [l[2], l[3]]], col);
      if(l[4] > l[2]) draw(0, [[l[2], l[3]], [l[4], l[5]]], col, 2);
    });
    if(p.pole) draw(0, [[p.pole[0], p.pole[1]], [p.pole[2], p.pole[3]]], col + '55', 0, 4);
    L.createSeriesMarkers(candles, p.touches.map(function(t){
      return {time: T(t[0]), position: 'atPriceMiddle', price: t[1], shape: 'circle', size: 0.6, color: col}; }).sort(function(x, y){ return x.time - y.time; }));
  }
  d.divs.forEach(function(v){
    [[0, v.price, pxFmt], [1, v.macd, mFmt]].forEach(function(k){
      L.createSeriesMarkers(draw(k[0], k[1], ab), k[1].map(function(pt, i){
        return {time: T(pt[0]), position: v.side === 'bullish' ? 'belowBar' : 'aboveBar', shape: 'circle', size: 0.7, color: ab,
                text: 'AB'[i] + (narrow ? '' : ' ' + (k[0] ? sig3(pt[1]) : fmtPx(pt[1])))}; }));
    });
  });
  L.createSeriesMarkers(macd[1], [].concat.apply([], d.divs.map(function(v){ return v.crosses; })).filter(function(c){ return c[0] < n; })
    .sort(function(x, y){ return x[0] - y[0]; })
    .map(function(c){ return {time: T(c[0]), position: 'inBar', shape: 'circle', size: 0.5, color: c[1] > 0 ? up : dn}; }));
  L.createSeriesMarkers(candles, [{time: T(d.end), position: d.divs.length && d.divs[0].side === 'bullish' ? 'aboveBar' : 'belowBar',
    shape: 'square', size: 0.5, color: acc, text: narrow ? '' : views ? 'Captured' : 'Signal'}]);      /* on a phone the word sat under the level names */

  chart.panes()[0].setStretchFactor(3);
  chart.panes()[1].setStretchFactor(1.3);
  if(narrow) chart.priceScale('right', 0).applyOptions({scaleMargins: {top: 0.28, bottom: 0.12}});      /* a phone's pane is short: keep the candles and a bearish A / B under .lwtag */
  var auto = function(){ [0, 1].forEach(function(pane){ chart.priceScale('right', pane).applyOptions({autoScale: true}); }); };
  var room = Math.max(8, (n - d.from) * (narrow ? 0.25 : 0.06));      /* the level names sit on the right edge: keep the last candles clear of them */
  var reset = function(){ auto(); chart.timeScale().setVisibleLogicalRange({from: d.from - 0.5, to: n + room}); };
  reset();
  if(narrow){
    /* a phone's pane is short and price can be far from the levels: one at the pane's edge had its name cut in half, so there it is not drawn at all.
       shortcut: checked on zoom, scroll, resize and the buttons, not while the price axis itself is dragged; Fit / Reset puts it right. */
    var clip = function(){
      if(!box.isConnected || !el.isConnected) return;
      var h = chart.panes()[0].getHeight();
      lines.forEach(function(pl){
        var y = candles.priceToCoordinate(pl.options().price), on = y != null && y > 12 && y < h - 12;
        if(pl.options().lineVisible !== on) pl.applyOptions({lineVisible: on, axisLabelVisible: on});
      });
    };
    var clipSoon = function(){ setTimeout(clip, 60); };      /* after the library has drawn the new scale */
    chart.timeScale().subscribeVisibleLogicalRangeChange(clipSoon);
    chart.timeScale().subscribeSizeChange(clipSoon);
    box.querySelector('.lwbar').addEventListener('click', clipSoon);
    clipSoon();
  }

  var say = function(i){
    var b = bars[i], cell = function(k, v){ return '<span>' + k + ' <b>' + v + '</b></span>'; };
    read.innerHTML = cell('', phtWhen(b[0] * 1000)) + cell('O', fmtPx(b[1])) + cell('H', fmtPx(b[2])) + cell('L', fmtPx(b[3])) + cell('C', fmtPx(b[4])) +
      cell('MACD', sig3(b[5])) + cell('Signal line', sig3(b[6])) + cell('Hist', sig3(b[5] - b[6]));
    read.style.minHeight = read.offsetHeight + 'px';      /* only ever grows, so the chart does not jump as the numbers change length */
  };
  say(n - 1);
  chart.subscribeCrosshairMove(function(e){ say(e.logical == null ? n - 1 : Math.max(0, Math.min(n - 1, Math.round(e.logical)))); });
  box.querySelector('.lwbar').addEventListener('click', function(e){
    var b = e.target.closest('button'), k = b && b.dataset.do;
    e.stopPropagation();      /* the table's own view switch must not answer this one */
    if(k === 'reset') reset();
    else if(k === 'png') zoomChart(a.getAttribute('href'), cap);
    else if(k === 'targets'){ fitTargets = !fitTargets; b.setAttribute('aria-pressed', fitTargets); auto(); }
    else if(k){ drawLive(box, d, png, k === 'frozen', views); box.querySelector('[data-do="' + k + '"]').focus({preventScroll: true}); }
  });
}
/* One sentence on what price has done since the signal, from the facts of /chart_facts. */
function nowSay(r, s, f){
  var moved = (f.chg_pct > 0 ? 'up ' : 'down ') + Math.abs(f.chg_pct) + '%';
  var open = f.forming ? ' The last candle is still open, so this can change.' : '';
  if(f.high == null) return 'Nothing has happened since the signal yet: its bar is the latest one' + (f.forming ? ' and is still open.' : '.');
  if(f.stop_touched) return 'Since the signal, price traded through the stop' + (f.stop_on_live ? ' on the candle that is still open' : '') +
    ' (' + phtWhen(f.stop_ms) + '). The setup has failed.' + (f.best_r >= 1 ? ' It also got as far as ' + f.best_r + 'R toward the targets.' : '') + open;
  if(f.best_r >= 1) return 'Since the signal, price went as far as ' + f.best_r + 'R toward the targets: the move has happened. It is now ' + moved +
    ' from the signal (' + f.chg_r + 'R) and has not touched the stop.' + open;
  if(Math.abs(f.chg_r) < 0.1) return 'Since the signal, price has barely moved (' + sgn(f.chg_pct) + ', ' + f.chg_r + 'R) and has not touched the stop.' + open;
  if(f.chg_r > 0) return 'Since the signal, price went ' + moved + ' (' + f.chg_r + 'R toward the targets) and has not touched the stop.' + open;
  return 'Since the signal, price went ' + moved + ', against the trade (' + Math.abs(f.chg_r) + 'R toward the stop), but has not touched it.' + open;
}
/* The scan said Yes, Not yet or Maybe valid, and the fresh candles show the stop hit or the move done: say so. The pill stays the scan's. */
function staleSay(r, f){
  var v = verdict(r), word = pillWord(r);
  if(v === 'skip' || !(f.stop_touched || (v !== 'maybe' && f.best_r >= 1))) return '';   /* a Maybe valid already ran: only the stop is news */
  return 'The scan answered ' + word + ', but price has since ' +
    (f.stop_touched ? 'traded through the stop' : 'gone ' + f.best_r + 'R toward the targets: the move has happened') + '. That answer is out of date.';
}
function staleHtml(t){
  return t ? '<p class="stale" role="alert"><b>&#9888; Out of date</b><span>' + t + '</span><button type="button" onclick="startScan()">Scan again</button></p>' : '';
}
function loadChart(refresh){
  var box = document.getElementById('chBox'), r = pendR.filter(function(x){ return rowKey(x) === openKey; })[0];
  if(!box || !r) return;
  var tf = shownTf(r), seq = ++chartSeq;
  box.classList.remove('failed');
  box.innerHTML = chartLoading(r);
  fetch('/chart_facts?pair=' + encodeURIComponent(r.pair) + '&side=' + r.side + '&tf=' + tf + (refresh ? '&refresh=1' : ''))
    .then(function(res){ return res.json().then(function(j){ return {ok: res.ok, j: j}; }); })
    .then(function(x){
      if(seq !== chartSeq || !document.getElementById('chBox')) return;      /* the row closed or changed meanwhile */
      if(x.ok) showChart(r, tf, x.j); else chartFailed(x.j.error);
    })
    .catch(function(){ if(seq === chartSeq) chartFailed('The app did not answer. Is it still running?'); });
}
function showChart(r, tf, f){
  var box = document.getElementById('chBox'), s = r.signals[tf];
  var capn = r.base + ' ' + tfLabel(tf) + ' ' + r.side + ' divergence, ' + (openView === 'now' ? 'now' : 'at the signal');
  /* the enlarged chart is always the wide render of the view that is showing */
  var png = chartLoading(r) + '<a href="' + chartSrc(r, tf, openView, f.as_of_ms, false) + '" data-tag="' + chartTag(r, tf) + '" data-cap="' + capn +
    '" onclick="return zoomChart(this.href, this.dataset.cap)" title="Enlarge the chart"><img class="chart" alt="' + capn +
    ': chart with entry, stop and targets" src="' + chartSrc(r, tf, openView, f.as_of_ms, box.classList.contains('narrow')) +
    '" onload="var l=this.closest(\'.cbox\').querySelector(\'.cload\');if(l)l.remove()" onerror="chartFailed(\'The chart could not be drawn from the candles.\')"></a>';
  liveChart(box, chartSrc(r, tf, openView, f.as_of_ms, false).replace('/chart?', '/chart_data?'), png, openView === 'signal', false, chartFailed);
  document.getElementById('chAsOf').textContent = openView === 'now' ? 'candles as of ' + phtTime(f.as_of_ms) + ' PHT' : '';
  document.getElementById('chSay').innerHTML = (tf === primaryTf(r) ? staleHtml(staleSay(r, f)) : '') +
    plain(openView === 'now' ? nowSay(r, s, f) : SIGNAL_VIEW_SAY);
  var cell = document.getElementById('lvNow');
  if(cell){ cell.innerHTML = nowCell(s, f.last); cell.title = 'fresh price, ' + phtTime(f.as_of_ms) + ' PHT'; }
}
function chartFailed(msg){
  var box = document.getElementById('chBox');
  if(!box) return;
  box.classList.add('failed');
  box.innerHTML = '<div class="cfail" role="alert"><span>' + calEsc(msg || 'The chart could not be loaded.') + '</span><button type="button" onclick="loadChart(true)">Try again</button></div>';
  document.getElementById('chAsOf').textContent = '';
}

/* The "In plain words" line of each context card, chosen from the data. */
function trendSay(r, s){
  var up = r.side === 'bullish', bet = up ? 'a bet on a rise' : 'a bet on a fall';
  if(!s.btc_state) return 'BTC data was unavailable at the scan, so the wider trend could not be read. The setup is tagged counter trend; the tag does not change the answer.';
  if(s.regime === 'WITH TREND') return 'The wider market is moving the same way as this trade. That is the easier side to be on.';
  if(s.regime === 'CHOP') return 'The wider market has no clear direction, so it neither helps nor hurts this trade.';
  if(s.btc_state === (up ? 'BULL' : 'BEAR')) return 'BTC is moving the same way, but this coin is on the wrong side of its own 200 EMA, so this is still ' + bet + ' against its trend.';
  return 'The wider market is moving the other way and this is ' + bet + '. Trades against the market fail more often.';
}
var FLOW_SAY = {
  'CAPITULATION':   'Traders have been closing their bets while price fell. The selling may be running out, but nobody is stepping in to buy yet.',
  'NEW LONGS':      'New money is betting on a rise while price climbs.',
  'NEW SHORTS':     'New money is betting on a fall while price drops.',
  'SHORT COVERING': 'Price is rising because sellers are closing their bets, not because new buyers arrived.',
  'SPOT-LED':       'Buyers are not paying extra to hold those bets: the healthy version of a rise.',
  'CROWDED LONGS':  'Buyers are crowded and paying a high fee to stay in, which often comes late in a move.',
  'SQUEEZE FUEL':   'Sellers are crowded and paying to stay in; if price turns up they may be forced to buy back.',
  'HIGH OI/VOL':    'Open bets are large next to a normal day of trading, so people leaving can move the price. Size down.'
};
function flowSay(r){
  var f = r.flow;
  if(!f) return 'Open interest data is unavailable for this coin (' + (r.context_error ? calEsc(r.context_error) : 'too little history') + '), so positioning cannot be read.';
  if(!f.quadrant) return 'Open bets barely changed over the week. Nothing unusual in how traders are positioned.';
  return [FLOW_SAY[f.quadrant] || 'Nothing unusual in how traders are positioned.']
    .concat((f.flags || []).map(function(k){ return FLOW_SAY[k] || ''; }))
    .concat(f.funding_day_pct == null ? ['Funding is not reported for this coin.'] : []).filter(Boolean).join(' ');
}
function daySay(r){
  var m = r.mover, fl = (m && m.flags) || [];
  if(!m) return 'Daily candles are unavailable for this coin (' + (r.context_error ? calEsc(r.context_error) : 'too little history') + '), so the last day cannot be read.';
  var vol = m.vol_mult == null ? 'volume that cannot be compared' : (m.vol_mult >= TH.vol ? 'heavy' : m.vol_mult <= 0.7 ? 'light' : 'normal') + ' volume';
  var where = fl.indexOf('ABOVE 7D HIGH') >= 0 ? 'above its 7-day high' : fl.indexOf('BELOW 7D LOW') >= 0 ? 'below its 7-day low'
            : (m.pos_in_range < 25 ? 'near the bottom' : m.pos_in_range > 75 ? 'near the top' : 'in the middle') + ' of its week';
  return (Math.abs(m.chg_1d_pct) >= TH.chg ? 'A big ' : 'An ordinary ') + (m.chg_1d_pct < 0 ? 'down' : 'up') + ' day on ' + vol + '. Price is ' + where + '.' +
    (fl.indexOf('RANGE EXPANSION') >= 0 ? ' The day\'s range was unusually wide.' : '');
}
function alsoOn(r){
  var t = (r.venue_tags || []).filter(function(x){ return x.indexOf('ALSO ON ') === 0; })[0];
  return t ? t.slice(8) : '';
}
function marketSay(r){
  var floor = scanMeta.min_weekly_vol, off = (r.venue_tags || []).indexOf('NOT ON BINANCE') >= 0;
  return (r.weekly_volume == null ? 'Its weekly volume is unknown.'
        : floor && r.weekly_volume < floor ? 'Thinly traded: below the volume floor, so expect worse fills and size down.'
        : 'Busy enough to get in and out easily.') + ' ' +
    (scanMeta.exchange !== 'all' ? 'Only this exchange was scanned.'
     : alsoOn(r) ? 'The same setup also shows on ' + alsoOn(r) + '.' : 'The setup shows on this exchange only.') +
    (off ? ' Binance does not list this coin.' : '');
}
function contextCards(r, tf){
  var s = r.signals[tf], f = r.flow, m = r.mover, word = r.side === 'bullish' ? 'long' : 'short', b = scanMeta.btc;
  var card = function(lbl, hl, body, say){ return '<div class="card"><span class="lbl">' + lbl + '</span><span class="hl">' + hl + '</span>' + body + plain(say) + '</div>'; };
  return '<div class="sec"><b>Context</b><span>what is going on around this setup</span></div><div class="four">' +
    card('Trend &middot; ' + tfLabel(tf), '<span' + tip(s.regime) + '>' + cap(s.regime) + '</span> for a ' + word,
      kvl([['BTC (4H)', s.btc_state ? s.btc_state.toLowerCase() : 'not available'],
           [r.base + ' vs 200 EMA', s.above_ema200 ? 'above' : 'below'],
           ['Higher TF (' + ((TFM[tf] || {}).htf || 'n/a') + ')', s.htf_ok == null ? 'not checked' : s.htf_ok ? 'agrees' : 'does not agree'],
           ['Since the signal', (SC[s.status] || SC.active) + ', ' + num(sgn(s.pct_chg))]]), trendSay(r, s)) +
    card('Positioning, 7 days to the last daily close', !f ? 'No data' : f.quadrant ? '<span' + tip(f.quadrant) + '>' + cap(f.quadrant) + '</span>' : 'Quiet',
      !f ? '' : kvl([f.price_chg_pct != null && ['Price', num(sgn(f.price_chg_pct))], ['Open bets (OI)', num(sgn(f.oi_chg_pct))],
                     f.quadrant && ['Funding', f.funding_day_pct == null ? 'not reported' : num(sgn(f.funding_day_pct, '% / day'))]]), flowSay(r)) +
    card('Last daily bar', !m ? 'No data' : num(sgn(m.chg_1d_pct)) + ' on ' + (m.vol_mult == null ? 'unknown' : num(m.vol_mult + 'x')) + ' volume',
      !m ? '' : '<div><div class="rng"><i style="left:' + m.pos_in_range + '%"></i></div><div class="rngl num"><span>7d low ' + fmtPx(m.r_lo) + '</span><span>7d high ' + fmtPx(m.r_hi) + '</span></div></div>' +
        kvl([['Prior day', num(fmtPx(m.pdl) + ' to ' + fmtPx(m.pdh))], m.range_mult != null && ['Range vs usual', num(m.range_mult + 'x')],
             m.chg_live_pct != null && ['Since that close', num(sgn(m.chg_live_pct))]]), daySay(r)) +
    card('Market', r.weekly_volume == null ? 'Volume unknown' : num(fmtVol(r.weekly_volume)) + ' traded a week',
      kvl([['Data from', (r.exchange || 'n/a').toUpperCase()], ['Also seen on', alsoOn(r) || (scanMeta.exchange === 'all' ? 'no other exchange' : 'not checked')],
           ['Diverges on', r.tfs.map(tfLabel).join(' and ')],
           b ? ['BTC now', b.state.toLowerCase() + ', ' + num(fmtPx(b.close))] : b === null ? ['BTC now', 'not available'] : null,
           r.macro && ['Calendar', calEsc(r.macro.replace(/^MACRO /, ''))]]), marketSay(r)) +
    '</div>';
}

function setupCard(r, s, tf){
  var up = r.side === 'bullish', dp = ((s.pivot2_price / s.pivot1_price - 1) * 100).toFixed(1);
  var st = function(k, when, v){ return '<div class="step"><span class="k" aria-hidden="true">' + k + '</span><span class="t">' + when + '</span><span class="v num">' + v + '</span></div>'; };
  return '<div class="card"><span class="lbl">The setup &middot; ' + tfLabel(tf) + '</span>' +
    st('A', 'A: ' + s.pivot1_time + ' PHT', fmtPx(s.pivot1_price)) + st('B', 'B: ' + s.pivot2_time + ' PHT', fmtPx(s.pivot2_price)) +
    st('S', 'Signal bar: ' + (s.forming ? 'still forming' : s.signal_time + ' PHT, ' + b2t(s.bars_ago, tf)), fmtPx(s.signal_price)) +
    '<p class="say">From A to B price made a <b>' + (up ? 'lower low' : 'higher high') + '</b> (<span class="num">' + (dp > 0 ? '+' : '') + dp +
    '%</span>) while MACD made a <b>' + (up ? 'higher trough' : 'lower peak') + '</b> (<span class="num">' + sig3(s.pivot1_macd) +
    '</span> to <span class="num">' + sig3(s.pivot2_macd) + '</span>).</p>' +
    plain('Price ' + (up ? 'fell further, but the selling had less force' : 'rose further, but the buying had less force') +
          '. That hints the move is tiring. It is a clue, not a guarantee.') + '</div>';
}
/* The score card is drawn from the parts the scan sends (score_parts), never re-derived here. */
var PART_LBL = {price_move: 'Size of the price move', macd: 'MACD improvement', bump: 'Bump between A and B',
  zero: 'Both on the right side of zero', vol_dry: 'Volume drying up at B', wick: 'Rejection wick at B',
  triple: 'Third divergence in a row', htf: 'Higher timeframe agrees', oi: 'Open interest falling into B', btc: 'BTC agrees'};
function scoreSums(s){
  var o = {ps: 0, cs: 0, ca: 0, pen: false};
  (s.score_parts || []).forEach(function(p){
    if(p.group === 'pattern') o.ps += p.pts;
    else if(p.checked){ o.cs += p.pts; o.ca += p.max; if(p.pts < 0) o.pen = true; }
  });
  return o;
}
function scoreSay(s){
  var o = scoreSums(s), ps = Math.round(o.ps);
  return (o.ps >= 49 ? 'The pattern itself is strong' : o.ps >= 35 ? 'The pattern itself is decent' : 'The pattern itself is weak') + ' (' + ps + ' of 70)' +
    (o.ca === 0 ? ', and none of the context around it could be checked.'
     : o.cs <= 0 ? ', but nothing around it supports it (' + o.cs + ' of ' + o.ca + ').'
     : o.cs >= o.ca * 2 / 3 ? ' and the market around it supports it (' + o.cs + ' of ' + o.ca + ').'
     : ', with only partial support around it (' + o.cs + ' of ' + o.ca + ').') +
    (o.pen ? ' Open interest rose into B against the trade, which costs 10 points.' : '') +
    (o.ca < 30 ? ' Some context could not be checked, so the score is ' + Math.round(o.ps + o.cs) + ' of the ' + (70 + o.ca) + ' points that could be, scaled to 100: ' + s.score + '.' : '');
}
function scoreCard(s, tf){
  var o = scoreSums(s);
  var bar = function(n, got, max){ return '<div class="barrow"><span>' + n + '</span><div class="sbar"><span style="width:' + (max ? Math.max(0, got) / max * 100 : 0) +
    '%"></span></div><span class="num">' + Math.round(got) + ' / ' + max + '</span></div>'; };
  var extra = {htf: ' (' + ((TFM[tf] || {}).htf || 'n/a') + ')', oi: s.oi_chg_pct == null ? '' : ' (' + sgn(s.oi_chg_pct) + ')', btc: s.btc_state ? ' (' + s.btc_state.toLowerCase() + ')' : ''};
  var part = function(p){
    var st = !p.checked ? ['miss', '–', 'not checked'] : p.pts < 0 ? ['neg', '×', Math.round(p.pts) + ' / ' + p.max]
           : [p.pts > 0 ? '' : 'miss', p.pts > 0 ? '✓' : '–', Math.round(p.pts) + ' / ' + p.max];
    return '<div class="part ' + st[0] + '"><i aria-hidden="true">' + st[1] + '</i><span>' + PART_LBL[p.key] + (extra[p.key] || '') + '</span><span class="num">' + st[2] + '</span></div>';
  };
  return '<div class="card"><span class="lbl">Score ' + s.score + ' of 100 &middot; grade ' + s.grade + ' &middot; ' + tfLabel(tf) + '</span>' +
    bar('Pattern', o.ps, 70) + bar('Context', o.cs, o.ca) +
    '<div class="parts">' + (s.score_parts || []).map(part).join('') + '</div>' + plain(scoreSay(s)) + '</div>';
}
/* Every tag of the row with the first sentence of its definition (past an 'All-exchanges scan only.' preamble);
   the full one stays in the tooltip. */
function tagsCard(r){
  var t = rowTags(r).map(function(x){
      return '<div>' + tag(x[0], x[1]) + '<span class="m">' + firstSentence((TIP[x[0]] || '').replace(/^All-exchanges scan only\.\s*/, '')) + '</span></div>'; })
    .concat(ptFor(r).map(function(p){      /* every chart pattern of the coin, each a link to its chart */
      return '<div>' + patChip(p) + '<span class="m">' + firstSentence(TIP[PT_TIP[p.kind]] || '') + '</span></div>'; }));
  return '<div class="card"><span class="lbl">Tags</span>' + (t.length ? '<div class="tagl">' + t.join('') + '</div>'
    : '<span class="calm">No tags on this row.</span>') + '</div>';
}
function words(up){
  var W = [['Divergence', 'Price and momentum disagree. Price makes a new ' + (up ? 'low' : 'high') + ' but with less force than before. A hint the move is tiring, not a promise it reverses.'],
    ['MACD', 'A line that measures how strong a move is. ' + (up ? 'Higher troughs mean selling is weakening.' : 'Lower peaks mean buying is weakening.')],
    ['R', 'Your risk: the distance from entry to stop. 2R means a gain twice the size of what you risked.'],
    ['Stop', 'The price where the idea is proven wrong and you exit.'],
    ['Grade and score', 'How clean the setup is, 0 to 100. A is 70 or more, B is 55 to 69, C is below 55 and is skipped.'],
    ['Counter trend', 'Trading against the direction of the wider market. A tag only; the 4H and daily trend set the side.'],
    ['Open interest (OI)', 'The amount of money in open futures bets. Falling OI means traders are closing positions.'],
    ['Funding', 'A small fee between buyers and sellers of futures. Strongly positive means buyers are crowded.'],
    ['200 EMA', 'The average price over the last 200 bars. Above it is broadly an uptrend, below it a downtrend.'],
    ['PHT', 'Philippine time, UTC+8. Every time on this page uses it.']];
  return '<details class="words"><summary>Words used here</summary><dl>' + W.map(function(w){ return '<dt>' + w[0] + '</dt><dd>' + w[1] + '</dd>'; }).join('') + '</dl></details>';
}

var openTf = null;      /* the timeframe tab showing in the opened row; null = the one that supplies the answer */
function shownTf(r){ return r.signals[openTf] ? openTf : primaryTf(r); }
function tfSwitch(r, tf){
  if(r.tfs.length < 2) return '';
  return '<div class="tfsw" role="group" aria-label="Timeframe shown">' + r.tfs.map(function(t){
    return '<button type="button" data-tf="' + t + '" aria-pressed="' + (t === tf) + '">' + tfLabel(t) +
      (t === primaryTf(r) ? '<span class="sr">, gives the answer</span>' : '') + '</button>'; }).join('') + '</div>';
}
/* One timeframe's own answer in the Scan tab's words. */
function ansWord(own, s){ return own.verdict === 'enter' && (own.early || s.forming) ? 'Yes (early)' : ANS[own.verdict]; }
/* An opened Watch row: the answer strip and the pattern's chart from the Patterns tab's list. No levels, context or score. */
function watchDetail(r){
  var q = r.pattern, p = ptFor(r, q.tf).filter(function(x){ return x.kind === q.kind && x.captured === q.captured && x.side === r.side && x.state === q.state; })[0];
  var capn = calEsc(r.base + ' ' + tfLabel(q.tf) + ' ' + q.name + ', ' + q.state);
  return '<tr class="det"><td colspan="10"><div class="detw">' + openHead('<b>' + r.base + '</b>' + sideHtml(r) + ansPill(r), true) + verdictStrip(r) + bothSides(r) +
    (p ? '<div class="chartbig"><div class="chead">' + chartName(r, q.tf) + tvCtl(r, scanMeta.exchange) + '</div><div class="cbox' + (matchMedia('(max-width:640px)').matches ? ' narrow' : '') + '" id="wtBox" data-src="' + calEsc(ptData(p)) +
         '">' + chartLoading(r) + '<template>' + ptPng(p, capn) + '</template></div></div>'
       : '<p class="cload">Chart unavailable until the patterns load. Open the Patterns tab.</p>') +
    '</div></td></tr>';
}
function loadWatchChart(){
  var box = document.getElementById('wtBox');
  if(!box || !box.dataset.src) return;
  liveChart(box, box.dataset.src, box.querySelector('template').innerHTML, true, true, function(msg){
    box.innerHTML = '<p class="cload" role="alert">' + calEsc(msg || 'The chart could not be loaded.') + '</p>'; });
}
function detailRow(r){
  if(isWatch(r)) return watchDetail(r);
  var tf = shownTf(r), s = r.signals[tf], ptf = primaryTf(r), own = (r.verdicts || {})[tf];
  return '<tr class="det"><td colspan="10"><div class="detw">' + openHead('<b>' + r.base + '</b>' + sideHtml(r) + ansPill(r), true) + verdictStrip(r) +
    (r.tfs.length > 1 ? plain('Both ' + r.tfs.map(tfLabel).join(' and ') + ' show the same ' + r.side + ' divergence. The answer above comes from ' +
                              tfLabel(ptf) + ', the better of the two; the ' + r.tfs.map(tfLabel).join(' | ') + ' switch on the chart shows each one\'s chart, levels and score.') : '') +
    bothSides(r) +
    chartBlock(r, tf, tf !== ptf && own ? '<p class="alone">On ' + tfLabel(tf) + ' alone this would be: <b>' + ansWord(own, s) +
                                          '</b>. ' + unprefixed(reasonOf(own)) + '</p>' : '') + contextCards(r, tf) +
    '<div class="sec"><b>The pattern</b><span>what the screener found on ' + tfLabel(tf) + ' and how it scored it</span></div>' +
    '<div class="three">' + setupCard(r, s, tf) + scoreCard(s, tf) + tagsCard(r) + '</div>' + words(r.side === 'bullish') +
    '</div></td></tr>';
}
/* The same coin's row on the other side, if the scan has one. */
function otherSide(r){ return pendR.filter(function(x){ return x.pair === r.pair && x.side !== r.side; })[0]; }
function bothSides(r){
  var o = otherSide(r); if(!o) return '';
  if(isWatch(o)) return plain('This coin also has a ' + (o.side === 'bullish' ? 'long' : 'short') + ' Watch row: ' + shortWhy(o) +
    ' on 1H, with the 4H and daily trend. Context only; check which side you are taking.');
  return plain('This coin also has a ' + (o.side === 'bullish' ? 'long' : 'short') + ' divergence on ' + o.tfs.map(tfLabel).join(' and ') +
    ', signal ' + primary(o).signal_time + ' PHT. On the same timeframe the newer completed one replaces the older (that one answers No); ' +
    'on different timeframes they are separate trades, so check which one you are taking.');
}
var openKey = null, showNo = true;    /* No rows show until folded away */
function buildRow(r){
  var p = primary(r), k = rowKey(r), tags = tagChips(r), more = tags.length - 2, w = isWatch(r), dash = mark('n', '\u2013');
  var brk = w ? ptNow(r.pattern).split(', ') : null;      /* a Watch row's Signal: when its pattern broke */
  return '<tr class="row" data-k="' + k + '" tabindex="0" aria-expanded="' + (openKey === k) + '">' +
    '<td class="coin"><b>' + r.base + '</b><span class="sub">' + patChips(r) + tags.slice(0, 2).join('') + (more > 0 ? '<span class="tag">+' + more + '</span>' : '') + '</span>' + tvCtl(r, scanMeta.exchange) + '</td>' +
    '<td>' + sideHtml(r) + '</td>' +
    '<td class="num" data-l="Signal">' + (w ? calEsc(brk[0]) + (brk.length > 1 ? '<span class="sub">' + calEsc(brk.slice(1).join(', ')) + '</span>' : '')
      : p.forming ? 'forming' : b2t(p.bars_ago, primaryTf(r)) + '<span class="sub">' + String(p.signal_time).replace(/ \d{4},/, ',') + '</span>') + '</td>' +
    '<td>' + (w ? dash : gradeCell(p)) + '</td><td class="why">' + evCell(r) + '</td>' +
    '<td data-l="Trend">' + trendCell(r) + '</td><td data-l="15m MACD">' + m15Cell(r) + '</td>' +
    '<td class="num" data-l="Entry">' + (w ? dash : fmtPx(p.entry_ref_price)) + '</td>' +
    '<td class="num" data-l="Stop">' + (w ? dash : fmtPx(p.stop_price) + '<span class="sub">risk ' + p.risk_pct + '%</span>') + '</td>' +
    '<td class="num ' + (oiVal(r) > 0 ? 'oi-up' : oiVal(r) < 0 ? 'oi-dn' : '') + '" data-l="7d OI">' + oiCell(r) + '</td></tr>';
}
function ageMin(r){
  if(isWatch(r)) return ((scanTs || Date.now()) - ((r.pattern.now || {}).break_ms || r.pattern.captured)) / 60000;     /* since the break */
  return primary(r).bars_ago * ((TFM[primaryTf(r)] && TFM[primaryTf(r)].minutes) || 240);
}

/* No rows stay folded under the table until asked for: the fold button, or picking All or All 4H. */
function renderAll(results){
  results = results || [];
  var rows = results.filter(function(d){ return matches(d, af); });
  rows.sort(function(a, b){
    if(sortKey === 'oi'){ var x = oiVal(a), y = oiVal(b); return (y == null ? -1e9 : y) - (x == null ? -1e9 : x); }
    if(sortKey === 'age') return (ageMin(a) - ageMin(b)) || (b.score - a.score);
    return (evRank(a) - evRank(b)) ||
           (verdict(a) === 'skip' || verdict(a) === 'watch' || verdict(a) === 'maybe' ? ageMin(a) - ageMin(b) : 0) ||   /* played-out and Watch rows: newest first */
           (b.plus_pattern ? 1 : 0) - (a.plus_pattern ? 1 : 0) ||    /* + PATTERN first within its answer */
           (b.score - a.score);
  });
  var h = '', no = 0;
  rows.forEach(function(r){
    if(verdict(r) === 'skip'){ no++; if(!showNo) return; }
    h += buildRow(r);
    if(openKey === rowKey(r)) h += detailRow(r);
  });
  if(!h) h = '<tr><td class="none" colspan="10">' + (!results.length ? 'No divergences found.'
    : af === 'all' || no ? 'No setup passes or is waiting right now.' : 'No setup matches this filter.') + '</td></tr>';
  document.getElementById('resB').innerHTML = h;
  fitTags();
  tvPaint();
  document.getElementById('resWrap').style.display = '';
  var f = document.getElementById('fold');
  f.style.display = no ? '' : 'none';
  f.textContent = showNo ? 'Hide the ' + no + ' that did not pass' : 'Show ' + no + ' that did not pass, newest first';
  f.setAttribute('aria-expanded', showNo);
  loadChart();                         /* the opened row's chart, if a row is open */
  loadWatchChart();                    /* ...or a Watch row's */
  loadM15();                           /* ...and its 15m now */
}
function rowEl(k){
  return Array.prototype.filter.call(document.querySelectorAll('#resB tr.row'), function(t){ return t.dataset.k === k; })[0];
}
function toggleRow(t){
  var k = t.dataset.k;
  openKey = openKey === k ? null : k;
  openTf = null;                       /* a row opens on the timeframe that supplies its answer */
  openView = 'now';                    /* ...and on the chart as it is now */
  rowDx(false);                        /* ...with its explanations folded (phones) */
  renderAll(pendR);
  if(rowEl(k)){ rowEl(k).focus({preventScroll:true}); showOpen(rowEl(k)); }
}
document.getElementById('resB').addEventListener('click', function(e){
  var chip = chipHit(e, '.pchip');
  if(chip){ openPattern(+chip.dataset.pid); return; }      /* the row itself stays as it is */
  var view = e.target.closest('.vsw button');
  if(view){                            /* At the signal | Now */
    openView = view.dataset.view;
    renderAll(pendR);
    var same = document.querySelector('.vsw button[data-view="' + openView + '"]');
    if(same) same.focus({preventScroll:true});
    return;
  }
  var tab = e.target.closest('.tfsw button');
  if(tab){                             /* the 4H | 1H switch of the opened row */
    openTf = tab.dataset.tf;
    renderAll(pendR);
    var again = document.querySelector('.tfsw button[data-tf="' + openTf + '"]');
    if(again) again.focus({preventScroll:true});
    return;
  }
  if(e.target.closest('.dtog')) return;      /* the page's own listener folds the explanations */
  var t = tapRow(e); if(t) toggleRow(t);
});
document.getElementById('resB').addEventListener('keydown', function(e){
  if(e.target.matches('tr.row') && (e.key === 'Enter' || e.key === ' ')){ e.preventDefault(); toggleRow(e.target); }
});
document.getElementById('fold').addEventListener('click', function(){ showNo = !showNo; renderAll(pendR); });

/* ── The brief: what matters now, in sentences ────────────────────────────── */
var scanMeta = {};
/* One line: BTC 4H, the next USD print, the three-timeframe rule. Scans saved before the brief existed have no
   btc / blocker / macro in their meta: those parts are then left out, not guessed. */
function briefState(){
  var m = scanMeta, b = m.btc, now = Date.now(), a = [], em = function(t){ return '<b>' + t + '</b>'; };
  if(b) a.push('<span class="mkt mkt-' + b.state.toLowerCase() + '" title="BTC 4H closed at ' + fmtPx(b.close) + ', ' +
    (b.close > b.ema200 ? 'above' : 'below') + ' its 200 EMA at ' + fmtPx(b.ema200) + ', RSI ' + Math.round(b.rsi) + '.">BTC 4H <b>' + b.state + '</b></span>');
  else if(b === null) a.push('<span>BTC 4H ' + em('not available') + '</span>');
  if(m.blocker){
    var h = (m.blocker.ts_ms - now) / 3600000, t = calEsc(m.blocker.title);
    a.push(h < -1 ? '<span>Last USD print ' + em(t + ' ' + calUntil(-h * 3600000) + ' ago') + '; scan again for the next</span>'
      : '<span>Next USD print ' + em(t + (h > 0 ? ' in ' + calUntil(h * 3600000) : ' printed ' + calUntil(-h * 3600000) + ' ago')) + '</span>');
  } else if(m.blocker === null) a.push('<span>Next USD print ' + em('none on the calendar') + '</span>');
  if(m.macro && m.macro.ts_ms > now) a.push('<span title="Context only, it never blocks an entry.">Also due ' + em(calEsc(m.macro.title) + ' in ' + calUntil(m.macro.ts_ms - now)) + '</span>');
  a.push('<span class="brule">Rule: ' + em('4H + daily trend') + ' picks the side \u00b7 ' + em('1H divergence') + ' is the setup \u00b7 B holds above the last 1H leg \u00b7 ' + em('15m MACD') + ' says enter now</span>');
  document.getElementById('briefState').innerHTML = '<p class="bline">' + a.join('') + '</p>';
}
function renderBrief(){
  var R = pendR, byScore = function(a, b){ return b.score - a.score; };
  var yes = R.filter(function(r){ return verdict(r) === 'enter'; }).sort(byScore);
  var wait = R.filter(function(r){ return verdict(r) === 'wait'; }).sort(byScore);
  var n = {enter: yes.length, wait: wait.length, maybe: R.filter(function(r){ return verdict(r) === 'maybe'; }).length, watch: R.filter(isWatch).length};
  document.getElementById('briefH').textContent = ['enter', 'wait', 'maybe', 'watch'].filter(function(v){ return n[v]; })
    .map(function(v){ return n[v] + ' ' + ANS[v]; }).join(' \u00b7 ') || 'Nothing passes right now.';
  /* the tab says at a glance whether anything passes */
  document.title = (yes.length ? yes.length + ' Yes · ' : wait.length ? wait.length + ' Not yet · ' : '') + 'Divergence Screener';
  briefState();
  var list = yes.length ? yes.slice(0, 3) : wait.length ? wait.slice(0, 2)
           : R.filter(function(r){ return !isWatch(r); }).sort(function(a, b){ return ageMin(a) - ageMin(b); }).slice(0, 3);   /* never a Watch row */
  document.getElementById('briefLbl').textContent = yes.length ? 'Worth a look' : wait.length ? 'Closest to qualifying'
    : 'Nothing to act on. The three newest signals, and why each is a No or only Maybe valid';
  document.getElementById('picks').innerHTML = list.map(function(r){
    var p = primary(r);
    return '<button class="pick" data-k="' + rowKey(r) + '"><span class="head"><span class="coin">' + r.base + '</span><span>' + sideHtml(r) +
      '</span>' + gradeCell(p) + '<span class="old">' +
      (p.forming ? 'signal bar still forming' : 'signal ' + b2t(p.bars_ago, primaryTf(r))) + '</span></span>' +
      ansPill(r) + '<span class="why">' + reason(r) + '</span>' +
      '<span class="lv num">Entry <span>' + fmtPx(p.entry_ref_price) + '</span> &middot; Stop <span>' + fmtPx(p.stop_price) + '</span> (' + p.risk_pct +
      '%) &middot; 2R <span>' + fmtPx((p.targets || {})['2r']) + '</span> &middot; Now <span>' + fmtPx(r.current_price) + '</span></span></button>';
  }).join('');
  document.getElementById('briefPicks').style.display = list.length ? '' : 'none';
  setRunBtns('textContent', 'Scan again');
}
/* A card opens its row in the table, unfolding or unfiltering whatever hides it. */
document.getElementById('picks').addEventListener('click', function(e){
  var b = e.target.closest('.pick'); if(b) openScanRow(b.dataset.k);
});
/* Open a row of the Scan table from anywhere, unfolding or unfiltering whatever hides it. */
function openScanRow(k){
  var r = pendR.filter(function(x){ return rowKey(x) === k; })[0]; if(!r) return;
  showPg('scan');
  openKey = k; openTf = null; openView = 'now';
  rowDx(false);
  if(!matches(r, af)) setTab('all');
  if(verdict(r) === 'skip') showNo = true;
  renderAll(pendR);
  var el = rowEl(k); if(el && !showOpen(el)) el.scrollIntoView({block:'start'});
}

/* The verdict is only as fresh as the scan. Past one closed 1H bar it is dimmed. */
var scanTs = null;
function updAge(){
  var el = document.getElementById('scan-age');
  if(!scanTs){ el.textContent = ''; el.className = 'audit'; return; }
  var min = Math.max(0, Math.round((Date.now() - scanTs) / 60000)), stale = min > 60;
  el.className = 'audit' + (stale ? ' warn' : '');
  el.innerHTML = 'Entry verdicts as of ' + min + ' min ago' +
    (stale ? ' &mdash; more than one 1H bar has closed since. Re-run the scan before acting on them.' : '');
  document.getElementById('resT').classList.toggle('stale', stale);
}
setInterval(function(){ updAge(); if(scanTs) briefState(); }, 60000);   /* the macro countdown runs live */

function loadLast(){
  fetch('/signals').then(function(r){ return r.json(); }).then(function(d){
    var rows = d.rows || [];
    if(!d.ts) return;                       /* never scanned: leave the welcome panel */
    pendR = rows; hasScanned = true;
    scanTs = new Date(d.ts).getTime();
    resetStats();
    rows.forEach(function(r){ if(verdict(r) !== 'skip' && !isWatch(r)) updStats(r.side, verdict(r) === 'enter'); });
    scanMeta = d.meta || {};
    document.getElementById('scan-audit').innerHTML = auditLine(d.meta);
    showResults(); updAge();
    loadPatterns();                         /* the rows' pattern chips */
  }).catch(function(){});
}

function showResults(){ renderAll(pendR); renderBrief(); if(curPg === 'early') loadEarly(); }
/* A scan that ended early: show what it found, or say that it stopped. The log above the table has the detail. */
function scanStopped(msg){
  setRunBtns('disabled', false);
  dissolve();
  if(pendR.length){ scanTs = Date.now(); updAge(); setTimeout(function(){ showResults(); loadPatterns(); }, 350); return; }   /* the partial scan's own patterns */
  document.getElementById('briefH').textContent = 'The scan stopped.';
  document.getElementById('briefState').innerHTML = '<p>' + calEsc(msg) + '</p>';
}

var es = null;
function startScan(){
  showPg('scan');
  if(es){ es.close(); es = null; }
  resetStats();
  document.getElementById('lc').querySelectorAll('.lcard').forEach(function(c){
    c.classList.add('cx');
    setTimeout(function(){ if(c.parentNode) c.parentNode.removeChild(c); }, 420);
  });
  document.getElementById('resWrap').style.display = 'none';
  document.getElementById('briefH').textContent = 'Scanning the market...';
  document.getElementById('briefState').innerHTML = '';
  document.getElementById('briefPicks').style.display = 'none';
  document.getElementById('pgSec').style.display = '';
  setRunBtns('disabled', true);
  tot = 0; setProgress(0, 0, ''); setStatus('Scanning...', true);
  showLoader(); resetBg(); pendR = []; seenSig = {}; hasScanned = true;
  scanTs = null; updAge(); scanMeta = {}; openKey = null;
  document.getElementById('scan-audit').innerHTML = '';

  var exch = document.getElementById('exchange').value;
  var str  = document.querySelector('#strG .tbtn.active').dataset.val;
  var spd  = document.querySelector('#spdG .tbtn.active').dataset.val;
  var vol  = (parseInt(document.getElementById('minVol').value) || __DEFAULT_VOL_M__) * 1e6;
  var mp   = parseInt(document.getElementById('maxPairs').value) || __DEFAULT_MAX_PAIRS__;
  var syms = document.getElementById('symOverride').value.trim();

  var url = '/scan?exchange=' + exch + '&strictness=' + str +
            '&speed=' + spd + '&min_weekly_vol=' + vol + '&max_pairs=' + mp;
  if(syms) url += '&symbols=' + encodeURIComponent(syms);

  es = new EventSource(url);
  es.addEventListener('log', function(e){ pushLog(JSON.parse(e.data).msg, 'in'); });
  es.addEventListener('total', function(e){ tot = JSON.parse(e.data).total; });
  es.addEventListener('progress', function(e){
    var d = JSON.parse(e.data);
    setProgress(d.current, tot, d.pair);
    setStatus(d.current + '/' + tot, true);
    pushBg(d.pair, false);
  });
  es.addEventListener('result', function(e){
    var d = JSON.parse(e.data);
    var k = rowKey(d);
    if(seenSig[k]) return;            // duplicate guard, see es.onerror
    seenSig[k] = 1;
    if(verdict(d) !== 'skip' && !isWatch(d)) updStats(d.side, verdict(d) === 'enter');
    pendR.push(d);
    pushBg(d.pair, true);
  });
  es.addEventListener('done', function(e){
    var d = JSON.parse(e.data);
    es.close();
    setRunBtns('disabled', false);
    setProgress(tot, tot, '');
    setStatus('Done - ' + d.hits + ' row' + (d.hits !== 1 ? 's' : ''), false);
    var m = d.meta || {};
    pushLog('Scan complete - ' + d.hits + ' divergence row(s) from ' + (m.scanned || 0) + ' pairs analysed', 'dn');
    scanTs = Date.now(); updAge(); scanMeta = m;
    document.getElementById('scan-audit').innerHTML = auditLine(m);
    if(m.vol_rejected) pushLog(m.vol_rejected + ' pair(s) fell short on 7-day volume', 'in');
    if(m.no_data || m.errors) pushLog(((m.no_data||0) + (m.errors||0)) + ' pair(s) could not be analysed (no candles / error)', 'er');
    setRing(100, '');
    setTimeout(function(){
      dissolve();
      /* the progress and log give way to the brief; the audit line under the table keeps the counts */
      /* patterns after the table is shown: their reply redraws it, and they were found in the same pass */
      setTimeout(function(){ document.getElementById('pgSec').style.display = 'none'; showResults(); loadPatterns(); }, 350);
    }, 500);
  });
  es.addEventListener('error', function(e){
    if(!e.data) return;  // native connection errors handled by es.onerror
    var m = 'Scan error';
    try { m = JSON.parse(e.data).msg; } catch(x){}
    pushLog(m, 'er'); es.close();
    setStatus('Error', false);
    scanStopped(m);
  });
  es.onerror = function(){
    if(es.readyState === EventSource.CLOSED) return;
    // EventSource auto-reconnects on any transport drop, and a reconnect here
    // re-issues GET /scan - a second full market scan, sharing the exchange
    // quota with the first and appending duplicate rows to pendR. Close it and
    // let the user decide to re-run.
    es.close();
    pushLog('Connection lost - scan stopped. Run the scan again to restart.', 'er');
    setStatus('Disconnected', false);
    scanStopped('Connection lost. Run the scan again to restart.');
  };
}

/* Before any scan the brief is the welcome: headline, one sentence, and the Run Scan button under it. */
function renderWelcome(){
  var h = phtParts(new Date()).h;
  var subs = ['Ready to find divergences.',
              '4H and 1H, regular divergences only.',
              'Every liquid perp, one scan, one table.',
              'Set the volume floor and hit Run.'];
  document.getElementById('briefH').textContent = (h < 12 ? 'Good morning' : h < 18 ? 'Good afternoon' : 'Good evening') + '.';
  document.getElementById('briefState').innerHTML = '<p>' + subs[Math.floor(Math.random()*subs.length)] + '</p>';
}

/* ── Patterns: the last scan's chart setups, context only ──────────────────── */
var _pf = 'all', _prows = [], _pts = null, _popen = null, _pall = false, PT_CAP = 40;
var PT_RANK = {'broke out': 0, 'retest': 1, 'at the line': 2, 'near the line': 3, 'forming': 4};
function ptBase(r){ return r.pair.split('/')[0]; }
/* Where a row sorts inside its state, smaller first: the latest break; the closest to its line; among the forming,
   triangles furthest along, then flags with the fewest candles. A row saved before the fact existed sorts last. */
function ptFresh(r){
  var n = r.now || {}, flag = r.state === 'forming' && r.kind === 'flag' ? 1 : 0;
  return [flag, n.break_ms != null ? -n.break_ms : n.gap_pct != null ? n.gap_pct : n.progress != null ? -n.progress : n.bars != null ? n.bars : Infinity];
}
/* Pure: the rows a filter shows: broke out, retest, at the line, near the line, then forming; the freshest first; coin A to Z. */
function ptPick(rows, f){
  var cmp = function(x, y){ return x < y ? -1 : x > y ? 1 : 0; };      /* Infinity - Infinity is NaN */
  return rows.filter(function(r){ return f === 'all' || r.kind === f || (f === 'line' && (r.kind === 'resistance' || r.kind === 'support')); })
    .sort(function(a, b){ var x = ptFresh(a), y = ptFresh(b);
      return PT_RANK[a.state] - PT_RANK[b.state] || x[0] - y[0] || cmp(x[1], y[1]) || ptBase(a).localeCompare(ptBase(b)); });
}
/* Pure: the row's one fact about how fresh it is, as text. */
function ptNow(r){
  var n = r.now || {}, s = function(k, one){ return k === 1 ? '1 ' + one : k + ' ' + one + 's'; };
  if(n.break_ms != null){
    var ago = Math.round((r.captured - n.break_ms) / (((TFM[r.tf] && TFM[r.tf].minutes) || 240) * 60000));
    return (ago <= 0 ? 'this candle' : s(ago, 'candle') + ' ago') + ', ' + phtWhen(n.break_ms).replace(' PHT', '');
  }
  if(n.gap_pct != null) return n.gap_pct.toFixed(1) + '% away';
  if(n.progress != null) return Math.round(n.progress * 100) + '% to the tip';
  if(n.bars != null) return s(n.bars, 'candle');
  return '\u2014';
}
var PT_TIP = {flag: 'FLAG', triangle: 'TRIANGLE', resistance: 'DIAGONAL RESISTANCE', support: 'DIAGONAL SUPPORT',
  double: 'DOUBLE TOP / BOTTOM', head_shoulders: 'HEAD AND SHOULDERS', wedge: 'WEDGE'};
/* The last scan's patterns on a Scan row's coin (and timeframe, when given), in the Patterns tab's order. */
function ptFor(r, tf){
  return ptPick(_prows.filter(function(p){ return p.pair === r.pair && p.exchange === r.exchange && (!tf || p.tf === tf); }), 'all');
}
/* A pattern as a chip that opens its chart on the Patterns tab. Context only: it takes no part in the row's answer. */
function patChip(p){
  return '<button type="button" class="tag pchip" data-pid="' + p.id + '"' + tip(PT_TIP[p.kind]) + '>' +
    calEsc(p.name + ' ' + p.state + ' ' + tfLabel(p.tf)) + '</button>';
}
/* The collapsed Scan row: the coin's first pattern, and how many more it has. */
function patChips(r){
  var ps = ptFor(r);
  return ps.length ? patChip(ps[0]) + (ps.length > 1 ? '<span class="tag">+' + (ps.length - 1) + '</span>' : '') : '';
}
/* The divergences the scan found on a pattern's coin, its own timeframe first: [{k: the Scan row, side, tf, ans}]. */
function ptDivs(p){
  var out = [];
  pendR.forEach(function(r){
    if(r.pair !== p.pair || r.exchange !== p.exchange) return;
    Object.keys(r.signals || {}).forEach(function(tf){
      var own = (r.verdicts || {})[tf];
      out.push({k: rowKey(r), side: r.side, tf: tf, ans: own ? ansWord(own, r.signals[tf]) : ''});
    });
  });
  return out.filter(function(d){ return d.tf === p.tf; }).concat(out.filter(function(d){ return d.tf !== p.tf; }));
}
function ptDivCell(p){
  return ptDivs(p).map(function(d){
    return '<button type="button" class="tag pdiv" data-k="' + calEsc(d.k) + '">' + (d.side === 'bullish' ? 'Bullish ' : 'Bearish ') +
      calEsc(tfLabel(d.tf)) + (d.ans ? ' &middot; ' + calEsc(d.ans) : '') + '</button>'; }).join('') || '\u2014';
}
function openPattern(id){
  showPg('patterns');
  _pf = 'all'; _popen = id;
  document.querySelectorAll('.sig-ftab[data-pf]').forEach(function(b){ b.classList.toggle('active', b.dataset.pf === 'all'); });
  renderPatterns();
  var el = document.querySelector('#ptB tr.row[data-id="' + id + '"]');
  if(el && el.scrollIntoView && !showOpen(el)) el.scrollIntoView({block:'start'});
}
/* Only the name carries colour: up for bullish, down for bearish, none for a triangle that has not broken. */
function ptRow(r){
  var c = r.side === 'bullish' ? 'up' : r.side === 'bearish' ? 'dn' : '';
  return '<tr class="row" data-id="' + r.id + '" tabindex="0" aria-expanded="' + (_popen === r.id) + '">' +
    '<td class="ptc"><b>' + calEsc(ptBase(r)) + '</b><div>' + tvCtl(r) + '</div></td><td>' + calEsc(tfLabel(r.tf)) + '</td>' +
    '<td class="pn">' + (c ? '<span class="' + c + '">' + calEsc(r.name) + '</span>' : calEsc(r.name)) + '</td>' +
    '<td data-l="State">' + calEsc(r.state) + '</td><td class="num" data-l="Now">' + calEsc(ptNow(r)) + '</td>' +
    '<td data-l="Divergence">' + ptDivCell(r) + '</td>' +
    '<td class="num" data-l="Touches">' + r.n_touches + '</td></tr>';
}
/* tf, kind and captured too: ids are list positions, so the server checks the row is still this pattern. */
function ptSrc(r, narrow){
  return '/pattern_chart?id=' + r.id + '&pair=' + encodeURIComponent(r.pair) + '&tf=' + encodeURIComponent(r.tf) +
    '&kind=' + encodeURIComponent(r.kind) + '&captured=' + r.captured + (narrow ? '&w=narrow' : '');
}
function ptData(r){ return ptSrc(r, false).replace('/pattern_chart?', '/pattern_chart_data?'); }
/* The app's own image of the pattern, for when the interactive chart cannot be drawn. `cap` is escaped already. */
function ptPng(r, cap){
  return '<a href="' + ptSrc(r, false) + '" data-tag="' + chartTag(r, r.tf) + '" data-cap="' + cap + '" onclick="return zoomChart(this.href, this.dataset.cap)" title="Enlarge the chart">' +
    '<img class="chart" alt="' + cap + ' chart" onerror="this.closest(\'.cbox\').innerHTML = \'<p class=cload>The chart could not be loaded.</p>\'" src="' +
    ptSrc(r, matchMedia('(max-width:640px)').matches) + '"></a>';
}
/* The divergence rows' viewer with the chart only. */
function ptDetail(r){
  var c = r.side === 'bullish' ? 'up' : r.side === 'bearish' ? 'dn' : 'lo';
  return '<tr class="det"><td colspan="7"><div class="detw">' + openHead('<b>' + calEsc(ptBase(r)) + '</b><span class="tf on">' + calEsc(tfLabel(r.tf)) +
    '</span><span class="' + c + '">' + calEsc(r.name) + '</span><span class="lo">' + calEsc(r.state) + '</span>') + '<div class="chartbig"><div class="chead">' + chartName(r, r.tf) + tvCtl(r) + '</div><div class="cbox' +
    (matchMedia('(max-width:640px)').matches ? ' narrow' : '') + '" id="ptBox">' + chartLoading(r) + '</div></div></div></td></tr>';
}
function renderPatterns(){
  var all = ptPick(_prows, _pf), e = document.getElementById('ptEmpty'), f = document.getElementById('ptFold');
  if(all.slice(PT_CAP).some(function(r){ return r.id === _popen; })) _pall = true;   /* an opened row is never folded away */
  var rows = _pall ? all : all.slice(0, PT_CAP);
  f.style.display = all.length > PT_CAP ? '' : 'none';
  f.textContent = _pall ? 'Show the first ' + PT_CAP + ' only' : 'Show all ' + all.length + ' patterns';
  f.setAttribute('aria-expanded', _pall);
  document.getElementById('ptWhen').textContent = _pts ? 'Scanned ' + phtWhen(Date.parse(_pts)) : '';
  document.getElementById('ptT').style.display = rows.length ? 'table' : 'none';
  e.style.display = rows.length ? 'none' : '';
  e.textContent = _pts === null ? 'No scan yet. Run a scan on the Scan tab; patterns are found in the same pass.'
    : !_prows.length ? 'No patterns in the last scan.' : 'No patterns match this filter.';
  document.getElementById('ptB').innerHTML = rows.map(function(r){ return ptRow(r) + (r.id === _popen ? ptDetail(r) : ''); }).join('');
  tvPaint();
  loadPatChart();
}
function loadPatChart(){
  var r = _prows.filter(function(x){ return x.id === _popen; })[0], box = document.getElementById('ptBox');
  if(!r || !box) return;
  box.classList.remove('failed');
  box.innerHTML = chartLoading(r);
  liveChart(box, ptData(r), ptPng(r, calEsc(ptBase(r) + ' ' + tfLabel(r.tf) + ' ' + r.name + ', ' + r.state)), true, true, ptFailed);
}
function ptFailed(msg){
  var box = document.getElementById('ptBox');
  if(!box) return;
  box.classList.add('failed');
  box.innerHTML = '<div class="cfail" role="alert"><span>' + calEsc(msg || 'The chart could not be loaded.') + '</span><button type="button" onclick="loadPatChart()">Try again</button></div>';
}
var ptListSeq = 0;
function loadPatterns(){
  var seq = ++ptListSeq;
  fetch('/patterns').then(function(r){ return r.json(); }).then(function(d){
    if(seq !== ptListSeq) return;                      /* a newer request was sent: its reply wins */
    var fresh = d.ts !== _pts;
    if(fresh) _popen = null;                           /* a new scan numbers its patterns afresh */
    _prows = d.rows || []; _pts = d.ts;
    renderPatterns();
    if(fresh && hasScanned) renderAll(pendR);          /* the Scan rows' pattern chips */
  }).catch(function(){ if(seq === ptListSeq) document.getElementById('ptEmpty').textContent = 'The patterns could not be loaded. Is the app still running?'; });
}
function setPF(btn){
  document.querySelectorAll('.sig-ftab[data-pf]').forEach(function(b){ b.classList.remove('active'); });
  btn.classList.add('active'); _pf = btn.dataset.pf; renderPatterns();
}
document.getElementById('ptFold').addEventListener('click', function(){ _pall = !_pall; renderPatterns(); });
function ptToggle(t){
  var id = +t.dataset.id;
  _popen = _popen === id ? null : id;
  renderPatterns();
  var el = document.querySelector('#ptB tr.row[data-id="' + id + '"]');
  if(el){ el.focus({preventScroll:true}); showOpen(el); }
}
document.getElementById('ptB').addEventListener('click', function(e){
  var d = chipHit(e, '.pdiv');
  if(d){ openScanRow(d.dataset.k); return; }           /* the pattern's own row stays as it is */
  var t = tapRow(e); if(t) ptToggle(t);
});
document.getElementById('ptB').addEventListener('keydown', function(e){
  if(e.target.matches('tr.row') && (e.key === 'Enter' || e.key === ' ')){ e.preventDefault(); ptToggle(e.target); }
});

/* ── Calendar ─────────────────────────────────────────────────────────────── */
var _cal ={events: [], meta: {}, ts: null}, _cf = 'movers', _calSel = null;
var CAL_MON = ['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'];
/* Short names for the grid chips; the full title lives in the tooltip and the day table. */
var CAL_SHORT = [
  [/^Non-Farm Employment Change$/i, 'NFP'],
  [/^Average Hourly Earnings.*$/i, 'Avg Earnings'],
  [/^Unemployment Rate$/i, 'Unemployment'],
  [/^Federal Funds Rate$/i, 'Fed Rate'],
  [/^FOMC Press Conference$/i, 'FOMC Presser'],
  [/^FOMC Meeting Minutes$/i, 'FOMC Minutes'],
  [/^FOMC Economic Projections$/i, 'FOMC Projections'],
  [/^Fed Chair (\w+) (Speaks|Testifies)$/i, '$1 $2'],
  [/^Core PCE Price Index.*$/i, 'Core PCE'],
  [/^ISM Manufacturing PMI$/i, 'ISM Mfg'],
  [/^ISM Services PMI$/i, 'ISM Services'],
  [/^Main Refinancing Rate$/i, 'ECB Rate'],
  [/^Official Bank Rate$/i, 'BoE Rate'],
  [/^BOJ Policy Rate$/i, 'BoJ Rate'],
  [/^(Advance|Prelim|Final) GDP.*$/i, 'GDP ($1)'],
  [/^Core Retail Sales.*$/i, 'Core Retail'],
  [/^Retail Sales.*$/i, 'Retail Sales']
];
function calEsc(s){ return String(s == null ? '' : s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;'); }
function calShort(t){
  for(var i = 0; i < CAL_SHORT.length; i++){ if(CAL_SHORT[i][0].test(t)) return t.replace(CAL_SHORT[i][0], CAL_SHORT[i][1]); }
  return t.replace(/\s+(m\/m|q\/q|y\/y)$/i, '');
}
function calPad(n){ return (n < 10 ? '0' : '') + n; }
/* Every clock time and calendar day on the page is Philippine time (PHT), 12-hour, whatever zone the browser is in. */
var PHT_PARTS = new Intl.DateTimeFormat('en-US', {timeZone: 'Asia/Manila', hourCycle: 'h23', weekday: 'short',
                                                  year: 'numeric', month: 'numeric', day: 'numeric', hour: 'numeric'});
function phtParts(d){
  var o = {};
  PHT_PARTS.formatToParts(d).forEach(function(p){ o[p.type] = p.value; });
  return {y: +o.year, m: +o.month, d: +o.day, h: +o.hour % 24, dow: o.weekday};
}
function phtTime(d, sec){
  return new Date(d).toLocaleTimeString('en-US', {timeZone: 'Asia/Manila', hour: 'numeric', minute: '2-digit', second: sec ? '2-digit' : undefined});
}
function calHM(d){ return phtTime(d); }
function calUTC(d){ return calPad(d.getUTCHours()) + ':' + calPad(d.getUTCMinutes()) + ' UTC'; }
function calDayKey(d){ var p = phtParts(d); return p.y + '-' + calPad(p.m) + '-' + calPad(p.d); }
function calDayLabel(d){ var p = phtParts(d); return p.dow + ' ' + p.d + ' ' + CAL_MON[p.m - 1]; }
/* ForexFactory's own permalink shape, e.g. calendar?day=sep23.2026. If the
   param is ever rejected the site just opens on the current calendar, so a
   miss costs a click rather than a broken link. */
function calFFUrl(d){
  return 'https://www.forexfactory.com/calendar?day=' +
         CAL_MON[phtParts(d).m - 1].toLowerCase() + phtParts(d).d + '.' + phtParts(d).y;
}
function calUntil(ms){
  if(ms <= 0) return 'now';
  var m = Math.round(ms / 60000), d = Math.floor(m / 1440), h = Math.floor((m % 1440) / 60), mm = m % 60;
  if(d > 0) return d + 'd ' + h + 'h';
  if(h > 0) return h + 'h ' + mm + 'm';
  return mm + 'm';
}
function calFiltered(){
  return _cal.events.filter(function(e){ return _cf === 'movers' ? e.mover : e.impact === 'High'; });
}
/* The banner always uses the curated list, whatever the grid filter is. */
function calNextMover(now){
  var n = null;
  _cal.events.forEach(function(e){
    if(!e.mover) return;
    var t = new Date(e.ts).getTime();
    if(t > now && (n === null || t < n.t)) n = {e: e, t: t};
  });
  return n;
}
function calBanner(now){
  var n = calNextMover(now);
  var el = document.getElementById('cal-next'), strip = document.getElementById('dash-cal');
  if(!n){
    var msg = _cal.events.length ? 'No market movers on the schedule through ' + (_cal.meta.covered_to ? calDayLabel(new Date(_cal.meta.covered_to + 'T12:00:00Z')) : 'the current horizon') + '.' : 'Calendar not loaded yet.';
    el.className = 'cal-next';
    el.innerHTML = '<span class="cal-next-lbl">Next market mover</span><span class="cal-next-meta">' + msg + '</span>';
    if(strip) strip.style.display = 'none';
    return;
  }
  var sibs = _cal.events.filter(function(e){ return e.mover && e.ts === n.e.ts; });
  var d = new Date(n.t), soon = (n.t - now) <= 86400000;
  var names = sibs.map(function(e){ return calShort(e.title); }).join(' + ');
  var when = calDayLabel(d) + ' ' + calHM(d) + ' PHT';
  var vals = sibs.map(function(e){
    return '<b>' + calEsc(calShort(e.title)) + '</b> fc ' + (calEsc(e.forecast) || '&mdash;') + ' / prev ' + (calEsc(e.previous) || '&mdash;');
  }).join(' &nbsp;&middot;&nbsp; ');
  el.className = 'cal-next' + (soon ? ' soon' : '');
  el.innerHTML = '<span class="cal-next-lbl">Next market mover</span>' +
    '<span class="cal-next-ttl">' + calEsc(names) + ' <span style="color:var(--tx3);font-weight:400">' + calEsc(n.e.currency) + '</span></span>' +
    '<span class="cal-next-in">in ' + calUntil(n.t - now) + '</span>' +
    '<span class="cal-next-meta" title="' + calUTC(d) + '">' + when + ' &nbsp;&middot;&nbsp; ' + vals + '</span>';
  if(strip){
    strip.className = 'cal-strip' + (soon ? ' soon' : '');
    strip.style.display = 'flex';
    strip.innerHTML = '<span class="lbl">Next market mover</span><b>' + calEsc(names) + '</b>' +
      '<span title="' + calUTC(d) + '">' + calEsc(n.e.currency) + ' &middot; ' + when + '</span>' +
      '<span class="in">in ' + calUntil(n.t - now) + '</span>' +
      '<a onclick="showPg(\'calendar\')">Calendar &rarr;</a>';
  }
}
function calGrid(now){
  var g = document.getElementById('cal-grid'); g.innerHTML = '';
  var byDay = {};
  calFiltered().forEach(function(e){ var k = calDayKey(new Date(e.ts)); (byDay[k] = byDay[k] || []).push(e); });
  if(_calSel === null) _calSel = calDayKey(new Date(now));
  /* Past the horizon the feeds actually cover, a blank cell means "no data", not "quiet".
     This is the requested range, not the last event: an empty Saturday inside a published week is genuinely quiet. */
  var coveredTo = _cal.meta.covered_to || '';
  for(var i = 0; i < 14; i++){
    var d = new Date(now + i * 86400000), dp = phtParts(d);      /* Manila has no clock changes: a day is 24 hours */
    var k = calDayKey(d), list = byDay[k] || [];
    var soon = list.some(function(e){ var t = new Date(e.ts).getTime(); return e.mover && t > now && t - now <= 86400000; });
    var cell = document.createElement('div');
    cell.className = 'cal-day' + (i === 0 ? ' today' : '') + (soon ? ' soon' : '') + (k === _calSel ? ' sel' : '');
    cell.dataset.k = k;
    var html = '<div class="cal-dh"><span class="cal-dow">' + dp.dow + '</span>' +
               '<span class="cal-dn">' + dp.d + ((dp.d === 1 || i === 0) ? ' ' + CAL_MON[dp.m - 1] : '') + '</span></div>';
    if(list.length === 0){
      var nodata = coveredTo && k > coveredTo;
      html += '<div class="cal-quiet">' + (nodata ? 'no data yet' : 'quiet') + '</div>';
    } else {
      var groups = [], last = null;
      list.forEach(function(e){
        if(last && last.ts === e.ts){ last.items.push(e); } else { last = {ts: e.ts, items: [e]}; groups.push(last); }
      });
      groups.forEach(function(gr){
        var t = new Date(gr.ts), done = t.getTime() < now, mv = gr.items.some(function(e){ return e.mover; });
        var names = gr.items.slice(0, 3).map(function(e){ return calEsc(calShort(e.title)); }).join(' + ') +
                    (gr.items.length > 3 ? ' +' + (gr.items.length - 3) : '');
        var curs = []; gr.items.forEach(function(e){ if(curs.indexOf(e.currency) < 0) curs.push(e.currency); });
        html += '<div class="cal-ev' + (mv ? ' mv' : '') + (done ? ' done' : '') + '" title="' +
                calEsc(gr.items.map(function(e){ return e.title; }).join(', ')) + ' (' + calUTC(t) + ')">' +
                '<span class="cal-ev-t">' + calHM(t) + '</span>' + names + '<span class="cal-ev-c">' + calEsc(curs.join('/')) + '</span></div>';
      });
    }
    cell.innerHTML = html;
    cell.addEventListener('click', function(){ _calSel = this.dataset.k; renderCalendar(); });
    g.appendChild(cell);
  }
}
function calDetail(now){
  var sel = _calSel, rows = calFiltered().filter(function(e){ return calDayKey(new Date(e.ts)) === sel; });
  var p = sel.split('-'), d = new Date(Date.UTC(+p[0], +p[1] - 1, +p[2]));      /* midnight UTC is 8 AM that day in Manila */
  var ffl = document.getElementById('cal-ff-day');
  ffl.href = calFFUrl(d);
  ffl.textContent = 'Open ' + calDayLabel(d) + ' on ForexFactory \u2197';
  document.getElementById('cal-day-ttl').textContent =
    calDayLabel(d) + ' \u2014 ' + (rows.length ? rows.length + ' scheduled' : 'nothing scheduled') +
    (_cf === 'movers' ? ' (market movers)' : ' (all high-impact)');
  var tb = document.getElementById('calB'); tb.innerHTML = '';
  document.getElementById('calT').style.display = rows.length ? 'table' : 'none';
  document.getElementById('calEmpty').style.display = rows.length ? 'none' : '';
  rows.forEach(function(e){
    var t = new Date(e.ts), done = t.getTime() < now;
    var tr = document.createElement('tr'); if(done) tr.style.opacity = '.5';
    var impCls = e.impact === 'High' ? ' hi' : '';
    tr.innerHTML =
      '<td class="num"><span title="' + calUTC(t) + '">' + calHM(t) + '</span></td>' +
      '<td class="lo">' + calEsc(e.currency) + '</td>' +
      '<td><b>' + calEsc(e.title) + '</b>' +
        (e.mover ? ' &nbsp;<span class="cal-imp hi" title="On the curated market-mover list">MOVER</span>' : '') + '</td>' +
      '<td><span class="cal-imp' + impCls + '">' + calEsc(e.impact) + '</span></td>' +
      '<td class="num">' + (calEsc(e.forecast) || '&mdash;') + '</td>' +
      '<td class="num">' + (calEsc(e.previous) || '&mdash;') + '</td>' +
      '<td class="num">' + (calEsc(e.actual) || '&mdash;') + '</td>';
    tb.appendChild(tr);
  });
}
function calMetaLine(){
  var m = _cal.meta || {}, bits = [];
  var SRC = {'jblanked+forexfactory': 'ForexFactory + JBlanked', 'jblanked': 'JBlanked only', 'forexfactory': 'ForexFactory feed'};
  bits.push(SRC[m.source] || 'no source');
  if(_cal.ts) bits.push('updated ' + Math.round((Date.now() - new Date(_cal.ts)) / 60000) + ' min ago');
  if(m.covered_to) bits.push('through ' + calDayLabel(new Date(m.covered_to + 'T12:00:00Z')));
  document.getElementById('cal-meta').textContent = bits.join(' \u00b7 ');
  var warn = [], info = [];
  if(m.fallback) warn.push(m.fallback + ': only the current week is shown. A JBlanked key with credits in .env extends the horizon.');
  if(/credit/i.test(m.error || '')) warn.push('JBlanked needs credits on the account before it can extend the calendar past this week. ForexFactory covers the current week either way.');
  if(m.error) warn.push('Last fetch problem: ' + m.error);
  if(m.time_check_h) info.push('JBlanked clock was ' + (m.time_check_h > 0 ? '+' : '') + m.time_check_h + 'h vs ForexFactory; its events were corrected.');
  var a = document.getElementById('cal-audit');
  a.className = 'audit' + (warn.length ? ' warn' : '');
  a.innerHTML = (warn.length ? '&#9888; ' : '') + warn.concat(info).map(calEsc).join('<br>');
}
function renderCalendar(){
  var now = Date.now();
  calBanner(now); calGrid(now); calDetail(now); calMetaLine();
}
function calApply(d){ _cal = {events: d.events || [], meta: d.meta || {}, ts: d.ts}; renderCalendar(); }
function loadCalendar(){
  fetch('/calendar').then(function(r){ return r.json(); }).then(calApply)
    .catch(function(){ document.getElementById('cal-meta').textContent = 'Failed to load calendar.'; });
}
function refreshCalendar(){
  var b = document.getElementById('calRefreshBtn'); b.disabled = true;
  fetch('/calendar?refresh=1').then(function(r){ return r.json(); }).then(calApply)
    .catch(function(){}).then(function(){ b.disabled = false; });
}
function setCF(btn){
  document.querySelectorAll('.sig-ftab[data-cf]').forEach(function(b){ b.classList.remove('active'); });
  btn.classList.add('active'); _cf = btn.dataset.cf; renderCalendar();
}
setInterval(function(){ if(_cal.events.length) calBanner(Date.now()); }, 60000);

/* ── News ─────────────────────────────────────────────────────────────────── */
/* Headlines come from outside feeds: escape first, then turn **bold** into tags. */
function newsText(s){ return calEsc(s).replace(/\*\*([^*]+)\*\*/g, '<b>$1</b>'); }
function newsSrc(b){
  var name = calEsc(b.source || 'Source');
  return /^https?:\/\//i.test(b.url || '') ?
    ' <a class="news-src" href="' + calEsc(b.url) + '" target="_blank" rel="noopener noreferrer">' + name + ' &#8599;</a>' :
    (b.source ? ' <span class="news-src">' + name + '</span>' : '');
}
function newsTick(name, t){
  if(!t || !isFinite(t.price) || !isFinite(t.chg_pct)) return '';
  var c = Number(t.chg_pct), p = Number(t.price);
  return '<span>' + name + ' <b>$' + p.toLocaleString('en-US', {maximumFractionDigits: p >= 1000 ? 0 : 2}) + '</b> <span class="' +
         (c < 0 ? 'oi-dn' : 'oi-up') + '">' + (c > 0 ? '+' : '') + c.toFixed(2) + '%</span> 24h</span>';
}
function newsHtml(d){
  var m = d.market || {}, s = d.sentiment || {}, none = 'Nothing in this brief.';
  var strip = newsTick('BTC', m.btc) + newsTick('ETH', m.eth) +
    (m.fng ? '<span>Fear &amp; Greed <b>' + calEsc(m.fng.value) + '</b> ' + calEsc(m.fng.label) + '</span>' : '');
  var row = function(icon, label, text){
    return '<li><span aria-hidden="true">' + icon + '</span><span><b>' + label + ':</b> ' + newsText(text || none) + '</span></li>';
  };
  return '<h3 class="news-hl">' + newsText(d.headline) + '</h3>' +
    (strip ? '<div class="news-mkt">' + strip + '</div>' : '') +
    '<ul>' + (Array.isArray(d.bullets) ? d.bullets : []).map(function(b){ return '<li>' + newsText(b.text) + newsSrc(b) + '</li>'; }).join('') + '</ul>' +
    '<section class="news-sent"><h4>Market sentiment</h4><ul>' +
    row('&#128994;', 'Short-term bullish', s.short_term) +
    row('&#128308;', 'Medium-term caution', s.medium_term) +
    row('&#9888;&#65039;', 'Upcoming volatility', s.upcoming) + '</ul></section>' +
    (d.error ? '<div class="audit' + (d.degraded ? ' warn' : '') + '">' + calEsc(d.error) + '</div>' : '');
}
function newsDay(day){
  var d = new Date(day + 'T12:00:00Z');
  return isNaN(d) ? String(day || '') : d.toLocaleDateString('en-US', {timeZone: 'UTC', year: 'numeric', month: 'long', day: 'numeric'});
}
function loadNews(refresh){
  var card = document.getElementById('newsCard'), b = document.getElementById('newsBtn'), upd = document.getElementById('newsUpd');
  card.classList.add('busy'); b.disabled = true; upd.textContent = refresh ? 'Refreshing...' : 'Loading...';
  fetch('/daily_brief' + (refresh ? '?refresh=1' : '')).then(function(r){
    if(!r.ok) throw new Error(r.status);
    return r.json();
  }).then(function(d){
    document.getElementById('newsBody').innerHTML = newsHtml(d);
    document.getElementById('newsDate').textContent = '\u2014 ' + newsDay(d.date);
    var t = new Date(d.updated);
    upd.textContent = d.updated && !isNaN(t) ? 'Updated ' + phtTime(t) + ' PHT' : '';
  }).catch(function(){ upd.textContent = 'Could not load the brief. Try Refresh.'; })
    .then(function(){ card.classList.remove('busy'); b.disabled = false; });
}

document.addEventListener('DOMContentLoaded', function(){
  renderWelcome();
  loadLast();
  loadCalendar();
  var pg = (location.hash || '').slice(1);
  if(pg && document.getElementById('pg-' + pg)) showPg(pg);   /* deep link, e.g. /#calendar */
});
</script>
<dialog id="zoom" class="zoom" aria-labelledby="zoomCap" onclick="if(!event.target.closest('.zhead') || event.target.tagName === 'BUTTON') this.close()">
  <div class="zhead"><span id="zoomTf" class="tfb" hidden></span><b id="zoomCap"></b><span id="zoomTv"></span><span class="zhint">Esc or a click closes this</span><button type="button">Close</button></div>
  <div class="zbody"><img id="zoomImg" alt=""></div>
</dialog>
</body>
</html>"""

if __name__ == "__main__":
    import argparse

    def count(s):
        if not s.lstrip("-").isdigit() or int(s) < 0:
            raise argparse.ArgumentTypeError(f"must be a whole number, 0 or more (got {s})")
        return int(s)

    ap = argparse.ArgumentParser(description="MACD wave divergence screener")
    ap.add_argument("--backtest", action="store_true",
                    help="replay the stored history and print win rates instead of starting the dashboard")
    ap.add_argument("--backtest-building", action="store_true",
                    help="measure how often BUILDING coins become movers the next day")
    ap.add_argument("--backtest-patterns", action="store_true",
                    help="replay the chart-pattern rules and print what followed each pattern")
    ap.add_argument("--samples", type=count, default=0,
                    help="with --backtest-patterns: write up to N example charts per table row")
    ap.add_argument("--skip", type=count, default=0,
                    help="with --backtest-patterns: skip the N most liquid pairs first")
    ap.add_argument("--exchange", default="binance", choices=sorted(ALLOWED_EXCHANGES))
    ap.add_argument("--pairs", type=int, default=30,
                    help="backtest the N most liquid pairs (the BUILDING numbers in the docs used 150)")
    ap.add_argument("--symbols", default="", help="backtest exactly these, e.g. BTC,ETH")
    ap.add_argument("--strictness", default="balanced", choices=sorted(STRICTNESS))
    args = ap.parse_args()
    symbols = {s.strip().upper() for s in args.symbols.split(",") if s.strip()}
    if args.backtest_patterns:
        run_pattern_backtest(args.exchange, args.pairs, symbols, args.samples, args.skip)
    elif args.backtest_building:
        run_building_backtest(args.exchange, args.pairs, symbols)
    elif args.backtest:
        run_backtest(args.exchange, args.pairs, symbols, args.strictness)
    else:
        import logging
        from werkzeug.serving import run_simple

        load_dotenv()     # JBLANKED_API_KEY and SCREENER_LAN from .env, if they are there
        port = int(os.environ.get("SCREENER_PORT") or 5099)      # set by the launcher's -Port
        lan = os.environ.get("SCREENER_LAN") == "1"              # off by default: the page has no login
        con.banner(port, [v.upper() for v in (PRIMARY_VENUE, *(v for v in VENUE_ORDER if v != PRIMARY_VENUE))],
                   lan, screener_console.lan_ip())
        load_state()      # restore the last scan so the dashboard isn't amnesiac
        load_movers()     # ...and the last movers scan
        load_calendar()   # ...and the news calendar
        if not os.environ.get("SCREENER_CONSOLE"):               # the launcher shows its own keys
            con.line("ready", "press Ctrl+C to stop")
        logging.getLogger("werkzeug").setLevel(logging.WARNING)
        # run_simple is what app.run calls, minus Flask's own startup text
        run_simple("0.0.0.0" if lan else "127.0.0.1", port, app, threaded=True,
                   request_handler=screener_console.request_handler(con))
