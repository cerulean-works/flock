"""Defaults and choices `flock eval run` shows in its options.

They live here, apart from `flock.eval.model` and `flock.eval.run`, because click reads them when
`flock.eval.cli` is imported, and those modules import torch and transformers.
"""

from typing import Literal

DEFAULT_BATCH_TOKENS = 32768

# The weights' dtypes `run` loads. Log-softmax always runs in FP32.
Dtype = Literal["bfloat16", "float32"]
