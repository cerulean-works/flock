from __future__ import annotations

import dataclasses
import random
from typing import TYPE_CHECKING

import datasets
import pytest
import torch

from flock.eval.metrics import MULTIPLE_CHOICE_METRICS
from flock.eval.requests import Scores
from flock.eval.tasks import (
    TASKS,
    Choice,
    Dataset,
    Fewshot,
    GoldOnlyTask,
    MCDoc,
    Truncation,
    cloze,
)
from flock.eval.tasks.arc import ARC_EASY, arc_doc

from .toy import ROWS, TASK, not_about_bees, two_asks

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Any


@pytest.mark.parametrize(
    ("primary_metric", "unconditional_context"),
    [
        pytest.param("acc_per_chars", "Answer:", id="unknown-name"),
        pytest.param("acc_uncond", None, id="uncond-without-context"),
    ],
)
def test_task_rejects_unreported_primary_metric(
    primary_metric: str, unconditional_context: str | None
) -> None:
    with pytest.raises(ValueError, match="primary_metric"):
        dataclasses.replace(
            TASK, primary_metric=primary_metric, unconditional_context=unconditional_context
        )


def test_arc_doc_maps_letter_and_digit_keys() -> None:
    assert arc_doc(ROWS["train"][0]) == MCDoc(
        "shot-1", cloze("Which gas do plants take in?", ("oxygen", "carbon dioxide")), 1
    )
    assert arc_doc(ROWS["train"][1]).gold == 0


def test_load_keeps_fewshot_order_and_limit() -> None:
    docs, shots = TASK.load(limit=1)
    assert [d.id for d in docs] == ["q-1"]
    assert [s.id for s in shots] == ["shot-2", "shot-1"]


def test_keep_filters_scored_rows_before_limit_and_leaves_examples_and_hash_alone() -> None:
    task = dataclasses.replace(TASK, keep=not_about_bees)

    docs, shots = task.load(limit=1)
    assert [d.id for d in docs] == ["q-2"]  # q-1 is dropped before the limit takes the first
    assert [s.id for s in shots] == ["shot-2", "shot-1"]

    # The predicate isn't hashed, but the docs it keeps are.
    assert task.requests(docs, shots).hash == TASK.requests(docs, shots).hash
    assert task.requests(*task.load()).hash != TASK.requests(*TASK.load()).hash


def test_expand_makes_several_docs_of_a_row_that_keep_its_source() -> None:
    task = dataclasses.replace(TASK, expand=two_asks)

    docs, _ = task.load()

    assert [doc.id for doc in docs] == ["q-1", "q-1-again", "q-2", "q-2-again"]
    assert docs[1].choices[0].context == "Question: Again: What do bees make?\nAnswer:"
    # Both docs of a row point at it: its position and its hash as the dataset gives it.
    assert docs[0].source == docs[1].source
    assert [doc.source.index for doc in docs if doc.source is not None] == [0, 0, 1, 1]
    # Not hashed itself, but the docs it makes are.
    assert task.requests(*task.load(limit=2)).hash != TASK.requests(*TASK.load()).hash


def test_sample_draws_olmes_docs_in_its_order_before_limit_and_isnt_hashed() -> None:
    task = dataclasses.replace(TASK, expand=two_asks, sample=3)
    every = [doc.id for doc in dataclasses.replace(task, sample=None).load()[0]]

    docs, _ = task.load()

    # OLMES's `Random(1234).sample(docs, limit)` over the expanded docs, in the order drawn.
    assert [doc.id for doc in docs] == random.Random(1234).sample(every, 3)
    assert [doc.id for doc in task.load(limit=2)[0]] == [doc.id for doc in docs[:2]]
    # As many or more than the rows: every doc, in its order.
    assert [doc.id for doc in dataclasses.replace(task, sample=4).load()[0]] == every
    unsampled = dataclasses.replace(task, sample=None)
    assert task.requests(docs, []).hash == unsampled.requests(docs, []).hash


def test_sample_refuses_below_one() -> None:
    with pytest.raises(ValueError, match="sample must be at least 1"):
        dataclasses.replace(TASK, sample=0)


@pytest.mark.parametrize("limit", [0, -1])
def test_load_rejects_limit_below_one(limit: int) -> None:
    with pytest.raises(ValueError, match="at least 1"):
        TASK.load(limit=limit)


