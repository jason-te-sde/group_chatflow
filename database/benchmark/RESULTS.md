# Results: analytics queries, raw table vs materialized views

Measured on 2026-12-13, following [`PROTOCOL.md`](PROTOCOL.md).

ChatFlow is a 4-person team project (CS6650). These are measurements of one
member's part of it: Jason Te's database work in PR #10. That work routes three
analytics queries (`messagesPerMinute`, `topUsers`, `topRooms`) to
materialized views and adds the scheduled refresh. The view definitions,
indexes, schema, the other six analytics queries and all of the team's load
testing are not part of that work. They appear here only as the unchanged
surroundings, the same in both arms. No team load-test number is re-measured
or cited.

## Summary

- **The three routed queries** (p50, 1 client, 10x dataset: 35M rows, 5M in
  the last 24 hours):

  | Query | before | after |
  | --- | ---: | ---: |
  | `messagesPerMinute` over 24 h | 1,927 ms | 0.87 ms |
  | `topUsers` over 24 h | 2,126 ms | 10.0 ms |
  | `topRooms` over 24 h | 643 ms | 0.12 ms |
  | `messagesPerMinute` over 1 h | 59.9 ms | 0.17 ms |

- **One full `/metrics/analytics` request** (nine statements):
  - Over a 24-hour window at 10x, p50 drops from 9,545 to 4,315 ms with 1
    client, and from 58,948 to 24,361 ms with 20 clients.
  - At the controller's default 1-hour window it improves only 1.1x. At 1 hour
    only `messagesPerMinute` is routed, and it was about 9% of the request's
    database time.
- **The largest remaining cost** is `countActiveUsers`
  (`COUNT(DISTINCT user_id)`), which this work does not change. It is 54–79% of
  the after arm's request time.
- **Refresh** takes 1.90 s at 1x and 5.63 s at 10x. At the default 60-second
  interval that keeps 3.2% and 9.4% of one backend busy.
- **Answers** agree, apart from the two differences named in the protocol in
  advance.
- **Validity:** every case has 3 valid runs. There were 0 failed transactions
  and 0 runs flagged for client load. Both datasets were measured, because the
  time box allowed 10x.

## Run

| | |
| --- | --- |
| Database | DigitalOcean managed PostgreSQL 17.12, `db-s-4vcpu-8gb`, 1 node, `sfo2`, default settings (`results/*/settings.txt`) |
| Client | DigitalOcean `c-4` Droplet (4 vCPUs, Intel Xeon Platinum 8280), `sfo2`, same VPC, private network, `sslmode=require` |
| Tools | pgbench and psql 17.12 (PGDG packages) |
| Scripts | commit `19eb816` of this branch, clean tree (`results/environment.txt`) |
| Run | 13:04:59Z to 14:51:03Z; dataset `1x` until 13:47:51Z, then `10x` |
| Time box | At 13:47:51Z the estimate for `10x` was 13:47:51 + 10 × 56 s + 55 min = 14:52:11Z, before the 16:20Z limit. So `10x` ran with the protocol's parameters. It took 63 minutes. Its query runs took 46 minutes against the 40 estimated, because pgbench lets transactions still in flight at the 30-second mark finish, and at 10x one 24-hour request took up to 61.6 s. |

### Datasets

| | `1x` | `10x` |
| --- | ---: | ---: |
| Rows (7 days) | 3,500,000 | 35,000,000 |
| Rows in the 24-hour window | 500,000 | 5,000,000 |
| Rows in the 1-hour window | 20,833 | 208,333 |
| `messages` size (table and indexes) | 1,148 MB | 11 GB |
| Load: insert / indexes / vacuum / views (s) | 23 / 31 / 1 / 1 | 195 / 364 / 23 / 8 |
| Rows in `mv_top_users` / `mv_top_rooms` / `mv_messages_per_minute` | 99,319 / 20 / 1,440 | 100,000 / 20 / 1,431 |

Both datasets have 100,000 distinct users and 20 rooms. Counts and fingerprints
are in `results/*/fingerprint.txt`.

## A. Single queries

Latency is per transaction, pooled over 3 runs of 30 s. p99 is shown only when
there are at least 100 transactions. Throughput is the median of the three
runs. Speedup is before divided by after.

### Dataset `1x`

