# trading-divergence-screener

A self-contained Flask app that scans linear USDT perpetuals on OKX, Binance,
and Bybit for **regular MACD divergences** (bullish and bearish), read trough to trough on MACD crossover waves, on the **4H
and 1H** timeframes in one run. Each result row says whether the setup is
enterable right now, and carries daily-movers and open-interest context for
that coin. A news calendar covers the scheduled macro prints that move
crypto. Everything runs from one file: `macd_divergence_screener_v5.py`
serves both the API and a browser dashboard.

## What it does

- **Universe**: every active linear `.../USDT:USDT` perp on the chosen
  exchange, minus stablecoin bases and TradFi perps (stocks/ETFs/commodities
  listed as perps — filtered via exchange instrument metadata, with a name
  backstop). No hardcoded coin basket.
- **All exchanges (default)**: one row per coin, Binance first. A coin
  Binance does not list is read on whichever of OKX / Bybit has the larger
  24h volume and tagged `NOT ON BINANCE`. Each row's primary timeframe is
  then re-detected on the other venues listing the coin; where the same side
  fires within one bar the row is tagged `ALSO ON OKX, BYBIT` (only the
  venues that confirmed). A tag, not points; a venue that fails to fetch
  never costs the row. The venue the data came from is shown under the pair.
  Picking one exchange scans only that one, without venue tags.
- **Liquidity gate**: a pair is only scanned if its true rolling 7-day traded
  value clears a floor (default $20M/week ≈ $3M/day, up to 700 pairs).
- **Thin-coin filters**: a top-of-book spread above 0.10% or a 4H ATR outside
  0.6%–8% of price keeps a pair out of the scan; a timeframe with fewer than
  300 completed bars is not analysed on that timeframe; a pair with a setup
  but under $5M open interest (latest daily OI point) has its rows dropped.
  On OKX that OI (and the 7d OI column) is the whole coin's, all contracts.
  Unknown spread or OI never filters, a symbol override skips all four, and
  the audit line counts each. There's no BTC regime gate; the
  coin's own 4H and daily trend decide the side (a signal against either is watch only).
- **Divergence detection**: the MACD/signal crossovers split the MACD line
  into waves. Each wave below the signal line is one trough (above it, one
  peak). Two neighbouring troughs A and B, 8 to 80 bars apart with a real
  bump between them, are compared with the lowest wicks inside those same
  waves: price lower, MACD trough higher is a regular bullish divergence
  (bearish is the mirror). A cross must open a real gap (5% of the 50-bar
  MACD range and 0.05 ATR). When it does so within 3 bars, the cross bar
  itself counts. A slower cross counts on the first later bar whose gap is
  real, as long as the line has not crossed back; that bar is then the
  cross. A cross that never opens a gap and a wave shorter
  than 3 bars are merged away, so a double dot cannot split a trough. A
  divergence is reported only once the cross that ends wave B has closed;
  that bar is the signal bar. The still-forming candle is dropped, with one
  labelled exception (see *Good to enter?*).
- **Strictness presets**: `balanced` (default) and `strict`. Strict needs a
  larger divergence and both troughs below the zero line (peaks above it).
- **Quality score and grade**: 0-100, graded A (70+), B (55-69) or C.
  Pattern points (up to 70) for the size of the price and MACD differences,
  the height of the bump, the zero-line side, volume drying up in wave B, a
  rejection wick at B and a triple divergence. Context points (10 each) for
  the higher timeframe's MACD agreeing (1D for a 4H signal, 4H for a 1H
  signal), open interest falling into B with funding against the crowd, and
  the BTC 4H state on the signal's side; OI rising more than 5% against the
  signal costs 10. Context the data cannot check is left out and the score
  rescaled to 100 (tag `PARTIAL DATA`). It describes the setup; the backtest
  below is what measures it.
