# deep-lob

A replication of DeepLOB (Zhang, Zohren, Roberts, *DeepLOB: Deep Convolutional Neural Networks for Limit Order
Books*, 2019) on CME futures. The network reads the last 100 states of a ten-level book and says whether
the price goes down, stays, or goes up.

**Status: stage 1 (one seed) is trained and scored on the preliminary December days; see [below](#preliminary-results).
The main test on January sessions is still to come.**

## Questions

1. Does it reach the paper's accuracy (70.2 / 63.9 / 61.5% at 20 / 50 / 100 book updates, London stocks)?
2. Does it know more than simple baselines?
3. Does it work on futures it was not trained on (paper: 68.6 / 63.4 / 61.5%)?

## The trap in the paper's label

The label compares the average of the next k mid-prices with the average of the past k, so part of the "future" move
has already happened. On 2026-12-15, with three equal classes, the past move alone got 57-61% right at 20 to 100
updates in the six products whose prices move often (ES, RTY, CL, GC, SI, HG), where guessing gets 33%. So every network is trained and scored
on two labels:

- `paper`: the average of the next k mids minus the average of the past k (the paper's equation 4);
- `clean`: the average of the next k mids minus the current mid (its equation 3).

## Design, fixed before training

Everything is in [`configs/deeplob.toml`](configs/deeplob.toml).

- **Products:** trained on ES, ZN, CL, 6E, GC together; RTY, ZF, HG, 6J, SI are only ever tested on.
- **Days:** 14:30-21:00 UTC, full sessions. Train 7-17 December 2026, validate 18-22 December, preliminary test
  23-30 December (four holiday-season days). **Main test: the first ten full sessions of January 2027, scored
  once with frozen models.** The `score` command refuses a second time, or while days are missing.
- **Horizons:** 20, 50 and 100 book updates as in the paper, and 1,000: 20 updates last 0.02 s in ES, and ZN's price hardly
  ever moves within them.
- **Clock:** `ts_recv`. A state is one exchange event that changed the best ten levels.
- **Inputs:** prices and sizes z-scored with the five sessions before. After a contract roll the earlier prices are
  shifted by the gap between the contracts. Variant at 100 updates: prices as ticks from the mid.
- **Classes:** a move is flat if it is among the third smallest of the product's training days. That threshold also
  applies to the unseen products, from the same dates.
- **Sample:** 30 unbroken runs of 10,000 states per product and day; each epoch draws 20,000 new windows from each.
- **Network and training** follow the paper (60,691 parameters; Adam with rate 0.01 and epsilon 1; batches of 32; stop after 20 epochs
  without improvement). On the paper's label it stops on accuracy, as in the paper; on the clean label, on log loss, by which
  it is judged.
- **Baselines:** `past move` (logistic on that alone), `logistic` (past move, queue imbalance, ten-level imbalance, spread,
  order-flow imbalance of the last 100 states, and how often the mid changed in the last 1,000), and
  `logistic, own product`, the same fitted to each training product separately.

What counts as success:

1. Accuracy and macro F1 on the paper's label, always next to the baselines.
2. On the clean label, on the five training products, a lower log loss than `logistic, own product` in at least 9 of
   the 10 main sessions (averaged over the products and seeds; about 1% by chance). Uncertainty is by day, since
   windows overlap.
3. The same on the five unseen products, against `logistic`, which has not seen them either.
4. Size: the average mid move after an up or down call, 0, 1 and 10 ms later, against half the spread. There is
   no profit curve: the paper's assumes fills at the mid and no costs.

Changed once, on 2026-12-31, before any full run: point 2 first compared with `logistic`, which had no measure of
activity. A pilot (ES and ZN, two training days) showed that it could not tell a busy product from a quiet one, so
a network could win without knowing anything about direction.

## Preliminary results

One seed, four holiday-season days (23, 28, 29, 30 December 2026), scored 2027-01-01. They decide nothing: the main test does.

Clean label, log loss averaged over products and days (lower is better), and the days on which DeepLOB is lower:

| Updates ahead | Trained: DeepLOB | `logistic, own product` | Days won | Unseen: DeepLOB | `logistic` | Days won |
|---|---|---|---|---|---|---|
| 20 | 0.621 | 0.628 | 3 of 4 | 0.760 | 0.793 | 4 of 4 |
| 50 | 0.784 | 0.768 | 0 of 4 | 0.840 | 0.860 | 4 of 4 |
| 100 | 0.963 | 0.862 | 0 of 4 | 0.988 | 0.924 | 0 of 4 |
| 1,000 | 1.055 | 0.997 | 0 of 4 | 1.067 | 1.069 | 3 of 4 |

Paper's label, accuracy in %. Our classes are less balanced than the paper's, so compare with the baselines first:

| Updates ahead | Paper | Trained: DeepLOB | `past move` | `logistic, own product` | Paper, unseen | Unseen: DeepLOB | `past move` |
|---|---|---|---|---|---|---|---|
| 20 | 70.2 | 76.5 | 73.9 | 75.2 | 68.6 | 70.9 | 70.8 |
| 50 | 63.9 | 69.2 | 68.1 | 69.5 | 63.4 | 68.6 | 67.6 |
| 100 | 61.5 | 64.8 | 64.8 | 66.0 | 61.5 | 65.5 | 64.4 |
| 1,000 | | 40.9 | 58.7 | 61.1 | | 40.3 | 58.5 |

- At 100 updates most of the clean-label gap is ZN (and ZF among the unseen products). Prices relative to the mid close it, see below.
- At 1,000 updates the network sees only the last 100 states, while the paper's label needs the last 1,000.
- In no product and at no horizon does the average move after DeepLOB's clean-label calls reach half the spread.

**Prices relative to the mid** (the variant at 100 updates). Clean label, log loss:

| Products | Relative prices | Original | Regression | Days won against the regression |
|---|---|---|---|---|
| Trained | 0.859 | 0.963 | 0.862 (`logistic, own product`) | 4 of 4 |
| of which ZN | 0.314 | 0.750 | 0.300 | |
| Unseen | 0.890 | 0.988 | 0.924 (`logistic`) | 4 of 4 |
| of which ZF | 0.323 | 0.767 | 0.439 | |

So z-scored price levels were what held the network back on this label. Its lead on the trained products is 0.3%, too small
to call.

Paper's label, accuracy in % (log loss in brackets):

| Products | Paper | Relative prices | Original | `past move` | Regression |
|---|---|---|---|---|---|
| Trained | 61.5 | 65.8 (0.724) | 64.8 (0.744) | 64.8 (0.836) | 66.0 (0.733, `logistic, own product`) |
| Unseen | 61.5 | 65.5 (0.742) | 65.5 (0.741) | 64.4 (0.828) | 63.8 (0.788, `logistic`) |

- On the trained products relative prices add 1.0 point, on all four days. That is still 0.2 points below
  `logistic, own product`, also on all four days, while the log loss is lower on all four. On the unseen products they change nothing.
- The mid hardly moves the called way after these calls (from -0.21 to +0.12 ticks on average, against half spreads of 0.5 to 1.4):
  most of the accuracy on this label is about the move that has already happened.

The paper-label network was trained in full precision, the others in half. In half precision it broke down in its first epoch:
its activations passed 65,504, the largest number that format holds. All networks have one seed so far, so nothing here shows
how much the results depend on the random start.

[`notebooks/01_deeplob_results.ipynb`](notebooks/01_deeplob_results.ipynb) charts all of this, by product and day, with the conclusions so far.

The `logistic` baselines have a notebook of their own, with their inputs, importances and results by horizon:
[`notebooks/00_logistic_baseline.ipynb`](notebooks/00_logistic_baseline.ipynb).

## Run

Data and models go to `~/market_data/deep-lob/` (`$LOCUTUS_DATA_ROOT/deep-lob`), about 14 GB for December.

```bash
uv run python -m deep_lob build                                      # replay sessions, store samples
uv run python -m deep_lob build --clock                              # targets in seconds, for the notebook (2 GB)
uv run python -m deep_lob train --label paper --horizon 100 --seed 0
uv run python -m deep_lob score --days preliminary                   # networks and baselines
```

`build` skips what exists, so run it again when new sessions arrive. Trial settings go in with
`--set batch=128 --tag trial`; `score` leaves such runs out. If training diverges in half precision, use
`--set half_precision=false` (1.5 times slower); it needs no tag. [`configs/pilot.toml`](configs/pilot.toml) is a small setup
for timing.

### On an NVIDIA card (Linux or WSL2)

Training picks an NVIDIA card by itself, but the locked environment has PyTorch for the processor only on Linux, to keep CI
small. So make a second environment there, with the same version from PyPI (CUDA 13.2, which needs a recent driver):

```bash
export UV_PROJECT_ENVIRONMENT=.venv-cuda
uv sync --all-packages --no-install-package torch
uv pip install --python .venv-cuda torch==2.16.0
.venv-cuda/bin/python -m deep_lob speed --jobs 1 2 3 4   # seconds per epoch, with that many networks at once
```

Call its Python directly, as in the last line: `uv run` would put the processor version back. `speed` runs the training loop on
random data, so it needs no dataset. An Apple M5 takes 88 s per epoch for one network and 149 s each for two at once. Real
epochs took it about a third longer, so compare machines with `speed` and not with training logs.
