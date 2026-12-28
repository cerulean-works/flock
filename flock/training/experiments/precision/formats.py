import torch
from torch import Tensor

# Largest magnitudes of the element formats: E2M1 (FP4) and E4M3 (FP8), as the OCP formats define them.
E2M1_MAX = 6.0
E4M3_MAX = 448.0


def round_e2m1(x: Tensor, *, stochastic: bool = False) -> Tensor:
    """Round FP32 values to E2M1 (0, 0.5, 1, 1.5, 2, 3, 4, 6 and their negatives), saturating at 6.

    By default the nearest value wins and a tie goes to the even code, as round-to-nearest-even does. With `stochastic`, a value rounds to one of its two neighbours with probability in proportion to its nearness, so the rounding is unbiased (NVIDIA's NVFP4 recipe applies it to gradients only).
    """
    magnitude = x.abs().clamp(max=E2M1_MAX)
    if stochastic:
        # The grid's spacing: 0.5 below 2, 1 below 4, then 2 up to 6.
        step = torch.where(magnitude < 2, 0.5, torch.where(magnitude < 4, 1.0, 2.0))
        lower = torch.floor(magnitude / step) * step
        rounded = lower + step * (torch.rand_like(magnitude) * step < magnitude - lower)
        return torch.copysign(rounded, x)
    # Count the midpoints below the value. At a tie `>` keeps the lower neighbour and `>=` takes the
    # upper, which alternate so that the neighbour with the even code wins.
    code = (
        (magnitude > 0.25).long()
        + (magnitude >= 0.75)
        + (magnitude > 1.25)
        + (magnitude >= 1.75)
        + (magnitude > 2.5)
        + (magnitude >= 3.5)
        + (magnitude > 5)
    )
    grid = torch.tensor([0.0, 0.5, 1.0, 1.5, 2.0, 3.0, 4.0, 6.0], device=x.device)
    return torch.copysign(grid[code], x)


def round_e4m3(x: Tensor) -> Tensor:
    """Round FP32 values to E4M3 (round-to-nearest-even), saturating at 448 as the OCP FP8 spec's saturating conversion does; returned in FP32."""
    # PyTorch's cast is the OCP E4M3 format but turns values past 448 into NaN, hence the clamp.
    return x.clamp(-E4M3_MAX, E4M3_MAX).to(torch.float8_e4m3fn).float()


def mxfp8_blocks(x: Tensor) -> tuple[Tensor, Tensor]:
    """Quantize `x` to MXFP8: E4M3 elements in blocks of 32 along the last dimension, each block with a power-of-two (E8M0) scale.

    The scale is the block's amax over 448 rounded *up* to a power of two, so no element saturates, as Mishra et al. (2025, Algorithm 1) do; the OCP v1 spec rounds it down.

    Returns:
        `tuple[Tensor, Tensor]`: The E4M3 elements in FP32, shaped as `x`, and the scales in FP32, shaped as `x` with its last dimension divided by 32; an element times its block's scale is the quantized value.

    Raises:
        `ValueError`: If the last dimension is not a multiple of 32.
    """
    if x.shape[-1] % 32:
        raise ValueError(f"MXFP8 needs a last dimension divisible by 32, not {x.shape[-1]}")
    blocks = x.float().unflatten(-1, (-1, 32))
    target = blocks.abs().amax(-1, keepdim=True) / E4M3_MAX
    # frexp gives target = m * 2^e with m in [0.5, 1): the ceiling of log2 is e, or e - 1 when the
    # target is a power of two (m = 0.5). An all-zero block keeps zeros under any scale.
    mantissa, exponent = torch.frexp(target)
    exponent = (exponent - (mantissa == 0.5).int()).clamp(-127, 127)
    scale = torch.ldexp(torch.ones_like(target), exponent)
    return round_e4m3(blocks / scale).flatten(-2), scale[..., 0]


