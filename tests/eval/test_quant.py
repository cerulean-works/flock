from __future__ import annotations

import copy
import gzip
import json
from pathlib import Path
from typing import TYPE_CHECKING

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
import torch
from transformers import LlamaConfig, LlamaForCausalLM

from flock.eval import flips, run
from flock.eval.model import ScoringModel
from flock.eval.quant import E0M3, E2M1, FORMATS, QuantizedLinear, quantize, quantize_model
from flock.eval.run import EvalConfig, evaluate
from flock.eval.tasks import Suite
from flock.eval.tracking import log_to_tracker

from .toy import TASK

if TYPE_CHECKING:
    from transformers import PreTrainedTokenizerFast


def e4m3_values() -> list[float]:
    """Every finite non-negative E4M3 value, from its definition: 3 mantissa bits, bias 7, subnormals below 2^-6, and S.1111.111 (which would be 480) is NaN, so 448 is the largest."""
    values = [m / 8 * 2**-6 for m in range(8)]
    values += [(1 + m / 8) * 2.0 ** (e - 7) for e in range(1, 16) for m in range(8)]
    return values[:-1]


def nearest(value: float, grid: list[float]) -> int:
    """The index of `grid`'s value nearest to `value`, a tie going to the even index: round to nearest even, for grids whose index is the code."""
    distances = [abs(value - level) for level in grid]
    best = min(distances)
    ties = [i for i, d in enumerate(distances) if d == best]
    return next((i for i in ties if i % 2 == 0), ties[0])


def reference(
    x: torch.Tensor, grid: tuple[float, ...], per_row: bool, four_over_six: bool
) -> tuple[torch.Tensor, torch.Tensor]:
    """NVFP4 one element at a time, in FP32 as the definition's arithmetic runs (arXiv 2611.18769, appendix A.2)."""
    e4m3 = e4m3_values()
    x = x.float()
    values = torch.zeros_like(x)
    scales = []
    for row in range(x.shape[0]):
        amax = x[row].abs().max() if per_row else x.abs().max()
        scale = amax / (6 * 448) if amax > 0 else torch.tensor(1.0)
        scales.append(scale)
        for start in range(0, x.shape[1], 16):
            block = x[row, start : start + 16] / scale
            best = best_error = None
            for top in (grid[-1], 4.0) if four_over_six else (grid[-1],):
                clipped = min(max(float(block.abs().max() / top), 2**-9), 448.0)
                block_scale = torch.tensor(e4m3[nearest(clipped, e4m3)])
                codes = [nearest(float(v), list(grid)) for v in block.abs() / block_scale]
                candidate = block.sign() * torch.tensor([grid[c] for c in codes]) * block_scale
                error = float((candidate - block).square().sum())
                if best is None or best_error is None or error < best_error:
                    best, best_error = candidate, error
            assert best is not None
            values[row, start : start + 16] = best
    scale = torch.stack(scales)[:, None] if per_row else scales[0]
    return values, scale


@pytest.mark.parametrize(
    ("grid", "per_row", "four_over_six"),
    [(E2M1, False, False), (E2M1, True, False), (E2M1, False, True), (E0M3, False, False)],
)
def test_quantize_matches_the_format_bit_for_bit(
    grid: tuple[float, ...], per_row: bool, four_over_six: bool
) -> None:
    torch.manual_seed(0)
    # Heavy tails, a zero row and a block of zeros, so tensor and block scales both vary widely.
    x = torch.randn(6, 64) * torch.logspace(-3, 2, 6)[:, None]
    x[2] = 0
    x[3, :16] = 0
    x[4, 5] = 40.0

    values, scale = quantize(x, grid, per_row=per_row, four_over_six=four_over_six)
    expected_values, expected_scale = reference(x, grid, per_row, four_over_six)

    assert torch.equal(values, expected_values)
    assert torch.equal(scale, expected_scale)
    # Every value is a grid value times an E4M3 scale, exact in BF16 as the GEMM needs.
    assert torch.equal(values.bfloat16().float(), values)


