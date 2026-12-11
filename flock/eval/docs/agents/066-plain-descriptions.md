# 066: every suite and task says in one sentence what it measures

| | |
| --- | --- |
| Status | built |
| Date | 2026-12-11 |
| Builds on | [026](026-tw-text.md) (`source_suite`), [012](012-task-snapshot.md) (the task snapshot), [061](061-nest-ci.md) to [065](065-watcher.md) (the `nest` workflow and its watcher) |
| Keeps | every task, request, task hash, suite hash and score; the results schema; the workflow's inputs |
| Result | an `about` on `Suite`, `MultipleChoiceTask` and `PerplexityTask`, set on every registered one; a logged eval run's notes open with what was scored; the `nest` workflow's log and job summary say what each eval scores and why it failed; a generated docs page lists every sentence |

The decision numbers are provisional: `066.D1` to `066.D6` take the next free global numbers after every stage merged before it.

## 1. Goal

Eval now runs by itself: a teammate meets it as an eval run's page in the tracker and as a log of the `nest` workflow, not as a command they typed. Both showed only ids (`tw_text`, `decide`, `report_no_generation`), which say nothing to someone who doesn't know them. Each suite and task now carries one plain sentence, defined once beside its definition, and every place that shows a run prints that sentence.

**Out of scope:** the leaderboard's column titles and hover text (an app change, which can read the same field later); the terminal lines of `flock eval run`; new tasks; any change to a prompt, metric or hash.

---

## 2. Design decisions

### 066.D1. The sentence is a field named `about`, beside the definition

`Suite`, `MultipleChoiceTask` (and so `GoldOnlyTask` and `GenerativeTask`) and `PerplexityTask` take `about: str = ""`. `description` was the obvious name, but `MultipleChoiceTask.description` is already prompt text shown before the few-shot examples, and it is hashed. Renaming that field would change a public field and make old hashes need special care, so the new one gets a name that can't be mistaken for prompt text.

Tasks built in a loop (subjects, languages, domains, categories) build their sentence in that loop from the subject's name, so it is still defined once, beside the definition. `source_suite` takes the source's sentence, gives it to the source's suite, and to each domain task with the domain named after it. The Chinese exam builders take a phrase for their questions and build each subject's, category's and `:bpb` twin's sentence from it.

The field defaults to empty so that a definition outside the registry, such as a test's toy task, needs none. A test fails for any registered task or suite whose `about` is empty, spans lines, or is over 160 characters.

### 066.D2. `about` is outside every hash

A sentence that tells a reader what a task is changes no request, so it must not split one instrument into two. `MultipleChoiceTask._hash` leaves it out with the other fields that change no request. `PerplexityTask.task_hash` deletes it before hashing, as it deletes `primary_metric`. A suite's hash is built from named fields (`score_suites`), so it never held it. Two tests check this: every registered task gives the same hash with its sentence reworded, and a whole toy run gives the same task and suite hashes with every sentence reworded. The task snapshot (012) pins `about` like any other field, so a changed sentence shows in review, but no hash moves.

### 066.D3. What a sentence says, and what it never says

A task's sentence says what it measures, on what text and in which language. Where OLMo 3 defines the benchmark, it opens with OLMo 3's capability label from its Base Easy table (Table 45: "Science QA", "Commonsense QA", "Language Modeling", "Passage QA" and so on) and describes the text as the benchmark's paper does. Our own sets are described from their own docs. A suite's sentence says what it measures and what decision it serves: `decide` chooses between proxy runs, `report` says how good a large model is, `heldout` is never used for a decision.

A sentence never states a number. A suite's task count is computed and printed beside its sentence everywhere, so it can't go stale. Digits appear only inside proper names (OLMo 3, GSM8K, FineWeb-2) and inside generated subject or domain names. A private set's sentence describes the kind of text, never an item.

### 066.D4. A logged eval run's notes open with what was scored

