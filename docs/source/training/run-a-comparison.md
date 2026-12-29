# Run a data comparison

A data comparison trains small proxy models on several data mixes, called arms, under one fixed set of training settings, and judges each arm against a base arm. This page takes you from a config file to a ranked table of results. [Comparisons](comparisons) lists every config key, stage and output.

Everything that varies between comparisons is in one JSON config, so a new comparison needs no new Python. The stages run with `python -m flock.training.experiments.compare`, an experiment outside the shared training core that trains on [mix recipes](train-on-a-mix).

## Before you start

You need:

- **Each source as a local Lance dataset with a counts table**: the tokens of each row, in the layout of [Counts tables](mixes-and-streams#counts-tables). The plan draws rows by their token counts, so the counts must be of the version the config names. `plan` reads no receipt and checks only the row count. Arms read zero-copy clones of the sources, so the datasets must stay in place while the comparison runs.
- **A Slurm cluster of 8-GPU Hopper nodes.** Runs train with FlashAttention 3 and `torch.compile`, and a job runs on one node unless its run needs more GPUs than a node has.
- **Access** to the Llama 3.2 tokenizer on Hugging Face (`meta-llama/Llama-3.2-1B`), and a [sign-in](../cli/sign-in) for the tracker, on the nodes.
- **A scoring command** that evaluates a run's export with `flock eval run`. See [Score the runs](#score-the-runs).

## Write the config

Save this as `edu-share.json`. It compares two mixes of web, educational and code text with a base mix, at one proxy size with three seeds:

```json
{
  "name": "edu-share",
  "workdir": "/shared/compare/edu-share",
  "sources": {
    "web": {"uri": "/data/dclm", "version": 3, "counts": "/data/dclm.counts"},
    "edu": {"uri": "/data/fineweb-edu", "version": 4, "counts": "/data/fineweb-edu.counts"},
    "code": {
      "uri": "/data/stack-v2",
      "version": 2,
      "column": "content",
      "counts": "/data/stack-v2.counts"
    }
  },
  "arms": {
    "base": {"shares": {"web": 0.6, "edu": 0.3, "code": 0.1}},
    "more-edu": {"shares": {"web": 0.4, "edu": 0.5, "code": 0.1}},
    "code-rep2": {"shares": {"web": 0.6, "edu": 0.3, "code": 0.1}, "passes": {"code": 2}}
  },
  "base": "base",
  "sizes": {
    "150m": {
      "model": {
        "hidden_size": 768,
        "intermediate_size": 2048,
        "num_hidden_layers": 12,
        "num_attention_heads": 12,
        "num_key_value_heads": 4
      },
      "updates": 5000,
      "tokens_per_update": 524288,
      "gpus": 1,
      "seeds": [0, 1, 2],
      "floors": "/shared/compare/floors-150m.json",
      "h200_hours_per_run": 6
    }
  },
  "budget_h200h": 60,
  "submit": "sbatch --job-name {name} --nodes {nodes} --gpus-per-node {gpus} --time {hours}:00:00 --wrap \"source $HOME/flock/.venv/bin/activate && {command}\"",
  "score": "sbatch --wait --gpus 1 --time 12:00:00 --wrap \"bash /shared/compare/score.sh {workdir} {runs}\"",
  "results": "/shared/compare/results.jsonl"
}
```

- **A share** is a source's part of the trained targets. `code-rep2` has the same shares as `base`, but draws half as many unique code rows and reads each twice.
- **A size** is the model's shape, replaced in Meta's Llama 3.2 1B config, with its length (`updates` times `tokens_per_update` targets) and the seeds. Seeds change only the initialization: every seed of an arm reads the same rows.
- **`floors`** is the measured seed-to-seed spread that the verdicts use. `plan` reads it once and keeps it, and the file's path is part of the comparison, so name it before you plan. Without it, the verdicts read `no floor measured`.
- **The training settings** that every run shares (optimizer, learning rates, schedule, context, reader) take the defaults of [`bench`](comparisons#bench). Set a key under `bench` only to depart from them, so the departure is named in the file.
- **`submit`** and **`score`** are shell commands, formatted with the values in braces. Activate the workspace's environment in the job, since the job script calls `torchrun`.

## Plan and build the arms

```bash
uv run python -m flock.training.experiments.compare plan edu-share.json
uv run python -m flock.training.experiments.compare build edu-share.json
```

`plan` draws every arm's rows from the counts tables and writes the drawn row ordinals to the workdir, with `plan.json` recording each draw's file and SHA-256. It refuses an arm that a source can't supply. Each source's rows are ordered by one seeded number per row, and every arm takes the shortest prefix of that order that holds its targets. So arms that share a source share rows, and a smaller draw sits inside a larger one.

`build` gives every arm a zero-copy clone of each of its sources that keeps only the drawn rows, and a [manifest](mixes-and-streams#manifests) that pins them. It checks that the reader gives every arm the size's updates. Both stages log as they go:

```text
INFO:flock.training.experiments.compare.plan:Drew 3 arms from web (31,457,280,102)
INFO:flock.training.experiments.compare.build:Built more-edu at 150m: 14,108,227 rows, 5004 updates
```

Plan and build on a CPU node: they read only the counts tables and the datasets' metadata.

## Submit the runs

Print the jobs first:

```bash
uv run python -m flock.training.experiments.compare submit edu-share.json --dry-run
```

`submit` packs runs of one size onto 8-GPU nodes, eight one-GPU runs to a job here, and costs each job at its runs times `h200_hours_per_run`. It refuses a job that would take the comparison past `budget_h200h`. The dry run writes the job scripts and prints the commands, but submits nothing. When the jobs look right, submit them:

```bash
uv run python -m flock.training.experiments.compare submit edu-share.json
```

Run it from a shell with no virtual memory limit (`ulimit -v`): Slurm passes the submitter's limits on to the job. Each submitted job is a line of `ledger.jsonl` in the workdir. A run that is in the ledger or already exported isn't submitted again, so rerunning `submit` submits only runs that were never submitted. Add `--arms more-edu` to submit only those arms' runs. To resubmit failed runs, name them:

```bash
uv run python -m flock.training.experiments.compare submit edu-share.json --retry edu-share.more-edu-150m-s1
```

A run that finds saves in its directory resumes from the latest. A run is named `<name>.<arm>-<size>-s<seed>`.

While the runs train, list rising or nonfinite losses:

```bash
uv run python -m flock.training.experiments.compare watch edu-share.json
```

It prints each run's last update and loss, and a line on standard error for each trip. It reports and never stops a run.

## Score the runs[[score-the-runs]]

Every run ends by exporting its final save to `runs/<run>/export-<update>/` in the workdir, with the update padded to six digits, such as `export-005000`. The `score` stage calls the config's `score` command once per size, with every exported run of that size that has no results yet:

```bash
uv run python -m flock.training.experiments.compare score edu-share.json
```

The command must leave each run's results at `runs/eval/<run>/results.json` in the workdir, scored on the config's `metrics`. This `score.sh` scores the default metrics:

```bash
#!/bin/bash
# score.sh WORKDIR RUN...: score each run's export into WORKDIR/runs/eval/RUN.
set -euo pipefail
source "$HOME/flock/.venv/bin/activate"
workdir=$1
shift
for run in "$@"; do
  folder=$(ls -d "$workdir/runs/$run"/export-* | tail -n 1)
  flock eval run \
    --model "$(flock eval digest "$folder")" \
    --suite base_easy:qa_bpb --task fineweb_en --task fineweb_zh_hant \
    --suite tw_text --suite zh_tw:bpb \
    --out "$workdir/runs/eval/$run"
done
```

Score every run of a comparison with the same command. The read-out refuses runs scored with different evaluator settings or task documents, and results that don't name their run's export. `fineweb_zh_hant`, `tw_text` and `zh_tw:bpb` read private datasets: see [Scoring Taiwan Traditional Chinese text](../evals/tw-text) and [Tasks](../evals/tasks) for access.

## Read the results

```bash
uv run python -m flock.training.experiments.compare readout edu-share.json
```

`readout` appends one row per arm and size to the `results` table, once all of the arm's seeds and its base's are scored. It prints each new row's verdicts:

```text
{"arm": "more-edu", "size": "150m", "against": {"tw_text": {"difference": 0.0108, "floors": 2.21, "verdict": "better"}, ...}}
```

A difference is the base's bits per byte minus the arm's, so positive is better. `floors` is the difference in units of the floor, and the verdict is `better`, `worse` or `tie` by the [beat rule](comparisons#verdicts). Rerunning `readout` writes nothing twice.

To rank every row ever recorded on one metric, from any comparison that wrote to the same table:

```bash
uv run python -m flock.training.experiments.compare table /shared/compare/results.jsonl tw_text --size 150m
```

```text
  1  0.9897  edu-share.more-edu (150m, streamed)  better
  2  0.9995  edu-share.code-rep2 (150m, streamed)  tie
  3  1.0006  edu-share.base (150m, streamed)
```

Each line is the rank, the mean over seeds, the comparison and arm, the size and pipeline, and the verdict against that row's base.

## Change a comparison

`plan.json` records the config's digest, and every later stage refuses a config whose digest differs. Changing anything that decides rows, runs or verdicts (a share, a size, a seed, a source or the bench) is therefore a new comparison in a new workdir. `budget_h200h`, `submit`, `score` and `results` are left out of the digest, so you can raise the budget or change the commands of a comparison in progress.

To grow a comparison in other ways, write a new config:

- **A swarm** is a `sample` block, alone or beside named arms: `count` arms with shares drawn from a Dirichlet distribution around `center`. The `fit` command fits a mixing law to a swarm's rows. See [Read the table](comparisons#read-the-table).
- **A ladder** is several entries in `sizes`: every arm runs at every size.
- **Row filters** are an `exclude` file per source: row ordinals no arm draws, such as a [label mask's](mixes-and-streams#label-masks) dropped rows.
