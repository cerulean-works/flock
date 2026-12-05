import dataclasses
import json
import math
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import torch
from transformers import LlamaForCausalLM, PreTrainedTokenizerFast, TopPLogitsWarper

from flock.eval.metrics import pass_at_k
from flock.eval.model import FlockCausalLM, ScoringModel
from flock.eval.requests import Generation, Sampling
from flock.eval.results import read_results
from flock.eval.run import EvalConfig, evaluate, prepare_task, score_prepared, score_task
from flock.eval.tasks import TASKS, Choice, GenerativeTask, Grade, MCDoc
from flock.eval.tasks.genqa import squad_f1
from flock.eval.tasks.gsm8k import GSM8K, gsm8k_answer, gsm8k_doc, gsm8k_generation_doc

from . import toy

TOY_GENERATIVE = next(task for task in toy.PROMPT_PATHS if isinstance(task, GenerativeTask))
GREEDY = Sampling(max_new_tokens=12, stops=("\n\n",))
SAMPLED = Sampling(max_new_tokens=12, stops=("\n\n",), temperature=0.9, top_p=0.8)
CONTEXTS = [
    "Question: Which gas do plants take in?\nAnswer:",
    "Question: 臺灣最高的山是哪一座？\nAnswer:",
    "The quick brown fox",
    "繁體中文的評估。 The lazy dog",
]


def reference_decode(
    lm: LlamaForCausalLM, context: list[int], sampling: Sampling, seed: int
) -> list[int]:
    """One context decoded alone, reading the whole sequence again at every step, with no cache and no padding: the oracle `generate`'s batches must match."""
    draws = torch.rand(sampling.max_new_tokens, generator=torch.Generator().manual_seed(seed))
    ids = list(context)
    written = []
    for step in range(sampling.max_new_tokens):
        logits = lm(input_ids=torch.tensor([ids])).logits[0, -1].float()
        if sampling.temperature == 0:
            token = int(logits.argmax())
        else:
            probs = (logits / sampling.temperature).softmax(-1).tolist()
            ranked = sorted(range(len(probs)), key=lambda i: -probs[i])
            kept, mass = [], 0.0
            for i in ranked:
                if mass >= sampling.top_p:
                    break
                kept.append(i)
                mass += probs[i]
            threshold, total = float(draws[step]) * mass, 0.0
            token = kept[-1]
            for i in kept:
                total += probs[i]
                if total > threshold:
                    token = i
                    break
        written.append(token)
        ids.append(token)
    return written


def generate_texts(scorer: ScoringModel, sampling: Sampling, order: list[int]) -> list[Generation]:
    contexts = scorer.encode_contexts([CONTEXTS[i] for i in order])
    return scorer.generate(contexts, sampling, [100 + i for i in order])


@pytest.mark.parametrize("sampling", [GREEDY, SAMPLED], ids=["greedy", "sampled"])
def test_generation_matches_decoding_each_context_alone_without_a_cache(
    lm: LlamaForCausalLM, tokenizer: PreTrainedTokenizerFast, sampling: Sampling
) -> None:
    # No stop the toy model writes, so every row runs to the cap and its tokens can be compared.
    no_stop = dataclasses.replace(sampling, stops=("@@@",))
    scorer = ScoringModel(lm, tokenizer, name="tiny@0")
    contexts = scorer.encode_contexts(CONTEXTS)
    seeds = [100 + i for i in range(len(CONTEXTS))]

    generations = scorer.generate(contexts, no_stop, seeds)

    for context, seed, generation in zip(contexts, seeds, generations, strict=True):
        expected = reference_decode(lm, context, no_stop, seed)
        # The end-of-sequence token ends a row, so compare the text before it.
        end = expected.index(tokenizer.eos_token_id) if tokenizer.eos_token_id in expected else None
        assert generation.text == scorer.decode(expected[:end])


@pytest.mark.parametrize("sampling", [GREEDY, SAMPLED], ids=["greedy", "sampled"])
def test_generation_does_not_depend_on_batch_size_or_order(
    lm: LlamaForCausalLM, tokenizer: PreTrainedTokenizerFast, sampling: Sampling
) -> None:
    one_batch = ScoringModel(lm, tokenizer, name="tiny@0", batch_tokens=4096)
    # A budget of 8 tokens fits one row at a time.
    one_row = ScoringModel(lm, tokenizer, name="tiny@0", batch_tokens=8)
    order = [0, 1, 2, 3]
    reverse = [3, 2, 1, 0]

    batched = generate_texts(one_batch, sampling, order)
    alone = generate_texts(one_row, sampling, order)
    reversed_order = generate_texts(one_batch, sampling, reverse)[::-1]

    assert batched == alone == reversed_order


