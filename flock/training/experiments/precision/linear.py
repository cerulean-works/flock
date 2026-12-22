from typing import Any, Literal, Self

import torch
from pydantic import BaseModel, ConfigDict, Field, model_validator
from torch import Tensor, nn
from torch.nn import functional as F

from flock.training.core.models import Llama32
from flock.training.experiments.precision.formats import fp8_tiles, mxfp8, nvfp4

Format = Literal["mxfp8", "fp8_tiles", "nvfp4", "nvfp4_recipe"]


class PrecisionConfig(BaseModel):
    """The low-precision GEMMs of a run's decoder linears, emulated: no setting at all is BF16.

    Formats:
        - `mxfp8`: the forward GEMM's operands in MXFP8 (E4M3, blocks of 32, power-of-two scales rounded up; Mishra et al., 2506.08027).
        - `fp8_tiles`: the forward GEMM's operands in E4M3 with FP32 scales per 1 x 128 activation tile and 128 x 128 weight block, the scaled partial sums of each 128-wide block added in FP32 (DeepSeek-V3, 2412.19437).
        - `nvfp4`: the forward GEMM's operands in NVFP4, 1 x 16 blocks (NVIDIA, 2509.25149).
        - `nvfp4_recipe`: NVIDIA's NVFP4 training recipe: all three GEMMs in NVFP4, weights in 16 x 16 blocks, gradients rounded stochastically, a random Hadamard transform of size 16 on the weight-gradient GEMM's inputs.

    The three forward-only formats pass the gradient straight through the rounding (Bengio et al., 1308.3432): the backward GEMMs run in BF16 on the quantized operands.

    Args:
        format (`str`): One of the formats above.
        bf16_after (`float`, *optional*): Fraction of the run's updates after which the forward GEMMs run in BF16; `nvfp4_recipe`'s backward stays in NVFP4, since NVIDIA found switching the forward is what recovers the loss.
        bf16_last_layers (`int`, *optional*, defaults to `0`): Decoder blocks at the end of the model whose linears stay in BF16 (the recipe keeps about 15 percent of the linears so, and `nvfp4_recipe` needs at least one).
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    format: Format
    bf16_after: float | None = Field(default=None, gt=0, lt=1)
    bf16_last_layers: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def _check(self) -> Self:
        # NVIDIA report divergence with every linear in FP4: the recipe keeps some blocks in BF16.
        if self.format == "nvfp4_recipe" and self.bf16_last_layers == 0:
            raise ValueError("nvfp4_recipe keeps its last blocks in BF16: set bf16_last_layers")
        return self


def _matmul(a: Tensor, b: Tensor) -> Tensor:
    """Multiply (batches of) matrices of BF16-exact values with FP32 accumulation and an FP32 result, as a tensor core does after its block scales."""
    with torch.autocast(a.device.type, enabled=False):
        if a.is_cuda:
            gemm = torch.bmm if a.ndim == 3 else torch.mm
            return gemm(a.bfloat16(), b.bfloat16(), out_dtype=torch.float32)
        # CPU (the tests): products of BF16 values are exact in FP32.
        return a.bfloat16().float() @ b.bfloat16().float()


class _QuantizedMatmul(torch.autograd.Function):
    """`x @ weight.T` with the format's quantized GEMMs, and its gradients."""

    @staticmethod
    def forward(
        ctx: Any,
        x: Tensor,
        weight: Tensor,
        form: Format,
        quantized_forward: bool,
        rotation: Tensor | None,
    ) -> Tensor:
        inputs, w = x.detach().flatten(0, -2), weight.detach()
        if form == "mxfp8":
            x_values, w_values = mxfp8(inputs), mxfp8(w)
            out = _matmul(x_values, w_values.T)
        elif form == "nvfp4":
            x_values, x_decode = nvfp4(inputs)
            w_values, w_decode = nvfp4(w)
            # The per-tensor decode scales apply to the GEMM's output, as on the tensor core.
            out = _matmul(x_values, w_values.T) * (x_decode * w_decode)
            x_values, w_values = x_values * x_decode, w_values * w_decode
        elif form == "fp8_tiles":
            x_values, x_scale = fp8_tiles(inputs, 1, 128)
            w_values, w_scale = fp8_tiles(w, 128, 128)
            # One partial GEMM per 128-wide block of the inner dimension, scaled and added in FP32:
            # [blocks, tokens, 128] @ [blocks, 128, outputs].
            partial = _matmul(
                x_values.unflatten(1, (-1, 128)).transpose(0, 1),
                w_values.unflatten(1, (-1, 128)).permute(1, 2, 0),
            )
            w_scale = w_scale.repeat_interleave(128, 0)
            out = (partial * x_scale.T[:, :, None] * w_scale.T[:, None, :]).sum(0)
            x_values = x_values * x_scale.repeat_interleave(128, 1)
            w_values = w_values * w_scale.repeat_interleave(128, 1)
        else:
            w_values, w_decode = nvfp4(w, square=True)
            if quantized_forward:
                x_values, x_decode = nvfp4(inputs)
                out = _matmul(x_values, w_values.T) * (x_decode * w_decode)
            else:
                out = _matmul(inputs, w.T)
            # The weight gradient quantizes the inputs again along the token dimension.
            x_values = inputs
            ctx.w_decode = w_decode
        if form != "nvfp4_recipe":
            # The backward GEMMs run in BF16, so the activations are kept at that width.
            x_values = x_values.bfloat16()
        ctx.form, ctx.rotation = form, rotation
        ctx.save_for_backward(x_values, w_values)
        # The output takes the dtype a plain linear layer would give under the same autocast.
        device = x.device.type
        dtype = torch.get_autocast_dtype(device) if torch.is_autocast_enabled(device) else x.dtype
        return out.to(dtype).unflatten(0, x.shape[:-1])

    @staticmethod
    def backward(ctx: Any, *grads: Tensor) -> tuple[Tensor | None, ...]:
        (grad,) = grads
        x_values, w_values = ctx.saved_tensors
        grad_out = grad.flatten(0, -2)
        if ctx.form != "nvfp4_recipe":
            # Straight through the rounding: the gradients of the GEMM of the quantized operands.
            grad_x = _matmul(grad_out, w_values)
            grad_w = _matmul(grad_out.T, x_values)
        else:
            # Dgrad: the output gradient in 1 x 16 blocks along the outputs, rounded stochastically,
            # against the same 16 x 16-block weight the forward used.
            g_values, g_decode = nvfp4(grad_out, stochastic=True)
            grad_x = _matmul(g_values, w_values) * (g_decode * ctx.w_decode)
            # Wgrad: both operands blocked along the tokens, each block of 16 tokens rotated by the
            # same random Hadamard matrix, which cancels in the product (rotation @ rotation.T = I).
            # Packed batches hold any number of tokens: zero tokens fill the last block, as a
            # kernel pads it, and add nothing to the product.
            pad = (0, -grad_out.shape[0] % 16)
            g_tokens = F.pad(grad_out.T.float(), pad).unflatten(-1, (-1, 16))
            x_tokens = F.pad(x_values.T.float(), pad).unflatten(-1, (-1, 16))
            g_rotated = (g_tokens @ ctx.rotation).flatten(-2)
            x_rotated = (x_tokens @ ctx.rotation).flatten(-2)
            g_values, g_decode = nvfp4(g_rotated, stochastic=True)
            x_values, x_decode = nvfp4(x_rotated)
            grad_w = _matmul(g_values, x_values.T) * (g_decode * x_decode)
        return grad_x.to(grad.dtype).unflatten(0, grad.shape[:-1]), grad_w, None, None, None


