#!/usr/bin/env bash
# Runs the analytics view benchmark (PROTOCOL.md) against one PostgreSQL cluster.
#
# Usage: run.sh OUT_DIR
#
# Connection comes from the standard libpq variables (PGHOST, PGPORT, PGUSER,
# PGPASSWORD, PGSSLMODE); they are never printed. The rest is configurable for
# smoke runs; the defaults are the protocol's values:
#   ADMIN_DB=defaultdb  DATASETS="1x:500000 10x:5000000"  DAYS=7  SEED=1
#   CHUNK_ROWS=1000000  RUN_SECONDS=30  WARMUP_SECONDS=10  REPEATS=3
#   CLIENT_LEVELS="1 20"  STEP_TIMEOUT=7200
set -euo pipefail

OUT=${1:?usage: run.sh OUT_DIR}
HERE=$(cd "$(dirname "$0")" && pwd)
REPO=$(cd "$HERE/../.." && pwd)
ADMIN_DB=${ADMIN_DB:-defaultdb}
DATASETS=${DATASETS:-"1x:500000 10x:5000000"}
DAYS=${DAYS:-7}
SEED=${SEED:-1}
CHUNK_ROWS=${CHUNK_ROWS:-1000000}
RUN_SECONDS=${RUN_SECONDS:-30}
WARMUP_SECONDS=${WARMUP_SECONDS:-10}
REPEATS=${REPEATS:-3}
CLIENT_LEVELS=${CLIENT_LEVELS:-"1 20"}
STEP_TIMEOUT=${STEP_TIMEOUT:-7200}

# case | before script | after script | window seconds (PROTOCOL.md, section 6)
CASES="per_minute_1h|per_minute.before.sql|per_minute.after.sql|3600
per_minute_24h|per_minute.before.sql|per_minute.after.sql|86400
top_users_24h|top_users.before.sql|top_users.after.sql|86400
top_rooms_24h|top_rooms.before.sql|top_rooms.after.sql|86400
request_1h|request.before.sql|request_1h.after.sql|3600
request_24h|request.before.sql|request_24h.after.sql|86400"

mkdir -p "$OUT"
TMP=$(mktemp -d)
mkdir -p "$TMP/logs"
trap 'rm -rf "$TMP"' EXIT

log() { printf '%s %s\n' "$(date -u +%FT%TZ)" "$*" | tee -a "$OUT/run.log" >&2; }

# Bounds every step; macOS has no timeout(1), so local smoke runs go unbounded.
bounded() { if command -v timeout >/dev/null; then timeout "$STEP_TIMEOUT" "$@"; else "$@"; fi; }

iso() { date -u -d "@$1" +%FT%T+00:00 2>/dev/null || date -u -r "$1" +%FT%T+00:00; }

loadavg() {
  if [ -r /proc/loadavg ]; then cat /proc/loadavg; else sysctl -n vm.loadavg | tr -d '{}' | sed 's/^ *//'; fi
}

sql() { local db=$1; shift; bounded psql -X -q -v ON_ERROR_STOP=1 -d "$db" "$@"; }

environment() {
  {
    echo "started: $(date -u +%FT%TZ)"
    echo "client: $(uname -srm), $(getconf _NPROCESSORS_ONLN) CPUs"
    grep -m1 'model name' /proc/cpuinfo 2>/dev/null || true
    pgbench --version
    psql --version
    echo "commit: $(git -C "$REPO" rev-parse HEAD) dirty=$(git -C "$REPO" status --porcelain | wc -l | tr -d ' ')"
    sql "$ADMIN_DB" -At -c 'SELECT version()'
    echo "parameters: DATASETS=$DATASETS DAYS=$DAYS SEED=$SEED RUN_SECONDS=$RUN_SECONDS" \
      "WARMUP_SECONDS=$WARMUP_SECONDS REPEATS=$REPEATS CLIENT_LEVELS=$CLIENT_LEVELS"
  } > "$OUT/environment.txt"
}

