# Get your run on the leaderboard

Tag a training run once, and each checkpoint it saves to Flock is scored for you and shown on a leaderboard. You run no eval command and reserve no GPU.

## Words used here

- A **task** is one benchmark, such as `arc_easy`. A **suite** is a named group of tasks scored together, such as `decide`.
- A **leaderboard**, or board, is a table in the dashboard with one **row** per model and one column per suite. The **reference models** are released models, such as OLMo 2 1B, already scored there for comparison.
- An **eval run** is a run of its own in the dashboard, with job type `eval`, that holds one model's scores.

## Before you start

Your run qualifies when all three hold. You can tag it while it trains or after it has finished.

- **It saves checkpoints to Flock.** The Trainer does this when `save_to_hub_repo` is set ([Train with Flock](../training/trainer)). To check, open your project's **Models** page ([Browse and manage models](../app/browse-models)): the model you named there has one version per checkpoint, tagged `checkpoint-<step>`. A checkpoint that exists only on disk is never seen.
- **Its model is `Llama32` or `Olmo2`.** `Llama32` is what the Trainer saves for a Llama 3.2 style model. A checkpoint is scored only when its Flock model class has been checked against the reference models' settings. Any other class is refused before anything is scored. The attention a run trained with doesn't matter: every checkpoint is scored with PyTorch's SDPA attention, as the reference models are.
- **Its config names a tokenizer.** The model config's `hf_repo` names the Hugging Face repo its tokenizer loads from, such as `meta-llama/Llama-3.2-1B`. The Trainer's Llama 3.2 1B preset sets it; a config you built yourself may not.

The project can be public or private. An eval run's page shows the machine and job that scored it, and a results file with private tasks can't be logged to a public project, so a run in a public project gets its row in the organization's private project `model-evals` instead of its own ([Share projects and datasets publicly](../app/share-publicly)).

## Tag the run