def test_row_index_numbers_rows_per_split(
    monkeypatch: pytest.MonkeyPatch, real_load: Callable[..., list[dict[str, Any]]]
) -> None:
    splits = {"dev": [{"q": "a"}, {"q": "b"}], "test": [{"q": "c"}]}
    monkeypatch.setattr(
        datasets,
        "load_dataset",
        lambda *args, split, **kwargs: datasets.Dataset.from_list(splits[split]),
    )
    dataset = Dataset("cerulean/toy", "0" * 40, None, "test", row_index=True)

    assert real_load(dataset, "dev") == [{"q": "a", "index": 0}, {"q": "b", "index": 1}]
    assert real_load(dataset) == [{"q": "c", "index": 0}]
    assert real_load(dataclasses.replace(dataset, row_index=False)) == [{"q": "c"}]


def test_row_index_task_needs_an_index_in_written_out_examples() -> None:
    numbered = dataclasses.replace(TASK.dataset, row_index=True)
    with pytest.raises(ValueError, match="needs an index in each written-out example"):
        dataclasses.replace(TASK, dataset=numbered, fewshot=Fewshot(rows=({"q": "a"},)))
    # With the index present the task defines fine.
    dataclasses.replace(TASK, dataset=numbered, fewshot=Fewshot(rows=({"q": "a", "index": 0},)))


def test_row_index_rejects_an_index_column(
    monkeypatch: pytest.MonkeyPatch, real_load: Callable[..., list[dict[str, Any]]]
) -> None:
    rows = datasets.Dataset.from_list([{"index": 7}])
    monkeypatch.setattr(datasets, "load_dataset", lambda *args, **kwargs: rows)
    with pytest.raises(ValueError, match="test: the rows already have an index column"):
        real_load(Dataset("cerulean/toy", "0" * 40, None, "test", row_index=True))


def test_load_rejects_unknown_fewshot_id() -> None:
    task = dataclasses.replace(TASK, fewshot=Fewshot("train", ("shot-1", "nope")))
    with pytest.raises(KeyError, match="nope"):
        task.load()


def test_context_matches_olmes_format() -> None:
    assert TASK.requests(*TASK.load()).requests[0].context == (
        "Question: 臺灣最高的山是哪一座？\nAnswer: 玉山\n\n"
        "Question: Which gas do plants take in?\nAnswer: carbon dioxide\n\n"
        "Question: What do bees make?\nAnswer:"
    )


def test_requests_cover_every_choice_then_the_unconditional_ones() -> None:
    built = TASK.requests(*TASK.load())
    assert len(built.requests) == 2 * (3 + 4)
    contexted, uncond = built.requests[:7], built.requests[7:]
    assert [r.continuation for r in contexted] == [
        " honey",
        " milk",
        " silk",
        " 石頭",
        " 蘋果",
        " 椅子",
        " 雲",
    ]
    assert all(r.context.endswith("What do bees make?\nAnswer:") for r in contexted[:3])
    assert [r.context for r in uncond] == ["Answer:"] * 7
    assert [r.continuation for r in uncond] == [r.continuation for r in contexted]


def uniform_scores(n: int, tokens_cut: list[int] | None = None) -> Scores:
    """Scores for `n` requests: log-probability 0, one token each, not greedy, and `tokens_cut` (default none)."""
    cut = torch.tensor(tokens_cut) if tokens_cut is not None else torch.zeros(n, dtype=torch.int64)
    return Scores(
        torch.zeros(n), torch.ones(n, dtype=torch.int64), cut, torch.zeros(n, dtype=torch.bool)
    )


def test_choice_scores_lays_requests_out_per_doc() -> None:
    built = TASK.requests(*TASK.load())
    n = len(built.requests)
    # Request i scores -i with i + 1 tokens, and only odd requests are greedy, so each cell shows
    # which request it came from.
    scores = Scores(
        -torch.arange(n, dtype=torch.float32),
        torch.arange(n) + 1,
        torch.zeros_like(torch.arange(n)),
        torch.arange(n) % 2 == 1,
    )
    layout = built.choice_scores(scores)

    # Doc 0 has 3 choices (requests 0 to 2), doc 1 has 4 (requests 3 to 6).
    assert layout.valid.tolist() == [[True, True, True, False], [True, True, True, True]]
    assert layout.logprob[:, :3].tolist() == [[0, -1, -2], [-3, -4, -5]]
    assert layout.logprob[1, 3].item() == -6
    assert layout.num_tokens[0, :3].tolist() == [1, 2, 3]
    assert layout.is_greedy[1].tolist() == [True, False, True, False]
    assert layout.gold.tolist() == [0, 1]

    # The unconditional requests follow the 7 conditional ones, so doc 1's are 7 + 3 to 7 + 6.
    assert layout.logprob_uncond is not None
    assert layout.logprob_uncond[1].tolist() == [-10, -11, -12, -13]


