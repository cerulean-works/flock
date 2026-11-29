"""Decay canary-11w4 for two epochs over the MCQA mix at 10x `decay_mcqa.py`'s rates.

The same continuation as `decay_mcqa.py`, from the main run's final checkpoint, with two
changes: Muon and AdamW start at 10x that run's rates (2.1213e-4 and 1.0607e-4), and the run
makes two passes, the second reshuffled with seed 43. The 1-sqrt decay to zero spans both.
Launch with `decay_mcqa_lr10x_2ep.sbatch`.
"""

from pathlib import Path

from flock.training.experiments.canary.decay_mcqa import DecayRun, main

# Two epochs: the packed batches the busiest rank needs, measured by `count_pass_batches` with
# `epochs=2`. Ranks 0-3 need 662, 661, 660 and 663 batches; ranks 0 and 2 reach their second
# epoch in step 330, ranks 1 and 3 in step 332.
LR10X_2EP = DecayRun(
    name="canary-11w4-mcqa-lr10x-2ep",
    output_dir=Path("/work/u4982363/canary/11w4-mcqa-lr10x-2ep"),
    steps=663,
    epochs=2,
    lr_scale=10.0,
)

if __name__ == "__main__":
    main(LR10X_2EP)
