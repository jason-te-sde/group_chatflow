# Analytics query benchmark: raw table vs materialized views

This protocol is committed before any measured run. Changes after the first
measured run go in the Amendments section at the end, dated and with a reason.
Results go in `RESULTS.md` next to this file.

## 1. What is measured, and whose work it is

ChatFlow is a 4-person team project (CS6650). This benchmark measures one
member's part of it: the database work in issue #2, merged as PR #10
(`4b4f7d5`), by Jason Te (commits authored as "Rigong").

How that work was identified:

- `git log` authorship: six non-merge commits by that author, all on
  2026-04-13 on branch `database-2-optimization`: `ab1dd72`, `590de63`,
  `8a04e52`, `4371b27`, `2a05090`, `37818e1`. The branch was merged as PR #10.
- Of those, two change how the database is used:
  - `ab1dd72` changes three methods of `AnalyticsService`:
    `messagesPerMinute`, `topUsers` and `topRooms`. Each now reads a
    materialized view when the requested window allows it and the raw
    `messages` table otherwise:
    - `messagesPerMinute` reads `mv_messages_per_minute` when the window lies
      inside the last 24 hours.
    - `topUsers` and `topRooms` read `mv_top_users` / `mv_top_rooms` only when
      the window is the rolling 24 hours (both ends within 1 minute of
      `now() - 24h` and `now()`).
  - `590de63` adds `AnalyticsRefreshService`, which calls
    `refresh_analytics_views()` every 60 s by default.
- The other four add `database/explain_analytics.sql`, the measurement guide
  and a password option in a metrics script; they do not change queries.