def test_a_magnitude_on_a_midpoint_rounds_to_the_even_code() -> None:
    # Scales that are powers of two: tensor scale 2^-12 and block scale 448, so each value's
    # magnitude on the grid is exactly `on_grid`.
    on_grid = [6.0, 0.25, 0.75, 1.25, 1.75, 2.5, 3.5, 5.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]
    x = torch.tensor([on_grid]) * 448 * 2**-12

    values, scale = quantize(x, E2M1)

    assert scale == 2**-12
    # 0.25 -> 0 (code 0), 0.75 -> 1 (2), 1.25 -> 1 (2), 1.75 -> 2 (4), 2.5 -> 2 (4), 3.5 -> 4 (6),
    # 5 -> 4 (6): the even code each time, whether that is the level above or below.
    assert (values[0, :8] / 448).tolist() == [6.0, 0.0, 1.0, 1.0, 2.0, 2.0, 4.0, 4.0]


def test_quantize_refuses_rows_not_in_blocks_and_four_over_six_on_e0m3() -> None:
    with pytest.raises(ValueError, match="multiple of 16"):
        quantize(torch.ones(2, 24), E2M1)
    with pytest.raises(ValueError, match="E2M1"):
        quantize(torch.ones(2, 16), E0M3, four_over_six=True)


@pytest.mark.parametrize("activations", [False, True])
def test_a_quantized_linear_multiplies_the_dequantized_values(activations: bool) -> None:
    torch.manual_seed(0)
    weight, x = torch.randn(8, 64), torch.randn(3, 5, 64).bfloat16()
    layer = QuantizedLinear(quantize(weight, E2M1), activations=activations)

    out = layer(x)

    inputs = x.reshape(-1, 64).double()
    if activations:
        values, row_scale = quantize(x.reshape(-1, 64), E2M1, per_row=True)
        inputs = values.double() * row_scale.double()
    weight_values, weight_scale = quantize(weight, E2M1)
    expected = inputs @ (weight_values.double() * weight_scale.double()).T
    assert out.shape == (3, 5, 8)
    # Rounded once, from FP32 sums, to the input's dtype.
    torch.testing.assert_close(out.reshape(-1, 8).double(), expected, rtol=2**-8, atol=1e-6)


def tiny(vocab: int) -> LlamaForCausalLM:
    """A Llama whose linear layers take whole 64-wide MMA operands."""
    torch.manual_seed(0)
    config = LlamaConfig(
        vocab_size=vocab,
        hidden_size=64,
        intermediate_size=128,
        num_hidden_layers=2,
        num_attention_heads=4,
        num_key_value_heads=2,
        max_position_embeddings=128,
        bos_token_id=None,
    )
    return LlamaForCausalLM(config).eval()


def test_quantize_model_swaps_every_linear_layer_but_the_head(
    tokenizer: PreTrainedTokenizerFast,
) -> None:
    lm = tiny(len(tokenizer))
    weight = lm.state_dict()["model.layers.0.mlp.down_proj.weight"].clone()

    quantize_model(ScoringModel(lm, tokenizer, name="tiny@0"), FORMATS["w4_nvfp4"])

    quantized = [name for name, m in lm.named_modules() if isinstance(m, QuantizedLinear)]
    assert len(quantized) == 2 * 7  # q, k, v, o, gate, up and down in each layer
    assert isinstance(lm.lm_head, torch.nn.Linear)
    down = lm.get_submodule("model.layers.0.mlp.down_proj")
    assert isinstance(down, QuantizedLinear)
    values, scale = quantize(weight, E2M1)
    assert torch.equal(down.values.float(), values)
    assert torch.equal(down.scale, scale)
    # Scored with CUDA's FP32-sum BF16 multiply, which takes no weight that needs a gradient.
    assert not down.values.requires_grad and not down.scale.requires_grad


def test_quantize_model_refuses_an_input_size_off_the_mma_operand(
    lm: LlamaForCausalLM, tokenizer: PreTrainedTokenizerFast
) -> None:
    with pytest.raises(ValueError, match="multiple of 64"):
        quantize_model(ScoringModel(lm, tokenizer, name="tiny@0"), FORMATS["w4_nvfp4"])


