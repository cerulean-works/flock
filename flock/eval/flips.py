"""A choice between E2M1 and E0M3 for each tile of a model's 4-bit weights, learned against the unquantized model (FlipQuant, arXiv 2611.18769)."""

import contextlib
import gzip
import hashlib
import itertools
import json
import logging
import math

import torch
from huggingface_hub import hf_hub_download
from torch import nn
from torch.nn.attention import SDPBackend, sdpa_kernel

from flock.eval.model import ScoringModel
from flock.eval.quant import E0M3, E2M1, Quantized, QuantizedLinear, quantize

logger = logging.getLogger(__name__)

# The paper's calibration text (its appendix C.1), half web mathematics and half Python, each the
# first rows of one pinned file with at least `LENGTH` tokens, cut to that length.
SOURCES = (
    (
        "open-web-math/open-web-math",
        "fde8ef8de2300f5e778f56261843dab89f230815",
        "data/train-00000-of-00114-5a023365406cb9c4.parquet",
        "text",
    ),
    (
        "codeparrot/codeparrot-clean",
        "35a59fb025bc0a102f7d96eac09d145b896d487b",
        "file-000000000001.json.gz",
        "content",
    ),
)


class Calibration:
    """The paper's calibration settings (arXiv 2611.18769, table C.1)."""

    SEQUENCES_PER_SOURCE = 512
    LENGTH = 512
    # Teacher tokens kept per position; the rest of the vocabulary is one more outcome.
    TOP = 1000
    BATCH = 8
    EPOCHS = 5
    STEP_SIZE = 0.02


