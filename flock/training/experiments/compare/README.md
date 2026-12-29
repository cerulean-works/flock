# Data comparisons: one config in, a ranked row per arm out

An experiment outside the shared training core. A comparison trains small proxies on several data mixes ("arms") under one fixed bench and judges each against a base arm. Everything that varies between comparisons is in one JSON config: no new Python per comparison.

## How to run a comparison

1. **Write a config** (`CompareConfig`). It names the sources (local Lance datasets with a counts table of tokens per row), the arms (each source's trained share and its passes), the sizes (shape, updates, GPUs, seeds, floors) and the base arm. Fields left out take the bench of record: Ak's 400M Llama 3.2 settings at 20 tokens per parameter (Muon and AdamW at 3e-3, betas 0.9 and 0.99, WSD 1/79/20, 4,096-token rows, three seeds that change only the initialization). A departure from the bench is a field in the file, so it is named where it is read.
2. **Run the stages**, each `python -m flock.training.experiments.compare <stage> config.json`:

| Stage | What it does |
| --- | --- |
| `plan` | Draws every arm's rows from the counts tables, checks supply, writes `plan.json` and the drawn row ordinals. The plan pins each source's numeric version and each size's floors as they read then. |
| `build` | Gives every arm a zero-copy source per dataset (the mix's `drop_rows` clone keeping only the drawn rows, its deletion named `compare <config digest>`) and a manifest; checks the reader gives the planned updates. |
| `submit` | Packs runs onto 8-GPU nodes, or spans whole nodes with one run, and submits them with the config's `submit` command; refuses past `budget_h200h`. Add `--dry-run` to print only, `--retry RUN ...` to resubmit failed runs, `--arms ARM ...` to submit only those arms. One submit runs at a time per workdir. Each job script holds only its runs' `torchrun` lines; the cluster's settings (thread caps for trainers sharing a node, network, compile caches, a check that the job's GPUs are free and all visible) go in the `submit` command, which wraps the script. Run it from a shell with no virtual memory limit (`ulimit -v`): Slurm passes the submitter's limits on to the job. |
| `watch` | Lists rising or nonfinite losses from each run's `loss.jsonl` (reported, never stopped). |
| `score` | Runs the config's `score` command on every exported run not yet scored. |
| `readout` | Appends one row per arm and size to the results table, with its verdicts against the base under the size's floors and under the comparison's own pooled seed SD. |

3. **Read the table:** `python -m flock.training.experiments.compare table results.jsonl tw_text --size 400m` ranks every row ever recorded, from any comparison, on one metric. `fit results.jsonl 200m <targets> tw_text --minimum N` fits Olmix's log-linear mixing law to every row at one size and length, and refuses with fewer than `N` points.

Every stage reads and writes the config's `workdir`. `plan.json` records the config's digest (what decides rows, runs and verdicts; the budget and commands are left out), and every later stage refuses a config whose digest differs: a changed comparison is a new workdir.

## Arms

```json
"arms": {
  "fit-b": {"shares": {"dolmino": 0.1225, "dclm": 0.1244, "ultrafw": 0.2466, "fwedu": 0.2343, "zhweb": 0.2579, "synth": 0.0143}},
  "fit-b-rep4": {
    "shares": {"dolmino": 0.1225, "dclm": 0.1244, "ultrafw": 0.2466, "fwedu": 0.2343, "zhweb": 0.2579, "synth": 0.0143},
    "passes": {"zhweb": 4, "synth": 4}
  }
}
```

- **A share** is a source's part of the trained targets (Llama 3.2 tokens with BOS and EOS, each row cut at the context). An arm with share `s` and `p` passes of a source draws `s / p` of the targets as unique rows and reads each `p` times: `fit-b-rep4` above sees a quarter of `fit-b`'s Chinese web four times.
- **A source swap** is two arms whose shares differ only in the swapped sources.
- **A swarm** is a `sample` block: `count` arms with shares drawn from a Dirichlet distribution around `center` (after Olmix).
- **A ladder** is several entries in `sizes`: every arm runs at every size. A size without a `floors` file reads "no floor measured".
- **Early saves** are a size's `keep`: updates (multiples of the bench's `save_steps`, in order) whose saves are hard-linked to `runs/<run>/early/` as they are made and exported there after training, to score how an early save ranks. The scoring and readout stages read only the final export.
- **Row filters:** a source's `exclude` lists row ordinals no arm draws (rows flagged for a phone number or email, or by a stored label).
- **A run on fewer GPUs** than its size's `gpus` (`submit --gpus SIZE=N`, N dividing `gpus`) trains the same update on the same rows: each rank reads the batches of `gpus / N` planned ranks and cuts them into as many micro-batches (the Trainer's `micro_batches`), so the gradient is the planned run's up to the order of sums. The plan and digest do not change; the ledger names each job's `gpus_per_run`, and its hours are the size's spread over the GPUs it has. The update matches only up to rounding, and over a run that acts like a small change of seed: in a test of 200M and 400M runs at 8, 2 and 1 GPUs, scores moved by less than a seed's spread, but verdicts near a floor flipped. So keep every run of a size at one width, and do not read runs of one width against a base trained at another.
- **A run past one node** (a size's `gpus`, or `submit --gpus SIZE=N`, a multiple of `node_gpus`) gets a job of its own on `gpus / node_gpus` nodes. Its script starts one `torchrun` a node through `srun`, which meet at the node that runs the job script, so the `submit` command must ask for `{nodes}` whole nodes with `{gpus}` GPUs each (`--gpus-per-node`, and `--exclusive --mem=0` or a node's CPUs and memory), and must not pin NCCL to the loopback device (`NCCL_SOCKET_IFNAME=lo`). The other nodes get its environment and its core dump, open-file and locked-memory limits, not its commands.
- **Leave one out** is a `leave_one_out` block: one arm per value of a labelled column, each the base arm with that value's rows of one source never drawn (below).
- **An arm-level label filter** is an arm's `keep`: per source, a rule on the source's label table (`LabelRule` of `experiments.mix`); the arm fills that source's share from the rows the rule keeps.

