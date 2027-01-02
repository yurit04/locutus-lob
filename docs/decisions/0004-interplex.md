# 0004: Crypto and prediction market data (`interplex`)

Date: 2027-01-01. Status: accepted.

- **One package for contracts and exchanges.** The contract settles on an index computed from those exchanges' books,
  and every study needs both on one receive clock. No order code: recording must not be able to trade.
- **Outcomes come from the index, not from market pages.** Polymarket US publishes the settlement average every
  second. Strike and settlement equal its value one second before a window's ends (20 of 20 windows over four assets
  in the live test), so a day of outcomes costs 24 requests instead of 288.
- **Quotes carry the time they were knowable.** The API labels a minute by its start and returns its last value. In 648
  windows the gap between quote and fair value shrank steadily as the model was moved from the label to 60 s after it.
  The label would have leaked a minute of future into every study.
- **Raw messages, one file per connection.** Live books cannot be downloaded later, so nothing is thrown away or
  parsed while recording. Each file starts with the feed's snapshot and can be replayed alone. Hourly replacement opens
  the new connection first, which leaves an overlap instead of a gap.
- **Presence of a file is the manifest.** Days are written whole and atomically, so the SQLite manifest of
  `assimilator` (partial months, lost days) is not needed.
- **Books on a time grid**, not per message: signals act at most ten times a second, and Kraken alone sends about 300
  messages a second. `regenerator` replays single orders and does not fit feeds of price levels.
- **The index is approximated by the median mid of the four exchanges.** Over 15 minutes its 60-second average
  followed the published one with an error of 0.12 bp (standard deviation) after removing a constant of 0.8 bp, against
  typical five-minute moves of 16 bp. The official calculation over eight exchanges is not worth copying.
- **A contract feed is "the window open now"**, one book that moves to the next window by itself, because every live
  question is about the open window. Each message carries the whole book (up to 99 price levels), so there is nothing to
  rebuild. A book with one empty side is valid: near the close that is normal, and it is where strategy 4 would trade.
- **One perpetual, Coinbase's US one.** In a five-minute sample of nine free futures feeds it said most about spot's next
  move beyond the four spot books (partial correlation 0.24 +/- 0.07 over 5 s, 0.03 GB a day). The sample is small. Bybit
  and Binance exclude US users; Kraken Futures is next if its terms allow it. It is not part of the index, so it is kept
  apart from `EXCHANGES`.
- **No order-by-order (L3) books yet.** Coinbase and Kraken, nearly 90% of the traded volume, give them only with a key, and the
  signals under study need totals per price.