def test_sampled_draws_follow_the_seed(
    lm: LlamaForCausalLM, tokenizer: PreTrainedTokenizerFast
) -> None:
    scorer = ScoringModel(lm, tokenizer, name="tiny@0")
    context = scorer.encode_contexts(CONTEXTS[:1])
    no_stop = dataclasses.replace(SAMPLED, stops=("@@@",), temperature=2.0, top_p=1.0)

    texts = {seed: scorer.generate(context, no_stop, [seed])[0].text for seed in range(6)}

    assert scorer.generate(context, no_stop, [3])[0].text == texts[3]
    assert len(set(texts.values())) > 1  # a hot distribution over 300 tokens


class FixedLogits(LlamaForCausalLM):
    """A transformers model whose next token is always one of the four tokens from `FIRST` on, with probabilities `NEXT`, whatever it reads."""

    # Byte tokens, past the special tokens at the start of the toy vocabulary.
    FIRST = 10
    NEXT = torch.tensor([0.5, 0.3, 0.15, 0.05]).log()

    def forward(  # ty: ignore[invalid-mutable-override]
        self, input_ids: torch.Tensor, **kwargs: object
    ) -> SimpleNamespace:
        logits = torch.full((len(input_ids), 1, self.config.vocab_size), -math.inf)
        logits[:, :, self.FIRST : self.FIRST + len(self.NEXT)] = self.NEXT
        # Any cache will do, since the logits ignore it.
        return SimpleNamespace(logits=logits, past_key_values=())


def test_top_p_keeps_the_tokens_transformers_keeps_in_their_shares(
    lm: LlamaForCausalLM, tokenizer: PreTrainedTokenizerFast
) -> None:
    fixed = FixedLogits(lm.config).eval()
    scorer = ScoringModel(fixed, tokenizer, name="fixed@0", batch_tokens=4096)
    # The two most likely tokens hold 0.8: 0.5 alone is below 0.6, so the second stays too.
    sampling = Sampling(max_new_tokens=1, stops=("@@@",), temperature=1.0, top_p=0.6)
    count = 4000

    generations = scorer.generate([[5]] * count, sampling, list(range(count)))
    # Each of the four byte tokens decodes to its own character.
    token_of = {scorer.decode([FixedLogits.FIRST + i]): i for i in range(len(FixedLogits.NEXT))}
    tokens = [token_of[generation.text] for generation in generations]

    warped = TopPLogitsWarper(0.6)(torch.zeros(1, 1), FixedLogits.NEXT[None].clone())
    assert {i for i, logit in enumerate(warped[0].tolist()) if logit > -math.inf} == set(tokens)
    share = tokens.count(0) / count
    # 0.5 / 0.8 of the kept mass, within four standard errors.
    assert abs(share - 0.625) < 4 * math.sqrt(0.625 * 0.375 / count)


def generations_of(
    scorer: ScoringModel, rows: list[list[int]], sampling: Sampling
) -> list[Generation]:
    """`generate` on contexts of one token each, with `_decode` writing `rows` instead of the model."""
    scorer._decode = (  # ty: ignore[invalid-assignment]
        lambda contexts, sampling, steps, draws, end_ids: rows
    )
    return scorer.generate([[5]] * len(rows), sampling)


def test_a_continuation_is_cut_before_its_first_stop_and_counts_the_token_that_completed_it(
    scorer: ScoringModel, tokenizer: PreTrainedTokenizerFast
) -> None:
    sampling = Sampling(max_new_tokens=40, stops=("Question:", "\n\n"))
    before = " 玉山 is 3,952 m."
    tokens = tokenizer.encode(before + "\n\nQuestion: next", add_special_tokens=False)
    stop_at = next(n for n in range(1, len(tokens) + 1) if "\n\n" in scorer.decode(tokens[:n]))

    (generation,) = generations_of(scorer, [tokens], sampling)

    # Multi-byte characters decode whole, and the stop's own text is dropped.
    assert generation == Generation(text=before, num_tokens=stop_at, cap_hit=False, tokens_cut=0)