1. Open your project in [Cerulean's dashboard](https://flock.cerulean.works) and open the run.
2. Open the run's menu at the top of its page, choose **Tags** and add `board:<name>`, with the name of a leaderboard whose suite fits the model's size: `board:report` from a billion parameters up, where the reference models are, and a board on `decide` for a smaller proxy.

The part after `board:` is the name of a leaderboard of your organization. The boards are listed under **Evals**, then **Leaderboard**, each with its suite. A tag that names no board does nothing, and the other tags on this page do nothing without a `board:` tag.

Nothing confirms the tag. The first sign is the scheduled job's summary within the hour ([When a run was not scored](#not-scored)), and the row follows when the eval ends, usually within two hours.

You can also set the tag when the run starts, since the tracker reads tags from the environment:

```bash
export WANDB_TAGS=board:report
```

Separate several tags with commas.

Remove the tag to stop: checkpoints saved later are no longer scored, and rows already on the board stay.

## What gets scored, and when

Once an hour, a scheduled job looks for tagged runs. When a run has finished, the job scores the **last checkpoint** it saved, by step, if no eval run has scored it on that board's suite yet. A run that is still training, or that crashed, is not scored by default: ask for its checkpoints with the tags below.

The board picks the suite ([Choose a tier](tiers)):

| Board's suite | Suite scored | Tasks | For |
|---|---|---|---|
| `decide` | `decide` | 219 | proxies under a billion parameters |
| `report` | `report_no_generation` | 568 | models from a billion parameters up |
| any other | the board's suite | | a suite where no task has the model write its answer |

`report_no_generation` is `report` without the six tasks where the model writes its answer, which a Flock model class cannot be scored on yet. Its parts keep their names, so they fill the same columns as the reference models' `report` rows. The full `report` waits for generation in Flock models. A run tagged for two boards on different suites gets one eval of each.

Every checkpoint is scored on the same settings as the reference models: BF16 precision, SDPA attention, and every question of each task, not a sample.

## Ask for more

Add tags to the same run:

| Tag | Effect |
|---|---|
| `eval:all` | Scores every checkpoint the run saves, as they appear, not only the last |
| `eval:step-12000` | Scores the checkpoint saved at step 12000, also while the run trains. Add one tag per step. |

At most two evals start each hour, and a run on boards of two suites uses both, so `eval:all` on a run with many checkpoints takes several hours to catch up.

## Find the row

The eval run appears in your run's own project, or in `model-evals` for a run of a public project, with job type `eval`, named after the checkpoint and its step: `proxy-400m, step 20000`. Its notes open with a sentence saying which checkpoint was scored on which suite, how many tasks on how many GPUs, then what the suite measures. Its summary holds `<task>/<metric>` and `suites/<suite>`, and its files hold `results.json` and every task's predictions.

In the dashboard, open **Evals**, then **Leaderboard**, and choose the board you tagged. The eval run is a row there, ranked beside the reference models by the board's key column. To take the row off, delete the eval run.

## What it costs

Each eval takes four H200s for at most four hours. Scoring takes about 12 minutes for `decide` and 14 minutes for `report_no_generation` on a 1B model, plus a few minutes to load the model and the datasets. That is about 1 H200-hour a checkpoint. The GPUs are the eval workflow's own, not your training job's.

## When a run was not scored[[not-scored]]

Open the [`nest` workflow](https://github.com/cerulean-works/flock/actions/workflows/nest.yml) in the Flock repository and read the summary of the latest scheduled run. It lists each tagged run by its id, the last part of the run's address in the dashboard, with one line per checkpoint. A line about an eval that has started ends with the last line of its own summary: the suite it scores and what that suite measures, how far it got, or for a try that failed while scoring, the task it stopped on and why.

| The summary says | What it means |
|---|---|
| `left out, its project and model-evals are not private` | Someone made `model-evals` public. Ask an admin of your organization to make it private again. |
| `left out, running: its last checkpoint is scored once it finishes` | Wait for the run to finish, or add `eval:step-<n>` or `eval:all`. The same line starts with `crashed` or `failed` for a run that ended that way. |
| `left out, a board's suite is not a suite's name` | A board you tagged names a suite that doesn't exist. Fix the board's suite, or tag another board. |
| `left out, no checkpoint it asks for is saved to Flock` | The run has saved nothing to Flock yet, or no checkpoint at the step an `eval:step-` tag names. |
| `started, try 1 of 3` | Its eval started this hour. |
| `its eval runs` | It was started in an earlier hour and has not finished. |
| `waits for a later cycle` | Two evals already started this hour. It starts in a later one. |
| `the Project's GPUs are taken` | Other evals hold the workflow's GPUs. It starts in a later hour. |
| `try 1 ended FAILED` | That eval failed, and the next try starts. A checkpoint of another model class, with no `hf_repo` in its config, or on a board whose suite has the model write answers, fails every try. |
| `its eval failed 3 times and is not tried again` | Open an issue in the Flock repository with the key from that line. |
| Your run is not listed | It has no `board:` tag that names a board. |

## Score a checkpoint by hand

To score a checkpoint now, or on a suite or a board of your choice, run the workflow yourself. This needs write access to the Flock repository. Open the [`nest` workflow](https://github.com/cerulean-works/flock/actions/workflows/nest.yml), choose **Run workflow** and fill in:

| Input | Value |
|---|---|
| `step` | `eval` |
| `model` | `flock:<project>:<path>@<version>`: your project, the model's name on its **Models** page, and a version's number or tag, such as `flock:pretrain:proxy-400m@checkpoint-20000` |
| `suite` | `auto`, or a suite's name |
| `gpus` | `4` |
| `project` | The private project to log the row to |
| `leaderboards` | The boards the row joins, such as `report` |

To score on your own GPU and keep the results file, use `flock eval run` ([Evaluate a model and read its scores](run-evaluation)).
