"""4-bit block-scaled formats of Blackwell's FP4 tensor cores, emulated in PyTorch, so a model can be scored as such a GEMM would run it."""

import logging
from dataclasses import dataclass
from typing import NamedTuple

import torch
from torch import nn
from transformers import PreTrainedModel

from flock.eval.model import ScoringModel

logger = logging.getLogger(__name__)

# The element grids as magnitudes: NVFP4's E2M1, and E0M3, the uniform grid Blackwell's
# block-scaled MMAs also accept (arXiv 2611.18769, sections 2.1 and 2.3).
E2M1 = (0.0, 0.5, 1.0, 1.5, 2.0, 3.0, 4.0, 6.0)
E0M3 = (0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0)


class Quantized(NamedTuple):
    """A tensor in a block-scaled 4-bit format: `values`, each a grid value times its block's scale (FP32, and exact in BF16), and the FP32 tensor `scale` they are multiplied by, one per tensor or one per row."""

    values: torch.Tensor
    scale: torch.Tensor


def quantize(
    x: torch.Tensor, grid: tuple[float, ...], *, per_row: bool = False, four_over_six: bool = False
) -> Quantized:
    """
    Quantizes `x` along its last dimension as NVFP4 does (NVIDIA's recipe, arXiv 2611.18769 appendix A.2): one FP32 tensor scale `amax / (6 * 448)`, blocks of 16 elements with a scale `max|v| / top` clipped to `[2^-9, 448]` and rounded to E4M3, and each element rounded to the nearest grid value, saturating at `top`, the grid's largest. A tie goes to the even code, as the hardware's round-to-nearest-even conversion does.

    Args:
        x (`torch.Tensor`):
            The values, any float dtype, with a last dimension that is a multiple of 16.
        grid (`tuple[float, ...]`):
            The element grid's magnitudes, ascending from 0: [`E2M1`] or [`E0M3`].
        per_row (`bool`, *optional*, defaults to `False`):
            One tensor scale per row (each token's activations) rather than one for the whole tensor, so no row's values depend on another's.
        four_over_six (`bool`, *optional*, defaults to `False`):
            FourOverSix (Cook et al., 2025): each block also tries the scale `max|v| / 4` and keeps it where its squared error is strictly lower. For [`E2M1`] only.

    Raises:
        `ValueError`: if the last dimension isn't a multiple of 16, or `four_over_six` is set with a grid other than [`E2M1`].
    """
    if x.shape[-1] % 16:
        raise ValueError(f"the last dimension must be a multiple of 16, got {x.shape[-1]}")
    if four_over_six and grid != E2M1:
        raise ValueError("FourOverSix maps a block's maximum to E2M1's 4 or 6; use it with E2M1")

    # The tensor scale maps the largest magnitude to 6 x 448, E2M1's top times E4M3's, for both
    # grids (the paper shares it between them). An all-zero tensor or row keeps the scale 1.
    x = x.float()
    amax = x.abs().amax(dim=-1, keepdim=True) if per_row else x.abs().amax()
    scale = torch.where(amax > 0, amax / (6 * 448), 1.0)
    blocks = (x / scale).unflatten(-1, (-1, 16))
    peak = blocks.abs().amax(dim=-1, keepdim=True)

    levels = torch.tensor(grid, device=x.device)
    # `bucketize` puts a magnitude on a midpoint into the level below it; that tie goes to the
    # even code instead, which is the level above when the one below is odd.
    midpoints = (levels[1:] + levels[:-1]) / 2
    candidates = []
    for top in (grid[-1], 4.0) if four_over_six else (grid[-1],):
        block_scale = (peak / top).clamp(2**-9, 448).to(torch.float8_e4m3fn).float()
        magnitude = blocks.abs() / block_scale
        code = torch.bucketize(magnitude, midpoints)
        tie = (code < len(grid) - 1) & (magnitude == midpoints[code.clamp(max=len(grid) - 2)])
        code = torch.where(tie & (code % 2 == 1), code + 1, code)
        values = blocks.sign() * levels[code] * block_scale
        candidates.append((values, (values - blocks).square().sum(dim=-1, keepdim=True)))
    # FourOverSix takes the second scale only where its error is strictly lower.
    best, error = candidates[0]
    for values, other in candidates[1:]:
        best = torch.where(other < error, values, best)

    return Quantized(best.flatten(-2), scale)


