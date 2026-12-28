"""Toy dataset rows and toy tasks in ARC's and Paloma's row formats, read by every eval test instead of a download, and toy results built by hand."""

import dataclasses
import functools
import json
from pathlib import Path
from typing import Any

from flock.eval.provenance import Provenance
from flock.eval.requests import Sampling
from flock.eval.results import Results, TaskResult, Truncation, WrittenResults
from flock.eval.tasks import (
    CHINESE_ANSWER_PREFIX,
    CHINESE_QUESTION_PREFIX,
    SIMPLIFIED_QUESTION_PREFIX,
    BehaviourTask,
    Choice,
    Dataset,
    Fewshot,
    GenerativeTask,
    GoldOnlyTask,
    Grade,
    MCDoc,
    MultipleChoiceTask,
    PerplexityTask,
    cloze,
)
from flock.eval.tasks.arc import arc_doc
from flock.eval.tasks.behaviour import grid_doc, paraphrase_agreement
from flock.eval.tasks.genqa import squad_f1
from flock.eval.tasks.lbpp import lbpp_grade
from flock.eval.tracking import outcome_files

# Paloma's row format, as the split "text" of a source with one domain and the split "domains"
# of a source with two. Longer than one window of `TEXT_TASK`, with multi-byte UTF-8.
TEXT_ROWS = [
    {"id": "t-1", "text": "The quick brown fox jumps over the lazy dog."},
    {"id": "t-2", "text": "臺灣最高的山是哪一座？答案：玉山 🏔"},
    {"id": "t-3", "text": "繁體中文的評估。 The lazy dog sleeps."},
]
DOMAIN_ROWS = [
    {**TEXT_ROWS[0], "subdomain": "news"},
    {**TEXT_ROWS[1], "subdomain": "exam"},
    {**TEXT_ROWS[2], "subdomain": "news"},
]

ROWS = {
    "train": [
        {
            "id": "shot-1",
            "question": "Which gas do plants take in?",
            "choices": {"text": ["oxygen", "carbon dioxide"], "label": ["A", "B"]},
            "answerKey": "B",
        },
        {
            "id": "shot-2",
            "question": "臺灣最高的山是哪一座？",
            "choices": {"text": ["玉山", "雪山", "合歡山"], "label": ["1", "2", "3"]},
            "answerKey": "1",
        },
        {
            "id": "shot-3",
            "question": "What do cows drink?",
            "choices": {"text": ["water", "milk"], "label": ["A", "B"]},
            "answerKey": "A",
        },
    ],
    "test": [
        {
            "id": "q-1",
            "question": "What do bees make?",
            "choices": {"text": ["honey", "milk", "silk"], "label": ["A", "B", "C"]},
            "answerKey": "A",
        },
        {
            "id": "q-2",
            "question": "哪一個是水果？",
            "choices": {"text": ["石頭", "蘋果", "椅子", "雲"], "label": ["1", "2", "3", "4"]},
            "answerKey": "2",
        },
    ],
    "text": TEXT_ROWS,
    "domains": DOMAIN_ROWS,
    # Another split repeating q-1 with its choices reordered, as some TMMLU+ dev rows repeat a
    # test row.
    "dev": [
        {
            "id": "dev-1",
            "question": "What do bees make?",
            "choices": {"text": ["silk", "honey"], "label": ["A", "B"]},
            "answerKey": "B",
        },
        {
            "id": "dev-2",
            "question": "What do cows drink?",
            "choices": {"text": ["water", "milk"], "label": ["A", "B"]},
            "answerKey": "A",
        },
    ],
}


def chinese_doc(row: dict[str, Any], question_prefix: str = CHINESE_QUESTION_PREFIX) -> MCDoc:
    """A toy row in the Traditional Chinese cloze format, with no space before the answer, as TMMLU+ renders it, or with another question prefix."""
    return MCDoc(
        id=row["id"],
        choices=cloze(
            row["question"],
            row["choices"]["text"],
            question_prefix=question_prefix,
            answer_prefix=CHINESE_ANSWER_PREFIX,
            separator="",
        ),
        gold=row["choices"]["label"].index(row["answerKey"]),
    )


