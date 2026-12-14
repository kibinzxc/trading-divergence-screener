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


def flag_volume(n):
    """3.0 on bars 30..40 (the pole), 1.0 elsewhere."""
    v = np.ones(n)
    v[30:41] = 3.0
    return v
