# Get your run on the leaderboard

Tag a training run once, and each checkpoint it saves to Flock is scored for you and shown on a leaderboard. You run no eval command and reserve no GPU.

## Before you start

Your run qualifies when all three hold:

- **It saves checkpoints to Flock.** The Trainer does this when `save_to_hub_repo` is set ([Train with Flock](../training/trainer)). A checkpoint that exists only on disk is never seen.
- **Its project is private.** The eval run holds each task's predictions, and some tasks are private. A run in a public project is left out.
- **Its model class is `Olmo2`.** A checkpoint is scored only when its Flock model class is on record as scoring the same as the Hugging Face class on the same weights. Any other class is refused before anything is scored.

## Tag the run

1. Open your project in [Cerulean's dashboard](https://flock.cerulean.works) and select the run in **Table**.
2. Open the run's menu, choose **Tags** and add `board:report`.

The part after `board:` is the name of a leaderboard of your organization. `report` is the board the reference models are on. A tag that names no board does nothing.

You can also set the tag when the run starts, since the tracker reads tags from the environment:

```bash
export WANDB_TAGS=board:report
```

Remove the tag to stop: checkpoints saved later are no longer scored, and rows already on the board stay.

## What gets scored, and when

Once an hour, a scheduled job looks for tagged runs and scores the **last checkpoint** each has saved, by step, if it has no row yet. When the run saves a later checkpoint, that one is scored in the next hour.

The suite follows the model's size ([Choose a tier](tiers)):

| Parameters | Suite | Tasks |
|---|---|---|
| under 1 billion | `decide` | 219 |
| 1 billion and up | `report_no_generation` | 568 |

`report_no_generation` is `report` without the six tasks where the model writes its answer, which a Flock model class cannot be scored on yet. Its parts keep their names, so they fill the same columns as a `report` row.

Every checkpoint is scored on the same settings as the reference models: BF16, 16,384 batch tokens, all of each task's docs.

## Ask for more

Add tags to the same run:

| Tag | Effect |
|---|---|
| `eval:all` | Scores every checkpoint the run saved, not only the last |
| `eval:step-12000` | Also scores the checkpoint saved at step 12000. Add one tag per step. |
| `suite:decide` | Scores that suite, whatever the model's size. Use any name from [Tasks](tasks#suites). |

At most two checkpoints start each hour, so `eval:all` on a run with many checkpoints takes several hours to catch up.

## Find the row

The eval run appears in your run's own project, with job type `eval`, named after the checkpoint and its step: `proxy-400m, step 20000`. Its summary holds `<task>/<metric>` and `suites/<suite>`, and its files hold `results.json` and every task's predictions.

Open **Evals**, then **Leaderboard**, and choose the board you tagged. The eval run is a row there, ranked beside the reference models.

## What it costs

Each eval takes four H200s. Scoring takes about 12 minutes for `decide` and 14 minutes for `report_no_generation` on a 1B model, plus a few minutes to load the model and the datasets. That is about 1 H200-hour a checkpoint. The time is not charged to your run.

## When a run was not scored

Open the `nest` workflow under **Actions** in the Flock repository and read the summary of the latest scheduled run. It lists each tagged run by its id, with one line per checkpoint.

| The summary says | What it means |
|---|---|
| `left out` and a reason | The run's project is not private. Move the run to a private project, or score the checkpoint by hand. |
| `waits for a later cycle` | Two evals already started this hour. It starts in a later one. |
| `the Project's GPUs are taken` | Other evals hold the GPUs. It starts in a later hour. |
| `its eval runs` | It was started in an earlier hour and has not finished. |
| `its eval failed 3 times and is not tried again` | Ask in the eval channel with the key from that line. |
| Your run is not listed | It has no `board:` tag that names a board, or it has saved no checkpoint to Flock yet. |

A `NotAtParity` failure on the eval's own workflow run means the checkpoint's model class is not on record as matching its Hugging Face class.

## Score a checkpoint by hand

To score a checkpoint now, or on a suite or a board of your choice, run the workflow yourself. Under **Actions**, open `nest`, choose **Run workflow** and fill in:

| Input | Value |
|---|---|
| `step` | `eval` |
| `model` | `flock:<project>:<path>@<version>`, such as `flock:pretrain:proxy-400m@checkpoint-20000` |
| `suite` | `auto`, or a suite's name |
| `gpus` | `4` |
| `project` | The private project to log the row to |
| `leaderboards` | The boards the row joins, such as `report` |

To score on your own GPU and keep the results file, use `flock eval run` ([Evaluate a model and read its scores](run-evaluation)).