def not_about_bees(row: dict[str, Any]) -> bool:
    """A `keep` predicate that drops q-1."""
    return "bees" not in row["question"]


def gold_doc(row: dict[str, Any]) -> MCDoc:
    """A toy row as a gold-only doc: its question, then only its correct answer."""
    gold = row["choices"]["label"].index(row["answerKey"])

    return MCDoc(
        id=row["id"], choices=cloze(row["question"], (row["choices"]["text"][gold],)), gold=0
    )


def answer(text: str) -> str:
    """A toy grader: the text's first line, stripped."""
    return text.strip().split("\n")[0].strip()


def grade(text: str, references: tuple[str, ...]) -> Grade:
    """A toy grader: whether `answer` reads one of the references from the text."""
    return Grade(answer(text), float(answer(text) in references))


def generation_doc(row: dict[str, Any]) -> MCDoc:
    """A toy row as a generative doc: its question, its correct answer as `answer` reads it, and the gold-only doc's text as an example."""
    doc = gold_doc(row)
    gold = doc.choices[0]

    return MCDoc(
        id=doc.id,
        choices=(Choice(gold.context, answer(gold.continuation)),),
        gold=0,
        example=doc.example_text,
    )


def references_doc(row: dict[str, Any]) -> MCDoc:
    """A toy row as a generative doc with several references: its question, and each choice as an answer that scores."""
    doc = gold_doc(row)
    context = doc.choices[0].context
    return MCDoc(
        id=doc.id,
        choices=tuple(Choice(context, " " + text) for text in row["choices"]["text"]),
        gold=0,
        example=doc.example_text,
    )


def code_doc(row: dict[str, Any]) -> MCDoc:
    """A toy row as a code doc: its question, and a test any program that runs passes."""
    return MCDoc(id=row["id"], choices=(Choice(gold_doc(row).choices[0].context, "pass"),), gold=0)


def two_asks(row: dict[str, Any]) -> list[dict[str, Any]]:
    """A toy row as two rows, the second asking again, as CoQA makes one row per turn."""
    again = {**row, "id": f"{row['id']}-again", "question": f"Again: {row['question']}"}
    return [row, again]


def asked_twice_doc(row: dict[str, Any]) -> MCDoc:
    """A toy row as a behaviour doc: its question, then asked again, each row with every choice, as a fact is under its paraphrases."""
    choices = [" " + text for text in row["choices"]["text"]]
    asked = [f"Question: {row['question']}\nAnswer:", f"Asked again: {row['question']}\nAnswer:"]
    gold = row["choices"]["label"].index(row["answerKey"])
    return grid_doc(row["id"], [(context, choices) for context in asked], gold)


TASK = MultipleChoiceTask(
    name="toy",
    dataset=Dataset("cerulean/toy", "0" * 40, None, "test"),
    to_doc=arc_doc,
    primary_metric="acc_per_char",
    fewshot=Fewshot("train", ("shot-2", "shot-1")),
)

TEXT_TASK = PerplexityTask(
    name="toy_text", dataset=Dataset("cerulean/toy", "0" * 40, None, "text"), window=8
)