| Case | Clients | before p50 / p95 / p99 (ms) | after p50 / p95 / p99 (ms) | before tps | after tps | p50 speedup | tps gain |
| --- | ---: | --- | --- | ---: | ---: | ---: | ---: |
| `per_minute_1h` | 1 | 6.1 / 11.1 / 14.2 | 0.17 / 0.25 / 0.31 | 150 | 5,459 | 35.7x | 36.5x |
| `per_minute_1h` | 20 | 32.7 / 62.3 / 75.3 | 0.56 / 1.2 / 1.9 | 533 | 30,786 | 58.4x | 57.7x |
| `per_minute_24h` | 1 | 171 / 254 / 312 | 0.84 / 1.5 / 1.6 | 5.6 | 1,083 | 204x | 194x |
| `per_minute_24h` | 20 | 966 / 1,263 / 1,442 | 3.9 / 12.2 / 15.4 | 19.9 | 3,653 | 248x | 184x |
| `top_users_24h` | 1 | 214 / 255 / 331 | 8.7 / 15.8 / 23.5 | 4.6 | 104 | 24.5x | 22.5x |
| `top_users_24h` | 20 | 1,468 / 1,756 / 1,846 | 44.3 / 89.1 / 117 | 13.4 | 385 | 33.2x | 28.7x |
| `top_rooms_24h` | 1 | 154 / 202 / 252 | 0.12 / 0.16 / 0.20 | 6.3 | 7,903 | 1,327x | 1,254x |
| `top_rooms_24h` | 20 | 887 / 1,201 / 1,355 | 0.38 / 0.74 / 1.2 | 22.0 | 46,888 | 2,342x | 2,135x |

### Dataset `10x`

| Case | Clients | before p50 / p95 / p99 (ms) | after p50 / p95 / p99 (ms) | before tps | after tps | p50 speedup | tps gain |
| --- | ---: | --- | --- | ---: | ---: | ---: | ---: |
| `per_minute_1h` | 1 | 59.9 / 103 / 130 | 0.17 / 0.26 / 0.32 | 14.7 | 5,292 | 348x | 359x |
| `per_minute_1h` | 20 | 334 / 486 / 557 | 0.61 / 1.3 / 2.1 | 57.1 | 28,381 | 542x | 497x |
| `per_minute_24h` | 1 | 1,927 / 2,389 / n < 100 | 0.87 / 1.5 / 1.7 | 0.51 | 990 | 2,208x | 1,952x |
| `per_minute_24h` | 20 | 10,667 / 12,741 / 13,592 | 4.7 / 13.3 / 16.3 | 1.8 | 3,253 | 2,269x | 1,840x |
| `top_users_24h` | 1 | 2,126 / 2,445 / n < 100 | 10.0 / 19.7 / 25.9 | 0.55 | 87.4 | 212x | 158x |
| `top_users_24h` | 20 | 15,414 / 16,169 / 16,414 | 52.0 / 99.5 / 126 | 1.5 | 338 | 297x | 232x |
| `top_rooms_24h` | 1 | 643 / 1,477 / 2,286 | 0.12 / 0.17 / 0.21 | 1.3 | 7,602 | 5,358x | 5,759x |
| `top_rooms_24h` | 20 | 12,837 / 14,272 / 14,757 | 0.37 / 0.75 / 1.2 | 1.6 | 46,449 | 34,601x | 28,703x |

From `1x` to `10x` the before arm's p50 grows 9.8–14.5x in seven of the
eight rows, roughly in line with the rows it reads. The exception is
`top_rooms_24h` with 1 client, which grows 4.2x. The after arm's p50 changes by
at most 20%, because each view holds about the same number of rows at both
sizes.

### What the plans show (10x, custom plans with the literal window)

| Query | before | after |
| --- | --- | --- |
| `messagesPerMinute` 24 h | Index Only Scan on `idx_messages_time_user` (5,000,000 rows), then an external merge sort (57 MB on disk), then GroupAggregate: 2,847 ms | Index Scan on `idx_mv_messages_per_minute_bucket` (1,430 rows): 0.28 ms |
| `topUsers` 24 h | parallel HashAggregate over 5,000,000 rows: 1,078 ms (generic plan: 2,838 ms) | Seq Scan of the 100,000-row view, then a top-N heapsort: 15.9 ms |
| `topRooms` 24 h | parallel GroupAggregate over 5,000,000 rows: 2,167 ms (generic plan: 935 ms) | Seq Scan of the 20-row view: 0.04 ms |

Full plans are in `results/*/plans_1h.txt` and `results/*/plans_24h.txt`.

## B. One `/metrics/analytics` request

The nine statements run in the controller's order with its defaults.

### Request latency