class QuantizedLinear(nn.Linear):
    """A bias-free linear layer whose GEMMs are emulated in a low-precision format.

    Its weight is the replaced layer's own parameter, so state dicts, checkpoints and optimizers see no change. `quantized_forward` set to `False` runs the forward in BF16, as a plain linear layer (for `nvfp4_recipe`, with its backward still in NVFP4).

    Args:
        linear (`nn.Linear`): The layer replaced; it must have no bias.
        form (`str`): A [`PrecisionConfig`] format.
        rotation (`Tensor`): The 16 x 16 random Hadamard matrix `nvfp4_recipe` rotates its weight-gradient inputs by.

    Raises:
        `ValueError`: If the layer has a bias, or its widths are not multiples of the format's blocks.
    """

    def __init__(self, linear: nn.Linear, form: Format, rotation: Tensor) -> None:
        if linear.bias is not None:
            raise ValueError("QuantizedLinear replaces bias-free layers only")
        # The weight's blocks: along the inputs (the GEMM's inner dimension), and along the outputs.
        blocks = {
            "mxfp8": (32, 1),
            "fp8_tiles": (128, 128),
            "nvfp4": (16, 1),
            "nvfp4_recipe": (16, 16),
        }
        inner, outer = blocks[form]
        if linear.in_features % inner or linear.out_features % outer:
            raise ValueError(
                f"{form} needs widths divisible by {inner} (in) and {outer} (out), "
                f"not {linear.in_features} and {linear.out_features}"
            )
        # Built on the meta device: the weight is the replaced layer's.
        super().__init__(linear.in_features, linear.out_features, bias=False, device="meta")
        self.weight = linear.weight
        self.form: Format = form
        self.quantized_forward = True
        self.register_buffer(
            "rotation", rotation if form == "nvfp4_recipe" else None, persistent=False
        )

    def forward(self, x: Tensor) -> Tensor:  # ty: ignore[invalid-method-override]
        """Return `x @ weight.T` with the format's GEMMs."""
        if not self.quantized_forward and self.form != "nvfp4_recipe":
            return super().forward(x)
        return _QuantizedMatmul.apply(
            x, self.weight, self.form, self.quantized_forward, self.rotation
        )