# One toy task per prompt path the core renders. `snapshot/toy_requests.json` pins what each
# renders, so a new prompt path adds its toy task here.
PROMPT_PATHS = (
    TASK,
    # Scores the train split, so `shot-1` and `shot-2` each skip themselves and `shot-3`, which
    # is no example, is cut to `num_shots`.
    dataclasses.replace(
        TASK,
        name="toy:num_shots",
        dataset=dataclasses.replace(TASK.dataset, split="train"),
        fewshot=Fewshot("train", ("shot-2", "shot-1"), num_shots=1),
        description="Science and geography.\n\n",
    ),
    dataclasses.replace(TASK, name="toy:rows", fewshot=Fewshot(rows=tuple(ROWS["train"]))),
    # A split's first rows, in its order, as many-shot tasks take a prefix of a fixed list.
    dataclasses.replace(TASK, name="toy:first_rows", fewshot=Fewshot("train", num_shots=2)),
    dataclasses.replace(TASK, name="toy:zero_shot", fewshot=None, unconditional_context=None),
    # Examples from another split: q-1 isn't shown `dev-1`, which shows its own answer.
    dataclasses.replace(TASK, name="toy:repeat", fewshot=Fewshot("dev", ("dev-1", "dev-2"))),
    # A row filter: only q-2 is scored, and the examples aren't filtered.
    dataclasses.replace(TASK, name="toy:keep", keep=not_about_bees),
    # The Chinese prefixes, with PMI scored after `答案：`.
    dataclasses.replace(
        TASK,
        name="toy:chinese",
        to_doc=chinese_doc,
        description="以下是關於常識考試單選題，請選出正確的答案。\n\n",
        unconditional_context=CHINESE_ANSWER_PREFIX,
    ),
    # The Simplified prefix of C-Eval and CMMLU, the same format otherwise.
    dataclasses.replace(
        TASK,
        name="toy:simplified",
        to_doc=functools.partial(chinese_doc, question_prefix=SIMPLIFIED_QUESTION_PREFIX),
        description="以下是关于常识的单项选择题，请直接给出正确答案的选项。\n\n",
        unconditional_context=CHINESE_ANSWER_PREFIX,
    ),
    # One choice per doc and no unconditional requests, as math, code and LAMBADA are scored.
    GoldOnlyTask(
        name="toy:gold_only",
        dataset=TASK.dataset,
        to_doc=gold_doc,
        primary_metric="acc_greedy",
        metrics=("acc_greedy", "bpb"),
        fewshot=TASK.fewshot,
    ),
    # Sampled continuations of each doc's question, graded against its correct answer.
    GenerativeTask(
        name="toy:generative",
        dataset=TASK.dataset,
        to_doc=generation_doc,
        fewshot=TASK.fewshot,
        sampling=Sampling(max_new_tokens=6, stops=("\n",), temperature=0.8, top_p=0.9),
        samples=3,
        grade=grade,
    ),
    # Greedy continuations scored by F1 against several references, as the GenQA tasks are.
    GenerativeTask(
        name="toy:generative_f1",
        dataset=TASK.dataset,
        to_doc=references_doc,
        primary_metric="f1",
        fewshot=TASK.fewshot,
        sampling=Sampling(max_new_tokens=6, stops=("\n",)),
        samples=1,
        grade=squad_f1,
    ),
    # Zero-shot continuations after a header, graded by running them with the doc's tests, as
    # LBPP is.
    GenerativeTask(
        name="toy:generative_code",
        dataset=TASK.dataset,
        to_doc=code_doc,
        description="Write Python.\n\n",
        sampling=Sampling(max_new_tokens=6, stops=("\n",), temperature=0.8, top_p=0.9),
        samples=2,
        grade=lbpp_grade,
        runs_code=True,
    ),
    # Each row made two, then 3 of the 4 drawn by OLMES's `Random(1234)`, as CoQA's turns are.
    dataclasses.replace(TASK, name="toy:expand_sample", expand=two_asks, sample=3),
    # Each doc a grid of two contexts by its choices, read by a measure, as behaviour tests are.
    BehaviourTask(
        name="toy:behaviour",
        dataset=TASK.dataset,
        to_doc=asked_twice_doc,
        contexts=2,
        measure=paraphrase_agreement,
    ),
    TEXT_TASK,
    # One domain of a source with two, as each Paloma source with domains is scored.
    dataclasses.replace(
        TEXT_TASK,
        name="toy_text__news",
        dataset=dataclasses.replace(TEXT_TASK.dataset, split="domains"),
        domain="news",
    ),
)


def load(dataset: Dataset, split: str | None = None) -> list[dict[str, Any]]:
    """Stands in for `Dataset.load`, returning the toy rows of `split` whatever the dataset."""
    return ROWS[split or dataset.split]


