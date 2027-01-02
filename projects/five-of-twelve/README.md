# five-of-twelve

Can free crypto data predict Polymarket US 5-minute Bitcoin up/down contracts well enough to pay the fees?

**Status: strategies 1 to 3 show no edge on past quotes. Strategies that need live order books are still to be tested.
There is no order code.**

## History study, December 2026

Fitted on 9,580 windows to 30 November, judged on 8,754 windows in December, one quote a minute:

| Strategy | Result after the API fee |
|---|---|
| 1. Opening lead (first minute only) | loses 0.9 to 1.4 cents a contract; a weak test, because no past quote exists at the open itself |
| 2. Two contracts with the same close | a sure profit in 2 of 7,681 quotes |
| 3. Fair value with a volatility forecast | loses 1.4 to 1.6 cents a contract; the quote predicts better at every minute |
| Quote corrected by the model | no reliable profit; one of four variants passes, on 9 trades, which is likely luck |

The first run had a false pass: the exchange's history repeats the bid as the ask when nobody sells, so the study bought winners that
were not for sale. The [notebook](notebooks/01_history_study.ipynb) has the details and every variant tried.

## Parts

| Part | What it does |
|---|---|
| `prob_up` | Fair probability of Up from the index, the strike, the volatility and the time left. Both ends settle on 60-second averages |
| `VarianceModel` | Forecasts volatility over the rest of the window |
| `same_close` | Pairs a 5-minute window with the 15-minute or hourly one that settles on the same number |
| `taker`, `log_loss` | Profit after fees with an interval clustered by window, and forecast quality |
| `run` | The history study: fit to 30 November 2026, judge on December, leave January 2027 untouched |
| `load_recording`, `simulate` | Replay of recorded books with delay, queues and fees |
| `take`, `rest`, `evaluate` | A strategy's orders, and profit per contract after fees |

A strategy passes if the 95% interval of its profit per contract is above zero at the API fee and the profit is still positive
at the higher app fee. All variants tried are reported.

## Simulator

A strategy is a function from what was known at each moment to orders. Side +1 buys Up; -1 buys Down.

```python
import five_of_twelve as fot


def buy_cheap(market):  # an example of the form, not a strategy
    ask = market.book.price[:, 1, 0]
    rows = (ask < 0.10).nonzero()[0][::600]
    return fot.take(rows, 1, 0.10, size=10)


recording = fot.load_recording(start, end)  # ns, on window boundaries
orders = fot.simulate(recording, buy_cheap, delay=1.0)
fot.evaluate(orders), fot.evaluate(orders, fot.APP_FEE)
```

- `take` trades at once; `rest` waits in the queue without paying a fee, until a given row.
- Orders that depend on later data raise `LookAheadError`.
- Outcomes need the day's index: run `uv run interplex backfill index --since <day>` once the UTC day is over.
- For paper trading, freeze the strategy and run it on days recorded afterwards.

Its rules and limits: [0005](../../docs/decisions/0005-contract-simulator.md).

The data comes from [`interplex`](../../core/interplex/README.md).
