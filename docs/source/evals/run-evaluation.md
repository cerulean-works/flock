# Evaluate a model and read its scores

Run a benchmark with `flock eval`, understand what it measures, and keep results that you can compare across Cerulean experiments.

> [!TIP]
> To have a training run's checkpoints scored and put on a leaderboard for you, start with [Get your run on the leaderboard](leaderboard). This page is the by-hand path: your own GPU, your own choice of tasks, and a results file you keep.

## What an evaluation measures

A **task** defines a benchmark: a pinned dataset, the prompt for each question, any few-shot examples shown before it, and the metrics to report. `arc_easy`, for example, is a multiple-choice science benchmark. A **suite** groups tasks so you can run a broader assessment with one model load.

Flock's scorer measures how likely a model finds a given continuation after a context. For a multiple-choice question, it scores the answer choices rather than generating a free-form answer. A few-shot example is an answered question included in the context to show the expected format. A math or code task can instead score a supplied gold solution by its likelihood. A generative task, such as `gsm8k` or the `minerva_math_gen` suite, has the model write its answer and grades that text instead.

The reported metrics summarize those scores. **Accuracy** is higher-is-better; its normalization determines which choice wins. **Bits per byte (bpb)** measures how much information the model needs to encode the gold continuation, and lower is better. The byte unit lets you compare models with different tokenizers, but only when they score the same benchmark text and setup. Use the task's `primary_metric` first, then the [metric reference](metrics) when interpreting a particular normalization.

A score describes both the model and the evaluation setup. Changing prompts, data or numerical settings can move it. Flock pins model and dataset revisions and records task hashes so you can tell whether two results came from the same instrument. [Scoring behavior](scoring) covers the technical details.

## Choose a suite

After a training run, run the tier its size calls for: `decide` for a proxy, `report` for a 1B-and-up model ([Choose a tier](tiers)). To compare English base models with one number, run `base_easy:qa_rc`: the question answering of OLMo 3's Base Easy, as far as it exists here. [Tasks](tasks#suites) lists every suite.

Suite names say how they score. An `rc` suite averages each member's accuracy, so higher is better. A member scores each answer choice's text after the question (WinoGrande instead puts each choice in the sentence and scores the same ending after it), and its pick is the choice that ranks first under the task's primary metric, such as `acc_per_char` (see [Metrics](metrics) for each ranking). `lambada` instead checks whether the last word is the model's greedy prediction. A `bpb` suite averages each member's [bits per byte](metrics) of the gold continuation (the answer, the solution, or for WinoGrande the ending after the right choice), so lower is better. `base_easy:qa_bpb`, `mmlu:bpb` and `basic_skills:bpb` hold the same tasks as their `rc` suites, so each runs the same forward passes and its results hold the accuracies too. A generative suite, such as `minerva_math_gen` or `genqa`, averages each member's `pass_at_1` or `f1` over answers the model writes, so higher is better.

### What `base_easy:qa_rc` holds

Its score is the unweighted mean of its 22 members. Two members are suites, and each counts as one member, whatever its size.

| Member | Benchmark | Docs |
|---|---|---|
| `arc_easy` | ARC-Easy | 2,376 |
| `arc_challenge` | ARC-Challenge | 1,172 |
| `csqa` | CommonsenseQA | 1,221 |
| `hellaswag` | HellaSwag | 10,042 |
| `winogrande` | WinoGrande | 1,267 |
| `socialiqa` | SocialIQA | 1,954 |
| `piqa` | PIQA | 1,838 |
| `sciq` | SciQ | 1,000 |
| `qasper_yesno` | Qasper yes/no | 319 |
| `sciriff_yesno` | SciRIFF yes/no | 1,582 |
| `lab_bench_dbqa` | LAB-Bench DbQA | 520 |
| `lab_bench_protocolqa` | LAB-Bench ProtocolQA | 108 |
| `medmcqa` | MedMCQA | 4,183 |
| `medqa_en` | MedQA (English) | 1,273 |
| `coqa` | CoQA, as multiple choice | 7,728 |
| `drop` | DROP, as multiple choice | 8,380 |
| `jeopardy` | Jeopardy, as multiple choice | 2,099 |
| `naturalqs` | Natural Questions, as multiple choice | 3,293 |
| `squad` | SQuAD, as multiple choice | 10,205 |
| `mmlu` | Suite: the 57 `mmlu_<subject>` tasks | 14,042 |
| `basic_skills` | Suite: the 6 `basic_skills_<skill>` tasks (arithmetic, coding, common knowledge, logical reasoning, string operations, pattern) | 5,967 |
| `lambada` | LAMBADA, scored by `acc_greedy` | 5,153 |