PROVENANCE = Provenance(
    model="tiny@0",
    flock_commit="abc123",
    command="test",
    device="cpu",
    dtype="float32",
    batch_tokens=64,
    max_length=128,
    add_bos=False,
    attention="eager",
    sdpa_backend=None,
    torch="2.8.0",
    transformers="4.57.6",
    tokenizers="0.23.3",
    datasets="5.1.0",
    python="3.14.0",
    created_at="now",
)


def comparable(folder: Path) -> dict[str, Any]:
    """A run's results without what differs between two runs of one instrument: when and how it was started, and its clock."""
    data = json.loads((folder / "results.json").read_text())
    del data["provenance"]["created_at"], data["provenance"]["command"]
    for task in data["tasks"]:
        del task["seconds"], task["stages"], task["docs_per_second"]
    return data


def task_result(name: str, metrics: dict[str, float], seconds: float = 1.0) -> TaskResult:
    return TaskResult(
        task=name,
        task_hash="hash-" + name,
        dataset=TASK.dataset,
        primary_metric=next(iter(metrics)),
        metrics=metrics,
        num_docs=2,
        limit=None,
        seconds=seconds,
        truncation=Truncation(requests=0, docs=0, max_tokens_cut=0),
    )


def write_run(
    folder: Path,
    tasks: dict[str, tuple[str, list[bool] | None]],
    provenance: Provenance = PROVENANCE,
    schema: int = 11,
) -> str:
    """Writes a run whose tasks are read by `acc_raw`, each as `name: (task_hash, outcomes)`, with docs `d-0`, `d-1`, ... of two choices, gold first, and returns its folder. Outcomes of `None` write no predictions file. From schema 11 the rows hold text and a pick, and the file a header."""
    results = []
    for name, (task_hash, outcomes) in tasks.items():
        right = sum(outcomes) / len(outcomes) if outcomes else 0.0
        result = dataclasses.replace(task_result(name, {"acc_raw": right}), task_hash=task_hash)
        results.append(dataclasses.replace(result, num_docs=len(outcomes or [])))
    data = Results(provenance, results).to_dict()
    data["schema_version"] = schema
    folder.mkdir(parents=True)
    (folder / "results.json").write_text(json.dumps(data))

    (folder / "predictions").mkdir()
    for name, (_, outcomes) in tasks.items():
        if outcomes is None:
            continue
        rows: list[dict[str, Any]] = []
        if schema >= 11:
            rows.append({"prompt": {"description": "", "shots": []}})
        for i, right in enumerate(outcomes):
            row: dict[str, Any] = {"id": f"d-{i}", "gold": 0}
            if schema >= 9:
                row["correct"] = right
            if schema >= 11:
                # A right doc puts gold first.
                row |= {
                    "pick": 0 if right else 1,
                    "question": f"Question: {name} {i}?\nAnswer:",
                    "choices": [" yes", " no"],
                    "logprob": [-1.0, -2.0] if right else [-2.0, -1.0],
                    "num_tokens": [1, 1],
                    "num_chars": [4, 3],
                    "num_bytes": [4, 3],
                }
            rows.append(row)
        text = "".join(json.dumps(row) + "\n" for row in rows)
        (folder / "predictions" / f"{name}.jsonl").write_text(text)
    return str(folder)


def read_as_run(folder: str) -> WrittenResults:
    """Reads a folder laid out as a tracker run's files are, `private/` included, with their sizes, as the app reads a run."""
    root = Path(folder)

    def read_file(name: str) -> str | None:
        return (root / name).read_text() if (root / name).is_file() else None

    def sizes() -> dict[str, int]:
        files = [path for path in root.rglob("*") if path.is_file()]
        return {path.relative_to(root).as_posix(): path.stat().st_size for path in files}

    return WrittenResults.read(f"run:{root.name}", read_file, sizes=sizes)


def write_outcomes(folder: str) -> None:
    """Writes the outcomes files a tracker run would have beside a written run's other files."""
    for name, text in outcome_files(read_as_run(folder)).items():
        (Path(folder) / name).write_text(text)