seed_dataset() { # name per_day db dir
  local name=$1 per_day=$2 db=$3 dir=$4 total=$(($2 * DAYS)) t_ref_epoch t_ref chunk lo hi started
  sql "$ADMIN_DB" -c "DROP DATABASE IF EXISTS $db" -c "CREATE DATABASE $db"
  t_ref_epoch=$(date -u +%s)
  t_ref=$(iso "$t_ref_epoch")
  echo "$t_ref_epoch" > "$TMP/$name.t_ref"
  {
    echo "dataset: $name"
    echo "messages_per_day: $per_day"
    echo "days: $DAYS"
    echo "rows: $total"
    echo "seed: $SEED"
    echo "t_ref: $t_ref"
  } > "$dir/dataset.txt"
  log "$name: schema, primary key dropped for the load"
  sql "$db" -f "$REPO/database/schema.sql" -c 'ALTER TABLE messages DROP CONSTRAINT messages_pkey'
  started=$(date +%s)
  chunk=0
  for ((lo = 0; lo < total; lo += CHUNK_ROWS)); do
    hi=$((lo + CHUNK_ROWS < total ? lo + CHUNK_ROWS : total))
    sql "$db" -v seed="$SEED" -v chunk="$chunk" -v lo="$lo" -v hi="$hi" -v total="$total" \
      -v days="$DAYS" -v t_ref="$t_ref" -f "$HERE/seed.sql" > /dev/null
    chunk=$((chunk + 1))
    log "$name: inserted $hi / $total rows"
  done
  echo "insert_seconds: $(($(date +%s) - started))" >> "$dir/dataset.txt"
  started=$(date +%s)
  PGOPTIONS='-c maintenance_work_mem=1GB' sql "$db" -c 'ALTER TABLE messages ADD PRIMARY KEY (message_id)' \
    -f "$REPO/database/indexes.sql"
  echo "index_seconds: $(($(date +%s) - started))" >> "$dir/dataset.txt"
  started=$(date +%s)
  sql "$db" -c 'VACUUM (ANALYZE) messages'
  echo "vacuum_seconds: $(($(date +%s) - started))" >> "$dir/dataset.txt"
  started=$(date +%s)
  sql "$db" -f "$REPO/database/materialized_views.sql"
  echo "views_seconds: $(($(date +%s) - started))" >> "$dir/dataset.txt"
  echo "views_built_at: $(date -u +%FT%TZ)" >> "$dir/dataset.txt"
  log "$name: loaded and indexed"
  sql "$db" -c "
    SELECT count(*) AS rows, count(DISTINCT user_id) AS users, count(DISTINCT room_id) AS rooms,
           sum(hashtext(user_id)::bigint) AS user_hash_sum, min(created_at), max(created_at),
           count(*) FILTER (WHERE created_at >= '$t_ref'::timestamptz - interval '24 hours') AS rows_24h,
           count(*) FILTER (WHERE created_at >= '$t_ref'::timestamptz - interval '1 hour') AS rows_1h
    FROM messages" \
    -c "SELECT 'mv_top_users' AS view, count(*) FROM mv_top_users
        UNION ALL SELECT 'mv_top_rooms', count(*) FROM mv_top_rooms
        UNION ALL SELECT 'mv_messages_per_minute', count(*) FROM mv_messages_per_minute" \
    -c "SELECT relname, pg_size_pretty(pg_total_relation_size(oid)) AS total_size
        FROM pg_class WHERE relname IN ('messages', 'mv_top_users', 'mv_top_rooms', 'mv_messages_per_minute')
        ORDER BY relname" > "$dir/fingerprint.txt"
  sql "$db" -c 'SHOW ALL' > "$dir/settings.txt"
}

# One pgbench run; a run with errors is moved to runs/failed and rerun once.
pgbench_run() { # db dir name script clients seconds w_start w_end
  local db=$1 dir=$2 name=$3 script=$4 clients=$5 seconds=$6 w_start=$7 w_end=$8 attempt rc threads
  threads=$((clients < 4 ? clients : 4))
  for attempt in 1 2; do
    rm -f "$TMP/logs/$name".*
    rc=0
    bounded pgbench -n -M prepared -c "$clients" -j "$threads" -T "$seconds" -r -l \
      --log-prefix="$TMP/logs/$name" -D w_start="$w_start" -D w_end="$w_end" -D room_id=1 -D user_id=1 \
      -D top_n=5 -D limit_n=1000 -f "$HERE/queries/$script" "$db" < /dev/null > "$dir/$name.out" 2>&1 || rc=$?
    cat "$TMP/logs/$name".* 2>/dev/null | gzip > "$dir/$name.log.gz"
    loadavg > "$dir/$name.loadavg"
    if [ "$rc" -eq 0 ] && grep -q '^number of failed transactions: 0 ' "$dir/$name.out"; then
      return 0
    fi
    log "$name: attempt $attempt failed (exit $rc)"
    mkdir -p "$dir/failed"
    for f in "$dir/$name".*; do mv "$f" "$dir/failed/$(basename "$f").attempt$attempt"; done
  done
  log "$name: failed twice, reported as failed"
}