def test_the_text_is_cut_at_the_stop_that_ended_the_continuation(
    scorer: ScoringModel, tokenizer: PreTrainedTokenizerFast
) -> None:
    # " ab cd ef" starts first but completes after " cd", which ends the continuation.
    sampling = Sampling(max_new_tokens=40, stops=(" ab cd ef", " cd"))
    tokens = tokenizer.encode(" ab cd ef", add_special_tokens=False)
    stop_at = next(n for n in range(1, len(tokens) + 1) if " cd" in scorer.decode(tokens[:n]))
    assert stop_at < len(tokens)

    (generation,) = generations_of(scorer, [tokens], sampling)

    assert generation == Generation(text=" ab", num_tokens=stop_at, cap_hit=False, tokens_cut=0)


def test_the_end_of_sequence_token_ends_a_continuation_and_the_cap_marks_one_cut_short(
    scorer: ScoringModel, tokenizer: PreTrainedTokenizerFast
) -> None:
    sampling = Sampling(max_new_tokens=6, stops=("\n\n",))
    words = tokenizer.encode(" fox", add_special_tokens=False)
    eos = tokenizer.eos_token_id
    ended = (words + [eos] + words * 6)[:6]
    capped = (words * 6)[:6]
    assert len(words) < 5

    ends, caps = generations_of(scorer, [ended, capped], sampling)

    assert ends == Generation(" fox", len(words) + 1, cap_hit=False, tokens_cut=0)
    assert caps == Generation(scorer.decode(capped), 6, cap_hit=True, tokens_cut=0)


def test_a_long_context_loses_tokens_from_the_left_to_make_room(
    lm: LlamaForCausalLM, tokenizer: PreTrainedTokenizerFast
) -> None:
    scorer = ScoringModel(lm, tokenizer, name="tiny@0", max_length=20)
    sampling = Sampling(max_new_tokens=8, stops=("@@@",))

    (generation,) = scorer.generate([list(range(3, 33))], sampling)

    assert generation.tokens_cut == 30 - (20 - 8)


def test_a_cap_past_the_model_length_keeps_contexts_whole_and_ends_rows_at_it(
    monkeypatch: pytest.MonkeyPatch, lm: LlamaForCausalLM, tokenizer: PreTrainedTokenizerFast
) -> None:
    scorer = ScoringModel(lm, tokenizer, name="tiny@0", max_length=20)
    sampling = Sampling(max_new_tokens=32, stops=("@@@",))
    decode = ScoringModel._decode
    widths = []

    def spy(
        self: ScoringModel,
        contexts: list[list[int]],
        sampling: Sampling,
        steps: int,
        draws: torch.Tensor | None,
        end_ids: set[int],
    ) -> list[list[int]]:
        widths.append(max(len(ids) for ids in contexts) + steps)
        return decode(self, contexts, sampling, steps, draws, end_ids)

    monkeypatch.setattr(ScoringModel, "_decode", spy)
    short, long, too_long = scorer.generate([[5] * 4, [6] * 12, [7] * 25], sampling)
    # No batch pads past the model's length: rows of different caps aren't batched together.
    assert widths == [20, 20, 20]

    # Each row fills the model's length, after a context kept whole when it fits at all.
    assert (short.num_tokens, short.cap_hit, short.tokens_cut) == (16, True, 0)
    assert (long.num_tokens, long.cap_hit, long.tokens_cut) == (8, True, 0)
    assert (too_long.num_tokens, too_long.cap_hit, too_long.tokens_cut) == (1, True, 6)
    # The longer row stopped at its own cap, as it would decoding alone.
    (alone,) = scorer.generate([[6] * 12], sampling)
    assert long == alone


def test_generation_refuses_what_it_cannot_decode(
    lm: LlamaForCausalLM, tokenizer: PreTrainedTokenizerFast
) -> None:
    scorer = ScoringModel(lm, tokenizer, name="tiny@0")
    with pytest.raises(ValueError, match="one seed per context"):
        scorer.generate([[5], [6]], SAMPLED, [1])
    with pytest.raises(ValueError, match="no token ids"):
        scorer.generate([[]], GREEDY)
    with pytest.raises(ValueError, match="no room to write"):
        ScoringModel(lm, tokenizer, name="tiny@0", max_length=1).generate([[5]], GREEDY)

    flock = ScoringModel(FlockCausalLM(lm.model), tokenizer, name="flock:a/b@1", max_length=64)
    with pytest.raises(TypeError, match="key-value cache"):
        flock.generate([[5]], GREEDY)


