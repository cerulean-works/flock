# Add an evaluation task

A multiple-choice task is a definition and one registry line. You don't write any scoring code.

## Before you start

Work in an installed repository checkout. Choose a pinned dataset and a stable task name. You need a row fixture for a network-free test.

## Use an existing definition

This is the whole task, `flock/eval/tasks/arc.py`:

<literalinclude>{"path": "../../../flock/eval/tasks/arc.py", "language": "python"}</literalinclude>

## Steps

1. **Pin the dataset** to a commit hash. Find it on the dataset's **Files and versions** tab, or with `huggingface_hub.HfApi().dataset_info(repo).sha`. A dataset whose repo has only a loading script, which `datasets` no longer runs, is mirrored as parquet under `cerulean-works`, as basic skills is.
2. **Write a function** that turns one dataset row into an [`~eval.tasks.MCDoc`]. It renders each choice as the model sees it: [`~eval.tasks.cloze`] gives OLMES's `Question: ... Answer:` format, as `arc_doc` uses. [Task definition reference](task-definitions#the-prompt-format) covers other formats. A dataset with no unique id column sets `Dataset(row_index=True)`, and the function reads the id as `str(row["index"])`, the row's position in its split, as MMLU does.
3. **Choose the few-shot examples** by id. Use the curated OLMES examples when the task has them, so results compare with published numbers. Examples that aren't rows of the dataset go in `Fewshot.rows`, in the dataset's row format.
4. **Choose the primary metric.** Follow OLMES or OLMo 3 for the task. [Metrics](metrics) lists the options.
5. **Say what it measures.** Give the task an `about`: one plain sentence, at most 160 characters, on what it measures, on what text and in which language, worded as the benchmark's paper describes it. A new suite says what it measures and what decision it serves, without a task count, which is printed beside it. A run's notes, the `nest` workflow's log and [What each suite and task measures](suites-and-tasks) print it, and it changes no hash. Don't confuse it with `description`, which is prompt text before the examples.
6. **Register the task.** Add it to its suite, such as `_QA_TASKS` in `flock/eval/tasks/base_easy.py` for a Base Easy QA task (see [Suites](tasks#suites)): every task in a suite is registered. A task in no suite goes in the tuple that builds `TASKS` in `flock/eval/tasks/registry.py`, and a new top-level suite in the expression that builds `SUITES` there. `flock eval run --task` accepts it from then on.
7. **Test the row function.** Add a test in `tests/eval/` that maps a hand-written row to the expected [`~eval.tasks.MCDoc`], as `test_arc_doc_maps_letter_and_digit_keys` does. Tests never download: `tests/eval/conftest.py` makes every task read the toy rows in `tests/eval/toy.py`.
8. **Update the snapshot.** CI pins every registered task's definition (dataset, revision, few-shot examples, metrics, row function, `about`) in `tests/eval/snapshot/tasks.json`, and fails when the code no longer matches it or when a task has no `about`. Run `uv run python -m tests.eval.snapshot` and commit the files it rewrites, the page [What each suite and task measures](suites-and-tasks) among them. The JSON diff shows your reviewer exactly what changed, so regenerate it only for a change you mean to make. A new prompt format also adds a toy task to `PROMPT_PATHS` in `tests/eval/toy.py`, which pins the requests it renders in `toy_requests.json`.
9. **List the task** in the table of [Tasks](tasks#available-tasks).

To check a new task, print the first doc's prompt:

```python
from flock.eval.tasks import TASKS

task = TASKS["arc_easy"]
docs, shots = task.load(limit=1)
print(task.requests(docs, shots).requests[0])
```

Then score a few docs with a small model:

```bash
uv run flock eval run \
  --model allenai/OLMo-2-0425-1B@a1847dff35000b4271fa70afc5db10fd29fedbdf \
  --task arc_easy \
  --limit 20 \
  --out results/arc-easy-check
```


## A perplexity task

A [`~eval.tasks.PerplexityTask`] needs no row function: it reads each row's `id` and `text`, and keeps the rows whose `subdomain` is its `domain`. A Paloma source is one line in `DOMAINS` in `flock/eval/tasks/paloma.py`. `source_suite` makes one task per domain and the source's suite, and `PALOMA` registers them. `tw_text` and `tw_text_v1` are built the same way from `SOURCES` and `SOURCES_V1` in `flock/eval/tasks/tw_text.py`, whose rows always carry `subdomain`: list a source whose rows carry one value with that value, such as `"cna": ("cna",)`, never with none, and list every distinct `subdomain` value of the other sources' `test` split.

A new revision of the set is a new suite, such as `tw_text_v1`: give it its own table and its own `tw_text_suite` line, and never move an existing suite's pin, so numbers already banked keep their meaning.

A row whose `subdomain` the table leaves out is never scored, and nothing at run time says so. Run the census whenever you add a source or a revision:

```bash
uv run python flock/eval/scripts/source_census.py tw_text_v1 tw-text-v1-census.json
```

It counts every source's documents, bytes, tokens and windows in the scored split, prints each source's domains in the table's format, and exits with status 1 if a source the suite lists has a domain the table leaves out or lists one the split lacks. A source the suite leaves out on purpose is reported, not failed. Pass `paloma` for Paloma, after accepting its terms on the Hugging Face Hub.

## Check that it works

Run your row-mapping test and the snapshot check before the GPU smoke run. Review the generated snapshot diff and confirm that only the intended task definitions changed. A smoke run should write one predictions file and a task entry in `results.json`.

Prompt formats, few-shot filtering and task identity are specified in [Task definitions](task-definitions).
