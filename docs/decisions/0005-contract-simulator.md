# 0005: Simulating orders on recorded contract books (`five-of-twelve`)

Date: 2027-01-01. Status: accepted.

- **One code path for tests and paper trading.** Paper trading is the same replay on a day recorded after the strategy was
  frozen. It gives the evidence of a live process, and it can be repeated.
- **The clock is our receive time, on a 100 ms grid.** Delay runs from the row that decided an order to the first book that could
  meet it, rounded up. Cancellations take the same delay. Studies use 0.25, 1 and 3 s.
- **A strategy sees a `Market`, which holds no outcome, and is checked for looking ahead.** It is run again on a recording cut
  right after some of its orders; what it had decided by then must not change. Strategies can therefore work on whole
  arrays, which is fast and easy to get wrong. The check samples five orders, so a rare slip can escape it.
- **Where the recording cannot tell, the worse answer is used.** Resting orders join the end of the queue and only trades move it:
  the feed gives totals per price, so a cancellation ahead of us cannot be told from one behind. An order the market moves through is
  filled whole. Size once taken does not come back for us in that window.
- **Trades move the queue, not the shrinking book.** Both arrive within about 20 ms of each other, and using both would
  count one event twice and fill resting orders too easily.
- **Windows with a hole in the contract's recording are left out**, because an order could have been filled in it unseen.
- **Checked** against a slow reference on random books, and on 16 recorded windows: over 400 runs, random takers lost 2.03 cents
  a contract where spread and fee predict 2.06.

Not modelled: the effect of our orders on others, and size beyond the ten best prices. Results hold for small sizes only.
