#!/usr/bin/env bash
# One arm of the prod-clone curve benchmark, end to end:
#
#   run_arm.sh ARM SRC DBPORT APIPORT [active|paused|-] [steps...]
#
# ARM names the copy ($ROOT/ARM) and the result files; SRC is the source tree whose API is
# measured (VENV=its uv environment); the fifth argument sets meta.curve_storage before the
# API first starts (- leaves it). Steps default to all of them, in this order:
#   copy start prepare drain reads-prod conc-prod reads-nocache conc-nocache parity ingest sizes stop
set -euo pipefail

arm=${1:?arm}
src=${2:?source tree}
dbport=${3:?db port}
apiport=${4:?api port}
storage=${5:--}
shift 5 || true
steps=("$@")
[ ${#steps[@]} -gt 0 ] || steps=(copy start prepare drain reads-prod conc-prod reads-nocache conc-nocache parity ingest sizes stop)

ROOT=${ROOT:-/mnt/data/andrew/flock-bench}
export ROOT
here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$here/../../.." && pwd)
export VENV=${VENV:-$ROOT/venv-main}
results="$ROOT/results"
mkdir -p "$results" "$ROOT/logs"
COLD=${COLD:-3}
WARM=${WARM:-10}
CONC_SECONDS=${CONC_SECONDS:-90}
INGEST_RUNS=${INGEST_RUNS:-32}
INGEST_LINES=${INGEST_LINES:-15}
INGEST_REQUESTS=${INGEST_REQUESTS:-40}

b() { (cd "$repo" && UV_PROJECT_ENVIRONMENT="$VENV" uv run --no-sync python "$here/bench.py" "$@"); }
sh() { "$here/bench.sh" "$@"; }
stamp() { echo "[$(date '+%F %T')] $arm: $*"; }

for step in "${steps[@]}"; do
  stamp "$step"
  case "$step" in
  copy) sh copy "$arm" ;;
  start) sh pg-start "$arm" "$dbport" ;;
  prepare)
    if [ "$storage" = "-" ]; then b prepare --arm "$arm" --db-port "$dbport"
    else b prepare --arm "$arm" --db-port "$dbport" --curve-storage "$storage"; fi
    b sizes --arm "$arm" --db-port "$dbport" --label initial --out "$results/sizes.jsonl"
    ;;
  drain)
    # The first start applies this release's migrations, and its work loop compacts, purges
    # and folds whatever the copy had pending; measurements start once that is done.
    sh api-start "$arm" "$src" "$apiport" "$dbport"
    b drain --arm "$arm" --db-port "$dbport"
    sh api-stop "$arm"
    ;;
  targets) b targets --arm "$arm" --db-port "$dbport" ;;
  reads-prod)
    b reads --arm "$arm" --db-port "$dbport" --api-port "$apiport" --src "$src" --mode prod \
      --cold-rounds "$COLD" --warm-reps "$WARM" --out "$results/reads.jsonl"
    ;;
  conc-prod)
    b concurrency --arm "$arm" --db-port "$dbport" --api-port "$apiport" --mode prod \
      --seconds "$CONC_SECONDS" --out "$results/concurrency.jsonl"
    ;;
  reads-nocache)
    b reads --arm "$arm" --db-port "$dbport" --api-port "$apiport" --src "$src" --mode nocache \
      --cold-rounds "$COLD" --warm-reps "$WARM" --api-env FLOCK_SAMPLED_CACHE_MB=0 \
      --out "$results/reads.jsonl"
    ;;
  conc-nocache)
    b concurrency --arm "$arm" --db-port "$dbport" --api-port "$apiport" --mode nocache \
      --seconds "$CONC_SECONDS" --out "$results/concurrency.jsonl"
    ;;
  parity)
    sh api-stop "$arm"
    sh api-start "$arm" "$src" "$apiport" "$dbport" FLOCK_SAMPLED_CACHE_MB=0
    b parity-dump --arm "$arm" --db-port "$dbport" --api-port "$apiport" ;;
  ingest)
    sh api-stop "$arm"
    sh api-start "$arm" "$src" "$apiport" "$dbport"
    b ingest --arm "$arm" --db-port "$dbport" --api-port "$apiport" --runs "$INGEST_RUNS" \
      --lines "$INGEST_LINES" --requests "$INGEST_REQUESTS" --out "$results/ingest.jsonl"
    ;;
  sizes) b sizes --arm "$arm" --db-port "$dbport" --label final --out "$results/sizes.jsonl" ;;
  stop)
    sh api-stop "$arm"
    sh pg-stop "$arm"
    ;;
  *) echo "unknown step $step" >&2; exit 2 ;;
  esac
done
stamp done
