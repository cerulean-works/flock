from typing import cast

import torch
import torch.nn.functional as F

from flock.eval.health import Probe, attention_monitors
from flock.training.core.attention import GroupedAttentionWithRoPE
from flock.training.core.models import Llama32, Llama32Config


def sdpa(
    q: torch.Tensor,
    k: torch.Tensor,
    v: torch.Tensor,
    *,
    attention_metadata: object = None,
    is_causal: bool = False,
) -> torch.Tensor:
    """A causal grouped-query kernel in the inputs' dtype, as flock's registry calls one."""
    return F.scaled_dot_product_attention(
        q, k, v, is_causal=is_causal, enable_gqa=q.shape[1] != k.shape[1]
    )


def tiny_model() -> Llama32:
    config = Llama32Config(
        vocab_size=97,
        hidden_size=32,
        intermediate_size=64,
        num_hidden_layers=2,
        num_attention_heads=4,
        num_key_value_heads=2,
        max_position_embeddings=64,
        rope_scaling_factor=None,
        init_seed=0,
    )
    return Llama32(config)


def test_attention_monitors_against_fp32_attention_and_a_broken_backward() -> None:
    generator = torch.Generator().manual_seed(2)
    q = torch.randn(2, 4, 16, 8, generator=generator)
    k, v = (torch.randn(2, 2, 16, 8, generator=generator) for _ in range(2))
    found = attention_monitors(q, k, v, sdpa, None)
    assert set(found) == {"logit_scale", "max_logit", "backward_error_q", "backward_error_k"}

    # Query head h reads key head h // 2; the first query sees only the first key.
    keys = k.repeat_interleave(2, 1)
    logits = (q @ keys.mT / 8**0.5).masked_fill(torch.ones(16, 16).triu(1).bool(), -torch.inf)
    assert torch.allclose(found["max_logit"], logits.amax((0, 2, 3)))
    rms = q.square().mean().sqrt() * k.square().mean().sqrt()
    assert torch.allclose(found["logit_scale"], rms[None])
    # A BF16 kernel errs by about BF16's resolution.
    assert found["backward_error_q"].item() < 0.02 and found["backward_error_k"].item() < 0.02

    def broken(
        q: torch.Tensor,
        k: torch.Tensor,
        v: torch.Tensor,
        *,
        attention_metadata: object = None,
        is_causal: bool = False,
    ) -> torch.Tensor:
        # The same output with a wrong query gradient.
        return sdpa(q, k, v, is_causal=is_causal) + q.mean(1, True) - q.mean(1, True).detach()

    wrong = attention_monitors(q, k, v, broken, None)
    assert wrong["backward_error_q"].item() > 0.1
    assert torch.equal(wrong["max_logit"], found["max_logit"])  # the forward monitors never call it


def test_attention_monitors_do_not_depend_on_the_batch_they_share() -> None:
    generator = torch.Generator().manual_seed(3)
    q = torch.randn(3, 4, 12, 8, generator=generator)
    k, v = (torch.randn(3, 2, 12, 8, generator=generator) for _ in range(2))
    rows = [
        attention_monitors(q[i : i + 1], k[i : i + 1], v[i : i + 1], sdpa, None) for i in range(3)
    ]
    together = attention_monitors(q, k, v, sdpa, None)
    # The largest logit of the batch is the largest of its rows'.
    largest = torch.stack([row["max_logit"] for row in rows]).amax(0)
    assert torch.allclose(together["max_logit"], largest)