def test_choice_scores_counts_leading_space_and_bytes() -> None:
    built = TASK.requests(*TASK.load())
    n = len(built.requests)
    layout = built.choice_scores(uniform_scores(n))

    # " 石頭": a space and two 3-byte characters
    assert layout.num_chars[1, 0].item() == 3
    assert layout.num_bytes[1, 0].item() == 7
    assert layout.num_bytes[0, 0].item() == len(" honey")


def test_without_unconditional_context_there_is_no_pmi() -> None:
    task = dataclasses.replace(TASK, unconditional_context=None)
    built = task.requests(*task.load())
    assert len(built.requests) == 7
    n = len(built.requests)
    layout = built.choice_scores(uniform_scores(n))
    assert layout.logprob_uncond is None


def test_choice_scores_rejects_mismatched_request_count() -> None:
    built = TASK.requests(*TASK.load())
    broken = dataclasses.replace(built, requests=built.requests[:-1])
    n = len(broken.requests)
    with pytest.raises(ValueError, match="13 requests for 7 choices"):
        broken.choice_scores(uniform_scores(n))


def test_choice_scores_rejects_no_docs() -> None:
    built = TASK.requests([], [])
    with pytest.raises(ValueError, match="no docs"):
        built.choice_scores(uniform_scores(0))


def test_truncation_is_zero_when_nothing_is_cut() -> None:
    built = TASK.requests(*TASK.load())
    assert built.truncation(uniform_scores(len(built.requests))) == Truncation(0, 0, 0)


def test_truncation_counts_requests_and_their_docs() -> None:
    built = TASK.requests(*TASK.load())
    # Doc 1's first choice (request 3) and doc 0's first unconditional request (7 + 0) are cut:
    # two requests in two docs. Mapping the unconditional half to the wrong docs would give 1.
    cut = [0] * len(built.requests)
    cut[3], cut[7 + 0] = 5, 2
    assert built.truncation(uniform_scores(len(cut), cut)) == Truncation(
        requests=2, docs=2, max_tokens_cut=5
    )

    # A request and its own unconditional twin (7 + 3) are one doc.
    cut[7 + 0], cut[7 + 3] = 0, 2
    assert built.truncation(uniform_scores(len(cut), cut)) == Truncation(
        requests=2, docs=1, max_tokens_cut=5
    )


def test_truncation_rejects_no_docs() -> None:
    with pytest.raises(ValueError, match="no docs"):
        TASK.requests([], []).truncation(uniform_scores(0))


def test_hash_is_stable() -> None:
    docs, shots = TASK.load()
    base = TASK.requests(docs, shots).hash
    assert base == TASK.requests(*TASK.load()).hash
    assert len(base) == 64


@pytest.mark.parametrize(
    "change",
    [
        pytest.param(lambda docs, shots: TASK.requests(docs[:1], shots), id="docs"),
        pytest.param(lambda docs, shots: TASK.requests(docs, shots[:1]), id="shots"),
        pytest.param(
            lambda docs, shots: TASK.requests(
                [dataclasses.replace(docs[0], gold=2), docs[1]], shots
            ),
            id="gold",
        ),
        pytest.param(
            lambda docs, shots: dataclasses.replace(TASK, description="Science.\n\n").requests(
                docs, shots
            ),
            id="description",
        ),
        pytest.param(
            lambda docs, shots: dataclasses.replace(TASK, unconditional_context=None).requests(
                docs, shots
            ),
            id="uncond",
        ),
        pytest.param(
            lambda docs, shots: dataclasses.replace(
                TASK, dataset=Dataset("cerulean/toy", "1" * 40, None, "test")
            ).requests(docs, shots),
            id="revision",
        ),
        pytest.param(
            lambda docs, shots: dataclasses.replace(TASK, name="toy2").requests(docs, shots),
            id="name",
        ),
        pytest.param(
            lambda docs, shots: dataclasses.replace(TASK, primary_metric="acc_raw").requests(
                docs, shots
            ),
            id="primary-metric",
        ),
        pytest.param(
            lambda docs, shots: dataclasses.replace(TASK, metrics=("acc_per_char",)).requests(
                docs, shots
            ),
            id="metrics",
        ),
    ],
)
def test_hash_tracks_what_is_scored(change: Callable[..., Any]) -> None:
    docs, shots = TASK.load()
    assert change(docs, shots).hash != TASK.requests(docs, shots).hash