class QuantizedLinear(nn.Module):
    """
    A linear layer, without bias, whose weight is 4-bit block-scaled and, with `activations`, whose input is too, one tensor scale per token in NVFP4. It multiplies the 4-bit values, exact in BF16, accumulates in FP32 and only then applies the tensor scales and rounds to the input's dtype, as a block-scaled FP4 GEMM does.

    Args:
        weight (`Quantized`):
            The quantized weight, `[out_features, in_features]`, with one tensor scale.
        activations (`bool`):
            Whether the input is quantized too (W4A4); otherwise it is used as it comes (W4A16).
    """

    values: torch.Tensor
    scale: torch.Tensor

    def __init__(self, weight: Quantized, activations: bool) -> None:
        super().__init__()
        # Detached: values quantized from a trained weight would otherwise carry its gradient and
        # send scoring down the slow FP32 multiply below.
        self.register_buffer("values", weight.values.detach().to(torch.bfloat16))
        self.register_buffer("scale", weight.scale.detach().float())
        self.activations = activations

    def forward(self, x: torch.Tensor) -> torch.Tensor:  # ty: ignore[invalid-mutable-override]
        rows = x.reshape(-1, x.shape[-1])
        scale = self.scale
        if self.activations:
            rows, row_scale = quantize(rows, E2M1, per_row=True)
            scale = scale * row_scale
        # CUDA's matmul returns its FP32 sums unrounded. It has no backward, so calibration (whose
        # weights need a gradient) and the CPU multiply in FP32, where products of these values
        # are exact: both round the same way once.
        if rows.is_cuda and not self.values.requires_grad:
            out = torch.mm(rows.to(torch.bfloat16), self.values.T, out_dtype=torch.float32)
        else:
            out = rows.float() @ self.values.float().T
        return (out * scale).to(x.dtype).reshape(*x.shape[:-1], -1)


@dataclass(frozen=True, slots=True)
class Format:
    """
    A named way to quantize a model's linear layers: its name joins every task and suite name a run scores, so its numbers are never compared with an unquantized model's.

    Args:
        name (`str`):
            The registry name, for example `w4_nvfp4`.
        activations (`bool`):
            Whether each linear layer's input is quantized too (W4A4), in NVFP4.
        tile_rows (`int`, *optional*):
            With a value, each weight tile of `tile_rows` output channels by 64 input channels is E2M1 with FourOverSix or E0M3, as a map learned against the unquantized model chooses (see [`~eval.flips.learn_flips`]). Without, every weight is plain NVFP4.
    """

    name: str
    activations: bool
    tile_rows: int | None = None


# 256 x 64 is the tile a GB200 (SM100) runs at NVFP4's speed, 1.7 percent more GEMM time against
# 374 percent at 16 x 64 (arXiv 2611.18769, figure 3b).
FORMATS = {
    fmt.name: fmt
    for fmt in (
        Format("w4_nvfp4", activations=False),
        Format("w4a4_nvfp4", activations=True),
        Format("w4_flip256", activations=False, tile_rows=256),
    )
}


def quantize_model(model: ScoringModel, fmt: Format) -> None:
    """
    Replaces every linear layer of `model`'s network but its output head with a [`QuantizedLinear`] in `fmt`, in place: embeddings, norms, attention and the head stay as they are, as in the paper's setup (arXiv 2611.18769 appendix A.1).

    Args:
        model (`ScoringModel`):
            A Hugging Face causal LM, on its device.
        fmt (`Format`):
            The format.

    Raises:
        `TypeError`: if the network is a Flock model.
        `ValueError`: if the network has no linear layer but its head, holds a weight matrix outside its linear layers and embeddings (a Mixture-of-Experts block's fused experts), or a linear layer has a bias or an input size that isn't a multiple of 64.
    """
    network = model.model
    if not isinstance(network, PreTrainedModel):
        raise TypeError(f"{model.name}: only a Hugging Face model can be quantized; export it")
    head = network.get_output_embeddings()
    layers = {
        name: module
        for name, module in network.named_modules()
        if isinstance(module, nn.Linear) and module is not head
    }
    if not layers:
        raise ValueError(f"{model.name} has no linear layer to quantize")
    # A matrix outside the linear layers, such as a Mixture-of-Experts block's fused experts,
    # would multiply in BF16 under 4-bit names.
    kept = {id(network.get_input_embeddings().weight), id(head.weight)}
    kept |= {id(layer.weight) for layer in layers.values()}
    other = [n for n, p in network.named_parameters() if p.dim() > 1 and id(p) not in kept]
    if other:
        raise ValueError(f"{model.name}: {other[0]} is a weight matrix outside a linear layer")
    for name, layer in layers.items():
        if layer.bias is not None:
            raise ValueError(f"{name} has a bias, which the 4-bit GEMM doesn't add")
        # A whole number of 64-wide MMA operands per row, so every tile is a full one.
        if layer.in_features % 64:
            raise ValueError(f"{name}: {layer.in_features} inputs isn't a multiple of 64")

    if fmt.tile_rows is None:
        weights = {name: quantize(layer.weight, E2M1) for name, layer in layers.items()}
    else:
        # Imported here: only this format reads calibration text and runs a backward pass.
        from flock.eval.flips import learn_flips

        weights = learn_flips(model, layers, fmt.tile_rows)

    for name, layer in layers.items():
        parent, _, child = name.rpartition(".")
        quantized = QuantizedLinear(weights[name], fmt.activations)
        setattr(network.get_submodule(parent), child, quantized)
    logger.info(f"{model.name}: quantized {len(layers)} linear layers to {fmt.name}")