`mmlu` and `basic_skills` are members of `base_easy:qa_rc`, and you can also run and read each alone. A mean of `base_easy:qa_rc`, `mmlu` and `basic_skills` therefore counts MMLU and basic skills twice: once inside `base_easy:qa_rc` and once on their own.

GSM8K has two tasks. `gsm8k` is the share of right answers among 8 solutions the model writes per problem, as OLMo 3 reports it, and runs on Hugging Face models only. `gsm8k_bpb` is the bits per byte of the human-written solution, so lower is better, and suits a model too small to solve the problems. `gsm8k` is in `report` and `gsm8k_bpb` in `decide`.

### Where the scores appear

Scores reach the tracker by one of three routes, under the same task and suite names.

| Route | What it scores | Where the scores go |
|---|---|---|
| `flock eval run` on a saved model | Every task of the suites you name, all of each task's docs unless `--limit` is set | `results.json`. With `--wandb-project`, or later with [`flock eval log`](commands#flock-eval-log), also a run of its own with job type `eval`, whose summary holds `<task>/<metric>` and `suites/<suite>`. |
| A `board:` tag on a training run ([Get your run on the leaderboard](leaderboard)) | The suite of the board the tag names (`report_no_generation` for `report`), all of each task's docs, on each checkpoint the run saves to Flock | A run of its own with job type `eval` in the training run's project (in `model-evals` for a public project), and a row on the board the tag names. |
| The Trainer's in-loop validation | The tasks in `validation_tasks`, every `validation_steps` updates and at the final one, each cut to its first `validation_limit` docs | The training run's history against `global_step`: `eval/<task>/<metric>`, and `eval/suites/<suite>` for each suite whose tasks are all listed and that has a score of its own. |

`flock eval` never writes to a training run: its scores stay on their own `eval` run, without the `eval/` prefix. The organization's [leaderboard](../app/api/evals#leaderboard) reads both kinds of run, and shows `suites/<suite>` and `eval/suites/<suite>` as one column.

`validation_tasks` takes task names, not suite names. To log `eval/suites/base_easy:qa_rc`, list all 83 of its tasks:

```python
from flock.eval.tasks import SUITES

validation_tasks = [task.name for task in SUITES["base_easy:qa_rc"].tasks]
```