def test_hash_leaves_out_whether_the_dataset_is_private() -> None:
    # Who may read the rows changes no request, so marking a dataset private keeps every hash.
    docs, shots = TASK.load()
    private = dataclasses.replace(TASK, dataset=dataclasses.replace(TASK.dataset, private=True))
    assert private.requests(docs, shots).hash == TASK.requests(docs, shots).hash


def test_tasks_reading_one_repo_agree_on_whether_it_is_private() -> None:
    private_by_repo = {}
    for task in TASKS.values():
        private = private_by_repo.setdefault(task.dataset.repo, task.dataset.private)
        assert task.dataset.private == private, task.name
    # The repos that answer an anonymous read with 401 on the Hugging Face Hub (2026-11-21; the
    # held-out copies 2026-12-03; the 會考 papers 2026-12-06; the civil-service papers 2026-12-24), and the topic sets, crawled text
    # staged under `$FLOCK_EVAL_HUB` only, with no copy on any hub yet.
    assert {repo for repo, private in private_by_repo.items() if private} == {
        "cerulean-works/cap-exams",
        "cerulean-works/civil-exams",
        "cerulean-works/cmmlu",
        "cerulean-works/deepmind-math-sample100",
        "cerulean-works/en-topics",
        "cerulean-works/fineweb-2-zh-dev",
        "cerulean-works/gsat-exams",
        "cerulean-works/lbpp-decoded",
        "cerulean-works/tc-edu-exams",
        "cerulean-works/tw-mock-exams",
        "cerulean-works/tw-text-v0",
        "cerulean-works/tw-text-v1",
        "cerulean-works/tw-topics",
    }


def test_registry_has_arc_easy_with_olmes_shots() -> None:
    assert TASKS["arc_easy"] is ARC_EASY
    assert ARC_EASY.fewshot is not None
    assert len(ARC_EASY.fewshot.ids) == 5
    assert ARC_EASY.dataset.split == "test"


def test_cloze_renders_olmes_prompt_and_spaced_answers() -> None:
    assert cloze("Why?", ("a", "b"), question_prefix="Goal: ") == (
        Choice("Goal: Why?\nAnswer:", " a"),
        Choice("Goal: Why?\nAnswer:", " b"),
    )


def test_cloze_rejects_one_string_as_answers() -> None:
    # A string is a sequence too, and would silently become one choice per character.
    with pytest.raises(TypeError, match=r"pass \(answer,\)"):
        cloze("Why?", "yes")
    assert cloze("Why?", ("yes",)) == (Choice("Question: Why?\nAnswer:", " yes"),)


@pytest.mark.parametrize(
    ("choices", "gold", "match"),
    [
        pytest.param((), 0, "doc d: no choices", id="no-choices"),
        pytest.param(cloze("?", ("a", "b")), 2, "doc d: gold 2", id="gold-past-end"),
        pytest.param(cloze("?", ("a", "b")), -1, "doc d: gold -1", id="gold-negative"),
    ],
)
def test_doc_rejects_bad_choices_or_gold(choices: tuple[()], gold: int, match: str) -> None:
    with pytest.raises(ValueError, match=match):
        MCDoc("d", choices, gold)


@pytest.mark.parametrize(
    ("kwargs", "match"),
    [
        pytest.param({}, "first num_shots rows", id="neither"),
        pytest.param({"split": "train"}, "first num_shots rows", id="first-rows-without-count"),
        pytest.param(
            {"split": "", "num_shots": 1}, "first num_shots rows", id="first-rows-no-split"
        ),
        pytest.param({"split": "train", "num_shots": 0}, "at least 1", id="first-rows-zero"),
        pytest.param(
            {"split": "train", "ids": ("a",), "rows": ({"id": "b"},)}, "either", id="both"
        ),
        pytest.param({"ids": ("a",)}, "need a split", id="ids-without-split"),
        pytest.param(
            {"split": "train", "rows": ({"id": "b"},)}, "take no split", id="rows-with-split"
        ),
        pytest.param({"split": "train", "ids": ("a", "b", "a")}, r"repeat: \['a'\]", id="repeat"),
        pytest.param({"split": "train", "ids": ("a", "b"), "num_shots": 2}, "below", id="no-spare"),
        pytest.param(
            {"split": "train", "ids": ("a", "b"), "num_shots": 0}, "at least 1", id="zero"
        ),
        pytest.param(
            {"rows": ({"id": "a"}, {"id": "b"}), "num_shots": 1}, "needs ids", id="rows-with-shots"
        ),
    ],
)
def test_fewshot_rejects_bad_definitions(
    kwargs: dict[str, Any],
    match: str,
) -> None:
    with pytest.raises(ValueError, match=match):
        Fewshot(**kwargs)