- **Regime tag**: BTC 4H is BULL (RSI > 55 and close above its 200 EMA),
  BEAR (RSI < 45 and close below it) or CHOP. `WITH TREND` when the BTC state
  and the coin's own 200 EMA both agree with the side, `CHOP` when BTC is
  CHOP, else `COUNTER TREND` (also when BTC data is missing). A tag only: it
  never hides a row or changes the answer (the coin's own 4H and daily trend do).
- **Transparent scan accounting**: every run reports pairs dispatched,
  analysed, rejected on volume, errored, or missing volume data, and whether
  the scan actually completed — so a quiet-looking result can't be mistaken
  for "the market is quiet" when it was actually a partial/failed scan.
- **One row per coin and side**: when 4H and 1H diverge the same way they
  share a row, which takes its answer, grade and levels from the better
  signal (Yes beats Not yet beats Maybe valid beats No; on a tie 1H gives the answer, and a 4H signal never answers Yes); the brighter timeframe
  shows which. The `All 4H` filter lists every row with a 4H divergence, with or
  without 1H and whatever the answer (Yes, Not yet, Maybe valid or No; the No
  rows are shown, and the button under the table folds them away). The `4H+1H`,
  `4H only` and `1H only` filters pick rows by which timeframes diverge and
  leave the No rows out; none of them is limited to Yes. A 4H divergence alone
  never answers Yes, so a `4H only` row is never under `Enter now`.
- **Both sides on one coin**: a coin with a long and a short row is tagged
  `BOTH SIDES`. On the same timeframe the newer completed signal replaces the
  older one, which answers No (its MACD has crossed back the other way); a
  forming or stopped signal never replaces anything. On different timeframes
  both stay as separate trades.
- **The opened row**: click a row (or focus it and press Enter or Space). Top
  to bottom: the answer strip (the answer, its reason, a tick / dots / cross
  chip per check and an "In plain words" line saying what to do); the chart
  of the A-to-B leg across the full width, with a one-line guide and a levels
  strip (stop, entry, now, 1R / 2R / 3R and the structure target, each with
  its distance from entry); four context cards (trend, 7-day positioning, the
  last daily bar, the market), each ending in plain words; then the setup as
  steps A / B / signal, the score card and every tag with the first sentence
  of its meaning; and a closed "Words used here" glossary. The score card is
  drawn from the parts `score_signal` adds up (`score_parts`), so it cannot
  drift from the score; context that could not be checked reads "not
  checked". A row that diverges on both timeframes gets a `4H | 1H` switch:
  the answer strip stays the row's, the chart, levels, setup, score and Trend
  card follow the tab, and the other tab says what that timeframe alone would
  answer.
- **The chart is fetched when you open the row**, from the row's own exchange,
  and placed on the fresh candles by the bar times saved with the signal, so
  it works for any saved row after a restart. Two views: **At the signal**
  ends on the signal bar; **Now** (the default) runs to the present, with the
  still-open candle faded, a "Now" line at the last price, the signal bar
  marked, and one plain sentence on what price has done since (from
  `/chart_facts`). If that contradicts a Yes or Not yet from the scan (stop
  hit, or 1R reached) the row says the answer is out of date; the pill itself
  stays the scan's. Fetched candles are reused for 60 seconds; Refresh
  fetches again. A scan fetches nothing for charts.
- **Interactive charts** (TradingView's lightweight-charts, loaded from the
  jsDelivr CDN at a pinned version): candles over a synced MACD panel. A chart
  opens with 70 bars before wave A, or before a pattern's first touch or flag
  pole. Drag to pan, scroll or pinch to zoom; the line above the chart reads
  the candle under the crosshair (time, OHLC, MACD, signal line, histogram).
  **Fit / Reset** goes back to the opening zoom. The price axis follows the
  visible candles, so a far 2R or 3R can be off the top; **Fit targets**
  stretches the axis to show them. **Image** opens the PNG version, to save or
  share. Without the CDN (offline, blocked) the PNG is shown instead.
- **TradingView controls**: every coin row on Scan (Watch rows included), Early, Movers and
  Patterns, and every chart header, has three buttons. **TradingView** opens the coin's USDT perpetual on
  TradingView (`BINANCE:BTCUSDT.P`, `OKX:...`, `BYBIT:...`, from the row's exchange); **Copy**
  copies that symbol, over plain HTTP on the LAN too; the tick marks the coin as charted today
  and dims its rows on every tab. Ticks are kept in the browser and start empty each Philippine
  day. Each tab shows `Charted N/M` for the coins it lists; **Reset** unticks those. TradingView asks for
  one shared browser tab (`screener_tv`), but TradingView's `Cross-Origin-Opener-Policy` header
  makes Chrome open a new tab each time (checked 2026-12-25).
- **Philippine time everywhere**: every clock time and calendar day on the
  seven pages and on the chart axis is PHT (UTC+8) in 12-hour form, whatever
  time zone the browser or the machine is in.
- **The brief**: the Scan page opens with plain sentences built from the last
  scan in one line: how many setups pass, BTC's 4H state (a tag only), the
  nearest USD print and the rule (4H + daily trend picks the side, 1H
  divergence is the setup, B holds above the last 1H leg, 15m MACD says enter now), and up to three cards (the Yes rows, highest score first;
  failing that the two closest Not yet rows; failing that the three newest
  signals and why each is a No or only Maybe valid). A card opens its row in the table.
- **A ten-column table**: Coin (with two tags and +N), Side and TF, Signal
  (how long ago the signal bar closed, and its PHT time; click to sort newest
  first), Grade, Answer (with a one-line answer; hover the pill for the full
  reason), Trend (4H and daily), 15m MACD, Entry, Stop, 7d OI. No rows are listed by default under the All and All 4H filters; the button under
  the table folds them away. The scan controls (exchange, volume floor,
  strictness, max pairs, speed, specific coins) are in the closed
  "Scan settings" panel next to the Run Scan button. The answer pill reads
  Yes, Yes (early), Not yet, Maybe valid, No or Watch. On a screen narrower than 640px each row
  stacks (coin and tags, then side / grade / answer, then entry / stop /
  7d OI with their labels) and the two sortable headers become a sort bar.
- **Three days, then gone, if it is already a No**: the live scan hides a signal
  whose signal bar closed more than 72 hours ago (`MAX_SIGNAL_AGE_H`, counted in
  completed bars) only when its answer is already No: stopped out, replaced by
  a newer opposite signal, or grade C (`old_and_dead`). An older setup that is
  still valid (Yes / Not yet: price still near the signal, stop untouched)
  stays listed with its age; past the fresh window that is always "Not yet.
  Watch only". One that already ran 1R or whose price moved away stays listed
  too, as **Maybe valid**. There is no second hour cap: it stays until it is
  stopped, is replaced or leaves the fetched candles (720 4H bars, 500 1H bars). The audit line says how many were hidden.
  The backtest still replays every signal.
- **Three timeframes**: the 4H and daily trend pick the side (the coin's last
  completed 4H and daily closes against their 200 EMA), the 1H divergence is
  the setup, the 15m MACD says enter now. On 1H, wave B must also hold above
  (below, for shorts) the low (high) the last 1H leg started from: a lower
  low, or no 1H leg in 6 days, is watch only. The chart draws that low as a
  dashed "leg low" line. Unknown never blocks. The table has a "Trend" column
  (4H and D marks: agree, against, unknown) and a "15m MACD" column (on side, almost, against, unknown). The
  opened row adds a "15m now" line from `GET /m15?pair=&side=&exchange=`
  (completed 15m candles, reused for 60 seconds); the pill stays the scan's.
- **Watch rows and + PATTERN**: a 1H pattern breakout (flag, triangle,
  diagonal line) that agrees with the 4H and daily trend (daily unknown does not block) is listed after Not yet as a
  violet `Watch` row: no grade, entry, stop or target, never Yes, and not made
  where the coin has a live 1H divergence on that side. The `Patterns` filter
  lists only them. A 1H divergence whose coin also has a same-side 1H pattern
  breakout gets the `+ PATTERN` tag and is listed first within its answer.
- **1H stop**: beyond the most recent 1H swing high (short) / low (long), 3
  candles each side, at or after B, confirmed by the signal bar and beyond the
  signal price, plus 0.25 ATR at that swing; otherwise beyond B as before. 4H
  keeps B.
- **Test numbers** (`docs/superpowers/backtests/2026-12-18-three-timeframes-binance.txt`):
  1H divergences with the 4H trend won 56.1% at 1R vs 47.6% against it (119 Binance coins, about 180 days to 2026-12-15).
  Neither the 15m rule nor the swing stop changed the win rate beyond luck.
- **Good to enter?** (the Answer column): every row answers Yes, Not yet, Maybe valid or No in plain language.
  First matching rule wins. No (the dead ones, hidden once older than 72h): stop hit,
  replaced by a newer opposite signal on the same timeframe, or grade C. Maybe valid
  (not a clean entry any more, not dead either; listed at any age, in every filter
  except Enter now, and never folded away with the No rows): already ran 1R, or more than 12
  completed 4H bars (48h) / 12 completed 1H bars (12h) after the signal bar
  (counted to the last completed bar's close, not the clock) with price moved
  away from the signal. Not yet: past that window but price still at the signal
  with the stop untouched (watch only, never a Yes); any 4H signal (watch
  only: 4H sets the side); a signal against the 4H or daily trend (the
  coin's last completed 4H and daily closes against their 200 EMA: above =
  longs only, below = shorts only; watch only); on 1H a lower low (wave B
  broke the low the last 1H leg up started from; mirror for shorts) or no 1H
  leg in 6 days (watch only); unknown never blocks; price more than 2% past
  the signal price; the 15m MACD against the side; or
  a high-impact USD print (CPI, Core PCE, PPI, non-farm payrolls, unemployment
  rate, FOMC rate / statement / press conference, Fed Chair) due within 12
  hours for a 4H signal or 4 hours for a 1H signal, or printed in the last
  hour (`MACRO_BLOCKERS`, `MACRO_WAIT_H`). The other market movers never
  block; one due within 24 hours shows as a `MACRO <name> in Xh` tag, and so
  does a USD print above that the answer does not name (e.g. CPI in 6h on a
  1H row); the sooner one is shown.
  Otherwise `Yes (confirmed)`. A signal bar that is still
  forming is listed as provisional: `Yes (early)` (1H only; a 4H signal
  always answers Not yet) if the 15m has already crossed its MACD and closed beyond its last
  swing since B, or the 15m MACD is "almost" (the gap to its signal line
  closed two candles running and crosses within 3 candles at that pace),
  otherwise Not yet. A 4H signal's 15m trigger (tag
  `15M TRIGGER`, within 8 hours of the 4H close) is context only. Each answer has a
  one-line short form in the row; the full sentence is in the pill's tooltip. It is a checklist judged at scan time,
  not a prediction; the page dims answers once the scan is over an hour old.
- **Context tags**: for coins that have a divergence, the scan also reads the
  last completed day against the coin's 20-day baseline (volume spike, range
  expansion, at the 7-day high or low) and 7-day open-interest flow with
  funding (new longs, crowded longs, squeeze fuel, spot-led). Tags never
  change the answer, and neither does `MACRO` (a calendar print due within
  24 hours that the answer does not name). Pattern tags sit with them under the coin name: TRIPLE,
  W-PATTERN, LTF TRIGGER, 15M TRIGGER, ZERO-LINE CROSS.
- **Early tab** (`/early`): coins that may be loading up before a move, longs only, filled by
  the normal scan. The score is Squeeze (40: open interest rising over 7 days while price stays
  within 10%, sized against market cap and 24h volume, with settled funding negative or just
  flipped) + Base (40: 4H Bollinger Bands and daily range tightening, higher lows on 4H and 1D,
  volume rising quietly) + Setup (20: a live bullish divergence, or a bullish pattern that has
  not broken out). A coin is listed from 40 points with clues from at least two groups, so a
  strong base with a setup qualifies without a squeeze and one group alone never does. Coins up
  more than 20% in 7 days or more than 3 daily ATR above their 20-day average are left out. The
  open interest floor is $2M here and stays $5M on the Scan tab. The clues use completed candles
  and settled funding only; data an exchange does not supply earns no points and is named
  on the row (market cap comes from Binance only). Context only: no entry or stop, and no effect
  on the Scan tab. The numbers (`EARLY`) are starting values; only the cutoff was checked, on
  SKYAI's August and December 2026 bases.
- **Movers tab** (`/movers`): a separate scan of every liquid crypto perp for
  an unusual last completed day (5%+ move, 2x its 20-day volume, or 1.5x its
  ATR20), whether or not the coin diverges. Each row lists the prior-day and
  7-day levels. An opt-in thin band adds coins from $20M a week up to the
  volume floor, held to volume spike and range expansion together. At the default
  $20M floor the thin band adds nothing.

  The **Building** filter lists coins that are not movers yet but have what
  comes before a mover day more often than for other quiet coins. A main-list
  coin (at or above $70M a week, its own gate, tested on those coins only) that is not a mover is
  tagged `BUILDING` when its last 3 completed days' traded value is at 1.3x+
  its 20-day average (`MOVER_BUILD_MULT`), or `BUILDING AT HIGHS` when its last
  close is also in the top 30% of its 20-day range (`MOVER_BUILD_POS`). Thin
  coins are never tagged. All, Top 4 and the other filters still list movers
  only, and the header reads "N movers, M building". The tags also show on
  divergence rows as context and never change the answer. Measured with
  `--backtest-building --pairs 150` on 2026-12-14 (150 Binance perps, public
  daily data, split at 2026-03-14; earlier 70% of quiet days / later 30%):

  | Flag on day D | Mover on D+1 | Strong mover on D+1 |
  |---|---|---|
  | Any quiet coin | 28% / 22% | 2.5% / 2.6% |
  | `BUILDING` (either tag) | 36% / 37% | 7.9% / 7.1% |
  | `BUILDING AT HIGHS` | 42% / 45% | 12.1% / 12.6% |

  So most `BUILDING` coins and more than half of `BUILDING AT HIGHS` coins are
  not movers the next day, and the direction is unknown: a 5% up day was about
  as likely as a 5% down day. These tags carry no entry, stop or target.
  Limits: only coins liquid today (survivorship), Binance only, the scan's
  thin-coin filters are not replayed.
- **Patterns tab** (`/patterns`): the flags, triangles, diagonal support /
  resistance lines, double tops / bottoms, head and shoulders (and inverse) and
  rising / falling wedges the normal scan finds on 4H and 1H in the same pass, each
  forming, at the line, near the line (a diagonal's last close within 1.5 ATR
  of it, on its unbroken side) or broke out; a head and shoulders can also be
  retest (price back at its broken neckline after running 2 ATR past it). A head
  and shoulders need not be perfect: a modest head on a flat neckline and choppy
  shoulders pass. Rows are ordered by what happened
  most recently: the latest break first, then the retests, the diagonals closest to their line,
  then the forming triangles and wedges furthest along, the forming doubles and
  head and shoulders nearest their neckline, and the youngest flags; a Now column
  says which. The first 40 rows are listed; a button under the table shows the rest.
  The two tabs point at each other: a Scan row carries a chip for
  its coin's pattern, which opens that pattern here, and a Divergence column here
  names the coin's divergences with the Scan tab's answer and opens that row. Context only, not entry signals: in the
  pattern backtest the short setups beat random shorts on 1H but not on 4H, on
  about 60 days of 1H history, which is a lead and not a rule, so a row has no
  entry, stop or target. Clicking a row draws its chart from candles fetched
  then. It opens frozen at capture, ending on the candle the pattern was found
  on; **Now** adds the candles since.
  The Tags page shows what each pattern looks like.
- **News calendar** (`/calendar`): the scheduled macro prints that actually
  move crypto perps — US CPI/PCE/PPI, the jobs report, FOMC and Powell, GDP,
  retail sales, ISM, plus the BoJ/ECB/BoE rate decisions — on a two-week grid
  with a countdown to the next one. Everything else on the economic calendar
  is hidden unless you ask for it. Data from ForexFactory's weekly feed,
  extended beyond the current week by JBlanked (ForexFactory's calendar
  behind a free API key). See [News calendar](#news-calendar).
- **News tab** (`/daily_brief`): one card a day with the top crypto headline, the main stories with links,
  BTC / ETH / Fear & Greed, and a short market sentiment read. See [Daily news brief](#daily-news-brief).
- Multi-threaded scanning (per-thread `ccxt` instance, shared token-bucket
  rate limiter) with `safe` / `normal` / `fast` speed presets per exchange.

## Requirements

- Python 3.9+
- `flask`, `ccxt`, `pandas`, `numpy`, `matplotlib` (chart preview)

```bash
pip install flask ccxt pandas numpy matplotlib
```

Optional: a [JBlanked](https://www.jblanked.com/news/api/docs/) API key to
extend the news calendar past the current week. Their calendar endpoints are
metered — each call spends an account credit — so the screener fetches them
only every 6 hours, about 4 credits a day. Without a key, or with an account
out of credits, the calendar still works from ForexFactory's free weekly
feed; that feed is the authoritative source for the current week anyway.

## Running

```bash
python macd_divergence_screener_v5.py
```

On Windows you can double-click `Start Screener.bat` instead. Its window shows a loading line until the app answers, opens the browser, then stays quiet: a card with the addresses, the keys and the running time. Only problems, such as failed requests, add lines. Scans report on the page, not here. Keys: `O` opens the browser again, `L` shows the last log lines, `Q` quits. Closing the window also stops the app.

The console is coloured in a terminal and plain text when redirected or when
`NO_COLOR` is set. Successful requests are not logged; 4xx and 5xx are.

To open the page from a phone on the same network, add `SCREENER_LAN=1` to
`.env` and restart. It is off by default: the page has no login, so anyone on
that network could open it. The startup card shows the address.

Serves on `http://localhost:5099`. Open `/` in a browser for the dashboard,
which drives the scan below via Server-Sent Events and shows live progress,
results, and any partial/incomplete-scan warnings.

To extend the calendar beyond the current week, put your JBlanked key in a
`.env` file next to the script (the file is gitignored):

```
jblanked_api_key=YOUR_KEY
```

The script reads `.env` itself at startup; no extra package and no shell
export needed. A real environment variable `JBLANKED_API_KEY` also works.

## Backtest

```bash
python macd_divergence_screener_v5.py --backtest                      # 30 most liquid pairs on Binance
python macd_divergence_screener_v5.py --backtest --exchange okx --pairs 60
python macd_divergence_screener_v5.py --backtest --symbols BTC,ETH,SOL --strictness strict
```

Fetches 1500 bars of 4H and of 1H (deeper than the scan's 720 / 500; 300
daily bars for the 1D check) and replays them bar by bar with the same
detector and scoring, each bar seeing only the bars up to and including it.
The replay starts where the live scan would (300 completed bars) and stops
30 bars (4H) / 48 bars (1H) before the end, so every trade resolves. A signal is entered at the close of the bar it first appears on
plus 0.05% slippage against the trade, with the scan's stop. Fees of 0.10% of
price round trip are converted to R and taken off every trade.

Each target (1R, 2R, 3R) is its own exit: the target, the stop, or the close
30 bars (4H) / 48 bars (1H) later, marked to market. A bar that touches both
the stop and the target counts as the stop. Trades are in-sample when their entry falls in the first
70% of the pair's replayed bars, out-of-sample otherwise.

The report has one block per timeframe: an `ALL` line, then one line per grade
x regime, in-sample and out-of-sample side by side: n, win rate and expectancy
(average R after fees) at 1R and 2R, and on the 2R exit the profit factor,
median bars to outcome, average MAE in R and longest losing streak. Fewer than
30 trades prints `insufficient`. It then checks the grade A cutoff on the 2R
exit, once per timeframe (their in / out-of-sample windows cover different
dates): the lowest in-sample score with 30+ trades at or above it averaging at
least +0.3R, kept only if out-of-sample trades at that cutoff average above 0
and at least half the in-sample value. Otherwise it says 70 / 55 are kept. It
only prints; `GRADE_A` / `GRADE_B` are not changed.

Known gaps: open interest is not replayed (no bar-by-bar history), so the OI
component is left out of the backtest score and the rest rescaled, as the live
scan does when OI is missing. The lower-timeframe triggers and funding are
not replayed, and neither are the scan's pair filters: the weekly volume
floor, the 4H ATR% range and the spread / OI thin-coin filters (the pairs are
today's most liquid). A saved run is in
`docs/superpowers/backtests/`.

```bash
python macd_divergence_screener_v5.py --backtest-building --pairs 150
```

Re-measures the Movers tab's `BUILDING` tags: for every quiet day (passes the
$70M / 7-day volume gate, not a mover) it checks whether the next day was a
mover, with the same movers rules the live scan uses, on completed daily bars
only. It prints all quiet days, `BUILDING` (either tag) and `BUILDING AT
HIGHS`, earlier 70% of quiet days next to the later 30%. Binance and Bybit only
(OKX's candle volume is in contracts). Direction is not measured.

```bash
python macd_divergence_screener_v5.py --backtest-patterns --pairs 150
python macd_divergence_screener_v5.py --backtest-patterns --pairs 150 --skip 150   # the next 150 by volume
python macd_divergence_screener_v5.py --backtest-patterns --symbols BTC,ETH,SOL --samples 2
```

Replays the chart-pattern rules (diagonal support / resistance, triangles,
flags) bar by bar on 1500 bars of 4H and of 1H and prints, per pattern and
state, the win rate and average R at 1R and 2R next to a random-entry baseline
(long and short every 20th bar), the average at 2R before fees and the average
stop distance (fees cost more R on a tight stop, so judge an edge on the
before-fee number against the random entry's), earlier 70% of patterns beside
the later 30%, and for patterns still forming where price went next (a flag:
the expected way, the other way, or neither). `--pairs` sets how many of the
most liquid pairs, `--skip` skips that many first, `--samples N` also writes up
to N example charts per table row to `pattern_samples/`. The
pattern rule numbers (`PATTERN`) are untuned starting values until its results
are in. `--pairs 150` takes about half an hour (the detector runs on every
replayed candle, about 4 ms each).

## API

The scan endpoint streams progress via SSE (`log`, `progress`, `result`,
`error`, `done` events) and caches its last completed result, retrievable
without re-scanning.

| Endpoint | Method | Purpose |
|---|---|---|
| `/` | GET | Dashboard UI |
| `/scan` | GET (SSE) | Run the 4H + 1H divergence scan |
| `/signals` | GET | Last cached `/scan` result (`rows`, `meta`, `ts`) |
| `/movers` | GET (SSE) | Run the daily movers scan; `thin=1` adds the low-liquidity band. Also returns non-mover rows marked `building: true`; `meta.building` counts them |
| `/mover_signals` | GET | Last cached `/movers` result (`rows`, `meta`, `ts`), including the non-mover rows marked `building: true` (counted in `meta.building`) |
| `/universe` | GET | Size of the tradable universe at a given volume floor (no scan) |
| `/chart` | GET | PNG of one row of the last scan, drawn from candles fetched now (`pair`, `side`, `tf`; `view=now` or `signal`; `w=narrow`; `refresh=1`) |
| `/chart_data` | GET | JSON for the interactive chart of the same row (`pair`, `side`, `tf`; `pat` and `pcap` add the coin's pattern): every candle with MACD, wave A / B, the signal bar, levels, and the bar to open the view on |
| `/chart_facts` | GET | JSON from the same candles: as-of time, last price, change since the signal in % and R, high / low, stop touched and when, best R, open-candle flag |
| `/m15` | GET | The 15m MACD state now for a row of the last scan (`pair`, `side`, `exchange`), from completed 15m candles, reused for 60 seconds |
| `/patterns` | GET | The last scan's chart patterns, 4H and 1H (`rows`, `ts`); context only, no entry or stop |
| `/early` | GET | The last scan's Early list (`rows`, `meta`, `ts`), highest score first; context only |
| `/pattern_chart` | GET | PNG of one pattern of the last scan, drawn from candles fetched now (`id`, `pair`, `tf`, `kind`, `captured`, all matching the row or a 404; `w=narrow`) |
| `/pattern_chart_data` | GET | JSON for the interactive chart of one pattern (same parameters as `/pattern_chart`), candles after the capture included |
| `/calendar` | GET | Upcoming economic events, cached; `refresh=1` forces a re-fetch (at most every 5 min) |
| `/daily_brief` | GET | Today's news brief (PHT), cached for the day; `refresh=1` writes a new one |

Common query params (all optional, sane defaults apply):

- `exchange` — `all` (default for `/scan` and `/universe`: Binance first, see
  above), `okx`, `binance`, or `bybit`. `/movers` takes one exchange (default `okx`)
- `strictness` — `balanced` (default) or `strict`
- `speed` — `safe`, `normal` (default), `fast`
- `min_weekly_vol` — liquidity floor in USD (default `20000000`)
- `max_pairs` — cap on pairs scanned (default `700`)
- `symbols` — comma-separated symbol allowlist

## News calendar

The Calendar tab answers one question: is there a scheduled print inside the
next day or two that can blow through a stop? It is deliberately narrow.

**What counts as a market mover.** A curated list, not the feed's own impact
rating — ForexFactory marks Australian jobs data and RBA speeches as High,
and those do nothing to crypto. The default view shows only:

- US inflation: CPI, Core CPI, Core PCE, PPI, Core PPI
- US jobs report: Non-Farm Employment Change, Unemployment Rate, Average
  Hourly Earnings
- Fed: Federal Funds Rate, FOMC Statement / Press Conference / Minutes /
  Projections, Fed Chair speeches and testimony
- US growth: Advance / Prelim / Final GDP, Retail Sales, Core Retail Sales,
  ISM Manufacturing and Services PMI
- Other central bank rate decisions only: BoJ, ECB, BoE

Weekly jobless claims, JOLTS, consumer confidence, flash PMIs, other Fed
speakers, every non-US data print and bank holidays are excluded on purpose.
The *All high-impact* toggle shows everything the feed rates High. The list
is `CAL_MOVERS` in the script: one currency plus one regex per rule.

**Sources.** ForexFactory's weekly JSON is authoritative for the current
week: it is free, complete, its times carry real UTC offsets and its numbers
have units. JBlanked only extends the horizon past that week. Its copy drops
some events (High-impact ones included), reports `0` where it has no value,
and runs on a broker clock, so it is aligned to the ForexFactory week rather
than trusted over it, and it supplies the actual value once a print is out.

The two are fetched on different clocks because they cost different things.
ForexFactory is free and refreshes every 30 minutes. JBlanked spends an
account credit per call and only carries next week's schedule, which barely
changes, so it refreshes every 6 hours and its last pull is cached (on disk,
so a restart does not re-spend). If it fails, the cached horizon stays and
the reason is named in the audit line. A 401 from JBlanked is usually an
account with no credits left rather than a bad key; the audit line says
which. Both caches live in `calendar_state.json`. The Refresh button
re-fetches at most once every five minutes.

**Times.** Shown in Philippine time (PHT, UTC+8) whatever the browser's time zone, with UTC in the tooltip. The
script measures JBlanked's clock against the shared ForexFactory events on
every refresh, corrects it, and reports the shift in the audit line. If
ForexFactory is unreachable there is nothing to measure against, so the last
known offset is reused and the audit line says so.

**Checking against the source.** The feed carries no actual values, only
forecast and previous, so the tab links out to ForexFactory in two places:
the header opens the calendar, and the selected day opens that same day
there, which is where the number appears once a print lands.

**The Scan-page strip** (under the table) repeats the next market mover with a
countdown and turns amber when it is inside 24 hours. The brief above the
table names the nearest blocking USD print as of the last scan. `/#calendar` opens the tab directly.

## Daily news brief

The News tab (`/#news`) shows one brief per Philippine day. It is written by fixed rules, not an AI: the public RSS
feeds of CoinDesk, Cointelegraph, Decrypt and The Block are ranked by recency, how many feeds carry the story, Bitcoin
relevance and keywords. BTC and ETH come from Binance (OKX if it fails), Fear & Greed from alternative.me. No key is
needed. *Upcoming volatility* reads the saved calendar for the next 72 hours and never fetches it; it also names the
monthly options expiry (last Friday, 08:00 UTC). Keyword rules can misread a headline, so treat the sentiment rows as
context and open the link.

- **Cache**: `daily_brief_state.json`, keyed by PHT date. The first visit of the day builds it; after that only
  Refresh (`/daily_brief?refresh=1`) does. A feed that is down is named under the card. With no headlines at all the
  brief is market data and calendar only, and is tried again after 10 minutes.
- **Custom brief**: another tool can write the file itself, with today's PHT `date` and `"source": "custom"`. It is
  served as it is until a refresh. An explicit refresh replaces it with the automatic brief and keeps the custom one as
  `daily_brief_state.json.bak`; if the refresh finds no headlines, the custom brief stays.

```json
{"date": "2026-12-25", "source": "custom", "updated": "2026-12-25T01:00:00Z", "headline": "...",
 "bullets": [{"text": "Bitcoin reached **$49,580**.", "url": "https://...", "source": "CoinDesk"}],
 "market": {"btc": {"price": 49000, "chg_pct": 1.2}, "eth": {"price": 1550, "chg_pct": 2.5}, "fng": {"value": 13, "label": "Extreme Fear"}},
 "sentiment": {"short_term": "...", "medium_term": "...", "upcoming": "..."}}
```

Every field but `date` is optional. Text is shown as plain text, except that `**words**` are bold.

## Reading a row

1. **Read the brief's macro line first.** A high-impact USD print within 12
   hours holds every otherwise-ready 4H row at Not yet (within 4 hours, the
   1H rows too), and so does one printed in the last hour; the reason names
   the event. The other movers show as a `MACRO` tag on the row instead.
2. **Read the audit line.** A short list from an unfinished scan is not a
   quiet market.
3. **Start with the Yes rows, highest grade first** (the brief's cards).
   Click a row and check the chart: the two troughs, the bump between them
   and the stop.
4. **Not yet rows are the ones to keep an eye on.** The reason says what to
   wait for: a pullback to the signal price, the macro print, the signal bar
   closing, the 15m MACD turning, or (against the 4H or daily trend, a 1H lower low, or a 4H signal) nothing: watch only.
5. **Weigh the context tags.** A bearish divergence `AT RANGE HIGH` with
   `CROWDED LONGS` is a stronger fade than the same divergence mid-range.
   `SQUEEZE FUEL` under a bearish row is a warning. `HIGH OI/VOL` means size
   down.
6. **Re-run before acting on an old table.** Answers use the price at scan
   time.

The *Specific coins* box scans only the tickers you type and skips the
volume floor and the thin-coin filters, so a thin name can still be checked
on demand. Use the exchange with the deepest book (Binance for most pairs),
or All.

## Disclaimer

The grade describes setup quality; the backtest measures the past, not the future. This is a research/screening tool, not trading advice.