def test_quantize_model_refuses_a_network_with_no_linear_layer_but_its_head(
    tokenizer: PreTrainedTokenizerFast,
) -> None:
    lm = tiny(len(tokenizer))
    lm.model.layers = torch.nn.ModuleList()

    with pytest.raises(ValueError, match="no linear layer"):
        quantize_model(ScoringModel(lm, tokenizer, name="tiny@0"), FORMATS["w4_nvfp4"])


def test_quantize_model_refuses_fused_experts_and_keeps_an_elementwise_factor(
    tokenizer: PreTrainedTokenizerFast,
) -> None:
    lm = tiny(len(tokenizer))
    mlp = lm.get_submodule("model.layers.0.mlp")
    mlp.register_parameter("mix", torch.nn.Parameter(torch.ones(1, 1, 64)))
    quantize_model(ScoringModel(lm, tokenizer, name="tiny@0"), FORMATS["w4_nvfp4"])

    lm = tiny(len(tokenizer))
    # As a Mixture-of-Experts block keeps its fused experts: one 3-D parameter.
    mlp = lm.get_submodule("model.layers.0.mlp")
    mlp.register_parameter("experts", torch.nn.Parameter(torch.ones(2, 64, 64)))
    with pytest.raises(ValueError, match="fused expert weights"):
        quantize_model(ScoringModel(lm, tokenizer, name="tiny@0"), FORMATS["w4_nvfp4"])


def test_a_quantized_run_is_never_logged_to_the_tracker() -> None:
    results = {"provenance": {}, "tasks": [{"task": "toy@w4_nvfp4"}], "suites": []}

    with pytest.raises(ValueError, match="isn't logged"):
        log_to_tracker(results, "p")


def test_a_quantized_run_names_and_hashes_every_task_and_suite_apart(
    monkeypatch: pytest.MonkeyPatch, tokenizer: PreTrainedTokenizerFast, tmp_path: Path
) -> None:
    monkeypatch.setitem(run.TASKS, TASK.name, TASK)
    monkeypatch.setitem(run.SUITES, "toys", Suite("toys", (TASK,)))
    monkeypatch.setenv("FLOCK_COMMIT", "abc123")

    models = iter([tiny(len(tokenizer)), tiny(len(tokenizer))])
    monkeypatch.setattr(
        ScoringModel,
        "from_pretrained",
        lambda *args, **kwargs: ScoringModel(next(models), tokenizer, name="tiny@0"),
    )
    plain = evaluate(EvalConfig(model="tiny@0", suites=("toys",), out=tmp_path / "plain"))
    four = evaluate(
        EvalConfig(model="tiny@0", suites=("toys",), out=tmp_path / "four", quant="w4a4_nvfp4")
    )

    assert [t.task for t in four.tasks] == ["toy@w4a4_nvfp4"]
    assert [s.suite for s in four.suites] == ["toys@w4a4_nvfp4"]
    assert four.suites[0].members == ["toy@w4a4_nvfp4"]
    assert four.tasks[0].task_hash != plain.tasks[0].task_hash
    assert four.suites[0].suite_hash != plain.suites[0].suite_hash
    assert (tmp_path / "four" / "predictions" / "toy@w4a4_nvfp4.jsonl").exists()
    # The same docs, scored by another model: the values move.
    assert four.tasks[0].num_docs == plain.tasks[0].num_docs
    assert four.tasks[0].metrics != plain.tasks[0].metrics


@pytest.mark.parametrize(
    ("kwargs", "match"),
    [
        ({"quant": "w8"}, "quant must be one of"),
        ({"quant": "w4_nvfp4", "dtype": "float32"}, "bfloat16"),
        ({"quant": "w4_nvfp4", "shard": (1, 2)}, "isn't sharded"),
        ({"quant": "w4_nvfp4", "wandb_project": "p"}, "isn't logged"),
        ({"quant": "w4_flip256", "resume": True, "out": Path("run")}, "can't be resumed"),
    ],
)
def test_eval_config_refuses_a_quantized_run_it_cannot_score(
    kwargs: dict[str, object], match: str
) -> None:
    with pytest.raises(ValueError, match=match):
        EvalConfig(model="tiny@0", tasks=("toy",), **kwargs)  # ty: ignore[invalid-argument-type]