def test_task_rejects_num_shots_from_another_split() -> None:
    # Ids are unique within a split, so dropping the scored doc's own example by id only works
    # when the examples come from the split the task scores.
    fewshot = Fewshot("train", ("shot-1", "shot-2"), num_shots=1)
    with pytest.raises(ValueError, match="scored split 'test', not 'train'"):
        dataclasses.replace(TASK, fewshot=fewshot)


def test_first_rows_of_another_split_are_the_examples_in_its_order() -> None:
    task = dataclasses.replace(TASK, fewshot=Fewshot("train", num_shots=2))
    docs, shots = task.load()

    assert [shot.id for shot in shots] == ["shot-1", "shot-2"]
    # Every doc sees the same prefix: nothing is dropped by id across splits.
    built = task.requests(docs, shots)
    assert built.requests[0].context.startswith("Question: Which gas do plants take in?")
    assert built.requests[0].context.count("\n\n") == 2


def test_first_rows_need_enough_rows_and_another_split() -> None:
    task = dataclasses.replace(TASK, fewshot=Fewshot("train", num_shots=4))
    with pytest.raises(ValueError, match="train has 3 rows, fewer than num_shots 4"):
        task.load()
    # The scored split's own first rows would show those docs themselves.
    with pytest.raises(ValueError, match="first rows of the scored split"):
        dataclasses.replace(TASK, fewshot=Fewshot("test", num_shots=1))


def test_fewshot_rows_go_through_to_doc() -> None:
    task = dataclasses.replace(TASK, fewshot=Fewshot(rows=(ROWS["test"][1],)))
    _, shots = task.load()
    assert shots == [arc_doc(ROWS["test"][1])]


def test_num_shots_skips_the_scored_doc() -> None:
    # Examples from the scored split: each doc is shown the first one that isn't itself.
    task = dataclasses.replace(TASK, fewshot=Fewshot("test", ("q-1", "q-2"), num_shots=1))
    built = task.requests(*task.load())
    first, second = built.requests[0].context, built.requests[3].context
    assert first.startswith(
        "Question: 哪一個是水果？\nAnswer: 蘋果\n\nQuestion: What do bees make?"
    )
    assert second.startswith(
        "Question: What do bees make?\nAnswer: honey\n\nQuestion: 哪一個是水果？"
    )


@pytest.mark.parametrize("reorder", [False, True])
def test_a_shot_showing_the_docs_answer_is_not_shown_to_it(reorder: bool) -> None:
    docs, shots = TASK.load()
    # Doc q-2 repeated under the few-shot id shot-9, as a dataset may repeat a question, perhaps
    # with its choices in another order. Either way the example would show q-2's answer.
    repeat = dataclasses.replace(docs[1], id="shot-9")
    if reorder:
        repeat = dataclasses.replace(repeat, choices=repeat.choices[::-1], gold=2)
    assert repeat.choices[repeat.gold] == docs[1].choices[docs[1].gold]

    built = TASK.requests(docs, [*shots, repeat])
    # Doc q-1 sees all three examples, and q-2 all but its repeat.
    assert built.requests[0].context.count("Question:") == 4
    assert built.requests[3].context.count("Question:") == 3


def test_a_shot_is_compared_with_the_doc_by_the_text_it_shows() -> None:
    docs, _ = TASK.load()
    # A doc whose examples read differently from its scored text, as HumanEval's do. An example
    # is the doc itself only if it shows the same text, so the plain repeat stays.
    doc = dataclasses.replace(docs[0], example="Question: q-1, as an example")
    repeat = dataclasses.replace(docs[0], id="shot-9")

    built = TASK.requests([doc], [repeat, dataclasses.replace(doc, id="shot-8")])
    assert built.requests[0].context.count("Question:") == 2
    assert "as an example" not in built.requests[0].context


def test_shots_from_the_scored_split_are_shown_to_their_own_doc() -> None:
    # OLMES shows a curated example from the scored split to every doc, its own included.
    task = dataclasses.replace(TASK, fewshot=Fewshot("test", ("q-1",)))
    docs, shots = task.load()

    built = task.requests(docs, shots)
    assert built.requests[0].context.count("Question:") == 2


