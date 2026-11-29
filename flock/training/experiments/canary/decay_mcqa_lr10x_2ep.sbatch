#!/bin/bash
# Decay canary-11w4 for two epochs over the MCQA mix at 10x the LR (decay_mcqa_lr10x_2ep.py) on 4 GB200 GPUs.
#
# Submit from the repository root (logs need their folder first):
#   mkdir -p /work/u4982363/canary/11w4-mcqa-lr10x-2ep/logs
#   sbatch flock/training/experiments/canary/decay_mcqa_lr10x_2ep.sbatch
#
# The run takes about 20 min with compilation. It starts from the main run's final checkpoint,
# or resumes from its own checkpoint if one exists. `--requeue` restarts the job if Slurm loses
# the node, and a failed launch is retried in the allocation. Once training finishes it writes
# DONE in the output directory, and later starts exit at once.
#SBATCH --job-name=canary-11w4-mcqa-lr10x-2ep
#SBATCH --account=ACD115198
#SBATCH --partition=gb200_72gpu
#SBATCH --nodes=1
#SBATCH --ntasks-per-node=1
#SBATCH --gpus-per-node=4
#SBATCH --cpus-per-task=136
#SBATCH --mem=0
#SBATCH --time=2:00:00
#SBATCH --requeue
#SBATCH --open-mode=append
#SBATCH --output=/work/u4982363/canary/11w4-mcqa-lr10x-2ep/logs/%x-%j.out
set -euo pipefail

OUTPUT_DIR=/work/u4982363/canary/11w4-mcqa-lr10x-2ep
REPO=/home/u4982363/experiments/canary/11w4-code
# The main run's GB200 environment and venv; W&B files go to this run's folder.
ENV_SH=$REPO/flock/training/experiments/canary/train_llama32.env.sh
GPUS_PER_NODE=4
MAX_ATTEMPTS=3

echo "$(date '+%F %T %Z') job $SLURM_JOB_ID restart ${SLURM_RESTART_COUNT:-0} on $SLURM_JOB_NODELIST"
if [[ -e $OUTPUT_DIR/DONE ]]; then
    echo "Training already finished ($OUTPUT_DIR/DONE)"
    exit 0
fi

source "$ENV_SH"
export WANDB_DIR=$OUTPUT_DIR/wandb
mkdir -p "$OUTPUT_DIR/logs" "$WANDB_DIR" "$FLASH_ATTENTION_CUTE_DSL_CACHE_DIR"
# Build or check the aarch64 venv once, on this node, before every rank imports it.
(cd "$REPO" && uv sync --all-packages --locked)

PORT=29513

for attempt in $(seq 1 "$MAX_ATTEMPTS"); do
    echo "$(date '+%F %T %Z') launch attempt $attempt of $MAX_ATTEMPTS"
    status=0
    # --propagate=NONE: do not copy the submitting shell's soft 2048-process limit.
    # --cpus-per-task: srun does not inherit it from sbatch. --cpu-bind=none: let the ranks and loader workers use all of the node's CPUs.
    srun --propagate=NONE --cpu-bind=none --cpus-per-task="$SLURM_CPUS_PER_TASK" --kill-on-bad-exit=1 \
        --nodes=1 --ntasks=1 --ntasks-per-node=1 \
        bash -c "
source '$ENV_SH'
export WANDB_DIR='$WANDB_DIR'
cd '$REPO'
exec python -m torch.distributed.run --nnodes=1 --nproc-per-node=$GPUS_PER_NODE \
    --master-addr=127.0.0.1 --master-port=$PORT \
    -m flock.training.experiments.canary.decay_mcqa_lr10x_2ep" || status=$?
    if [[ -e $OUTPUT_DIR/DONE ]]; then
        echo "$(date '+%F %T %Z') training finished"
        exit 0
    fi
    echo "$(date '+%F %T %Z') launch exited with status $status before DONE"
    sleep 30
done
exit 1
