from typing import NamedTuple, cast

import torch
import torch.nn.functional as F
from torch import Tensor

from flock.training.core.attention import AttentionFunction, GroupedAttentionWithRoPE
from flock.training.core.models import Llama32


class Reading(NamedTuple):
    """One monitor's values on one module: a value per head, or a single value."""

    monitor: str
    module: str
    values: Tensor


def attention_monitors(
    q: Tensor, k: Tensor, v: Tensor, kernel: AttentionFunction, metadata: object
) -> dict[str, Tensor]:
    """One layer's attention monitors on the probe, from its post-RoPE `[batch, heads, length, head_dim]` inputs, on their device.

    The inputs are one unpadded, unpacked causal batch, as the probe's are: the FP32 reference is plain causal attention, so a padding or document mask in `metadata` would read as a backward error.

    The monitors are the logit scale (2609.34272, sec. 3.1), each query head's largest attention logit (Wortsman et al., 2309.14322) from FP32 attention, and the relative L2 error of `kernel`'s query and key gradients against FP32 attention's at the same inputs for a fixed output gradient (2609.34272's diagnosis). In a pilot of 138 small runs these warned of a failing run earlier than the other readings.

    Args:
        q (`Tensor`): Queries after RoPE.
        k (`Tensor`): Keys after RoPE; grouped key heads are shared across their query heads.
        v (`Tensor`): Values.
        kernel (`AttentionFunction`): The layer's attention function, called in BF16.
        metadata (`object`): The attention metadata the layer passes to `kernel`.

    Returns:
        `dict[str, Tensor]`: `logit_scale`, `backward_error_q` and `backward_error_k` with one value each, and `max_logit` with one per query head.
    """
    with torch.enable_grad(), torch.autocast(q.device.type, enabled=False):
        q32, k32, v32 = (t.detach().float().requires_grad_() for t in (q, k, v))
        # Causal FP32 attention with the default scale; masked logits are -inf.
        groups = q32.shape[1] // k32.shape[1]
        keys, values = k32.repeat_interleave(groups, 1), v32.repeat_interleave(groups, 1)
        length = q32.shape[2]
        future = torch.ones(length, length, dtype=torch.bool, device=q.device).triu(1)
        logits = (q32 @ keys.mT * q32.shape[-1] ** -0.5).masked_fill(future, -torch.inf)
        out = logits.softmax(-1) @ values
        generator = torch.Generator(q.device).manual_seed(0)
        grad = torch.randn(out.shape, generator=generator, device=q.device)
        dq, dk = torch.autograd.grad(out, (q32, k32), grad)
    with torch.enable_grad():
        qb, kb, vb = (t.detach().to(torch.bfloat16).requires_grad_() for t in (q, k, v))
        kernel_out = kernel(qb, kb, vb, attention_metadata=metadata, is_causal=True)
        kernel_dq, kernel_dk = torch.autograd.grad(kernel_out, (qb, kb), grad.to(kernel_out.dtype))
    rms = [t.detach().float().square().mean().sqrt() for t in (q, k)]
    return {
        # alpha rms(Q) rms(K) sqrt(d) with the default scale alpha = 1 / sqrt(d).
        "logit_scale": (rms[0] * rms[1])[None],
        "max_logit": logits.detach().amax((0, 2, 3)),
        "backward_error_q": (torch.linalg.vector_norm(kernel_dq.float() - dq) / dq.norm())[None],
        "backward_error_k": (torch.linalg.vector_norm(kernel_dk.float() - dk) / dk.norm())[None],
    }


class Probe:
    """Instability monitors of a training run's model, read on a fixed probe batch.

    Each call reads every parameter's RMS and its update-to-weight ratio since the last call (with the whole model's), the attention monitors of every layer, and the probe's loss and mean log Z. It only reads: after a call the model's weights, gradients and attention functions are as they were before it. Every value stays on the device, so a caller makes one copy to the host per call.

    Args:
        ids (`Tensor`): The probe batch, `[rows, length]` token ids on the model's device, never trained on.

    Example:

    ```python
    probe = Probe(ids)
    for reading in probe.measure(model):
        print(reading.monitor, reading.module, reading.values)
    ```
    """

    def __init__(self, ids: Tensor) -> None:
        self.ids = ids
        self.positions = torch.arange(ids.shape[1], device=ids.device).expand_as(ids)
        # Each parameter's FP32 weights at the last call, for the update ratios.
        self.last: dict[str, Tensor] = {}

    @torch.no_grad()
    def measure(self, model: Llama32) -> list[Reading]:
        """Read every monitor on the model as it is now.

        Args:
            model (`Llama32`): The model in training; its decoder is called uncompiled.

        Returns:
            `list[Reading]`: Per parameter `param_rms` and, from the second call, `update_ratio`; `("update_ratio", "model")` over all parameters; per layer `layers.<i>` the attention monitors; `probe_loss` and `log_z` on `model`.
        """
        found: list[Reading] = []
        # The first call has no earlier weights to move from.
        earlier = bool(self.last)
        moved = total = torch.zeros((), device=self.ids.device)
        # Kept as the next call's earlier weights only once this call has read everything.
        weights: dict[str, Tensor] = {}
        for name, parameter in model.named_parameters():
            weight = parameter.detach().float()
            found.append(Reading("param_rms", name, weight.square().mean().sqrt()[None]))
            if name in self.last:
                change = torch.linalg.vector_norm(weight - self.last[name])
                found.append(Reading("update_ratio", name, (change / weight.norm())[None]))
                moved, total = moved + change.square(), total + weight.square().sum()
            weights[name] = weight.clone()
        if earlier:
            found.append(Reading("update_ratio", "model", (moved.sqrt() / total.sqrt())[None]))

        attentions = [
            cast(GroupedAttentionWithRoPE, layer.self_attn) for layer in model.model.layers
        ]
        kernels = [attention.attention_fn for attention in attentions]

        def capturing(index: int) -> AttentionFunction:
            # The layer's own kernel, called after its monitors are read from its inputs.
            def captured(
                q: Tensor,
                k: Tensor,
                v: Tensor,
                *,
                attention_metadata: object = None,
                is_causal: bool = False,
            ) -> Tensor:
                kernel = kernels[index]
                monitors = attention_monitors(q, k, v, kernel, attention_metadata)
                for monitor, values in monitors.items():
                    found.append(Reading(monitor, f"layers.{index}", values))
                return kernel(q, k, v, attention_metadata=attention_metadata, is_causal=is_causal)

            return captured

        try:
            for index, attention in enumerate(attentions):
                attention.attention_fn = capturing(index)
            # No cast cache: inside a training step's autocast, cached casts made under no_grad
            # would be reused by the step's forward and cut its weights' gradients.
            with torch.autocast(self.ids.device.type, dtype=torch.bfloat16, cache_enabled=False):
                # The decoder alone, uncompiled: the training model's compiled call is untouched.
                hidden = model.model(self.ids, None, self.positions)
                losses, log_z = [], []
                # Row by row: a row's FP32 logits over the vocabulary are about 1 GB.
                for row in range(self.ids.shape[0]):
                    scores = model.lm_head(hidden[row]).float()
                    losses.append(F.cross_entropy(scores[:-1], self.ids[row, 1:]))
                    log_z.append(scores.logsumexp(-1).mean())
        finally:
            for attention, kernel in zip(attentions, kernels, strict=True):
                attention.attention_fn = kernel
        found.append(Reading("probe_loss", "model", torch.stack(losses).mean()[None]))
        found.append(Reading("log_z", "model", torch.stack(log_z).mean()[None]))
        self.last = weights
        return found