def test_generation_takes_no_contexts_and_a_tiny_temperature(scorer: ScoringModel) -> None:
    assert scorer.generate([], SAMPLED, []) == []
    cold = dataclasses.replace(SAMPLED, temperature=1e-38)
    (greedy,), (sampled,) = scorer.generate([[5]], GREEDY), scorer.generate([[5]], cold, [7])
    # Near zero, sampling picks the most likely token, as greedy decoding does.
    assert sampled.text == greedy.text


def test_generation_refuses_a_model_that_returns_no_cache(
    monkeypatch: pytest.MonkeyPatch, lm: LlamaForCausalLM, tokenizer: PreTrainedTokenizerFast
) -> None:
    # As RWKV returns its `state` instead of a key-value cache.
    forward = lm.forward

    def without_cache(*args: Any, **kwargs: Any) -> Any:
        output = forward(*args, **kwargs)
        output.past_key_values = None
        return output

    monkeypatch.setattr(lm, "forward", without_cache)
    with pytest.raises(TypeError, match="no key-value cache"):
        ScoringModel(lm, tokenizer, name="tiny@0").generate([[5]], GREEDY)


@pytest.mark.parametrize(
    ("kwargs", "match"),
    [
        ({"max_new_tokens": 0}, "max_new_tokens"),
        ({"stops": ("",)}, "empty"),
        ({"temperature": -0.1}, "temperature"),
        ({"temperature": math.nan}, "temperature"),
        ({"temperature": 1.0, "top_p": 0.0}, "top_p"),
    ],
)
def test_sampling_refuses_settings_that_decode_nothing(kwargs: dict[str, Any], match: str) -> None:
    with pytest.raises(ValueError, match=match):
        dataclasses.replace(Sampling(max_new_tokens=4, stops=("\n",)), **kwargs)


def test_a_generative_task_refuses_repeated_greedy_samples() -> None:
    with pytest.raises(ValueError, match="greedy decoding writes one continuation"):
        dataclasses.replace(TOY_GENERATIVE, sampling=GREEDY, samples=2)
    with pytest.raises(ValueError, match="at least 1"):
        dataclasses.replace(TOY_GENERATIVE, samples=0)


def test_the_task_hash_covers_the_sampling_and_the_samples_but_not_the_grader() -> None:
    docs, shots = TOY_GENERATIVE.load()
    base = TOY_GENERATIVE.requests(docs, shots).hash

    def hashed(task: GenerativeTask) -> str:
        return task.requests(docs, shots).hash

    assert hashed(dataclasses.replace(TOY_GENERATIVE, samples=4)) != base
    hotter = dataclasses.replace(TOY_GENERATIVE.sampling, temperature=1.0)
    assert hashed(dataclasses.replace(TOY_GENERATIVE, sampling=hotter)) != base
    assert (
        hashed(dataclasses.replace(TOY_GENERATIVE, grade=lambda text, references: Grade(text, 0.0)))
        == base
    )
    # A doc's id keys its samples' draws, so renumbering a doc changes the hash.
    renumbered = [dataclasses.replace(docs[0], id="other"), *docs[1:]]
    assert TOY_GENERATIVE.requests(renumbered, shots).hash != base


def test_the_task_hash_says_which_doc_each_reference_grades() -> None:
    def docs(*groups: tuple[str, ...]) -> list[MCDoc]:
        return [
            MCDoc(id=str(i), choices=tuple(Choice("Q:", f" {r}") for r in group), gold=0)
            for i, group in enumerate(groups)
        ]

    def hashed(*groups: tuple[str, ...]) -> str:
        return TOY_GENERATIVE.requests(docs(*groups), TOY_GENERATIVE.load()[1]).hash

    # The same requests in the same order, split between the two docs differently.
    assert hashed(("A", "B"), ("C",)) != hashed(("A",), ("B", "C"))
    assert hashed(("A", "B"), ("C",)) == hashed(("A", "B"), ("C",))


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("So the answer is 18.", "18"),
        ("She pays $1,234,567 in all. So the answer is 1,234,567.", "1234567"),
        ("It falls to -3 degrees. So the answer is -3.", "-3"),
        # A plus sign reads as OLMES reads it: dropped before an integer, kept before a decimal.
        ("It rose by +3.", "3"),
        ("It rose by +2.5", "+2.5"),
        ("The ratio is 0.25, or 2.50 dollars.", "2.50"),
        ("He had 5 apples and gave away .5 of one", ".5"),
        ("No number here.", "no number here"),
        ("", ""),
    ],
)
def test_gsm8k_reads_the_last_number_with_its_sign(text: str, expected: str) -> None:
    assert gsm8k_answer(text) == expected


