import math
from itertools import pairwise
from pathlib import Path

import numpy as np
import pytest
import torch
from transformers import TokenizersBackend

from flock.training.core.lr_scheduler import LRSchedulerConfig, LRScheduleSegment
from flock.training.core.models import Llama32
from flock.training.core.models.llama32 import Llama32Config
from flock.training.core.optimizers import AdamWConfig
from flock.training.core.trainer import TrainerConfig
from flock.training.experiments.compare import plan, train
from flock.training.experiments.precision import (
    PrecisionConfig,
    QuantizedLinear,
    fp8_tiles,
    mxfp8,
    nvfp4,
    quantize_linears,
    round_e2m1,
    round_e4m3,
)
from flock.training.experiments.precision.linear import _QuantizedMatmul, _swizzle
from tests.training.test_compare_experiment import make_config
from tests.training.test_mix_experiment import letters_mix


# Reference decoders written from the formats' bit fields (OCP MX v1.0 for E2M1, the OCP FP8
# spec for E4M3), independent of the code under test.
def decode_e2m1(code: int) -> float:
    exponent, mantissa = code >> 1 & 3, code & 1
    value = mantissa * 0.5 if exponent == 0 else 2.0 ** (exponent - 1) * (1 + mantissa / 2)
    return -value if code & 8 else value


def decode_e4m3(code: int) -> float:
    exponent, mantissa = code >> 3 & 15, code & 7
    if exponent == 15 and mantissa == 7:
        return math.nan
    value = 2.0**-6 * mantissa / 8 if exponent == 0 else 2.0 ** (exponent - 7) * (1 + mantissa / 8)
    return -value if code & 128 else value


E2M1 = [(code, decode_e2m1(code)) for code in range(8)]
E4M3 = [(code, decode_e4m3(code)) for code in range(127)]


def nearest(value: float, table: list[tuple[int, float]]) -> float:
    """The format's value nearest `value`, a tie going to the even code, past the largest saturating."""
    _, best = min(table, key=lambda entry: (abs(abs(value) - entry[1]), entry[0] & 1))
    return math.copysign(best, value)


def probes(table: list[tuple[int, float]]) -> torch.Tensor:
    """Every value of the format, every midpoint and the FP32 neighbours of each, and values past the largest, both signs."""
    values = sorted(v for _, v in table)
    points = set(values) | {values[-1] * 1.04, values[-1] * 1.5, values[-1] * 100}
    for low, high in pairwise(values):
        middle = torch.tensor((low + high) / 2)
        points |= {
            middle.item(),
            middle.nextafter(torch.tensor(math.inf)).item(),
            middle.nextafter(torch.tensor(-math.inf)).item(),
        }
    points = sorted(points)
    return torch.tensor(points + [-p for p in points if p > 0])


def test_e2m1_and_e4m3_round_to_nearest_even_and_saturate_as_their_bit_fields_define() -> None:
    for rounding, table in ((round_e2m1, E2M1), (round_e4m3, E4M3)):
        x = probes(table)
        expected = torch.tensor([nearest(v, table) for v in x.tolist()])
        assert torch.equal(rounding(x), expected)


def test_stochastic_e2m1_lands_on_a_neighbour_and_is_unbiased() -> None:
    torch.manual_seed(0)
    x = torch.tensor([0.1, 0.6, 1.3, 2.25, 3.9, 4.5, -5.0, 6.0, 7.0])
    draws = torch.stack([round_e2m1(x, stochastic=True) for _ in range(20000)])
    grid = [v for _, v in E2M1]
    for value, column in zip(x.tolist(), draws.T, strict=True):
        magnitude = min(abs(value), 6.0)
        low = max(v for v in grid if v <= magnitude)
        high = min(v for v in grid if v >= magnitude)
        assert set(column.abs().tolist()) <= {low, high}
        assert column.mean().item() == pytest.approx(math.copysign(magnitude, value), abs=0.02)


def ref(value: float | np.floating) -> np.float32:
    return np.float32(value)


def reference_mxfp8(x: torch.Tensor) -> torch.Tensor:
    """Mishra et al.'s Algorithm 1 and the OCP conversion, one block of 32 at a time in FP32."""
    out = []
    for block in x.reshape(-1, 32).tolist():
        target = ref(max(abs(v) for v in block)) / ref(448)
        mantissa, exponent = math.frexp(float(target))
        scale = 2.0 ** max(-127, min(127, exponent - (mantissa == 0.5)))
        out += [nearest(float(ref(v) / ref(scale)), E4M3) * scale for v in block]
    return torch.tensor(out).reshape(x.shape)


