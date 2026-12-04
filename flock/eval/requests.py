"""What a task asks a model to score, and what the model answers."""

from dataclasses import dataclass

import torch


@dataclass(frozen=True, slots=True)
class Request:
    """
    One loglikelihood request: the log-probability of `continuation` given `context`.

    Args:
        context (`str`):
            The text the model conditions on. See [`~eval.model.ScoringModel.encode`] for how an empty one is scored.
        continuation (`str`):
            The text being scored, usually starting with a space (`" Paris"`).
    """

    context: str
    continuation: str


@dataclass(frozen=True, slots=True)
class TokenValues:
    """
    Per-token values of many token sequences, one after another: sequence `i` holds the next `lengths[i]` tokens of each array. Each value is of the model's distribution at the position that predicts the token, in FP32 as scoring computes it.

    Args:
        lengths (`tuple[int, ...]`):
            Each sequence's number of tokens, 0 for a sequence not asked for.
        token_ids (`torch.Tensor`):
            int64 `[sum(lengths)]` on the CPU, the tokens.
        logprob (`torch.Tensor`):
            FP32 `[sum(lengths)]`, each token's natural-log probability.
        rank (`torch.Tensor`):
            int64 `[sum(lengths)]`, 1 plus the number of tokens more likely than it, so the most likely token has rank 1.
        entropy (`torch.Tensor`):
            FP32 `[sum(lengths)]`, the entropy in nats of the distribution the token was drawn against. Its negative is that distribution's mean log-probability, Min-K%++'s mu (Zhang et al. 2024, arXiv 2404.02936).
        top1_logprob (`torch.Tensor`):
            FP32 `[sum(lengths)]`, the log-probability of the most likely token.
        logprob_std (`torch.Tensor`):
            FP32 `[sum(lengths)]`, the standard deviation of the log-probability over the distribution, Min-K%++'s sigma.
    """

    lengths: tuple[int, ...]
    token_ids: torch.Tensor
    logprob: torch.Tensor
    rank: torch.Tensor
    entropy: torch.Tensor
    top1_logprob: torch.Tensor
    logprob_std: torch.Tensor


@dataclass(frozen=True, slots=True)
class Scores:
    """
    The model's answers to a list of requests, one per request, in request order, on the model's device. [`~eval.model.ScoringModel.rolling_loglikelihood`] answers one per text, a text standing for the continuation.

    Args:
        logprob (`torch.Tensor`):
            float32 `[len(requests)]`, the summed natural-log probability of each continuation's tokens. FP64 from `rolling_loglikelihood`, whose sums run over long texts.
        num_tokens (`torch.Tensor`):
            int64 `[len(requests)]`, the number of tokens each continuation was scored over.
        tokens_cut (`torch.Tensor`):
            int64 `[len(requests)]`, the number of tokens cut from the left of each context to fit `max_length`, 0 if it fit.
        is_greedy (`torch.Tensor`):
            bool `[len(requests)]`, whether every continuation token is the model's most likely next token, so greedy decoding would produce the continuation.
        continuation_tokens (`TokenValues`, *optional*):
            Each continuation's per-token values, one sequence per request, if asked for.
    """

    logprob: torch.Tensor
    num_tokens: torch.Tensor
    tokens_cut: torch.Tensor
    is_greedy: torch.Tensor
    continuation_tokens: TokenValues | None = None


@dataclass(frozen=True, slots=True)
class Sampling:
    """
    How a generative task decodes a continuation after its context, as OLMES's `generation_kwargs` give it (`oe_eval/configs/tasks.py`).

    Args:
        max_new_tokens (`int`):
            The most tokens written after the context, OLMES's `max_gen_toks`.
        stops (`tuple[str, ...]`):
            Texts that end a continuation where they first appear, OLMES's `stop_sequences`. The continuation is cut before the earliest one. The tokenizer's end-of-sequence tokens always end it too.
        temperature (`float`, *optional*, defaults to `0.0`):
            The temperature of each next-token distribution, or 0 for greedy decoding.
        top_p (`float`, *optional*, defaults to `1.0`):
            Nucleus sampling: each token is drawn from the most likely tokens whose probabilities, after the temperature, add up to `top_p`, the smallest such set (Holtzman et al. 2020, arXiv 1904.09751). Unused by greedy decoding.

    Raises:
        `ValueError`: if `max_new_tokens` is below 1, a stop is empty, `temperature` is negative or NaN, or `top_p` isn't in (0, 1].
    """

    max_new_tokens: int
    stops: tuple[str, ...]
    temperature: float = 0.0
    top_p: float = 1.0

    def __post_init__(self) -> None:
        if self.max_new_tokens < 1:
            raise ValueError(f"max_new_tokens must be at least 1, got {self.max_new_tokens}")
        # `str.find("")` is 0, which would cut every continuation to nothing.
        if "" in self.stops:
            raise ValueError("a stop can't be empty")
        # Written so that NaN fails too.
        if not self.temperature >= 0:
            raise ValueError(f"temperature must be 0 or more, got {self.temperature}")
        if not 0 < self.top_p <= 1:
            raise ValueError(f"top_p must be in (0, 1], got {self.top_p}")


@dataclass(frozen=True, slots=True)
class Generation:
    """
    One continuation a model wrote, on the host.

    Args:
        text (`str`):
            The continuation, cut before the first stop, without end-of-sequence tokens.
        num_tokens (`int`):
            The tokens written, through the one that ended the continuation: the token that completed a stop or the end-of-sequence token, as vLLM counts a completion's `token_ids`.
        cap_hit (`bool`):
            Whether the continuation ran to its cap without a stop or an end-of-sequence token, so it may be cut short: `max_new_tokens`, or where it filled the model's `max_length` when `max_new_tokens` leaves no room for a context.
        tokens_cut (`int`):
            Context tokens cut from the left so the context and `max_new_tokens` fit the model.
    """

    text: str
    num_tokens: int
    cap_hit: bool
    tokens_cut: int