def test_the_probe_only_reads_and_puts_the_kernels_back() -> None:
    model = tiny_model()
    ids = torch.randint(0, 97, (3, 24), generator=torch.Generator().manual_seed(0))
    batch = {
        "input_ids": ids,
        "attention_mask": torch.ones_like(ids, dtype=torch.bool),
        "position_ids": torch.arange(24).expand(3, -1),
    }
    optimizer = torch.optim.AdamW(model.parameters(), lr=1e-2)

    def step() -> float:
        optimizer.zero_grad()
        logits = model(batch)
        loss = F.cross_entropy(logits[:, :-1].flatten(0, 1), ids[:, 1:].flatten())
        loss.backward()
        optimizer.step()
        return loss.item()

    state = {k: v.clone() for k, v in model.state_dict().items()}
    alone = [step() for _ in range(3)]
    model.load_state_dict(state)
    optimizer = torch.optim.AdamW(model.parameters(), lr=1e-2)
    attentions = [cast(GroupedAttentionWithRoPE, layer.self_attn) for layer in model.model.layers]
    kernels = [attention.attention_fn for attention in attentions]
    probe = Probe(ids[:2, :16])
    calls, watched = [], []
    for _ in range(3):
        calls.append(probe.measure(model))
        watched.append(step())

    # The monitors only read: the same updates give the same losses, and the kernels are back.
    assert watched == alone
    assert [attention.attention_fn for attention in attentions] == kernels
    first = {(r.monitor, r.module) for r in calls[0]}
    second = {(r.monitor, r.module) for r in calls[1]}
    assert {monitor for monitor, _ in second} == {
        "param_rms",
        "update_ratio",
        "logit_scale",
        "max_logit",
        "backward_error_q",
        "backward_error_k",
        "probe_loss",
        "log_z",
    }
    # The first call has no earlier weights, so no update ratio.
    assert second - first == {("update_ratio", name) for name, _ in model.named_parameters()} | {
        ("update_ratio", "model")
    }
    assert ("max_logit", "layers.1") in first
    assert all(bool(torch.isfinite(r.values).all()) for r in calls[1])


def test_update_ratio_and_probe_loss_by_hand() -> None:
    model = tiny_model()
    ids = torch.randint(0, 97, (2, 16), generator=torch.Generator().manual_seed(1))
    probe = Probe(ids)
    probe.measure(model)
    before = {name: p.detach().clone() for name, p in model.named_parameters()}
    with torch.no_grad():
        for parameter in model.parameters():
            parameter.mul_(1.5)
    readings = {(r.monitor, r.module): r.values for r in probe.measure(model)}

    # Every weight grew by half its size: each ratio is 0.5 / 1.5 of the new norm.
    for name in before:
        assert torch.allclose(readings["update_ratio", name], torch.tensor([1 / 3]))
    assert torch.allclose(readings["update_ratio", "model"], torch.tensor([1 / 3]))
    weight = model.model.embed_tokens.weight
    rms = weight.square().mean().sqrt()
    assert torch.allclose(readings["param_rms", "model.embed_tokens.weight"], rms[None])

    # The probe loss is the model's own next-token loss on the batch, under BF16 autocast.
    positions = torch.arange(16).expand(2, -1)
    batch = {"input_ids": ids, "attention_mask": torch.ones_like(ids, dtype=torch.bool)}
    with torch.no_grad(), torch.autocast("cpu", dtype=torch.bfloat16):
        logits = model({**batch, "position_ids": positions}).float()
    loss = F.cross_entropy(logits[:, :-1].flatten(0, 1), ids[:, 1:].flatten())
    assert torch.allclose(readings["probe_loss", "model"], loss[None], rtol=1e-3)
    log_z = logits.logsumexp(-1).mean()
    assert torch.allclose(readings["log_z", "model"], log_z[None], rtol=1e-3)


def test_a_probe_inside_a_training_steps_autocast_leaves_every_gradient() -> None:
    model = tiny_model()
    ids = torch.randint(0, 97, (2, 16), generator=torch.Generator().manual_seed(4))
    batch = {
        "input_ids": ids,
        "attention_mask": torch.ones_like(ids, dtype=torch.bool),
        "position_ids": torch.arange(16).expand(2, -1),
    }
    probe = Probe(ids)
    with torch.autocast("cpu", dtype=torch.bfloat16):
        probe.measure(model)
        logits = model(batch)
    loss = F.cross_entropy(logits[:, :-1].flatten(0, 1).float(), ids[:, 1:].flatten())
    loss.backward()
    # A cast the probe made without gradients must not stand in for a weight in the step.
    assert all(p.grad is not None for p in model.parameters())