def test_gsm8k_generation_doc_keeps_the_prompt_and_examples_and_reads_the_answer() -> None:
    row = {"index": 7, "question": "What is 2 - 5?", "answer": "2 - 5 = -3\n#### -3"}

    doc = gsm8k_generation_doc(row)

    assert doc.choices[0].context == gsm8k_doc(row).choices[0].context
    assert doc.choices[0].continuation == "-3"
    assert doc.example_text == gsm8k_doc(row).example_text
    assert GSM8K.requests([doc], []).requests[0].context == "Question: What is 2 - 5?\nAnswer:"


def test_gsm8k_is_registered_with_olmo3_base_main_settings() -> None:
    assert TASKS["gsm8k"] is GSM8K
    assert GSM8K.sampling == Sampling(
        max_new_tokens=512,
        stops=("Question:", "</s>", "<|im_end|>", "\n\n"),
        temperature=0.6,
        top_p=0.6,
    )
    assert GSM8K.samples == 8
    assert GSM8K.reported_metrics == ("pass_at_1", "pass_at_1_stderr")


def olmes_pass_at_k(n: int, c: int, k: int) -> float:
    """OLMES's `estimate_pass_at_k_1doc`, its product form."""
    if n - c < k:
        return 1.0
    return 1.0 - math.prod(1.0 - k / i for i in range(n - c + 1, n + 1))


@pytest.mark.parametrize(
    ("n", "c", "k"), [(8, 0, 1), (8, 3, 1), (8, 8, 1), (8, 3, 2), (8, 7, 4), (5, 1, 5)]
)
def test_pass_at_k_is_the_unbiased_estimate(n: int, c: int, k: int) -> None:
    assert pass_at_k(n, c, k) == pytest.approx(olmes_pass_at_k(n, c, k))
    if k == 1:
        assert pass_at_k(n, c, k) == pytest.approx(c / n)


@pytest.mark.parametrize(("n", "c", "k"), [(8, 9, 1), (8, -1, 1), (8, 2, 0), (8, 2, 9)])
def test_pass_at_k_refuses_impossible_counts(n: int, c: int, k: int) -> None:
    with pytest.raises(ValueError):
        pass_at_k(n, c, k)


def test_a_generative_task_scores_the_share_of_right_samples_and_writes_each_one(
    scorer: ScoringModel, tmp_path: Path
) -> None:
    result = score_task(scorer, TOY_GENERATIVE, out=tmp_path)
    again = score_prepared(scorer, prepare_task(scorer, TOY_GENERATIVE), out=tmp_path / "again")

    lines = (tmp_path / "predictions" / "toy:generative.jsonl").read_text().splitlines()
    header, rows = json.loads(lines[0]), [json.loads(line) for line in lines[1:]]
    assert [shot["id"] for shot in header["prompt"]["shots"]] == ["shot-2", "shot-1"]
    assert [row["id"] for row in rows] == ["q-1", "q-2"]
    for row in rows:
        assert len(row["samples"]) == TOY_GENERATIVE.samples
        right = [sample["answer"] == row["answer"] for sample in row["samples"]]
        assert [sample["correct"] for sample in row["samples"]] == right
        assert row["pass_at_1"] == sum(right) / len(right)
        assert all(sample["num_tokens"] <= 6 for sample in row["samples"])
        assert row["source_index"] in (0, 1) and "prompt_hash" in row
    # The same draws for the same docs: a rerun writes the same continuations.
    again_lines = (tmp_path / "again" / "predictions" / "toy:generative.jsonl").read_text()
    assert again_lines.splitlines() == lines

    shares = [row["pass_at_1"] for row in rows]
    assert result.metrics["pass_at_1"] == pytest.approx(sum(shares) / 2)
    standard_error = abs(shares[0] - shares[1]) / 2  # the stdev of two values, over sqrt(2)
    assert result.metrics["pass_at_1_stderr"] == pytest.approx(standard_error)
    assert result.metrics == again.metrics and result.task_hash == again.task_hash
    assert result.truncation.requests == 0


