"""Emulate low-precision training: a run's decoder linears compute their GEMMs in FP8 or FP4 formats, rounded in PyTorch, to measure what the precision costs in quality before any native kernel exists.

An experiment outside the shared training core, off unless an arm of a comparison names a `precision`.
"""

from .formats import fp8_tiles, mxfp8, mxfp8_blocks, nvfp4, round_e2m1, round_e4m3
from .linear import PrecisionConfig, QuantizedLinear, quantize_linears

__all__ = [
    "PrecisionConfig",
    "QuantizedLinear",
    "fp8_tiles",
    "mxfp8",
    "mxfp8_blocks",
    "nvfp4",
    "quantize_linears",
    "round_e2m1",
    "round_e4m3",
]