def reference_nvfp4(x: torch.Tensor, square: bool) -> tuple[torch.Tensor, float]:
    """NVIDIA's equations 1 to 4 (2509.25149, appendix B), element by element in FP32."""
    encode = ref(2688) / ref(x.abs().max().item())
    decode = ref(1) / encode
    rows, columns = x.shape
    tall = 16 if square else 1
    out = np.zeros(x.shape, dtype=np.float32)
    values = x.numpy()
    for top in range(0, rows, tall):
        for left in range(0, columns, 16):
            block = values[top : top + tall, left : left + 16]
            block_decode = ref(nearest(float(ref(np.abs(block).max()) / ref(6) * encode), E4M3))
            block_encode = ref(1) / (block_decode * decode) if block_decode > 0 else ref(0)
            for (i, j), v in np.ndenumerate(block):
                element = nearest(float(ref(float(v)) * block_encode), E2M1)
                out[top + i, left + j] = ref(element) * block_decode
    return torch.from_numpy(out), float(decode)


def spread_matrix(rows: int, columns: int, seed: int) -> torch.Tensor:
    """Gaussian values whose rows span ten orders of magnitude, with an all-zero row."""
    generator = torch.Generator().manual_seed(seed)
    x = torch.randn(rows, columns, generator=generator)
    x = x * torch.logspace(-6, 4, rows)[:, None]
    x[3] = 0
    return x


def test_mxfp8_matches_its_definition_bit_for_bit_and_never_saturates() -> None:
    x = spread_matrix(16, 64, seed=1)
    values = mxfp8(x)
    assert torch.equal(values, reference_mxfp8(x))
    assert torch.equal(values.bfloat16().float(), values)  # exact in BF16
    # The scale rounds up, so no block's amax lands past 448 times its scale: no element clips.
    assert ((values - x).abs() <= x.abs() * 2**-4 + 1e-30).all()

    with pytest.raises(ValueError, match="divisible by 32"):
        mxfp8(torch.ones(2, 48))


@pytest.mark.parametrize("square", [False, True])
def test_nvfp4_matches_nvidias_equations_bit_for_bit(square: bool) -> None:
    x = spread_matrix(32, 48, seed=2)
    values, decode = nvfp4(x, square=square)
    expected, expected_decode = reference_nvfp4(x, square)
    assert torch.equal(values, expected)
    assert decode.item() == expected_decode
    assert torch.equal(values.bfloat16().float(), values)

    zeros, zero_decode = nvfp4(torch.zeros(16, 16))
    assert torch.equal(zeros, torch.zeros(16, 16)) and zero_decode.item() == 1.0
    with pytest.raises(ValueError, match="divisible by 16"):
        nvfp4(torch.ones(8, 16), square=True)


def test_square_nvfp4_blocks_give_the_same_values_to_a_matrix_and_its_transpose() -> None:
    w = spread_matrix(32, 32, seed=3)
    assert torch.equal(nvfp4(w, square=True)[0].T, nvfp4(w.T, square=True)[0])


def test_fp8_tiles_scale_each_tile_to_448() -> None:
    x = spread_matrix(4, 256, seed=4)
    values, scale = fp8_tiles(x, 1, 128)
    assert scale.shape == (4, 2)
    for row in range(4):
        for tile in range(2):
            block = x[row, tile * 128 : (tile + 1) * 128]
            tile_scale = ref(float(block.abs().max())) / ref(448) if block.abs().max() > 0 else 1.0
            assert scale[row, tile].item() == tile_scale
            expected = [nearest(float(ref(v) / ref(tile_scale)), E4M3) for v in block.tolist()]
            assert values[row, tile * 128 : (tile + 1) * 128].tolist() == expected
    with pytest.raises(ValueError, match="tiles do not divide"):
        fp8_tiles(torch.ones(100, 128), 128, 128)