`flock.eval.tracking.run_notes` writes one sentence a teammate can read cold: the model at its revision, or a Flock checkpoint by its version and the step it was saved at, the suites the run asked for (those no other scored suite holds) with the task count, the dtype in prose (BF16) and the GPUs. Then each asked-for suite's `about` as the registry has it now. A run of tasks without a suite gives each task's sentence instead. Every run `log_to_tracker` logs gets these notes, a backfill with `flock eval log` included, and any notes the caller passes follow them. Ids stay in the config.

The step and the GPUs aren't in a results file, so `log_to_tracker` and `log_results_file` take them as keyword arguments. `evaluate` passes one GPU when it scored on CUDA. The `nest` workflow passes its shard count and the step from the checkpoint's `flock.json`. Adding them to the results file would change its fields and so its schema, for two words of notes.

### 066.D5. The workflow's worker says what it scores, and only its marked lines reach the public log

The GitHub runner installs only Nest's client, not flock, and the task registry imports torch, so the runner can't read a sentence itself. The Nest worker can: it holds the whole package. It prints plain lines marked `flock-eval: ` (for the log) or `flock-eval-summary: ` (for the log and the job summary). They say which suite it scores, with its sentence and task count; that it stages the datasets and downloads the weights; each time a shard moves on, the task it is on and what that task measures; that every task was scored, or on a failure which tasks are left, which task the shard stopped on, and the reason by kind (the GPU ran out of memory, a signal, or an exit code); whether the scores matched the bank; and that the row was logged.

`wait` reads the call's log through Nest's `GetExecutionLog` (the CI principal may read its own calls with `run.read`, the grant it already uses for their status) at each look, from where it last stopped, and copies only the marked lines: every other line of the worker's log names hosts and paths. The marked lines never name the model, its project or the node, because a dispatched model may be private and a watched checkpoint's name always may be. The `submit` step says why the eval runs (a push that changed the eval code, or a dispatch, with the bank check and the row if asked). `watch` adds to each eval it finds the last marked line its worker wrote: how far it got, or for a try that failed while scoring, where and why it stopped. `wait` reads the log once more after the final state, since the worker's last lines can reach its log after its state does.

A log that can't be read leaves the call's state and the watcher's cycle alone: the next look reads it again.

### 066.D6. The docs page is generated, never retyped

The docs page `docs/source/evals/suites-and-tasks.md`, "What each suite and task measures", lists every suite with its task count and every task, each with its sentence, in registry order. `uv run python -m tests.eval.snapshot`, the command a new task already needs, writes it with the snapshot, and a test fails when the page and the definitions differ. So the page, a run's notes and the workflow's log can't disagree.

---

## 3. Plan

1. Add `about` to the three definitions and to `source_suite`, leave it out of every hash, and test both.
2. Write the sentence of every registered suite and task beside its definition.
3. Open a logged run's notes with `run_notes`.
4. Make the workflow's worker print its marked lines, `wait` relay them and write the job summary, `submit` and `watch` say why.
5. Generate the docs page with the snapshot; document `about` in the "Adding a task" page.
6. Score `basic_skills` through the workflow's code on Nest against the bank, and read the notes and the summary it writes.

## 4. How it was actually built

As planned. The sentences of 125 suites and 849 tasks were written module by module against OLMo 3's Table 45 and the benchmarks' papers. The snapshot's diff adds an `about` line to each definition and changes nothing else.

Two things moved on the way. `test_tc_edu`'s check that a many-shot task equals its subject's task, but for its name, dataset and examples, now also sets the subject's sentence, since the two say different things on purpose. And `flock eval log --notes` now reads as more notes after the opening sentence.

## 5. Known gaps

- A shard that finishes a task and starts the next between two looks of the worker (30 seconds) is said to be on the later one only: the log names the task each shard is on at each look, not every task.
- The leaderboard shows no sentence yet. Its column titles can read `about` from the same registry in an app change.
- A try that failed outside scoring (a refused model class, a staging, download or merge error, a moved score) shows in `watch` only by its state and the last summary line before it; `wait` still prints the error's kind, and the script's own errors their message.
- The reason a shard failed is given by kind only. The traceback stays in the private progress run's shard log, since it names hosts and paths.
