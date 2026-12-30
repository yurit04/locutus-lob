# 0002: Databento data layer (`assimilator`)

Date: 2026-12-30. Status: accepted.

Context: Databento CME Standard plan (all history of bars, definitions, statistics and status; 12
months of L1; 1 month of MBP-10 and MBO), usage-based billing off, data on a laptop with a 250 GB budget.

- **Streaming requests, not batch jobs.** A batch job for one month of 1h bars took 7 minutes, streaming
  the same data 36 seconds. Files are small (a day of 1s bars, a month of
  coarser ones), so an interrupted run loses little. Each file's record count is checked against
  Databento's count. Requests for all symbols deliver about 3 MB/s (uncompressed) each, hence parallel
  requests.
- **Fee guard on the quote.** `metadata.get_cost` returns 0 inside the plan and a price outside it (one
  ES MBO day from June 2026: $1.06). Every download is refused unless the quote is exactly 0. No copy of
  the plan's date windows is kept in the code.
- **Bars as Parquet sorted by symbol, MBO as original DBN.** Sorted Parquet is smaller than Databento's
  compressed DBN and lets a query for one symbol skip most of the file. MBO is read a day at a time in
  its original order, so conversion would add nothing.
- **Symbols from the daily bars.** Databento does not resolve "all symbols" for CME, and ids are reused.
  Ids are resolved once, for 1d bars; finer bars join on (id, day), because every traded id has a daily
  bar. In the sample no id was missing.
- **MBO for the highest-volume contract only** (`ES.v.0`), whole UTC days, which open with a snapshot.
  Databento ranks by the previous day's volume, so the choice is point in time.
- **MBO outlives the plan's window** because the daily job keeps adding to it. Days that leave the
  window before they are fetched are recorded as lost.

Measured size (uncompressed bytes per stored byte, December 2026):

| Data | Ratio | Full history, on disk |
|---|---|---|
| 1d / 1h / 1m / 1s bars, all symbols | 3.8 / 4.7 / 6.0 / 6.0 | 1 / 2.5 / 10 / 39 GB |
| definitions, 15 products | 400 or more | under 0.1 GB |
| MBO, 15 products, last 30 days | 3.0 | 35 GB, then 9 to 11 GB a week |

At the size limit the daily job pauses MBO and goes on with bars. Nothing is ever deleted.
