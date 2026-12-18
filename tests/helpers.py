"""Synthetic candles whose MACD line is built by hand, one lobe per wave."""
import numpy as np
import pandas as pd


def wave_df(lobes, side="bullish", freq="1h", offset=0.0):
    """lobes: (bars, MACD amplitude, price depth), alternating, the first one a bump.

    For side="bullish" the odd lobes are troughs below a flat signal line and
    price dips by `depth` inside them. side="bearish" is the same picture
    upside down. `offset` lifts MACD and signal together (zero-line tests).
    """
    sgn = 1 if side == "bullish" else -1
    macd, ext = [], []
    for k, (n, amp, depth) in enumerate(lobes):
        shape = np.sin(np.pi * (np.arange(n) + 0.5) / n)
        bump = k % 2 == 0
        macd.append((amp if bump else -amp) * shape)
        ext.append(np.zeros(n) if bump else -depth * shape)
    macd = sgn * np.concatenate(macd) + offset
    ext = 100 + sgn * np.concatenate(ext)
    low, high = (ext, ext + 1) if side == "bullish" else (ext - 1, ext)
    idx = pd.date_range("2026-01-01", periods=len(macd), freq=freq)
    return pd.DataFrame({"open": low + .5, "high": high, "low": low, "close": low + .5,
                         "volume": 1.0, "macd": macd, "signal": offset, "atr": 1.0,
                         "ema200": 100.0}, index=idx)


# Trough A (MACD -2, price -5), bump, trough B (MACD -1, price -8), closing cross at bar 44.
W = [(10, 1, 0), (12, 2.0, 5), (10, 1.2, 0), (12, 1.0, 8), (8, 1, 0)]
# The same picture after 60 quiet bars: 102 bars, closing cross at bar 94.
LONG = [(60, 1, 0)] + W[1:]


def zigzag_df(points, freq="4h", wick=0.2, volume=1.0):
    """points: [(bar, price), ...] from bar 0; close runs straight between them.

    open is the previous close, high/low sit `wick` above/below the close, ATR
    is 1.0 everywhere so every threshold in PATTERN reads directly in price.
    """
    bars, prices = zip(*points)
    n = bars[-1] + 1
    close = np.interp(np.arange(n), bars, prices)
    idx = pd.date_range("2026-01-01", periods=n, freq=freq)
    return pd.DataFrame({"open": np.r_[close[0], close[:-1]], "high": close + wick,
                         "low": close - wick, "close": close, "volume": volume,
                         "atr": 1.0}, index=idx)


# Pattern fixtures (Tasks 2 to 7). Touch bars are swing points at lb=5.
RESIST = [(0, 114), (10, 120), (20, 108), (32, 113.4), (42, 103), (54, 106.8), (63, 99.5), (70, 101.9)]   # at the line; touches 10, 32, 54
RESIST_BREAK = RESIST + [(73, 105)]                                                                     # broke out
SUPPORT = [(0, 97), (8, 95), (18, 104), (30, 99.4), (40, 109), (52, 103.8), (62, 112.5), (71, 107.7)]     # at the line; touches 8, 30, 52
# Highs 119.6 / 120.2 / 119.85 at 5, 15, 25, then lower: the line through 15 and 25 is too flat to reach a
# later high; the one through 15 and 95 (falling 0.06 a candle) touches 15, 25 and 95. At the line on 105.
CLUSTER = [(0, 117), (5, 119.4), (10, 116.5), (15, 120.0), (20, 117), (25, 119.65), (40, 114), (60, 116.4),
           (75, 112), (95, 115.2), (100, 112.5), (105, 114.5)]
# The line through 25 and 95 touches 15 (0.25 under it) and 60 (0.25 over it) too; the one through 15 and 95
# misses 60, so the 4-touch line is anchored on 25, after its first touch. At the line on 105.
LATE_ANCHOR = [(0, 115), (15, 120.45), (20, 117), (25, 119.4), (40, 112), (60, 116.35), (80, 110), (95, 113.8),
               (100, 111), (105, 113.0)]
TRIANGLE = [(0, 90), (15, 104), (25, 94), (35, 102), (45, 96), (55, 100), (61, 98.4)]                     # forming, symmetrical
FLAG = [(0, 100), (10, 101), (20, 99.5), (30, 100), (40, 118), (45, 113), (50, 116.5), (55, 111.5), (60, 115), (65, 110), (68, 113)]  # forming
FLAG_BREAK = FLAG + [(70, 117)]                                                                           # breaks at 69; 30 candles after the pole


# Reversal patterns (ATR 1.0, wick 0.2). Each *_BREAK closes beyond the neckline / upper line on its last bar;
# each *_GONE runs 3 candles more, so the break is past break_bars.
DOUBLE_BOTTOM = [(0, 110), (15, 100), (30, 106), (45, 100.3), (55, 104)]   # lows 99.8 / 100.1, neckline 106.2; forming
DOUBLE_BOTTOM_BREAK = DOUBLE_BOTTOM + [(58, 107)]                         # breaks at 58 (106.5 needed)
DOUBLE_BOTTOM_GONE = DOUBLE_BOTTOM_BREAK + [(61, 108)]
# lows 100.8 / 97.8 / 101.1 at 15, 35, 55; neckline through highs 105.2 (25) and 105.7 (45); forming
INV_HS = [(0, 110), (15, 101), (25, 105), (35, 94), (45, 105.5), (55, 101.3), (65, 103.5)]   # head well under the shoulders
INV_HS_BREAK = INV_HS + [(68, 107)]                                       # breaks at 68 (neckline 106.28)
INV_HS_GONE = INV_HS_BREAK + [(71, 108)]
# upper line 120 - 0.3 (b - 10) through highs 10, 30, 50; lower 108 - 0.16 (b - 10) through lows 20, 40, 60;
# apex about bar 95.7, bar 70 is 70% of the way; forming
WEDGE = [(0, 112), (10, 119.8), (20, 106.6), (30, 113.8), (40, 103.4), (50, 107.8), (60, 100.2), (70, 101)]
WEDGE_BREAK = WEDGE + [(72, 102.5)]                                       # breaks the upper line (101.4) at 72
WEDGE_GONE = WEDGE_BREAK + [(75, 104)]


def mirror(points):
    """The same picture upside down: a top for a bottom, a rising wedge for a falling one."""
    return [(b, 200 - p) for b, p in points]


def flag_volume(n):
    """3.0 on bars 30..40 (the pole), 1.0 elsewhere."""
    v = np.ones(n)
    v[30:41] = 3.0
    return v
