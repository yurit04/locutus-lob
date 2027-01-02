# interplex

Data for short crypto up/down contracts, such as "will Bitcoin be higher in five minutes?", on Polymarket US and
Kalshi, together with what drives them.

| Data | Source | Key needed |
|---|---|---|
| Settlement index, every second (BTC, ETH, SOL, XRP) | Polymarket US, from CF Benchmarks | no |
| Contract bid and ask, every minute since 27 October 2026 | Polymarket US | no |
| Trades of the matching 15-minute contract | Kalshi | no |
| Live BTC-USD books and trades | Coinbase, Kraken, Bitstamp, Gemini | no |
| Live book and trades of the US Bitcoin perpetual | Coinbase | no |
| Live contract books and trades | Polymarket US | yes |

```bash
uv run interplex backfill index --since 2026-08-22
uv run interplex backfill quotes --since 2026-10-27 --horizon 5m
uv run interplex record
uv run interplex status
```

The recorder writes about 1 GB a day: 0.8 GB for the exchanges and 0.2 GB for Polymarket US (measured over 15 minutes
on a Friday evening, New York time). It stops at 100 GB unless `LOCUTUS_INTERPLEX_LIMIT_GB` says otherwise.

To record the contracts, put the key in `~/.config/locutus/polymarket.env` and run `chmod 600` on it:

```
POLYMARKET_KEY_ID=...
POLYMARKET_SECRET_KEY=...
```

API and traps: [CLAUDE.md](CLAUDE.md). Design: [0004](../../docs/decisions/0004-interplex.md).
