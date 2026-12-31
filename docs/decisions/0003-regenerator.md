# 0003: Book replay (`regenerator`)

Date: 2026-12-31. Status: accepted.

- **Its own core package.** The touch replay began in `projects/astrometrics`. A second project needs ten
  levels, and projects may not import each other.
- **Arrays in, arrays out.** It takes the message array and the tick rather than a product and a day, so it
  depends on no data package and is tested on made-up messages.
- **One row per exchange event that changes the kept levels**, not per message: between the messages of one
  event the book is in a state nobody could trade on.
- **Levels are the day's distinct prices, found by walking from the best one.** Finding ten levels per event costs
  less than keeping a sorted structure. A grid of every tick between the extremes was tried first and failed: one
  HG day has an order more than 10,000 times the market price, 113 million ticks away. ES on
  2026-12-15, 14:30-21:00 UTC: 11.4 million states in under 2 s on an M5.
- **Prices in ticks as int32** in `book_levels`: half the size of int64, and the form models use. `top_of_book`
  keeps 1e-9 prices, as its existing users expect.
- **Not here yet:** order-level output (queue position, order age). Add it when a study needs it.
