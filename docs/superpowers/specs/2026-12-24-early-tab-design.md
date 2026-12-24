# Early tab: coins that have not run yet (short design)

## Intent and why
The owner wants to see potential runners (SKYAI is the example) before the big move. The Scan
tab needs a divergence or a breakout, and Movers lists coins after their day. This is a scanner:
the owner judges each coin.

## Goals
- List coins where open interest, funding, a tight base and an existing setup point the same way.
- Leave out coins that already ran.
- Read completed candles and settled funding only.

## Non-goals
- No entry, stop, target, alert or change to a Scan answer or grade. No shorts.

## What SKYAI showed
- Before Aug 3 2026: about two weeks mostly flat on $2-6M a day. Open interest from then is not available
  (Binance keeps 30 days).
- Before Dec 19 2026: range shrinking and higher lows, but open interest falling, funding positive
  and volume fading. So a squeeze cannot be required.

## Approaches
- A. An Early tab filled by the main scan. **Chosen by the owner**: the scan already has the 4H
  candles, divergences and patterns, on all exchanges.
- B. Extend Movers: one exchange at a time, and no divergences or patterns there.
- C. More tags on Scan rows: would miss coins without a divergence, which is the point.

## Score
| Group | Max | Counts as a clue from | Parts |
|---|---|---|---|
| Squeeze | 40 | 15 | 7d open interest rise with price within 10% (15); its size against market cap or 24h volume (10); settled funding negative or just flipped (15) |
| Base | 40 | 20 | 4H Bollinger width near its 20-day low (15); daily range shrinking (10); higher lows on 4H and 1D (5 + 5); volume rising quietly (5) |
| Setup | 20 | 15 | live bullish divergence or bullish pattern not broken out (15); both (20) |

Listed at **40 points with at least two groups**. The first plan was 50 / 35 / 15 with a cutoff of
60, where Base + Setup could never qualify (owner's correction). With 40 / 40 / 20, a cutoff of 45
missed both SKYAI bases (44 on Aug 2, 42 on Dec 19), so it is 40. The two-group rule, not the
cutoff, keeps single-clue coins out. The other numbers are untuned starting values, and a cutoff
checked on one coin is not a backtest.

- Left out: up more than 20% in 7 days, or more than 3 daily ATR above the 20-day average.
- Open interest floor $2M on this tab only (owner). The Scan tab keeps $5M.
- Funding points need rising open interest, so funding history is fetched only for those coins.
- Market cap uses the circulating supply in Binance's open interest history. OKX and Bybit do not
  give it, so volume is used and the row says market cap was not checked.
- Missing data earns nothing and is named on the row. The score is not scaled up.
- The BUILDING design (2026-12-14) ruled out squeeze tags because coiled coins stay quiet the next
  day. Here a tight base alone never lists a coin.
