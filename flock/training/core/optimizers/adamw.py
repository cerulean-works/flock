from collections.abc import Collection, Iterable
from dataclasses import asdict, dataclass

from torch import Tensor
from torch.optim import AdamW


@dataclass(frozen=True, kw_only=True)
class AdamWConfig:
    """Configure PyTorch AdamW, optionally with its own weight decay for embeddings.

    Args:
        lr (`float`): Base learning rate before the scheduler multiplier.
        betas (`tuple[float, float]`): First- and second-moment decay coefficients.
        weight_decay (`float`, *optional*, defaults to `0.01`): Decoupled weight decay
            coefficient, PyTorch's default.
        embedding_weight_decay (`float`, *optional*): Weight decay for embedding weights,
            which then get a parameter group of their own. If unset, embeddings share
            one group, and `weight_decay`, with every other parameter.

    Other arguments use PyTorch's defaults. PyTorch validates these values when the
    trainer constructs the optimizer.
    """

    lr: float
    betas: tuple[float, float]
    weight_decay: float = 0.01
    embedding_weight_decay: float | None = None


def adamw(
    config: AdamWConfig, params: Iterable[Tensor], *, embeddings: Collection[Tensor] = ()
) -> AdamW:
    """Construct PyTorch AdamW, grouping `embeddings` apart if the config decays them separately."""
    settings = asdict(config)

    embedding_weight_decay = settings.pop("embedding_weight_decay")
    if embedding_weight_decay is None:
        return AdamW(params, **settings)

    embedding_ids = {id(param) for param in embeddings}
    params = list(params)
    grouped = [param for param in params if id(param) in embedding_ids]
    if not grouped:
        raise ValueError("embedding_weight_decay is set, but no embedding parameters were given")

    others = [param for param in params if id(param) not in embedding_ids]
    return AdamW(
        [
            {"params": others},
            {
                "params": grouped,
                "weight_decay": embedding_weight_decay,
                "name": "adamw_embedding",
            },
        ],
        **settings,
    )
