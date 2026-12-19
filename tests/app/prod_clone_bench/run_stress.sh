#!/usr/bin/env bash
# One arm of the 100-user stress test, on a fresh copy already at $ROOT/ARM:
#
#   VENV=$ROOT/venv-X run_stress.sh ARM SRC DBPORT APIPORT [stress.py run options...]
#
# Starts PostgreSQL with prod's settings and the API from SRC with prod's defaults for the
# background work (crash marking after 600 s, contract delay 1800 s), adds the bench and stress
# users, picks targets, runs the load and idle phases, prints the verdict and stops both.
set -euo pipefail
arm=${1:?arm}
src=${2:?source tree}
dbport=${3:?db port}
apiport=${4:?api port}
shift 4
ROOT=${ROOT:-/mnt/data/andrew/flock-bench}
export ROOT
here=$(cd "$(dirname "$0")" && pwd)
export VENV=${VENV:-$ROOT/venv-main}
py() { (cd "$here/../../.." && UV_PROJECT_ENVIRONMENT=$ROOT/venv-main uv run --no-sync python "$@"); }
stamp() { echo "[$(date -u '+%F %T') UTC] $arm: $*"; }

stamp pg-start
"$here/bench.sh" pg-start "$arm" "$dbport"
docker exec "flockbench-$arm" psql -qU flock -d flock -c "CREATE EXTENSION IF NOT EXISTS pg_stat_statements" >/dev/null
stamp prepare
py "$here/bench.py" prepare --arm "$arm" --db-port "$dbport"
py "$here/stress.py" targets --db-port "$dbport" --out "$ROOT/stress-targets-$arm.json"
stamp api-start
"$here/bench.sh" api-start "$arm" "$src" "$apiport" "$dbport" FLOCK_CRASH_TIMEOUT=600 FLOCK_CONTRACT_DELAY=1800
docker exec "flockbench-$arm" psql -qU flock -d flock -c "SELECT pg_stat_statements_reset()" >/dev/null
stamp "load and idle"
py "$here/stress.py" run --arm "$arm" --db-port "$dbport" --api-port "$apiport" \
  --targets "$ROOT/stress-targets-$arm.json" "$@"
stamp stop
"$here/bench.sh" api-stop "$arm"
"$here/bench.sh" pg-stop "$arm"
stamp done