### Leave one out

```json
"sources": {"synth": {"uri": "...", "version": 1, "counts": "...", "labels": "/work/<sources>/synth-labels"}},
"arms": {"syn30": {"shares": {"dclm": 0.5, "zhweb": 0.3, "synth": 0.2}}},
"leave_one_out": {"base": "syn30", "source": "synth", "column": "writer",
                  "values": ["writer-a", "writer-b", "writer-c"]}
```

This adds the arms `no-writer-a`, `no-writer-b` and `no-writer-c`, each judged against `syn30`. An arm keeps the base's shares and passes and draws `synth` only from rows whose `writer` is one of the other values. The draw stays uniform over the rows left, so the remaining values fill the freed share in proportion to what they held in the base; the source's share and the total do not change. A value that also decides another column moves it: leaving out a writer who wrote only one format shifts the format mix, which `plan` does not report.

- **The label table** is the one a mix label mask reads (`experiments/mix/README.md`): Parquet files of the dataset's rows in order with `row` and the label columns, and a `receipt.json` naming the dataset and version. `plan` resolves each arm's rule into a mask under `plan/masks/`, checked against that receipt.
- **`values` lists every value** the column holds over the source's drawable rows; `plan` refuses a row with another, which would sit in the base and in no arm, and a listed value no drawable row holds, whose arm would be the base under another name. The base's `keep` rules on other sources carry into every arm. Arms are named `<prefix><value>` (`prefix` defaults to `no-`), so a value must be a safe name.
- **Nested draws hold:** an arm skips the dropped rows in the source's one seeded order, so it holds every row of the base's draw but the dropped ones.
- **The same block leaves out a format, a topic or a source class:** name another column of the label table.

### A second stage: anneal from a kept save

```json
"start": {
  "config": "compare/anneal-base.json",
  "arm": "w2",
  "saves": {"200m-a10": {"size": "200m", "update": 8000}, "200m-a20": {"size": "200m", "update": 8000}}
},
"sizes": {"200m-a10": {"updates": 1017, "...": "..."}, "200m-a20": {"updates": 2035, "...": "..."}}
```

A comparison with `start` continues an earlier one: every run of size `200m-a10` and seed `s` starts from the save the earlier arm `w2`'s run of size `200m` and seed `s` kept at update 8,000 (its size's `keep`), with the save's weights and optimizer state, and trains its own arm's rows for its own updates. This is how an anneal is measured as two runs: the earlier comparison trains the base, and this one's arms are the texts to end on, with the base's own mix as the control.

