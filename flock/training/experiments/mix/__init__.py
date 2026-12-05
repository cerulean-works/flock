"""Train on a mix of pinned Lance datasets: read at random (`MixConfig`) or streamed by fragment from object storage (`MixStreamConfig`).

An experiment outside the shared training core. Import from `flock.training.experiments.mix`.
"""

from .labels import LabelMask, LabelRule, drop_rows
from .manifest import ManifestSource, MixManifest
from .recipe import MixConfig, MixDataset, MixSource, open_mix
from .streaming import MixStream, MixStreamConfig, open_stream
from .trainer import StreamTrainer

__all__ = [
    "LabelMask",
    "LabelRule",
    "ManifestSource",
    "MixConfig",
    "MixDataset",
    "MixManifest",
    "MixSource",
    "MixStream",
    "MixStreamConfig",
    "StreamTrainer",
    "drop_rows",
    "open_mix",
    "open_stream",
]