| Dataset | Case | Clients | before p50 / p95 / p99 (ms) | after p50 / p95 / p99 (ms) | before tps | after tps | p50 speedup | tps gain |
| --- | --- | ---: | --- | --- | ---: | ---: | ---: | ---: |
| `1x` | `request_1h` | 1 | 72.1 / 102 / 124 | 65.9 / 102 / 119 | 13.0 | 14.1 | 1.1x | 1.1x |
| `1x` | `request_1h` | 20 | 425 / 603 / 688 | 373 / 509 / 565 | 45.2 | 51.0 | 1.1x | 1.1x |
| `1x` | `request_24h` | 1 | 1,850 / 2,099 / n < 100 | 1,311 / 1,561 / n < 100 | 0.60 | 0.85 | 1.4x | 1.4x |
| `1x` | `request_24h` | 20 | 6,231 / 7,591 / 8,088 | 2,987 / 8,634 / 9,017 | 3.1 | 4.4 | 2.1x | 1.4x |
| `10x` | `request_1h` | 1 | 739 / 895 / 966 | 673 / 892 / 929 | 1.3 | 1.4 | 1.1x | 1.1x |
| `10x` | `request_1h` | 20 | 4,618 / 5,318 / 5,587 | 4,159 / 4,664 / 4,883 | 4.3 | 4.7 | 1.1x | 1.1x |
| `10x` | `request_24h` | 1 | 9,545 / 11,125 / n < 100 | 4,315 / 14,055 / n < 100 | 0.10 | 0.17 | 2.2x | 1.6x |
| `10x` | `request_24h` | 20 | 58,948 / 61,432 / n < 100 | 24,361 / 25,736 / 26,495 | 0.33 | 0.81 | 2.4x | 2.4x |

### Where the request's database time goes

These numbers come from pgbench's per-statement means (`-r`). "Routed" means
the statements this work sends to views:

- at 1 hour: `messagesPerMinute`;
- at 24 hours: `messagesPerMinute`, `topUsers` and `topRooms`.

| Dataset | Window | Clients | before: all nine (ms) | before: routed (ms) | routed share | after: all nine (ms) | after: routed (ms) | `countActiveUsers` share of after |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `1x` | 1 h | 1 | 76.3 | 6.9 | 9.1% | 71.1 | 0.3 | 54% |
| `1x` | 1 h | 20 | 448.6 | 35.8 | 8.0% | 391.4 | 2.8 | 54% |
| `1x` | 24 h | 1 | 1,667.0 | 548.1 | 32.9% | 1,190.5 | 11.3 | 79% |
| `1x` | 24 h | 20 | 6,279.8 | 3,364.7 | 53.6% | 4,402.4 | 61.7 | 67% |
| `10x` | 1 h | 1 | 749.1 | 67.4 | 9.0% | 694.1 | 0.3 | 66% |
| `10x` | 1 h | 20 | 4,601.5 | 372.8 | 8.1% | 4,115.4 | 3.5 | 66% |
| `10x` | 24 h | 1 | 9,951.4 | 4,985.0 | 50.1% | 5,836.2 | 14.0 | 67% |
| `10x` | 24 h | 20 | 58,213.5 | 33,878.1 | 58.2% | 24,478.3 | 67.8 | 54% |

The routing removes nearly all of the time of the statements it routes. How
much of the whole request it removes depends on how much of the request those
statements were: about 9% at 1 hour, and 33–58% at 24 hours. The rest is
`countActiveUsers`, `messagesPerSecond` and the two raw top-5 queries at
1 hour. None of these is part of this work.

### Why the after arm's p95 is higher in two `request_24h` rows

At `1x` with 20 clients and at `10x` with 1 client, the after arm's p95 is
above the before arm's. The per-transaction logs show why:

- **Fresh connections:** each pgbench run opens new connections, so every run
  starts with freshly prepared statements.
- **Plan switch:** PostgreSQL's plan cache uses custom plans for a prepared
  statement's first five executions and may then switch to a generic plan. For
  `countActiveUsers` it does switch, and at `10x` the generic plan takes
  12,034 ms against 3,107 ms for the custom plan (`results/10x/plans_24h.txt`).
- **Who reaches the switch:** at `10x` with 1 client, the sixth transaction of
  each after-arm run took 13,104, 13,281 and 14,054 ms, against 3,880–4,845 ms
  for the first five. The before arm is slower, so its runs ended after 3–4
  transactions and never reached the generic plan.