def learn_flips(
    model: ScoringModel, layers: dict[str, nn.Linear], tile_rows: int
) -> dict[str, Quantized]:
    """
    Learns which tiles of `tile_rows` output channels by 64 input channels of each layer's weight take E0M3 rather than E2M1 with FourOverSix, and returns each weight with its map applied. Each tile carries a latent value that starts at -1 (all E2M1) and is moved by Adam along the tile's gradient of a bucketed KL divergence to the unquantized model, recomputed at the hard map after every step (the paper's algorithm 1). The inputs stay unquantized, as they are scored.

    Args:
        model (`ScoringModel`):
            The unquantized model, the teacher. Its layers are swapped for the student's during calibration and put back after.
        layers (`dict[str, nn.Linear]`):
            The layers to quantize, by module name, each with an input size that is a multiple of 64.
        tile_rows (`int`):
            The output channels per tile.

    Raises:
        `ValueError`: if a calibration source has fewer than `Calibration.SEQUENCES_PER_SOURCE` texts of `Calibration.LENGTH` tokens.
    """
    network, settings = model.model, Calibration
    # Calibration text starts as every scored context does, with BOS where the model needs one.
    bos = [model.tokenizer.bos_token_id] if model.add_bos else []
    sequences = []
    for repo, revision, filename, column in SOURCES:
        path = hf_hub_download(repo, filename, repo_type="dataset", revision=revision)
        kept = []
        with contextlib.ExitStack() as files:
            if filename.endswith(".parquet"):
                # Imported here: no other path of a run reads Parquet itself.
                import pyarrow.parquet as pq

                batches = pq.ParquetFile(path).iter_batches(batch_size=256, columns=[column])
                texts = (text for batch in batches for text in batch.column(column).to_pylist())
            else:
                lines = files.enter_context(gzip.open(path, "rt"))
                texts = (json.loads(line)[column] for line in lines)
            for chunk in itertools.batched(texts, 256):
                kept.extend((bos + ids)[: settings.LENGTH] for ids in model.tokenize(list(chunk)))
                kept = [ids for ids in kept if len(ids) == settings.LENGTH]
                if len(kept) >= settings.SEQUENCES_PER_SOURCE:
                    break
        if len(kept) < settings.SEQUENCES_PER_SOURCE:
            raise ValueError(f"{repo}: {len(kept)} texts of {settings.LENGTH} tokens, too few")
        sequences.extend(kept[: settings.SEQUENCES_PER_SOURCE])
    tokens = torch.tensor(sequences, device=model.device)

    # The math kernel, so the backward pass is deterministic and the map repeats.
    frozen = [p for p in network.parameters() if p.requires_grad]
    for parameter in frozen:
        parameter.requires_grad_(False)
    with sdpa_kernel(SDPBackend.MATH):
        # The teacher at each predicted position: its likeliest tokens' log-probabilities and
        # the log-probability of all the others, one bucket (the paper's equation 2).
        parts = []
        with torch.no_grad():
            for batch in tokens.split(settings.BATCH):
                logp = network(batch).logits[:, :-1].float().log_softmax(dim=-1)
                top, ids = logp.topk(settings.TOP, dim=-1)
                rest = torch.log1p(-top.exp().sum(dim=-1).clamp(max=1 - 1e-7))
                parts.append((top, ids.int(), rest))
        teacher_top, teacher_ids, teacher_rest = (
            torch.cat(part) for part in zip(*parts, strict=True)
        )

        # Both candidates are fixed before the first step and share one tensor scale.
        candidates = {
            name: (quantize(layer.weight, E2M1, four_over_six=True), quantize(layer.weight, E0M3))
            for name, layer in layers.items()
        }
        students = {
            name: QuantizedLinear(e2m1, activations=False) for name, (e2m1, _) in candidates.items()
        }
        for name, student in students.items():
            parent, _, child = name.rpartition(".")
            setattr(network.get_submodule(parent), child, student)
        latent = {
            name: torch.full(
                (math.ceil(layer.out_features / tile_rows), layer.in_features // 64),
                -1.0,
                device=model.device,
            )
            for name, layer in layers.items()
        }
        optimizer = torch.optim.Adam(latent.values(), lr=settings.STEP_SIZE, eps=1e-12)
        # Reshuffled every epoch by one generator that sets nothing else.
        generator = torch.Generator().manual_seed(0)
        for _ in range(settings.EPOCHS):
            for batch in torch.randperm(len(tokens), generator=generator).split(settings.BATCH):
                for name, (e2m1, e0m3) in candidates.items():
                    rows = e2m1.values.shape[0]
                    tiles = latent[name] > 0
                    flip = tiles.repeat_interleave(tile_rows, 0)[:rows].repeat_interleave(64, 1)
                    selected = torch.where(flip, e0m3.values, e2m1.values)
                    students[name].values = selected.to(torch.bfloat16).requires_grad_()

                logp = network(tokens[batch]).logits[:, :-1].float().log_softmax(dim=-1)
                top, rest = teacher_top[batch], teacher_rest[batch]
                student_top = logp.gather(-1, teacher_ids[batch].long())
                student_rest = torch.log1p(-student_top.exp().sum(dim=-1).clamp(max=1 - 1e-7))
                # The mean over positions, then over sequences, of the KL over the buckets.
                divergence = (top.exp() * (top - student_top)).sum(dim=-1)
                divergence = divergence + rest.exp() * (rest - student_rest)
                divergence.mean().backward()

                # A tile's gradient: the weight's gradient times the move from E2M1 to E0M3,
                # summed over the tile (the paper's equation 3). The tensor scales cancel.
                for name, (e2m1, e0m3) in candidates.items():
                    rows, columns = e2m1.values.shape
                    grid = latent[name].shape[0] * tile_rows
                    grad = students[name].values.grad
                    assert grad is not None  # every layer is on the loss's path
                    moved = grad.float() * (e0m3.values - e2m1.values)
                    moved = nn.functional.pad(moved, (0, 0, 0, grid - rows))
                    latent[name].grad = moved.view(-1, tile_rows, columns // 64, 64).sum((1, 3))
                optimizer.step()
                optimizer.zero_grad()

    for name, layer in layers.items():
        parent, _, child = name.rpartition(".")
        setattr(network.get_submodule(parent), child, layer)
    for parameter in frozen:
        parameter.requires_grad_(True)

    weights, flipped, total = {}, 0, 0
    digest = hashlib.sha256()
    for name, (e2m1, e0m3) in candidates.items():
        rows = e2m1.values.shape[0]
        tiles = latent[name] > 0
        flip = tiles.repeat_interleave(tile_rows, 0)[:rows].repeat_interleave(64, 1)
        weights[name] = Quantized(torch.where(flip, e0m3.values, e2m1.values), e2m1.scale)
        flipped, total = flipped + int(tiles.sum()), total + tiles.numel()
        digest.update(tiles.cpu().numpy().tobytes())
    logger.info(
        f"{model.name}: {flipped} of {total} tiles of {tile_rows} x 64 flipped to E0M3, "
        f"map sha256 {digest.hexdigest()}"
    )
    return weights