run_cases() { # name db dir
  local name=$1 db=$2 dir=$3 t_ref_epoch clients repeat line case before after window arms arm script w_start w_end
  t_ref_epoch=$(cat "$TMP/$name.t_ref")
  w_end=$(iso "$t_ref_epoch")
  for clients in $CLIENT_LEVELS; do
    for ((repeat = 1; repeat <= REPEATS; repeat++)); do
      arms="before after"
      [ $((repeat % 2)) -eq 0 ] && arms="after before"
      while IFS='|' read -r case before after window; do
        w_start=$(iso $((t_ref_epoch - window)))
        for arm in $arms; do
          script=$before
          [ "$arm" = after ] && script=$after
          if [ "$repeat" -eq 1 ]; then
            pgbench_run "$db" "$TMP" "${case}__${arm}__c${clients}__warmup" "$script" "$clients" \
              "$WARMUP_SECONDS" "$w_start" "$w_end"
          fi
          pgbench_run "$db" "$dir/runs" "${case}__${arm}__c${clients}__r${repeat}" "$script" "$clients" \
            "$RUN_SECONDS" "$w_start" "$w_end"
        done
      done <<< "$CASES"
      log "$name: clients=$clients repeat=$repeat done"
    done
  done
}

record_plans() { # name db dir
  local name=$1 db=$2 dir=$3 t_ref_epoch w_end
  t_ref_epoch=$(cat "$TMP/$name.t_ref")
  w_end=$(iso "$t_ref_epoch")
  python3 "$HERE/plans.py" "$(iso $((t_ref_epoch - 3600)))" "$w_end" \
    "per_minute_1h:before:$HERE/queries/per_minute.before.sql" \
    "per_minute_1h:after:$HERE/queries/per_minute.after.sql" \
    "request_1h:before:$HERE/queries/request.before.sql" \
    "request_1h:after:$HERE/queries/request_1h.after.sql" > "$TMP/plans_1h.sql"
  python3 "$HERE/plans.py" "$(iso $((t_ref_epoch - 86400)))" "$w_end" \
    "per_minute_24h:before:$HERE/queries/per_minute.before.sql" \
    "per_minute_24h:after:$HERE/queries/per_minute.after.sql" \
    "top_users_24h:before:$HERE/queries/top_users.before.sql" \
    "top_users_24h:after:$HERE/queries/top_users.after.sql" \
    "top_rooms_24h:before:$HERE/queries/top_rooms.before.sql" \
    "top_rooms_24h:after:$HERE/queries/top_rooms.after.sql" \
    "request_24h:before:$HERE/queries/request.before.sql" \
    "request_24h:after:$HERE/queries/request_24h.after.sql" > "$TMP/plans_24h.sql"
  sql "$db" -f "$TMP/plans_1h.sql" > "$dir/plans_1h.txt"
  sql "$db" -f "$TMP/plans_24h.sql" > "$dir/plans_24h.txt"
  log "$name: plans recorded"
}

record_refresh() { # name db dir
  local name=$1 db=$2 dir=$3 t_ref_epoch
  t_ref_epoch=$(cat "$TMP/$name.t_ref")
  mkdir -p "$dir/refresh"
  echo "seconds_since_t_ref: $(($(date -u +%s) - t_ref_epoch))" > "$dir/refresh/context.txt"
  sql "$db" -At -c "SELECT 'rows aggregated by a refresh now: ' || count(*) FROM messages
                    WHERE created_at >= now() - interval '24 hours'" >> "$dir/refresh/context.txt"
  rm -f "$TMP/logs/refresh".*
  bounded pgbench -n -M simple -c 1 -j 1 -t 5 -r -l --log-prefix="$TMP/logs/refresh" \
    -f "$HERE/queries/refresh.sql" "$db" < /dev/null > "$dir/refresh/refresh__after__c1__r1.out" 2>&1
  cat "$TMP/logs/refresh".* | gzip > "$dir/refresh/refresh__after__c1__r1.log.gz"
  loadavg > "$dir/refresh/refresh__after__c1__r1.loadavg"
  log "$name: refresh cost recorded"
}

environment
for spec in $DATASETS; do
  name=${spec%%:*}
  per_day=${spec#*:}
  db=chatflow_$name
  dir=$OUT/$name
  mkdir -p "$dir/runs"
  log "$name: seeding $((per_day * DAYS)) rows"
  seed_dataset "$name" "$per_day" "$db" "$dir"
  # Agreement and refresh run first, while the data still fills the windows that end at now().
  sql "$db" -f "$HERE/agreement.sql" > "$dir/agreement.txt"
  log "$name: agreement recorded"
  record_refresh "$name" "$db" "$dir"
  run_cases "$name" "$db" "$dir"
  record_plans "$name" "$db" "$dir"
done
echo "finished: $(date -u +%FT%TZ)" >> "$OUT/environment.txt"
log "all datasets done"