With connections that live longer than five executions, as in a connection
pool, both arms would run the generic plan for that statement.

## C. Refresh cost

`refresh_analytics_views()`'s three statements ran as one transaction, 5 times,
with 1 client. That was right after the answer check: 61 s after `T_ref` at
`1x` and 634 s after it at `10x`. So a refresh aggregated 499,644 rows at
`1x` and 4,963,282 at `10x`.

| Dataset | Mean per refresh | p50 / p95 (ms) | `mv_top_users` | `mv_top_rooms` | `mv_messages_per_minute` | Share of one backend at 60 s |
| --- | ---: | --- | ---: | ---: | ---: | ---: |
| `1x` | 1,898 ms | 1,918 / 2,021 | 1,557 ms | 143 ms | 198 ms | 3.2% |
| `10x` | 5,635 ms | 5,699 / 5,826 | 2,601 ms | 1,187 ms | 1,847 ms | 9.4% |

The per-view columns are pgbench's per-statement means. The share is the mean
divided by 60 s.

## D. Answer agreement

Both arms ran in one transaction, so `now()` was fixed, right after each load
(`results/*/agreement.txt`).

| Check | `1x` | `10x` |
| --- | --- | --- |
| per-minute, 1 h: differing buckets | 1 of 60 | 1 of 50 |
| per-minute, 24 h: differing buckets | 0 of 1,440 | 0 of 1,430 |
| top 5 users: counts / ids | same / one id differs | same / one id differs |
| users tied at the fifth count | 4 (fifth count 17) | 4 (fifth count 80) |
| whole `mv_top_users` vs raw aggregate: differing users | 0 | 0 |
| top 5 rooms: counts / ids | same / same | same / same |
| whole `mv_top_rooms` vs raw aggregate: differing rooms | 0 | 0 |

Both differences are the ones the protocol named before the run:

- **First per-minute bucket:** in the window's first bucket the raw query
  counts only the part of the minute inside the window, while the view counts
  the whole minute.
- **Top-5 user ids:** the ids differ only among users tied at the fifth count.
  The raw query has no tie-break, while the view query orders ties by id.

At `10x` the windows hold fewer buckets because the check ran about 10 minutes
after `T_ref`, and no data exists after `T_ref`.

## Observations outside this work

These come from the plans. Neither was tested.

- **`countActiveUsers` plan switch:** its generic plan is about 4x slower than
  its custom plan at both sizes (1,183 vs 264 ms at `1x`, 12,034 vs 3,107 ms
  at `10x`). The plan cache picks the generic plan after five executions. It is
  the largest remaining statement in the request. A per-statement
  `plan_cache_mode = force_custom_plan`, or a different query shape, could be
  measured next.
- **`mv_top_users` top-5 read:** the read scans all 100,000 rows of the view
  and keeps the top 5 with a heapsort (15.9 ms at `10x`), because the view has
  no index on its count. An index on `(message_count DESC, user_id)` would
  likely let the read stop after 5 rows.

## Caveats

- **View window at 10x:** the views were last refreshed after `T_ref` (634 s
  after it at `10x`). So in `per_minute_24h` the after arm returned 1,430
  buckets at `10x` and 1,439 at `1x`, against the before arm's 1,441. In
  production the view and the request both end at `now()`, so this offset does
  not arise.
- **Not measured:** everything in section 12 of the protocol. That covers the
  HTTP endpoint, the Redis cache, writes during reads, database CPU, and other
  sizes or versions.
- **Logs kept outside the repository:** the per-transaction pgbench logs
  (136 MB gzipped) are not committed. `results/SHA256SUMS` lists every file
  the run produced, logs included. `results/summary.json` was computed from
  the full set. See the protocol's second amendment.

## Files

| Path | Content |
| --- | --- |
| `results/summary.json`, `results/tables.md` | output of `summarize.py` over the full results |
| `results/environment.txt`, `results/run.log`, `results/run.out` | client, versions, commit, timeline |
| `results/<dataset>/dataset.txt`, `fingerprint.txt`, `settings.txt` | load times, row counts and fingerprints, `SHOW ALL` |
| `results/<dataset>/agreement.txt` | section D |
| `results/<dataset>/refresh/` | section C: pgbench output and context |
| `results/<dataset>/runs/*.out`, `*.loadavg` | pgbench summary output and client load average per run |
| `results/<dataset>/plans_1h.txt`, `plans_24h.txt` | custom plan, generic plan and plan-cache choice per statement |
| `results/SHA256SUMS` | checksums of every file the run wrote |