The same list also logs `eval/suites/mmlu`, `eval/suites/basic_skills` and the `bpb` suites over those tasks (`base_easy:qa_bpb`, `mmlu:bpb` and `basic_skills:bpb`), since each task is scored once and reports every metric. In-loop scores use the training's autocast, and cover only each task's first docs when `validation_limit` is set. Compare two scores only when their task hashes (and suite hashes, for a suite), precision and batching match. [Validate during training](../training/trainer#validate-during-training) has the details.

### What it costs

One H200 scored the whole of `base_easy:qa_rc` on two 1B models in BF16 at `--batch-tokens 16384`. The times count the forward passes (each task's `seconds` in `results.json`), not loading the model or tokenizing the data.

| Suite | Docs | OLMo 2 1B | Llama 3.2 1B |
|---|---|---|---|
| `base_easy:qa_rc` | 85,722 | 24.5 min | 19.2 min |
| `mmlu`, inside it | 14,042 | 3.6 min | 2.9 min |
| `basic_skills`, inside it | 5,967 | 0.4 min | 0.3 min |

Tasks shared by the suites you name run once, so `base_easy:qa_rc`, `mmlu` and `basic_skills` together cost the same as `base_easy:qa_rc` alone.

In a distributed run, rank zero scores each validation while every other GPU of the job waits, so a validation costs its scoring time on every GPU. The table below estimates that cost for a 1B model trained on 8 H200s, from OLMo 2 1B's times above, with each task's time scaled by the share of its docs a limit keeps. These are estimates: the Trainer scores under autocast at its own `validation_batch_tokens` (32768 by default), and a task's first docs need not take its average time.

| `validation_limit` | Docs | Scoring per validation | H200 hours per validation | 10 validations | 40 validations |
|---|---|---|---|---|---|
| none | 85,722 | 24.5 min | 3.3 | 33 | 130 |
| 1000 | 36,989 | 7.8 min | 1.0 | 10 | 42 |
| 500 | 24,600 | 5.2 min | 0.7 | 7 | 28 |

A run validates every `validation_steps` updates and at its final update. On a run of 400 H200 hours, 40 full validations add about a third to its cost, and 40 at `validation_limit=500` about 7 percent.

## Run a benchmark

[Install Flock](../installation) first. You need enough device memory for the model, space for downloads and results, and Hugging Face access on the first run. CUDA is selected when available. Local scoring does not need a Flock account; sign-in is needed only when logging to the tracker.

1. Choose a new or empty output directory. Each directory holds one evaluation run.
2. Score OLMo 2 1B on ARC-Easy:

   ```bash
   uv run flock eval run \
     --model allenai/OLMo-2-0425-1B@a1847dff35000b4271fa70afc5db10fd29fedbdf \
     --task arc_easy \
     --out results/olmo2-1b
   ```

   The `repo@revision` form pins which weights are scored. A model name without a revision is refused.

3. The run prints each suite's score and each task's primary metric, and `--verbose` prints every metric. Check the printed scores and these output files:

   ```text
   results/olmo2-1b/
     results.json
     predictions/arc_easy.jsonl
   ```

For a smoke check, add `--limit 20` and use a different output directory. Limited scores do not represent the full benchmark. To reduce evaluation-batch memory, lower `--batch-tokens`; keep it consistent between runs you compare. CPU scoring can be selected with `--device cpu`. See [Commands](commands) for complete options.

## Score a model stored in Flock

A model saved with `save_to_hub` or `flock models push` (see [Store and load models](../hub/store-models)) is scored by its name with a `flock:` prefix:

```bash
uv run flock eval run \
  --model flock:acme/olmo2-1b@checkpoint-12000 \
  --task arc_easy \
  --out results/olmo2-1b-ckpt-12000
```

| `--model` | Scores |
|---|---|
| `flock:acme/olmo2-1b` or `flock:acme/olmo2-1b@primary` | the primary version |
| `flock:acme/olmo2-1b@12` | version 12 |
| `flock:acme/olmo2-1b@checkpoint-12000` | the version with that tag |

[Sign in](../cli/sign-in) first. The version is resolved to its number before anything loads, and the results record it as `flock:acme/olmo2-1b@12`, with the version's digest in `model_digest`. Moving the tag or the primary later doesn't change what the results say was scored. The tokenizer is the Hugging Face one that the model's config names in `hf_repo`, so a model saved without `hf_repo` can't be scored.

## Score a local model folder

A model saved in the Hugging Face format to a folder, such as a training run's export, is scored by the folder and a digest of its files with a `local:` prefix, written `local:{folder}@{digest}`. `flock eval digest` prints that id, so pass its output as `--model`:

```bash
model=$(uv run flock eval digest /work/acme/run-190m/export-000700)
uv run flock eval run \
  --model "$model" \
  --task arc_easy \
  --out results/run-190m-700
```

Keep the printed id with the run's notes: a later run of the same export passes the same id, and is refused if the files changed.

The digest names every file in the folder, the weights, config and tokenizer alike, in the same form as a Flock version's digest. A folder holding a link, an adapter, or a weights index or tokenizer config that names a file outside the folder is refused, since the digest couldn't pin what loads. Before anything loads, the folder's files are hashed again, and a folder whose files no longer match the digest is refused. The results record the model as `local:{digest}`, with the digest in `model_digest`, so the same files scored from another folder compare as one model. The folder's path appears only in `command`. A folder passed as `repo@revision` is refused, since a revision can't pin a folder's files, and the message gives the `local:` id to use.

## Run where there is no network

A job on a machine that can't reach the Hugging Face Hub reads its datasets from copies staged on shared disk. Each task's dataset is a Hugging Face repo pinned to a commit, and your organization keeps a private copy of that pin on Flock at `eval/<owner>/<name>`. The copy holds the configurations and splits the tasks read.

1. On a machine that reaches Flock, [sign in](../cli/sign-in) and stage each pinned dataset the run reads. ARC-Easy reads `allenai/ai2_arc`:

   ```bash
   uv run flock eval hub pull acme/allenai/ai2_arc@210d026faf9955653af8916fad021475a3f00453 --to /shared/eval-hub
   ```

2. In the job, set `FLOCK_EVAL_HUB` to the same folder and run as usual:

   ```bash
   export FLOCK_EVAL_HUB=/shared/eval-hub
   uv run flock eval run \
     --model allenai/OLMo-2-0425-1B@a1847dff35000b4271fa70afc5db10fd29fedbdf \
     --task arc_easy \
     --out results/olmo2-1b
   ```

With `FLOCK_EVAL_HUB` set, every dataset must be staged. The run checks them all before the model loads and lists the `pull` command for each missing one, with the organization left for you to fill in. The staged copy gives the same rows as the Hugging Face Hub, so the task hashes and scores don't depend on where the rows came from. A pin's commit is in its task's definition, and `pull` refuses a copy whose recorded commit differs.

> [!IMPORTANT]
> A staged copy is readable by whoever can read its staging folder, whatever your umask, and nobody who can only read it can change it. Some copies (exam sets, crawled text) are private on Flock, so choose a staging folder that only the people allowed to read them can open. A staging folder that doesn't exist yet is made readable by you only. A folder others can write to, such as a group's, needs the sticky bit (`chmod +t`), so writing to the folder isn't enough to replace someone else's copy; `pull` refuses one without it. Everyone who can write to the folder is trusted: the first copy staged for a dataset is the one every later `pull` keeps, and only its owner and the owners of the folders above it, up to the staging folder, can replace it.

## Read the results

`results.json` holds the task metrics and **provenance**: the model commit, Flock commit, numerical settings and machine that produced them. Prediction files hold one row per question, including its gold choice and the per-choice scores.

Open the summary:

```python
import json
from pathlib import Path

output = Path("results/olmo2-1b")
results = json.loads((output / "results.json").read_text())
print(results["provenance"])
for task in results["tasks"]:
    primary = task["primary_metric"]
    print(task["task"], primary, task["metrics"][primary])
```

Inspect a question's scores when investigating a result:

```python
with (output / "predictions" / "arc_easy.jsonl").open() as stream:
    prediction = json.loads(next(stream))
print(prediction)
```

Match the doc id across runs to compare the same question. Before comparing aggregates, check the task hash, full versus limited coverage, dtype and batching settings. [Results files](results) defines the schema and provenance; [compare with the regression bank](compare-regression) for a controlled regression check.

## Run more tasks or a suite

Repeat `--task` to evaluate several benchmarks with one model load. For example, add `--task piqa` alongside `--task arc_easy` in the command above and choose a fresh output directory.

To run the implemented Base Easy suite:

```bash
uv run flock eval run \
  --model allenai/OLMo-2-0425-1B@a1847dff35000b4271fa70afc5db10fd29fedbdf \
  --suite base_easy \
  --out results/olmo2-base-easy
```

You can combine tasks and suites; overlapping tasks run once. A suite can report a mean score or only group other suites, so not every suite has one aggregate number. [Choose a suite](#choose-a-suite) shows what `base_easy:qa_rc` holds. Check the [catalog](tasks#suites) for membership and aggregation, then inspect `tasks` and `suites` in `results.json` to verify coverage.

## Score a suite on several GPUs

A suite's tasks are independent, so you can split them across the GPUs of a node and join the results. Each GPU runs `flock eval run` with `--shard I/N` and scores only its share of the tasks. `flock eval merge` then writes the `results.json` and `predictions/` that one run on one GPU writes: the same tasks in the same order, the same task and suite hashes, and the same scores and predictions. Each task is scored by one process, with its own batches, so splitting changes no score.

Shards are balanced by each task's scoring seconds. Without them every task weighs the same, and one shard can end up with `drop` and `squad`, which take about half of `base_easy`'s scoring time. Write the seconds from an earlier run of the suite into a JSON object:

```bash
jq '[.tasks[] | {(.task): .seconds}] | add' results/olmo2-base-easy/results.json > base_easy-seconds.json
```

Then start one shard per GPU, each with the same suites, settings and seconds, and merge them once all have finished:

```bash
for i in 1 2 3 4 5 6 7 8; do
  CUDA_VISIBLE_DEVICES=$((i - 1)) uv run flock eval run \
    --model allenai/OLMo-2-0425-1B@a1847dff35000b4271fa70afc5db10fd29fedbdf \
    --suite base_easy --shard $i/8 --balance base_easy-seconds.json \
    --out results/olmo2-base-easy-shards/$i &
done
wait
uv run flock eval merge results/olmo2-base-easy-shards/* \
  --suite base_easy --out results/olmo2-base-easy-merged
```

Each shard loads the model and prepares its own tasks, so eight shards finish in about the time of the longest one. On one H200 node, `base_easy` on OLMo 2 1B has `drop` (7 of its 26 scoring minutes) as its longest task, and no split can finish before it.

A shard's own `results.json` holds its tasks and no suite score, so read only the merged folder. `flock eval merge` refuses shards whose provenance differs in anything but the start time and command (another commit, model, dtype or GPU type), a task scored by two shards, and shards that leave out a task of the suites you name or hold one outside them. The merged provenance records the first folder's command, which names its `--shard`, and the earliest start. Log the merged folder with [`flock eval log`](commands#flock-eval-log); a shard is never logged.

The folders can also come from runs without `--shard`. If one task is far longer than the others, give it a run of its own with `--task`, then merge its folder with the rest, naming every task and suite they cover. Score them all from one commit with no uncommitted changes: merging compares the recorded commit, not the code.

## Resume a killed run

A run keeps its finished tasks in `partial.json`, in its `--out` folder, until it writes `results.json`. If it is killed, by a job's time limit for example, run the same command again with `--resume`:

```bash
uv run flock eval run \
  --model allenai/OLMo-2-0425-1B@a1847dff35000b4271fa70afc5db10fd29fedbdf \
  --suite base_easy --out results/olmo2-base-easy \
  --resume
```

The finished tasks are kept and the others are scored. The task that was being scored starts again from its first doc, so a task that needs more time than the job has never finishes this way. `--resume` on a new or empty folder starts a run as usual, so a job script can pass it from the first attempt. A finished run is refused: if only its upload with `--wandb-project` failed, log it with [`flock eval log`](commands#flock-eval-log). Use one folder from one process at a time.

The run must be the same one. It stops, and leaves the folder as it was, if anything the scores depend on differs:
- a provenance field other than the start time and command, such as the model, dtype, flock commit, GPU type or a library version
- the finished tasks, which must be the first tasks of the new command, in order, with the same `--limit`
- a finished task's hash, which is computed again from its dataset
- a finished task's files: missing predictions, or per-token values where the new command has `--no-tokens`

A run whose flock commit is `unknown` or ends in `-dirty` can't be resumed, since the label doesn't say which code ran. Commit your changes before a long run. If you set `FLOCK_COMMIT` yourself, that label is trusted: don't change the code between attempts.

Only finished tasks are compared. The tasks still to score and the suites are those of the new command, so repeat every `--task` and `--suite` of the first one, or the run finishes without them. A run that had finished no task starts over, whatever changed.

A shard resumes the same way, with its own `--shard` and `--out`.

## Log to Flock

[Sign in](../cli/sign-in) and accept the wandb SDK setup. Add `--wandb-project model-evals` to the evaluation command. The SDK uses your default organization, just as a training script does.

Open `model-evals` in [Cerulean's dashboard](https://flock.cerulean.works) and find the run with job type `eval`. Its summary contains task metrics and suite scores, while config records the evaluation provenance. Its files hold `results.json` and the predictions, so each doc's outcome can be read back. The local `results.json` is still written. [Tracker fields](commands#tracker-runs) lists the details, including why a task on a private dataset needs a private project.

To see which docs two models disagree on, run [`flock eval diff`](commands#flock-eval-diff) on their two runs.

To log a `results.json` scored without `--wandb-project`, run `flock eval log` on it. See [`flock eval log`](commands#flock-eval-log).

To plot evaluation curves on an existing training run instead, use [Evaluate a checkpoint in memory](evaluate-checkpoint) and log its returned metrics with that run.
