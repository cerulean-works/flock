# Comparisons

`flock.training.experiments.compare` runs a data comparison from one JSON config: the keys of that config, the stages that read it, the files they write and the rules of the verdicts. [Run a data comparison](run-a-comparison) walks through one.

## Config

A config is a `CompareConfig`, read from JSON with `CompareConfig.load`. Unknown keys are refused at every level. Names of comparisons, sources, sizes and arms start with a letter or digit and hold only letters, digits, `.`, `_` and `-`, since they become paths and run names.

| Key | Default | Meaning |
|---|---|---|
| `name` | required | The comparison's name. Runs are named `<name>.<arm>-<size>-s<seed>`, and no two may share a name. |
| `workdir` | required | Directory every stage reads and writes. |
| `sources` | required | [Sources](#sources) by name, at least one. No source may be named `manifest.json`. |
| `sizes` | required | [Sizes](#sizes) by name, at least one. Every arm runs at every size. |
| `arms` | `{}` | [Arms](#arms) by name. |
| `sample` | none | A [swarm](#sample) of drawn arms, added to `arms`. A comparison needs at least one arm, named or drawn. |
| `bench` | the defaults below | The [settings every run shares](#bench). |
| `base` | none | The arm the verdicts are against, unless an arm names its own. |
| `metrics` | `["base_easy:qa_bpb", "fineweb_en", "tw_text", "fineweb_zh_hant", "zh_tw:bpb"]` | Suites or tasks of the verdicts, each scored in bits per byte. |
| `budget_h200h` | required | Planned H200 hours past which `submit` refuses a job. |
| `submit` | required | Shell command that submits one job, formatted with `name`, `gpus` (on each node), `nodes`, `hours` and `command`. A size past one node needs `{nodes}`. |
| `score` | required | Shell command that scores runs' exports, formatted with `workdir` and `runs` (space-separated run names). |
| `results` | required | The results table, a JSON-lines file that `readout` appends to. |
| `wandb_project` | `"proxy-recipe"` | Tracker project of the runs. |

### Sources[[sources]]

| Key | Default | Meaning |
|---|---|---|
| `uri` | required | Local Lance dataset. |
| `version` | required | Version number or tag. `plan` resolves it to a number and records it. |
| `column` | `"text"` | The text column. |
| `counts` | required | The [counts table](mixes-and-streams#counts-tables) of that version, with the bench's `tokens_column`. `plan` reads no receipt: it checks only that the table's rows number the dataset's. |
| `exclude` | none | A `.npy` of row ordinals no arm draws, such as a [label mask's](mixes-and-streams#exclusion-files-and-their-records) dropped rows. |

### Sizes[[sizes]]

| Key | Default | Meaning |
|---|---|---|
| `model` | required | Exactly `hidden_size`, `intermediate_size`, `num_hidden_layers`, `num_attention_heads` and `num_key_value_heads`, replaced in Meta's Llama 3.2 1B config. RoPE and the vocabulary stay Meta's. Heads divide `hidden_size`, KV heads divide heads, and the head width is even. |
| `updates` | required | Optimizer updates of every run at this size. Each phase of the schedule needs at least one. |
| `tokens_per_update` | required | Mean trained targets per update. A run trains `updates * tokens_per_update` targets. |
| `gpus` | required | GPUs per run: up to one node's, or a multiple of them, which the run spans as whole nodes. |
| `seeds` | required | Distinct model initialization seeds, at least one. |
| `floors` | none | JSON file whose `floors` map each metric to an object with its `pooled_sd`. `plan` reads it once and keeps the values. Without it the verdicts read `no floor measured`. |
| `h200_hours_per_run` | required | Planned H200 hours of one run, training and scoring, for the budget. |
| `lr` | the bench's | AdamW's rate at this size. |
| `muon_lr` | the bench's | Muon's rate at this size. |

### Bench[[bench]]

The settings every run of a comparison shares. The defaults are a 400M-parameter Llama 3.2 proxy bench at 20 tokens per parameter.

| Key | Default | Meaning |
|---|---|---|
| `context` | `4096` | Tokens per row, BOS and EOS included. Longer rows are cut. |
| `lr` | `3e-3` | AdamW's rate, for the parameters Muon doesn't update. |
| `muon_lr` | `3e-3` | Muon's rate. |
| `betas` | `[0.9, 0.99]` | AdamW's betas. |
| `weight_decay` | `0.0` | AdamW's weight decay. |
| `muon_weight_decay` | `0.1` | Muon's weight decay. |
| `muon_momentum` | `0.95` | Muon's momentum. |
| `warmup` | `0.01` | Fraction of the run warming up linearly. |
| `decay` | `0.2` | Final fraction of the run decaying linearly to zero. The rate holds in between. |
| `data_seed` | `0` | The reader's seed (fragment orders and block shuffles), the same for every run. |
| `draw_seed` | `0` | Seeds which rows the arms draw. |
| `block_rows` | `262144` | The reader's [shuffle block](mixes-and-streams#how-the-stream-is-planned). |
| `fragment_lanes` | `16` | The reader's lanes per source. |
| `workers` | `4` | Loader workers, and so streams, per rank. At least one. |
| `tokens_column` | `"llama"` | The counts column of the model's tokenizer. |
| `tokenizer` | `"meta-llama/Llama-3.2-1B@4e20de362430cd3b72f300e6b0f18e50e7166e08"` | The counted tokenizer, as `repo@revision`. Runs load it, and each arm's manifest records it. |
| `save_steps` | `3000` | Updates between resumable saves. |
| `min_read` | `0.98` | Smallest part of an arm's drawn rows its run may read. Whole batches leave the rest unread. |

These are fixed and not keys: Muon with an AdamW companion, packed rows, FlashAttention 3, `torch.compile`, the two newest saves kept, and FP32 weights in the export.

### Arms[[arms]]

| Key | Default | Meaning |
|---|---|---|
| `shares` | required | Each source's share of the trained targets, between 0 and 1. They sum to 1. |
| `passes` | `{}` | Reads of each drawn row by source, 1 when not named. A share of `s` at `p` passes draws `s / p` of the targets as unique rows. |
| `base` | the config's `base` | The arm this one is judged against. |

### Sample[[sample]]

| Key | Default | Meaning |
|---|---|---|
| `center` | required | Mean share per source. It sums to 1, and a source with center 0 is left out of every drawn arm. |
| `concentration` | required | Sum of the Dirichlet parameters. Larger keeps the draws nearer `center`. |
| `count` | required | Arms drawn, 1 to 1000. |
| `seed` | required | Seeds the draw. |
| `prefix` | `"s"` | Name prefix: arms are `<prefix>00`, `<prefix>01` and so on, zero-padded to the width of `count - 1`. They may not clash with named arms. |

## Stages

Each stage is `python -m flock.training.experiments.compare <stage> <config>`, except `table` and `fit`, which read a results table.

| Stage | Arguments | What it does |
|---|---|---|
| `plan` | `config` | Draws every arm's rows, checks supply and writes `plan.json`. A workdir that already holds a plan of this config returns it unchanged. |
| `build` | `config` | Clones each arm's sources keeping only the drawn rows, writes each arm's manifest and checks that the reader gives the size's updates. An interrupted build resumes. |
| `submit` | `config [--dry-run] [--retry RUN ...] [--arms ARM ...]` | Packs runs onto 8-GPU jobs and submits them within the budget. |
| `train` | `config arm size seed` | Trains one run and exports it. Submitted jobs call it, so you don't run it by hand. |
| `watch` | `config` | Lists rising or nonfinite losses. |
| `score` | `config [--dry-run]` | Runs the `score` command on every exported run with no results. |
| `readout` | `config` | Appends one row per scored arm and size to the results table. |
| `table` | `results metric [--size SIZE]` | Ranks every row of a results table on one metric. |
| `fit` | `results size targets metric --minimum N` | Fits a mixing law to the rows at one size and length. |

`plan.json` records the config's digest: the SHA-256 of everything but `budget_h200h`, `submit`, `score` and `results`. Every stage after `plan` refuses a config whose digest differs, so a changed comparison needs a new workdir.

### plan

For each source, one seeded uniform number per row orders the rows that aren't excluded. Every arm takes the shortest prefix of that order whose trained targets reach `share * updates * tokens_per_update / passes`, so arms that share a source share rows. A row of `n` tokens trains `min(n + 2, context) - 1` targets. `plan` refuses a source whose counts table holds another number of rows than the dataset, or that can't supply an arm.

Each arm's rows per rank per update is `rows // ((updates + workers) * gpus)`, counting every pass, so every arm takes the size's updates with a few batches to spare. `plan` refuses an arm whose run would read less than `min_read` of its rows.

### submit

A job holds as many runs of one size as fit on 8 GPUs, side by side. It runs each run with `torchrun` on its share of the GPUs, and exits non-zero if any run failed. The `submit` command wraps the job script, so your cluster's settings go there. A job's planned cost is its runs times `h200_hours_per_run`, and its wall time is `ceil(1.5 * h200_hours_per_run / gpus)` hours.

A run on more GPUs than a node holds gets a job of its own on whole nodes. The job script starts one `torchrun` per node through `srun`, with every CPU the job holds on that node, and rank 0 listens on the node that runs the job script. So the `submit` command asks for `{nodes}` whole nodes with `{gpus}` GPUs on each (`sbatch --nodes {nodes} --gpus-per-node {gpus} --exclusive --mem=0`, or a node's CPUs and memory by name), and must not pin NCCL to the loopback device. Only the first node runs the `submit` command's own settings: the other nodes get its environment variables and its core dump, open-file and locked-memory limits, but not its other commands, such as a check that the GPUs are free.

- **Skipped runs.** A run already exported or in the ledger isn't submitted again, unless `--retry` names it.
- **`--dry-run`** writes the job scripts and prints the commands, but submits nothing and leaves the ledger alone.
- **Locking.** One `submit` runs at a time per workdir.
- **Limits.** Run it from a shell with no virtual memory limit: Slurm passes the submitter's limits on to the job.

### train

The model is Meta's Llama 3.2 1B config with the size's shape, trained at `context` positions and initialized by the run's seed. The reader's seed is the bench's `data_seed`, so every seed of an arm reads the same rows in the same order. A run whose checkpoint directory holds saves resumes from the latest. At the end, rank zero exports the final save as a Hugging Face `LlamaForCausalLM` with Meta's tokenizer files and an `experiment.json` whose `contract` is the SHA-256 of the weights.

### watch

A loss trips when the mean over the 100 updates ending at a logged update is above the mean over the 100 updates ending 1,000 updates earlier by more than the larger of 0.3 nats and 5 SDs. The SD is that of the run's non-overlapping 100-update means over the 5,000 updates ending at the earlier window, with at least ten of them. With fewer, the limit is 0.3. A nonfinite loss also trips. Trips are reported on standard error and never stop a run.

## Workdir

| Path | Written by | Holds |
|---|---|---|
| `plan.json` | `plan` | The config's digest, each source's supply and resolved version, each size's floors as read then, and every arm's cells and batch. |
| `plan/<size>/<arm>/<source>.npy` | `plan` | The drawn row ordinals, ascending. |
| `arms/<size>/<arm>/<source>/` | `build` | The zero-copy clone of the source keeping the drawn rows. Its deletion records `compare <config digest>`, and the `_compare_done` file in it, holding the clone's version, marks it built. |
| `arms/<size>/<arm>/manifest.json` | `build` | The arm's [manifest](mixes-and-streams#manifests). |
| `jobs/config-<digest prefix>.json` | `submit` | The copy of the config that jobs read, so a queued job can't pick up an edited file. The name holds the digest's first 16 characters. |
| `jobs/<name>-<size>-<NNN>.sh` | `submit` | One job's script. |
| `submit.lock` | `submit` | The lock that lets one `submit` run at a time. |
| `ledger.jsonl` | `submit` | One line per submitted job: its runs, planned H200 hours, command, the scheduler's answer and time. |
| `runs/<run>/checkpoints/` | `train` | The run's saves. |
| `runs/<run>/loss.jsonl` | `train` | Every logged window's metrics, which `watch` reads. |
| `runs/<run>/export-<update>/` | `train` | The export that `score` evaluates, with the update padded to six digits, such as `export-005000`. |
| `runs/eval/<run>/results.json` | the `score` command | The run's `flock eval run` results. |

## Results table

`readout` writes one JSON line per arm and size once every seed of the arm and of its base has results. It refuses results that don't score their run's export, and runs scored with different evaluator settings or documents: the evaluator's commit and settings, each suite's hash and each task's hash and limit must agree.

| Field | Holds |
|---|---|
| `comparison`, `arm`, `size`, `seeds` | Which runs the row covers. |
| `config_sha256` | The config's digest. |
| `pipeline` | `streamed`. |
| `recipe` | Per source: drawn rows, passes and the SHA-256 of the drawn file. |
| `shares`, `drawn_targets`, `read`, `size_targets` | The shares as drawn, the drawn targets of all passes, the part of them read and the size's planned targets. |
| `train_flock`, `score_flock` | The flock commits that trained and scored the runs. |
| `instrument` | The evaluator settings and document hashes every run shared. |
| `scores` | Per metric: the mean, the SD and each seed's score. The `tw_text:<source>` suites are added to the configured metrics. |
| `base`, `against_base` | The base arm, and per metric the difference, the difference in floors and the verdict, then the same under the comparison's own seed SD (`own_sd`). `null` for the base itself. |
| `floors_source` | The size's floors file. |
| `h200h_planned` | The planned H200 hours of the row's runs. |
| `provenance` | Per run: its results file, the file's SHA-256 and the tokens it trained. |

A row is written once per comparison, arm, size and config digest, however often `readout` runs.

### Verdicts[[verdicts]]

Scores are bits per byte, so lower is better. A difference is the base's mean minus the arm's, so positive is better. The floor is `2 * SD * sqrt(1/kA + 1/kB)`, with the size's pooled SD for the metric and `kA` and `kB` the seeds of the arm and the base. A difference above the floor is `better`, below minus the floor `worse`, and otherwise `tie`. Where the two groups' own SDs differ more than sixfold, `with_larger_sd` gives the floor and verdict with the larger one beside.

Each metric also carries `own_sd`, the same rule with the comparison's own seed SD in place of the size's:

| Field | Holds |
|---|---|
| `sd` | The seed SD pooled over the base and every arm judged against it that is scored at this size, each group weighted by its degrees of freedom. |
| `degrees_of_freedom` | The pooled groups' seeds minus one, summed. |
| `arms` | The pooled arms. |
| `floors`, `verdict` | The difference in floors of `2 * sd * sqrt(1/kA + 1/kB)`, and its verdict. |

`own_sd` is `null` when every group has one seed. With few degrees of freedom the own SD is itself a rough estimate and the rule keeps its factor of 2, so read such a verdict as weak; one arm with a far wider spread widens the pool for every arm in it (each row's `scores` hold every group's SD). When the pooled spread is exactly zero, `floors` is `null` and any difference reads `better` or `worse`. A size's floors file may have been measured on another recipe, so read a verdict near one floor under both. Run `readout` once every arm is scored: a row written earlier pools only the arms scored by then, names them, and isn't rewritten.

### Read the table[[read-the-table]]

`table` prints one line per row holding the metric (at `--size`, if given), lowest mean first: the rank, the mean, `<comparison>.<arm>`, the size and pipeline, the verdict against that row's base and, where the row has one, the verdict under the comparison's own SD with its degrees of freedom.

`fit` fits Olmix's log-linear mixing law, `y = c + exp(A . p)`, to the rows at one size whose `size_targets` equal `targets`, each the mean over its seeds, with `p` the shares over every source the rows name. It prints `c`, `A` by source, and the leave-one-out Spearman correlation and RMSE as JSON. It refuses fewer than `--minimum` points. The Spearman correlation is `null` when either side is constant.

## What isn't done

- **Rows over the context are cut.** The cut tail isn't trained and isn't counted in an arm's targets.
- **The reader's limits hold.** Rows near a pass end and sources stored in long runs of one kind behave as [Mixes and streams](mixes-and-streams#what-isnt-done) describes. An arm's sources are subsets of whole datasets in stored order, so a source stored subset by subset reaches each arm in the same stretches.
- **Updates count rows, not tokens.** A run's batch is rows per rank, packed, so the tokens of an update vary by step around `tokens_per_update`.
- **Seeds vary only the initialization.** Every seed of an arm reads the same drawn rows in the same order, so the spread between seeds, and floors measured from it, leave out the noise of drawing other rows.
- **The budget counts planned hours.** `budget_h200h` is checked against each job's planned cost, not the hours it used. A failed or cancelled job keeps its planned hours in the ledger, and a retried run is costed again.
