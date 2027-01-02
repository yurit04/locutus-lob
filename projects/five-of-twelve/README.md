# five-of-twelve

Can free crypto data predict Polymarket US 5-minute Bitcoin up/down contracts well enough to pay the fees?

**Status: the history study is written but not yet run. No edge has been shown. There is no order code.**

| Part | What it does |
|---|---|
| `prob_up` | Fair probability of Up from the index, the strike, the volatility and the time left. Both ends settle on 60-second averages |
| `VarianceModel` | Forecasts volatility over the rest of the window |
| `same_close` | Pairs a 5-minute window with the 15-minute or hourly one that settles on the same number |
| `taker`, `log_loss` | Profit after fees with an interval clustered by window, and forecast quality |
| `run` | The history study: fit to 30 November 2026, judge on December, leave January 2027 untouched |

A strategy passes if the 95% interval of its profit per contract is above zero at the API fee and the profit is still positive
at the higher app fee. All variants tried are reported.

[`notebooks/01_history_study.ipynb`](notebooks/01_history_study.ipynb) shows the study. Its data comes from
[`interplex`](../../core/interplex/README.md).
