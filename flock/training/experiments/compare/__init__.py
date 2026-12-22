"""Compare training data: one config of arms, sizes and seeds in, one row per arm in a results table out.

An experiment outside the shared training core. Run its stages with `python -m flock.training.experiments.compare`.
"""

from .config import (
    ArmConfig,
    BenchConfig,
    CompareConfig,
    SampleConfig,
    SizeConfig,
    SourceConfig,
    StartConfig,
    StartSave,
)
from .plan import ArmPlan, Cell, Plan, Save, plan

__all__ = [
    "ArmConfig",
    "ArmPlan",
    "BenchConfig",
    "Cell",
    "CompareConfig",
    "Plan",
    "SampleConfig",
    "Save",
    "SizeConfig",
    "SourceConfig",
    "StartConfig",
    "StartSave",
    "plan",
]
