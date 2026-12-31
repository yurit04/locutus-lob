# hive-mind

A replication of DeepLOB (Zhang, Zohren, Roberts, *DeepLOB: Deep Convolutional Neural Networks for Limit Order
Books*, 2019) on CME futures. The network reads the last 100 states of a ten-level book and says whether
the price goes down, stays, or goes up.

**Status: stage 1 (one seed, December) started 2026-12-31. No results yet.**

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

## Run

Data and models go to `~/market_data/hive-mind/` (`$LOCUTUS_DATA_ROOT/hive-mind`), about 14 GB for December.

```bash
uv run python -m hive_mind build                                      # replay sessions, store samples
uv run python -m hive_mind train --label paper --horizon 100 --seed 0
uv run python -m hive_mind score --days preliminary                   # networks and baselines
```

`build` skips what exists, so run it again when new sessions arrive. Trial settings go in with
`--set batch=128 --tag trial`; `score` leaves such runs out. [`configs/pilot.toml`](configs/pilot.toml) is a small setup
for timing.