def quantize_linears(model: Llama32, config: PrecisionConfig) -> list[QuantizedLinear]:
    """Replace the attention and MLP linears of every decoder block but the last `config.bf16_last_layers` with [`QuantizedLinear`] in place, and return them.

    Embeddings, the output head, attention's own products, norms and the loss stay as they were, as in DeepSeek-V3 and NVIDIA's NVFP4 recipe. Call it before the optimizer is built and the model compiled.

    Raises:
        `ValueError`: If `bf16_last_layers` leaves no block quantized, or a layer's widths do not fit the format.
    """
    layers = model.model.layers
    if config.bf16_last_layers >= len(layers):
        raise ValueError(f"bf16_last_layers {config.bf16_last_layers} of {len(layers)} blocks")
    # NVIDIA's recipe uses one random sign vector for every layer and the whole run (p8): a fixed
    # seed, so a resumed run rotates as before. Sylvester's construction gives the Hadamard matrix.
    signs = torch.randint(0, 2, (16,), generator=torch.Generator().manual_seed(0)) * 2 - 1
    hadamard = torch.ones(1, 1)
    while len(hadamard) < 16:
        hadamard = torch.cat(
            (torch.cat((hadamard, hadamard), 1), torch.cat((hadamard, -hadamard), 1))
        )
    rotation = signs[:, None] * hadamard / 4

    quantized = []
    for layer in layers[: len(layers) - config.bf16_last_layers]:
        # The attention and the MLP hold the linears; the norms hold none.
        for parent in layer.children():
            for name, child in list(parent.named_children()):
                if isinstance(child, nn.Linear):
                    module = QuantizedLinear(child, config.format, rotation)
                    setattr(parent, name, module)
                    quantized.append(module)
    return quantized