- **The schedule is the decay alone:** the learning rate falls linearly from the size's peak (`lr` and `muon_lr`, else the bench's) to zero over all the run's updates. The bench's `warmup` and `decay` do not apply.
- **The save must be taken at the peak:** between the earlier run's warm-up end and decay start, and kept by its size's `keep`. `plan` refuses a save that is missing, of another shape or bench, not kept, outside that window, or of a seed the earlier size lacks, and a start that continues another comparison itself.
- **Rows are fresh:** `plan` draws no row the earlier arm drew from the same source (a local path is compared resolved) and refuses another version of that source, whose rows sit at other ordinals, so a control on the base's mix reads more of that mix, not the same rows again.
- **The saves are pinned:** `plan.json` records each size and seed's save with a digest of its files, `train` refuses a save that changed since, and each results row names its saves under `start`.

### A start from weights: a warm-up on other text

```json
"start": {"config": "compare/warmup-dyck.json", "arm": "dyck", "mode": "weights", "saves": {"200m": {"size": "200m", "update": 509}}}
```

With `"mode": "weights"` a run takes only the save's weights and trains with a fresh optimizer on the bench's own warm-up, hold and decay, as a run from initialization would. This measures a warm-up stage, such as pre-pretraining on a formal language, before the mix: the earlier comparison is the warm-up, with `warmup` at `1.0` and `decay` at `0` so that its rate ramps to its size's `lr` and `muon_lr` and stops there.

- **The save is any kept update or the last:** the final save (`checkpoints/checkpoint-<updates>`, which retention keeps beside the export) needs no `keep`, and no peak window applies.
- **Only the model must match:** the context and tokenizer are the save's; the optimizer's settings are this comparison's own.
- **A phase of no width is left out** of any schedule, so a bench of `warmup` `1.0` and `decay` `0` is a warm-up alone; a phase of some width still needs a whole update.

Rows are drawn by one seeded number per row and source: every arm takes the shortest prefix of that order holding its targets, so arms that share a source share rows, and a smaller draw is inside a larger one.

## Results table

One JSON line per arm, size and seed set: comparison, arm, size, seeds, config digest, recipe (rows, passes and the drawn file's digest per source), shares as drawn, targets drawn, the flock commits that trained and scored, the evaluator's settings and each metric's document hash (every run of a comparison must share them), scores (mean, SD and each seed) per metric, the base and each metric's difference, floors and verdict, the floors file, planned H200-h, and per run its results file with its SHA-256 and the tokens it trained. A difference is the base's bits per byte minus the arm's: positive is better. The verdict is the beat rule, `2 x SD x sqrt(1/kA + 1/kB)` with the size's pooled SD; where the two groups' own SDs differ more than sixfold, the verdict with the larger SD is stated beside. Each verdict is also stated under the comparison's own seed SD (`own_sd`), pooled over the base and every arm judged against it that is scored at that size when the row is written: the SD, its degrees of freedom, the pooled arms, the difference in floors and the verdict. The rule keeps its factor of 2 whatever the degrees of freedom, so a verdict from a small pool is weak. The size's floors may come from another recipe or pipeline, so a verdict the two readings disagree on is not settled; run `readout` once every arm is scored, since a row written earlier pools fewer arms and is not rewritten.

## What it relies on

- **The reader of `experiments.mix`:** `open_stream` with a manifest and `StreamTrainer`. Each run's batch is rows per rank, packed with FA3, so `plan` sets each arm's rows per update to give the size's updates; tokens per update then vary by step around the size's `tokens_per_update`.
- **Counts tables** in the layout of the clean forks' counts: Parquet files under `fragments/`, in row order, with `row` (the ordinal among kept rows) and a token column per tokenizer.
- **Exports** for scoring in the layout `runs/<run>/export-<update>/` with `experiment.json` naming the weights' SHA-256; the `score` command must leave `runs/eval/<run>/results.json`.

## Known limits

- **Rows over the context are cut,** as the core Trainer cuts them; the cut tail is not trained and not counted.
- **The reader's limits hold:** rows near a pass end and sources stored in long runs of one kind (see `experiments/mix/README.md`). An arm's sources are subsets of whole forks, so a source stored subset by subset reaches each arm in the same stretches.
- **Budget** counts planned H200-h per submitted job, not measured hours, and never reconciles them: a failed or cancelled job keeps its planned hours on the ledger. Set `budget_h200h` generously (it is left out of the digest, so raising it keeps the plan) and read actual use from the cluster's accounting.