@pytest.fixture
def calibration_files(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Small local copies of the two calibration sources, and settings small enough for a CPU."""
    words = ["the", "of", "a", "臺灣", "code", "def", "return", "0", "1", "x", "+", "y"]
    texts = [" ".join(words[(i + j) % len(words)] for j in range(60)) for i in range(12)]
    pq.write_table(pa.table({"text": texts}), tmp_path / "math.parquet")
    with gzip.open(tmp_path / "code.json.gz", "wt") as file:
        file.writelines(json.dumps({"content": text}) + "\n" for text in texts)
    by_name = {
        flips.SOURCES[0][2]: tmp_path / "math.parquet",
        flips.SOURCES[1][2]: tmp_path / "code.json.gz",
    }
    monkeypatch.setattr(flips, "hf_hub_download", lambda repo, name, **kwargs: by_name[name])
    monkeypatch.setattr(flips.Calibration, "SEQUENCES_PER_SOURCE", 4)
    monkeypatch.setattr(flips.Calibration, "LENGTH", 32)
    monkeypatch.setattr(flips.Calibration, "TOP", 20)
    monkeypatch.setattr(flips.Calibration, "BATCH", 4)
    monkeypatch.setattr(flips.Calibration, "EPOCHS", 3)
    # A large step, so a few steps flip tiles in both directions on a random model.
    monkeypatch.setattr(flips.Calibration, "STEP_SIZE", 2.0)


def test_learned_flips_pick_one_whole_candidate_per_tile_and_repeat(
    calibration_files: None, tokenizer: PreTrainedTokenizerFast
) -> None:
    maps = []
    for _ in range(2):
        lm = tiny(len(tokenizer))
        model = ScoringModel(lm, tokenizer, name="tiny@0")
        layers = {
            name: m
            for name, m in lm.named_modules()
            if isinstance(m, torch.nn.Linear) and m is not lm.lm_head
        }
        weights = flips.learn_flips(model, layers, tile_rows=32)
        # Calibration puts the teacher's own layers back.
        assert all(lm.get_submodule(name) is layer for name, layer in layers.items())
        maps.append(weights)

    flipped = 0
    for name, layer in layers.items():
        e2m1 = quantize(layer.weight, E2M1, four_over_six=True)
        e0m3 = quantize(layer.weight, E0M3)
        values = maps[0][name].values
        assert torch.equal(maps[0][name].scale, e2m1.scale)
        rows = layer.out_features
        for top in range(0, rows, 32):
            for left in range(0, layer.in_features, 64):
                tile = (slice(top, top + 32), slice(left, left + 64))
                as_e0m3 = torch.equal(values[tile], e0m3.values[tile])
                assert as_e0m3 or torch.equal(values[tile], e2m1.values[tile])
                flipped += as_e0m3 and not torch.equal(e0m3.values[tile], e2m1.values[tile])
        assert torch.equal(values, maps[1][name].values)  # the same map from the same model
    assert flipped > 0


def test_learned_flips_calibrate_on_text_that_starts_with_bos_when_the_model_adds_it(
    calibration_files: None, tokenizer: PreTrainedTokenizerFast
) -> None:
    with_bos = copy.deepcopy(tokenizer)
    with_bos.bos_token = "<|endoftext|>"
    lm = tiny(len(with_bos))
    model = ScoringModel(lm, with_bos, name="tiny@0", add_bos=True)
    layers = {
        name: m
        for name, m in lm.named_modules()
        if isinstance(m, torch.nn.Linear) and m is not lm.lm_head
    }
    firsts = []
    lm.model.embed_tokens.register_forward_pre_hook(lambda _, args: firsts.append(args[0][:, 0]))

    flips.learn_flips(model, layers, tile_rows=32)

    assert firsts
    assert all(bool((ids == with_bos.bos_token_id).all()) for ids in firsts)
