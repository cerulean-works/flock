#!/usr/bin/env bash
# Drives the prod-clone curve benchmark: per-arm database copies, PostgreSQL containers sized
# like prod, and the API run from a source tree the way the Dockerfile runs it.
#
#   bench.sh copy ARM                  copy the read-only template to $ROOT/ARM (root cp -a)
#   bench.sh pg-start ARM PORT         start PostgreSQL on 127.0.0.1:PORT with prod's settings
#   bench.sh pg-stop ARM               stop (and remove) the arm's container
#   bench.sh pg-restart ARM            restart PostgreSQL (empties shared_buffers)
#   bench.sh drop-cache                sync and drop the VM's page cache (privileged container)
#   bench.sh psql ARM [args]           psql in the arm's container as flock
#   bench.sh api-start ARM SRC PORT DBPORT [ENV=VAL ...]   start uvicorn from SRC in the background
#   bench.sh api-stop ARM              stop the arm's API
#
# Everything lives under $ROOT on /mnt/data; nothing uses Docker volumes. Ports bind to
# 127.0.0.1 only.
set -euo pipefail

TEMPLATE=${TEMPLATE:-/mnt/data/andrew/flock-prod-clone}
ROOT=${ROOT:-/mnt/data/andrew/flock-bench}
IMAGE=${IMAGE:-ghcr.io/cerulean-works/flock-postgres:18.7-ts2.32.1}
PGPASS=${PGPASS:-bench}

cmd=${1:?command}
shift

container() { echo "flockbench-$1"; }

wait_ready() {
  local name=$1
  for _ in $(seq 1 600); do
    if docker exec "$name" pg_isready -U flock -d flock -q 2>/dev/null; then return 0; fi
    sleep 1
  done
  echo "PostgreSQL in $name did not become ready" >&2
  docker logs --tail 50 "$name" >&2
  return 1
}

case "$cmd" in
copy)
  arm=${1:?arm}
  dst="$ROOT/$arm"
  if [ -e "$dst" ]; then echo "$dst exists; remove it first" >&2; exit 1; fi
  mkdir -p "$ROOT"
  start=$(date +%s)
  # Root inside the container keeps uid 999 ownership and modes; the template is mounted read-only.
  docker run --rm -v "$TEMPLATE":/src:ro -v "$ROOT":/dst --entrypoint bash "$IMAGE" \
    -c "cp -a /src /dst/$arm"
  echo "copied $TEMPLATE to $dst in $(( $(date +%s) - start )) s"
  ;;
pg-start)
  arm=${1:?arm}
  port=${2:?port}
  name=$(container "$arm")
  # Prod's settings (app/compose.swarm.yaml on origin/main), plus pg_stat_statements tracking.
  docker run -d --name "$name" --shm-size=1g \
    -p "127.0.0.1:$port:5432" \
    -v "$ROOT/$arm":/var/lib/postgresql \
    "$IMAGE" postgres \
    -c shared_preload_libraries=timescaledb,pg_stat_statements \
    -c shared_buffers=8GB \
    -c effective_cache_size=24GB \
    -c work_mem=32MB \
    -c maintenance_work_mem=1GB \
    -c max_connections=256 \
    -c max_worker_processes=32 \
    -c random_page_cost=1.1 \
    -c max_wal_size=16GB \
    -c checkpoint_timeout=15min \
    -c wal_compression=zstd \
    -c log_min_duration_statement=1s \
    -c log_lock_waits=on \
    -c log_temp_files=64MB \
    -c timescaledb.telemetry_level=off \
    >/dev/null
  wait_ready "$name"
  # The copy keeps prod's pg_hba.conf and password: give the flock role a local bench password
  # over the container's socket (trusted locally), so the API on the host can connect.
  docker exec "$name" psql -q -U flock -d flock -c "ALTER ROLE flock PASSWORD '$PGPASS'" >/dev/null
  echo "PostgreSQL for $arm on 127.0.0.1:$port"
  ;;
pg-stop)
  arm=${1:?arm}
  docker stop -t 120 "$(container "$arm")" >/dev/null && docker rm "$(container "$arm")" >/dev/null
  ;;
pg-restart)
  arm=${1:?arm}
  docker restart -t 120 "$(container "$arm")" >/dev/null
  wait_ready "$(container "$arm")"
  ;;
drop-cache)
  sync
  docker run --rm --privileged --entrypoint sh "$IMAGE" -c 'sync; echo 3 > /proc/sys/vm/drop_caches'
  ;;
psql)
  arm=${1:?arm}
  shift
  docker exec -i "$(container "$arm")" psql -U flock -d flock "$@"
  ;;
api-start)
  arm=${1:?arm}
  src=${2:?source tree}
  port=${3:?api port}
  dbport=${4:?db port}
  shift 4
  venv=${VENV:-$ROOT/venv-$arm}
  mkdir -p "$ROOT/files-$arm" "$ROOT/logs"
  log="$ROOT/logs/api-$arm.log"
  # Settings that keep background work from changing the copy during measurements: no crash
  # marking (timeout of ~30 years), no contract migrations, no rollup refresh, no Gravatar.
  # Compaction, purge and column folding have no setting; `prepare` drains them first.
  (
    cd "$src"
    env FLOCK_DATABASE_URL="postgresql://flock:$PGPASS@127.0.0.1:$dbport/flock" \
      FLOCK_FILES_DIR="$ROOT/files-$arm" \
      FLOCK_TIMESCALE=true \
      FLOCK_TIMESCALE_ROLLUPS=false \
      FLOCK_TIMESCALE_MERGE_REFRESH=false \
      FLOCK_CRASH_TIMEOUT=1000000000 \
      FLOCK_CONTRACT_DELAY=1000000000 \
      FLOCK_GRAVATAR=false \
      FLOCK_WEB_URL=http://127.0.0.1:9 \
      PYTHONUNBUFFERED=1 \
      UV_PROJECT_ENVIRONMENT="$venv" \
      "$@" \
      nohup uv run --no-sync uvicorn app.api.app:app --host 127.0.0.1 --port "$port" \
      >>"$log" 2>&1 &
    echo $! >"$ROOT/logs/api-$arm.pid"
  )
  for _ in $(seq 1 900); do
    if curl -fsS "http://127.0.0.1:$port/readyz" >/dev/null 2>&1; then
      echo "API for $arm on 127.0.0.1:$port (log $log)"
      exit 0
    fi
    if ! kill -0 "$(cat "$ROOT/logs/api-$arm.pid")" 2>/dev/null; then
      echo "API exited; see $log" >&2
      tail -30 "$log" >&2
      exit 1
    fi
    sleep 1
  done
  echo "API did not become ready" >&2
  exit 1
  ;;
api-stop)
  arm=${1:?arm}
  pidfile="$ROOT/logs/api-$arm.pid"
  if [ -f "$pidfile" ]; then
    pid=$(cat "$pidfile")
    # uv runs uvicorn as a child: stop the whole group.
    pkill -TERM -P "$pid" 2>/dev/null || true
    kill -TERM "$pid" 2>/dev/null || true
    for _ in $(seq 1 60); do kill -0 "$pid" 2>/dev/null || break; sleep 0.5; done
    rm -f "$pidfile"
  fi
  ;;
*)
  echo "unknown command $cmd" >&2
  exit 2
  ;;
esac
