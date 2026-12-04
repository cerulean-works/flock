"""Train on a mix of pinned Lance datasets: read at random (`MixConfig`) or streamed by fragment from object storage (`MixStreamConfig`).

An experiment outside the shared training core. Import from `flock.training.experiments.mix`.
"""

from .recipe import MixConfig, MixDataset, MixSource, open_mix
from .streaming import MixStream, MixStreamConfig, open_stream
from .trainer import StreamTrainer

__all__ = [
    "MixConfig",
    "MixDataset",
    "MixSource",
    "MixStream",
    "MixStreamConfig",
    "StreamTrainer",
    "open_mix",
    "open_stream",
]