def mxfp8(x: Tensor) -> Tensor:
    """Return `x` as MXFP8 values in FP32 (see [`mxfp8_blocks`]).

    Each value is an E4M3 value times a power of two, so it is exact in BF16 down to 2^-133.

    Raises:
        `ValueError`: If the last dimension is not a multiple of 32.
    """
    elements, scale = mxfp8_blocks(x)
    return (elements.unflatten(-1, (-1, 32)) * scale[..., None]).flatten(-2)


def nvfp4(x: Tensor, *, square: bool = False, stochastic: bool = False) -> tuple[Tensor, Tensor]:
    """Quantize `x` to NVFP4 as NVIDIA defines it (2509.25149, appendix B): E2M1 elements in blocks of 16 with an E4M3 block scale, under an FP32 per-tensor scale.

    Blocks are 1 x 16 along the last dimension, or 16 x 16 tiles of a matrix with `square` (the recipe's weights, so that the same values serve a GEMM and its transpose). `stochastic` rounds the elements stochastically (the recipe's gradients); block scales always round to nearest even.

    Returns:
        `tuple[Tensor, Tensor]`: The block-scaled values (each element times its block's E4M3 scale, in FP32, exact in BF16) and the per-tensor decode scale (a 0-d FP32 tensor). Their product is the quantized tensor.

    Raises:
        `ValueError`: If the blocked dimensions are not multiples of 16, or `square` is given a tensor that is not a matrix.
    """
    if square and x.ndim != 2:
        raise ValueError(f"square NVFP4 blocks need a matrix, not {x.ndim} dimensions")
    if x.shape[-1] % 16 or (square and x.shape[0] % 16):
        raise ValueError(f"NVFP4 needs blocked dimensions divisible by 16, not {tuple(x.shape)}")
    x = x.float()
    # Equation 1: the per-tensor encode scale maps the tensor's amax to the largest block value
    # (6 times 448). An all-zero tensor keeps zeros under any scale.
    amax = x.abs().amax()
    encode = torch.where(amax > 0, E2M1_MAX * E4M3_MAX / amax, 1.0)
    decode = 1 / encode
    if square:
        blocks = x.unflatten(0, (-1, 16)).unflatten(-1, (-1, 16))
        block_amax = blocks.abs().amax((1, 3), keepdim=True)
    else:
        blocks = x.unflatten(-1, (-1, 16))
        block_amax = blocks.abs().amax(-1, keepdim=True)
    # Equations 2 and 3: the block's decode scale, stored as E4M3 after the per-tensor encode.
    block_decode = round_e4m3(block_amax / E2M1_MAX * encode)
    # B.2: the element encode scale inverts the stored decode scales. A block scale that underflows
    # E4M3 to zero holds only values too small to represent, which quantize to zero.
    block_encode = torch.where(block_decode > 0, 1 / (block_decode * decode), 0.0)
    values = round_e2m1(blocks * block_encode, stochastic=stochastic) * block_decode
    return values.reshape(x.shape), decode


def fp8_tiles(x: Tensor, rows: int, columns: int) -> tuple[Tensor, Tensor]:
    """Quantize a matrix to E4M3 with one FP32 scale per `rows` x `columns` tile, each tile's amax mapped to 448, as DeepSeek-V3's FP8 training does (1 x 128 tiles for activations, 128 x 128 blocks for weights).

    Returns:
        `tuple[Tensor, Tensor]`: The E4M3 values in FP32, shaped as `x`, and the scales, shaped `[x.shape[0] // rows, x.shape[1] // columns]`; a value times its tile's scale is the quantized value.

    Raises:
        `ValueError`: If `x` is not a matrix whose dimensions the tile divides.
    """
    if x.ndim != 2 or x.shape[0] % rows or x.shape[1] % columns:
        raise ValueError(f"{rows} x {columns} tiles do not divide a {tuple(x.shape)} tensor")
    tiles = x.float().unflatten(0, (-1, rows)).unflatten(-1, (-1, columns))
    amax = tiles.abs().amax((1, 3), keepdim=True)
    # An all-zero tile keeps zeros under any scale.
    scale = torch.where(amax > 0, amax / E4M3_MAX, 1.0)
    return round_e4m3(tiles / scale).reshape(x.shape), scale[:, 0, :, 0]