def test_shots_from_another_split_may_share_an_id_with_the_doc() -> None:
    docs, shots = TASK.load()
    namesake = dataclasses.replace(shots[0], id=docs[0].id)

    built = TASK.requests(docs[:1], [namesake])
    assert built.requests[0].context.count("Question:") == 2


def test_description_and_per_choice_contexts() -> None:
    # A WinoGrande-like doc: the choices differ in context and share one continuation.
    doc = MCDoc("w", (Choice("Tom gave it to", " him."), Choice("Ann gave it to", " him.")), 1)
    task = dataclasses.replace(TASK, description="Header\n\n", unconditional_context=None)
    built = task.requests([doc], task.load()[1])

    head = (
        "Header\n\n"
        "Question: 臺灣最高的山是哪一座？\nAnswer: 玉山\n\n"
        "Question: Which gas do plants take in?\nAnswer: carbon dioxide\n\n"
    )
    assert [(r.context, r.continuation) for r in built.requests] == [
        (head + "Tom gave it to", " him."),
        (head + "Ann gave it to", " him."),
    ]


def test_doc_rejects_an_empty_example() -> None:
    with pytest.raises(ValueError, match="empty example"):
        MCDoc("s", (Choice("Q1", " a"),), 0, example="")


def test_example_replaces_the_gold_choice_in_the_shots() -> None:
    shot = MCDoc("s", (Choice("Q1", " a"),), 0, example="Q1  a")
    doc = MCDoc("d", (Choice("Q2", " b"),), 0)
    # An example from the scored split is shown to its own doc too, as OLMES's curated ones are.
    task = dataclasses.replace(TASK, fewshot=Fewshot("test", ("s",)), unconditional_context=None)

    # The doc's own `example` doesn't change how it is scored, only how it reads as a shot.
    built = task.requests([doc, shot], [shot])
    assert [(r.context, r.continuation) for r in built.requests] == [
        ("Q1  a\n\nQ2", " b"),
        ("Q1  a\n\nQ1", " a"),
    ]


def test_requests_are_immutable() -> None:
    built = TASK.requests(*TASK.load())
    assert isinstance(built.docs, tuple) and isinstance(built.requests, tuple)


def test_reported_metrics_follow_pmi_and_the_metrics_field() -> None:
    # `acc_greedy` compares no choices, so only a gold-only task reports it.
    assert TASK.reported_metrics == tuple(m for m in MULTIPLE_CHOICE_METRICS if m != "acc_greedy")
    no_pmi = dataclasses.replace(TASK, unconditional_context=None)
    assert "acc_uncond" not in no_pmi.reported_metrics
    bpb_only = dataclasses.replace(TASK, metrics=("bpb",), primary_metric="bpb")
    assert bpb_only.reported_metrics == ("bpb",)


def test_gold_only_tasks_report_bpb_unless_asked_for_greedy_match() -> None:
    gold_only = GoldOnlyTask(name="toy:gold", dataset=TASK.dataset, to_doc=arc_doc)
    assert (gold_only.primary_metric, gold_only.reported_metrics) == ("bpb", ("bpb",))
    assert gold_only.unconditional_context is None

    greedy = dataclasses.replace(
        gold_only, primary_metric="acc_greedy", metrics=("bpb", "acc_greedy")
    )
    assert greedy.reported_metrics == ("acc_greedy", "bpb")  # in `multiple_choice`'s order
    with pytest.raises(ValueError, match="metrics must be among"):
        dataclasses.replace(gold_only, metrics=("acc_raw",))


@pytest.mark.parametrize(
    ("kwargs", "match"),
    [
        pytest.param({"metrics": ("acc_nope",)}, "metrics must be among", id="unknown"),
        pytest.param({"metrics": ("acc_greedy",)}, "metrics must be among", id="greedy"),
        pytest.param(
            {
                "metrics": ("acc_uncond",),
                "primary_metric": "acc_uncond",
                "unconditional_context": None,
            },
            "metrics must be among",
            id="uncond-without-context",
        ),
        pytest.param({"metrics": ("bpb",)}, "primary_metric", id="primary-not-reported"),
        pytest.param({"metrics": ()}, "metrics is empty", id="empty"),
    ],
)
def test_task_rejects_metrics_it_does_not_compute(
    kwargs: dict[str, Any],
    match: str,
) -> None:
    with pytest.raises(ValueError, match=match):
        dataclasses.replace(TASK, **kwargs)
