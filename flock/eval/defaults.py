"""Defaults and choices `flock eval run` shows in its options.

They live here, apart from `flock.eval.model` and `flock.eval.run`, because click reads them when
`flock.eval.cli` is imported, and those modules import torch and transformers.
"""

from typing import Literal

DEFAULT_BATCH_TOKENS = 32768

# The weights' dtypes `run` loads. Log-softmax always runs in FP32.
Dtype = Literal["bfloat16", "float32"]
# The 4-bit formats a run can score in, as `flock.eval.quant.FORMATS` names them.
Quant = Literal["w4_nvfp4", "w4a4_nvfp4", "w4_flip256"]
# The formats whose weights a run learns from calibration text, so two processes may differ.
LEARNED_QUANTS = ("w4_flip256",)