def dequantized(form: str, x: torch.Tensor, w: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
    """Both operands as the format quantizes them, as full values."""
    if form == "mxfp8":
        return mxfp8(x), mxfp8(w)
    if form == "nvfp4":
        (xv, xd), (wv, wd) = nvfp4(x), nvfp4(w)
        return xv * xd, wv * wd
    (xv, xs), (wv, ws) = fp8_tiles(x, 1, 128), fp8_tiles(w, 128, 128)
    xs = xs.repeat_interleave(128, 1)
    return xv * xs, wv * ws.repeat_interleave(128, 0).repeat_interleave(128, 1)


@pytest.mark.parametrize("form", ["mxfp8", "nvfp4", "fp8_tiles"])
def test_forward_only_formats_multiply_the_quantized_operands_and_pass_gradients_through(
    form: str,
) -> None:
    generator = torch.Generator().manual_seed(5)
    x = torch.randn(2, 64, 256, generator=generator, requires_grad=True)
    w = torch.randn(128, 256, generator=generator, requires_grad=True)
    out = _QuantizedMatmul.apply(x, w, form, True, None, False)
    x_q, w_q = dequantized(form, x.detach().flatten(0, 1), w.detach())
    expected = (x_q.double() @ w_q.double().T).float().unflatten(0, (2, 64))
    torch.testing.assert_close(out, expected, rtol=1e-5, atol=1e-5)

    # Straight through: the gradients of the GEMM of the quantized operands, in BF16.
    grad = torch.randn(2, 64, 128, generator=generator)
    out.backward(grad)
    flat = grad.flatten(0, 1).bfloat16().float()
    expected_x = (flat @ w_q.bfloat16().float()).unflatten(0, (2, 64))
    torch.testing.assert_close(x.grad, expected_x, rtol=1e-5, atol=1e-4)
    torch.testing.assert_close(w.grad, flat.T @ x_q.bfloat16().float(), rtol=1e-5, atol=1e-4)


def test_the_nvfp4_recipe_gradients_are_unbiased_around_its_quantized_operands() -> None:
    generator = torch.Generator().manual_seed(6)
    x = torch.randn(64, 32, generator=generator)
    w = torch.randn(48, 32, generator=generator)
    grad = torch.randn(64, 48, generator=generator)
    rotation = quantize_linears_rotation()
    assert torch.allclose(rotation @ rotation.T, torch.eye(16), atol=1e-6)

    torch.manual_seed(0)
    grads_x, grads_w = [], []
    for _ in range(400):
        xs, ws = x.clone().requires_grad_(), w.clone().requires_grad_()
        _QuantizedMatmul.apply(xs, ws, "nvfp4_recipe", True, rotation, False).backward(grad)
        grads_x.append(xs.grad)
        grads_w.append(ws.grad)

    # Dgrad: stochastic rounding is unbiased up to the saturation at 6 the rounded block scale
    # allows; the weight is the forward's.
    w_values, w_decode = nvfp4(w, square=True)
    expected_x = saturated(grad) @ (w_values * w_decode)
    mean_x = torch.stack(grads_x).mean(0)
    assert (mean_x - expected_x).norm() < 0.01 * expected_x.norm()
    # Wgrad: the rotation cancels; the input's rounding (to nearest) is the only bias left.
    rotated = (x.T.unflatten(-1, (-1, 16)) @ rotation).flatten(-2)
    x_values, x_decode = nvfp4(rotated)
    rotated_grad = (grad.T.unflatten(-1, (-1, 16)) @ rotation).flatten(-2)
    expected_w = saturated(rotated_grad) @ (x_values * x_decode).T
    mean_w = torch.stack(grads_w).mean(0)
    assert (mean_w - expected_w).norm() < 0.01 * expected_w.norm()
    # And close to the exact gradient, as a working rotation must be.
    assert (mean_w - grad.T @ x).norm() < 0.2 * (grad.T @ x).norm()

    # Packed batches hold any number of tokens: zero tokens fill the last block of 16.
    xs, ws = x[:10].clone().requires_grad_(), w.clone().requires_grad_()
    _QuantizedMatmul.apply(xs, ws, "nvfp4_recipe", True, rotation, False).backward(grad[:10])
    assert ws.grad is not None and xs.grad is not None
    exact = grad[:10].T @ x[:10]
    assert (ws.grad - exact).norm() < 0.3 * exact.norm()


def saturated(x: torch.Tensor) -> torch.Tensor:
    """What stochastic NVFP4 rounding of `x` gives on average: `x`, but each element clipped where its block's rounded E4M3 scale puts it past 6."""
    encode = 2688 / x.abs().max()
    blocks = x.unflatten(-1, (-1, 16))
    block_decode = round_e4m3(blocks.abs().amax(-1, keepdim=True) / 6 * encode)
    block_encode = 1 / (block_decode / encode)
    return ((blocks * block_encode).clamp(-6, 6) / block_encode).flatten(-2)


def quantize_linears_rotation() -> torch.Tensor:
    model = Llama32(tiny_llama())
    (first, *_) = quantize_linears(
        model, PrecisionConfig(format="nvfp4_recipe", bf16_last_layers=1)
    )
    assert isinstance(first.rotation, torch.Tensor)
    return first.rotation


def tiny_llama() -> Llama32Config:
    # Widths that every format's blocks divide, but fp8_tiles' 128.
    return Llama32Config(
        vocab_size=32,
        hidden_size=32,
        intermediate_size=64,
        num_hidden_layers=3,
        num_attention_heads=2,
        num_key_value_heads=1,
        max_position_embeddings=64,
    )


def test_quantize_linears_swaps_the_decoder_linears_and_keeps_every_parameter() -> None:
    model = Llama32(tiny_llama())
    state = {name: value.clone() for name, value in model.state_dict().items()}
    parameters = dict(model.named_parameters())

    quantized = quantize_linears(model, PrecisionConfig(format="nvfp4", bf16_last_layers=1))
    assert len(quantized) == 2 * 7
    names = {name for name, module in model.named_modules() if isinstance(module, QuantizedLinear)}
    linears = ("self_attn.q_proj", "self_attn.k_proj", "self_attn.v_proj", "self_attn.o_proj")
    linears += ("mlp.gate_proj", "mlp.up_proj", "mlp.down_proj")
    assert names == {f"model.layers.{i}.{linear}" for i in (0, 1) for linear in linears}
    # The same parameter objects under the same names: optimizers, saves and exports see no change.
    assert dict(model.named_parameters()) == parameters
    assert model.state_dict().keys() == state.keys()
    assert all(torch.equal(model.state_dict()[name], value) for name, value in state.items())

    with pytest.raises(ValueError, match="of 3 blocks"):
        quantize_linears(Llama32(tiny_llama()), PrecisionConfig(format="mxfp8", bf16_last_layers=3))
    with pytest.raises(ValueError, match="divisible by 128"):
        quantize_linears(Llama32(tiny_llama()), PrecisionConfig(format="fp8_tiles"))


def test_a_precision_arm_draws_the_base_arms_rows_and_is_in_the_digest(tmp_path: Path) -> None:
    config = make_config(tmp_path)
    (name, arm), *_ = config.arms.items()
    low = arm.model_dump() | {"precision": {"format": "nvfp4", "bf16_after": 0.9}}
    arms = {name: arm.model_dump(), "low": low}
    with_low = make_config(tmp_path / "low", arms=arms)
    assert with_low.digest != make_config(tmp_path / "plain", arms={name: arm.model_dump()}).digest

    planned = plan(with_low)
    size = next(iter(with_low.sizes))
    for source, cell in planned.arm(name, size).cells.items():
        picked = Path(with_low.workdir) / cell.picked
        other = Path(with_low.workdir) / planned.arm("low", size).cells[source].picked
        assert np.array_equal(np.load(picked), np.load(other))


def test_the_bf16_tail_switches_the_forward_at_its_update_and_trains(
    tokenizer: TokenizersBackend, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(torch.cuda, "is_available", lambda: False)
    model = Llama32(tiny_llama())
    quantized = quantize_linears(model, PrecisionConfig(format="nvfp4", bf16_after=0.5))
    seen: list[bool] = []
    quantized[0].register_forward_pre_hook(lambda module, _: seen.append(module.quantized_forward))
    trainer = train.CompareTrainer(
        keep=(),
        quantized=quantized,
        bf16_from=6,
        config=TrainerConfig(
            run_name="tail",
            input_column="text",
            batch_size=2,
            pack_sequences=False,
            optimizer_config=AdamWConfig(lr=0.01, betas=(0.9, 0.95)),
            lr_scheduler_config=LRSchedulerConfig(
                schedule=[LRScheduleSegment(start=0, end=1, start_ratio=1, end_ratio=1)]
            ),
            dataloader_num_workers=0,
            dataloader_prefetch_factor=None,
            wandb_project="offline-test",
            wandb_mode="disabled",
            output_dir=str(tmp_path / "tail" / "checkpoints"),
            save_steps=10,
        ),
        model=model,
        tokenizer=tokenizer,
        mix=letters_mix(tmp_path),
    )
    trainer.train()
    assert seen == [True] * 5 + [False] * 5
    assert all(not module.quantized_forward for module in quantized)
    assert all(torch.isfinite(p).all() for p in model.parameters())


def test_the_recipe_needs_blocks_in_bf16() -> None:
    with pytest.raises(ValueError, match="set bf16_last_layers"):
        PrecisionConfig(format="nvfp4_recipe")


def test_a_compiled_layer_follows_the_bf16_switch() -> None:
    # The trainer flips the flag on a compiled model: the graph must not keep the quantized path.
    generator = torch.Generator().manual_seed(7)
    layer = QuantizedLinear(
        torch.nn.Linear(32, 16, bias=False), "nvfp4", quantize_linears_rotation()
    )
    x = torch.randn(4, 32, generator=generator)
    compiled = torch.compile(layer, backend="aot_eager")
    quantized = compiled(x)
    torch.testing.assert_close(quantized, layer(x))
    layer.quantized_forward = False
    plain = compiled(x)
    torch.testing.assert_close(plain, x @ layer.weight.T)
    assert not torch.equal(plain, quantized)


def test_native_is_for_fp8_formats_and_off_leaves_the_digest_as_before(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="native is for FP8 formats"):
        PrecisionConfig(format="nvfp4", native=True)
    config = make_config(tmp_path)
    (name, arm), *_ = config.arms.items()

    def digest(precision: dict) -> str:
        arms = {name: arm.model_dump(), "low": arm.model_dump() | {"precision": precision}}
        return make_config(tmp_path, arms=arms).digest

    # A config written before the field existed keeps its digest, so its saved plan still loads.
    assert digest({"format": "mxfp8", "native": False}) == digest({"format": "mxfp8"})
    assert digest({"format": "mxfp8", "native": True}) != digest({"format": "mxfp8"})


def test_swizzled_scales_sit_where_the_32_4_4_layout_puts_them() -> None:
    # cuBLAS's block-scaling layout: 128 x 4 tiles of scales, row-major over tiles, each tile
    # stored as 32 rows of 16 bytes, (row r, block c) at (r % 32) * 16 + (r % 128 // 32) * 4 + c.
    rows, blocks = 200, 6
    scale = torch.arange(rows * blocks, dtype=torch.float32).reshape(rows, blocks) + 2
    swizzled = _swizzle(scale)
    tiles_across = math.ceil(blocks / 4)
    assert swizzled.numel() == math.ceil(rows / 128) * 128 * tiles_across * 4
    expected = torch.ones_like(swizzled)
    for r in range(rows):
        for c in range(blocks):
            tile = (r // 128) * tiles_across + c // 4
            expected[tile * 512 + (r % 32) * 16 + (r % 128 // 32) * 4 + c % 4] = scale[r, c]
    assert torch.equal(swizzled, expected)


@pytest.mark.gpu
# Hopper's FP8 tensor cores accumulate in fewer than FP32's bits (DeepSeek-V3, 2412.19437).
@pytest.mark.parametrize(
    ("form", "major", "tolerance"), [("mxfp8", 10, 1e-5), ("fp8_tiles", 9, 1e-3)]
)
def test_the_native_forward_matches_the_emulated_one(
    form: str, major: int, tolerance: float
) -> None:
    # Torch runs MXFP8 GEMMs on Blackwell and DeepSeek-style tiles on Hopper only.
    if not torch.cuda.is_available() or torch.cuda.get_device_capability()[0] != major:
        pytest.skip(f"{form} runs natively on compute capability {major} only")
    generator = torch.Generator(device="cuda").manual_seed(8)
    # Packed batches hold any token count: 201 rows leave a partial scale tile and a ragged GEMM.
    x = torch.randn(201, 768, device="cuda", generator=generator) * 3
    w = torch.randn(256, 768, device="cuda", generator=generator) / 30
    # Proxies train compiled, and the compiler checks the native call's shapes on its own; it may
    # also round a scale differently from eager, so each path is held against its own mode.
    compiled = torch.compile(_QuantizedMatmul.apply)
    for apply in (_QuantizedMatmul.apply, compiled):
        emulated = apply(x, w, form, True, None, False)
        native = apply(x, w, form, True, None, True)
        # The products are exact on both paths; only the accumulation differs.
        assert (native - emulated).abs().max() <= tolerance * emulated.abs().max()
