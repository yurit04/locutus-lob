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

A strategy passes if the 95% interval of its profit per contract is above zero at the API fee and the profit is still positive
at the higher app fee. All variants tried are reported.

The data comes from [`interplex`](../../core/interplex/README.md).