- Not his work, present in both arms unchanged: the view definitions, the
  refresh function and the indexes (`database/materialized_views.sql`,
  `database/indexes.sql`, commit `685cee3` by a teammate), the schema, the
  other six analytics queries, the controller, the Redis cache (PR #9) and all
  load testing (`jmeter-tests/`, `load-tests/`, `test-cpu-memory-usage/`).
  None of the team's load-test numbers are re-measured or cited as results
  here.

## 2. Questions

- **A.** Per query, how latency (p50/p95/p99) and throughput change when each
  of the three routed queries reads its view instead of the raw table.
- **B.** For one `/metrics/analytics` request (nine queries), how much of its
  database time the routing removes, at the controller's default 1-hour window
  and at a 24-hour window.
- **C.** What the scheduled refresh costs.
- **D.** Whether the two arms return the same answers.

## 3. Arms

- **before:** the SQL of `AnalyticsService` at `ae98e82` (the parent of
  `ab1dd72`): every query reads `messages`.
- **after:** the SQL of `AnalyticsService` at `4b4f7d5`, with its routing rule
  applied to the window of each case.

The SQL text is copied verbatim into the pgbench scripts in `queries/`. The
only edit is that each JDBC `?` becomes a pgbench variable, so the statement is
still sent with parameters. Both arms run on the same database, with the same
indexes and the same views present.

## 4. Environment

- DigitalOcean managed PostgreSQL 17, size `db-s-4vcpu-8gb`, one node, region
  `sfo2`. PostgreSQL 17 matches `deployment/docker-compose.yml`
  (`postgres:17-alpine`). Server settings are left at DigitalOcean's defaults.
  `SHOW ALL` is saved with the results.
- One client Droplet, `c-4` (4 dedicated vCPUs), `sfo2`, in the same VPC,
  connecting over the private network with `sslmode=require`. pgbench and psql
  come from the PGDG packages for PostgreSQL 17.
- Nothing else uses the database cluster during the runs.

## 5. Data

The data shape follows the project's own load-test client
(`client/.../MessageGenerator.java`, `ClientConfig.java`):

- users `1..100000` and rooms `1..20`, both uniform;
- `username = 'user' || user_id`;
- message text drawn uniformly from the client's 50-message pool;
- message type JOIN 1/11, LEAVE 1/11, TEXT 9/11 (the steady state of the
  client's JOIN/TEXT/LEAVE rule);
- `message_id` a UUID-formatted string; 4 server ids; a private client IP.

Two datasets, each in its own database on the same cluster:

| Database | Messages per day | Days | Rows | In a 24-hour window | In a 1-hour window |
| --- | ---: | ---: | ---: | ---: | ---: |
| `chatflow_1x` | 500,000 | 7 | 3,500,000 | 500,000 | 20,833 |
| `chatflow_10x` | 5,000,000 | 7 | 35,000,000 | 5,000,000 | 208,333 |

500,000 is the client's default `TOTAL_MESSAGES`, so `1x` is one load-test run
per day kept for a week; `10x` is ten times that.

- `created_at` is spaced evenly over the 7 days that end at `T_ref`, the time
  the seed starts, and rows are inserted in time order, as the append-only
  write path produces them.
- The generator uses PostgreSQL's `random()` after `setseed()` with a fixed
  seed (1), per chunk of 1,000,000 rows. Row counts and a fingerprint
  (distinct users, distinct rooms, sum of `hashtext(user_id)`) are saved, so a
  reseed can be checked against the same data.

Load order (`seed.sql`, driven by `run.sh`):

1. `database/schema.sql`, with the primary key dropped;
2. insert the rows;
3. re-add the primary key;
4. `database/indexes.sql`;
5. `VACUUM (ANALYZE) messages`;
6. `database/materialized_views.sql`, which builds the three views at time
   `T_v` (a few minutes after `T_ref`).

Building the primary key and indexes after the load gives tighter indexes than
a live table that grew row by row. Both arms share the same indexes.

## 6. Cases

Windows end at `T_ref` and start at `T_ref - W`, for `W` of 1 hour or 24
hours. Fixed windows keep the raw-table arm reading the same rows in every run.
The views are not refreshed during query runs, so the view arm also reads the
same rows every time. Sections 9 and 10 measure the refresh and the answers on
their own.

| Case | Window | before | after |
| --- | --- | --- | --- |
| `per_minute_1h` | 1 h | raw `GROUP BY` minute | `mv_messages_per_minute` |
| `per_minute_24h` | 24 h | raw `GROUP BY` minute | `mv_messages_per_minute` |
| `top_users_24h` | 24 h | raw `GROUP BY user_id` top 5 | `mv_top_users` top 5 |
| `top_rooms_24h` | 24 h | raw `GROUP BY room_id` top 5 | `mv_top_rooms` top 5 |
| `request_1h` | 1 h | all nine queries raw | per-minute from its view, the other eight raw |
| `request_24h` | 24 h | all nine queries raw | three from views, the other six raw |

- At 1 hour, `topUsers` and `topRooms` stay on the raw table in both arms,
  because the routing rule sends only the rolling 24-hour window to their
  views. So no single-query case exists for them at 1 hour.
- The `request_*` cases run the controller's nine statements in its order,
  with its defaults: `roomId=1`, `userId=1`, `topN=5`, `limit=1000`.
- pgbench options: `-M prepared`, the same server-side prepared statements
  and plan-cache behaviour that PgJDBC reaches after its default
  `prepareThreshold` of 5. Also `-r` (per-statement latency) and `-l`
  (per-transaction log).
- Concurrency: 1 client, and 20 clients, the default Hikari
  `maximum-pool-size` in `consumer-v3/src/main/resources/application.yaml`.
  pgbench threads: 1 thread for 1 client, 4 for 20.
- Each (case, arm, concurrency) gets one 10-second warmup run, discarded,
  then 3 measured runs of 30 seconds.
- Order: dataset `1x` first, then `10x`. Per dataset: load, answer agreement
  (section 10), refresh cost (section 9), query runs, plans (section 8). The
  last refresh of section 9 leaves the views that the query runs read.
- Query runs: by concurrency
  (1, then 20), then by repeat. Inside a repeat every case runs both arms back
  to back. Repeats 1 and 3 run before first; repeat 2 runs after first.
- No writes run during the query cases.

## 7. Metrics

- **Latency:** per-transaction latency from the pgbench logs. p50, p95 and p99
  are nearest-rank (`ceil(p/100 * n)`-th smallest) over the three measured
  runs pooled. The median of the three per-run p50s is reported too, to show
  spread. p99 is reported only when the pooled count is at least 100; below
  that it shows `n < 100`.
- **Throughput:** pgbench's `tps` (without initial connection time). Report the
  median of the three runs.
- **Errors:** a run with any failed transaction is invalid. It is rerun once
  and the rerun is labelled. A case still failing is reported as failed.
- **Per statement:** pgbench `-r` averages, used for question B (which of the
  nine statements take the request's time).
- **Speedup:** before divided by after, for the same statistic, the same
  dataset and the same concurrency.

## 8. Query plans

For every statement of the six cases, both arms, on both datasets
(`plans.sql`):

- `EXPLAIN (ANALYZE, BUFFERS, SETTINGS)` with the case's literal window
  (custom plan);
- the same statement run with `PREPARE` and `EXPLAIN (ANALYZE, BUFFERS)
  EXECUTE` under `plan_cache_mode = force_generic_plan`;
- which plan the plan cache settles on in `auto` mode: prepare the statement
  again, execute it 10 times, then read `generic_plans` and `custom_plans` from
  `pg_prepared_statements`.

Plans are captured after the query runs of each dataset, so caches are warm,
as they are during the measured runs.

## 9. Refresh cost

The three statements of `refresh_analytics_views()`
(`REFRESH MATERIALIZED VIEW CONCURRENTLY` on each view) run as one pgbench
transaction, 1 client, 5 transactions (`-t 5 -r -l`), on each dataset right
after the agreement check and before the query runs, while the data still fills
nearly a whole day.

- Reported: per-call latency, and the per-statement mean.
- Derived: the share of one backend that the refresh keeps busy at the
  default 60-second interval (`ANALYTICS_REFRESH_INTERVAL_MS`), which is mean
  refresh time divided by 60 s.
- The data ends at `T_ref`, so a refresh at time `t` aggregates
  `24 h - (t - T_ref)` of messages rather than a full day. The run records
  `t - T_ref`, and the rows each view aggregated.

## 10. Answer agreement

For `W` of 1 hour and 24 hours, on each dataset, right after the load (the
data ends at `T_ref`, so later the windows that end at `now()` would hold less
data), in one transaction so `now()` is fixed (`agreement.sql`):

1. refresh the three views, which use the transaction's `now()`;
2. run the before and after statements with `start = now() - W` and
   `end = now()`;
3. count the rows that differ.

How rows are compared:

- per-minute results: whole result sets, compared bucket by bucket;
- top-5 results: the count sequences, and the id sets.

Expected differences, named before running:

- the first per-minute bucket: raw counts only the part of that minute inside
  the window, while the view counts the whole minute;
- top-5 ids among tied counts: the raw query has no tie-break, while the view
  query orders ties by id.

Staleness in production is a separate property: an answer can be up to one
refresh interval plus one refresh old. It is not measured; it follows from the
design.

## 11. Validity rules

- The client's 1-minute load average is recorded after each run. A run with a
  load average above 3.5 (of 4 vCPUs) is flagged in the results.
- Runs are rerun only for failed transactions or connection errors, never
  because a number looks wrong.
- No parameter changes after seeing a measured number, except through a dated
  amendment that states the reason.
- A local smoke run (Docker `postgres:17`, a tiny dataset, 2-second runs) and
  the CI job exercise the same scripts end to end. Their numbers are not
  results.

## 12. Not measured

- The HTTP endpoint end to end, the Redis cache in front of these queries,
  RabbitMQ, and the write path.
- Concurrent writes during reads. With live writes the view arm is unchanged
  between refreshes, while the raw arm reads newer rows that are not yet
  all-visible. That may make the raw arm somewhat slower than here.
- Database CPU, and any number from the team's JMeter or load tests.
- Other instance sizes, other PostgreSQL versions, and cold caches.

## 13. Files

| File | Role |
| --- | --- |
| `PROTOCOL.md` | this protocol |
| `seed.sql` | generates one chunk of rows (psql variables) |
| `queries/*.sql` | pgbench scripts, one per case and arm, plus `refresh.sql` |
| `plans.sql`, `agreement.sql` | section 8 and section 10 |
| `run.sh` | runs everything against one cluster and writes `results/` |
| `setup-client.sh` | installs the PostgreSQL 17 client on the client machine |
| `summarize.py` | reads `results/` and writes `results/summary.json` and the tables in `RESULTS.md` |
| `test_summarize.py` | unit tests for `summarize.py` |
| `results/` | raw pgbench output and logs (gzipped), plans, settings, fingerprints |

## Amendments

### 2026-12-13, before any measured run: time box

The cluster has a booked slot and must be deleted by 16:45Z on 2026-12-13.
When dataset `1x` finishes, the `10x` dataset runs only if `now + 10 × (1x
load time) + 55 min` is before 16:20Z. The 1x load time is the sum of its
insert, index, vacuum and view times in `dataset.txt`. The 55 minutes cover
the 40 minutes of query runs plus the agreement, refresh and plan steps. If the
estimate misses that time, `10x` is stopped and reported as not measured. It is
not shortened or run with other parameters.

### 2026-12-13, after the run: per-transaction logs kept outside the repository

The run wrote 136 MB of gzipped per-transaction pgbench logs (`*.log.gz`).
That is too large for this repository, so they are not committed, contrary to
the `results/` row in section 13. `results/SHA256SUMS` lists the checksum of
every file the run wrote, logs included. `results/summary.json` was computed
from the full set before the logs were left out. The measurement itself is
unchanged.

Also recorded: before the measured run started, `setup-client.sh` was fixed to
install pgbench from the `postgresql-17` package, because on Ubuntu
`postgresql-client-17` does not contain it (`19eb816`). The measured run used
that commit with a clean tree.