def test_a_generative_task_scored_by_f1_grades_each_doc_against_its_references(
    scorer: ScoringModel, tmp_path: Path
) -> None:
    task = next(task for task in toy.PROMPT_PATHS if task.name == "toy:generative_f1")
    assert isinstance(task, GenerativeTask)

    result = score_task(scorer, task, out=tmp_path)

    lines = (tmp_path / "predictions" / "toy:generative_f1.jsonl").read_text().splitlines()
    rows = [json.loads(line) for line in lines[1:]]
    for row, doc in zip(rows, task.load()[0], strict=True):
        references = [choice.continuation for choice in doc.choices]
        assert len(references) > 1
        assert row["answer"] == references[0]
        assert row["references"] == references
        (sample,) = row["samples"]
        assert "correct" not in sample
        assert sample["f1"] == squad_f1(sample["text"], tuple(references)).score
        assert row["f1"] == sample["f1"]
    assert result.metrics["f1"] == pytest.approx(sum(row["f1"] for row in rows) / 2)
    assert set(result.metrics) == {"f1", "f1_stderr"}
    # Each doc's context is decoded once, whatever its number of references.
    assert result.truncation.requests == 0


def test_a_generative_task_takes_pass_at_1_or_f1() -> None:
    with pytest.raises(ValueError, match="pass_at_1 or f1"):
        dataclasses.replace(TOY_GENERATIVE, primary_metric="exact_match")


def test_references_of_one_doc_share_its_context(scorer: ScoringModel) -> None:
    def two_contexts(row: dict[str, Any]) -> MCDoc:
        return MCDoc(id=row["id"], choices=(Choice("a", " b"), Choice("c", " d")), gold=0)

    with pytest.raises(ValueError, match="references with different contexts"):
        prepare_task(scorer, dataclasses.replace(TOY_GENERATIVE, to_doc=two_contexts))


def test_a_limited_run_draws_the_samples_the_full_run_draws(
    scorer: ScoringModel, tmp_path: Path
) -> None:
    score_task(scorer, TOY_GENERATIVE, out=tmp_path / "full")
    score_task(scorer, TOY_GENERATIVE, limit=1, out=tmp_path / "limit")

    def rows(folder: str) -> list[dict[str, Any]]:
        lines = (tmp_path / folder / "predictions" / "toy:generative.jsonl").read_text()
        return [json.loads(line) for line in lines.splitlines()[1:]]

    assert rows("limit") == rows("full")[:1]


def test_a_generative_task_reports_only_the_metrics_it_names(scorer: ScoringModel) -> None:
    task = dataclasses.replace(TOY_GENERATIVE, metrics=("pass_at_1",))

    assert set(score_task(scorer, task).metrics) == {"pass_at_1"}


def test_evaluate_refuses_a_flock_model_on_a_generative_task_before_scoring(
    lm: LlamaForCausalLM,
    tokenizer: PreTrainedTokenizerFast,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    flock = ScoringModel(FlockCausalLM(lm.model), tokenizer, name="flock:a/b@1", max_length=64)
    monkeypatch.setattr(ScoringModel, "from_pretrained", lambda *args, **kwargs: flock)
    monkeypatch.setitem(TASKS, "toy", toy.TASK)
    monkeypatch.setitem(TASKS, "toy:generative", TOY_GENERATIVE)

    with pytest.raises(TypeError, match="can't generate"):
        evaluate(EvalConfig("flock:a/b@1", tasks=("toy", "toy:generative"), out=tmp_path / "run"))
    assert not (tmp_path / "run").exists()


def test_written_generative_rows_read_back_without_their_header(
    scorer: ScoringModel, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ScoringModel, "from_pretrained", lambda *args, **kwargs: scorer)
    monkeypatch.setitem(TASKS, "toy:generative", TOY_GENERATIVE)

    evaluate(EvalConfig("tiny@0", tasks=("toy:generative",), out=tmp_path))

    rows = read_results(str(tmp_path)).predictions("toy:generative")
    assert rows is not None and [row["id"] for row in rows] == ["q-1", "q-2"]
