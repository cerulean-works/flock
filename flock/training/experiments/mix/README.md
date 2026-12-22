# Mix recipes: train on several pinned datasets

An experiment outside the shared training core. It trains on a recipe of pinned Lance datasets, each read a whole number of times, without building a mixed copy first.

Two ways to read a recipe:

- **`MixConfig` and `open_mix`** read rows at random positions. Pass the result to `Trainer` as `dataset`; the Trainer's sampler shuffles all rows of all passes together. Use it on local copies: object storage serves random reads at tens of rows per second.
- **`MixStreamConfig`, `open_stream` and `StreamTrainer`** read each fragment front to back, which object storage serves fast. Use them to train straight from hub URIs.

```python
from flock.training import DatasetConfig, TrainerConfig
from flock.training.experiments.mix import MixSource, MixStreamConfig, StreamTrainer, open_stream


def main() -> None:
    mix = open_stream(
        MixStreamConfig(
            sources=(
                MixSource(
                    dataset=DatasetConfig(uri="s3://flock-datasets/<dolmino>", version="clean")
                ),
                MixSource(
                    dataset=DatasetConfig(uri="s3://flock-datasets/<tc>", version="clean"), passes=2
                ),
            ),
        )
    )
    trainer = StreamTrainer(config=TrainerConfig(...), model=model, tokenizer=tokenizer, mix=mix)
    trainer.train()


# Spawned loader workers import this script again: only the main process trains.
if __name__ == "__main__":
    main()
```

`StreamTrainer` takes the same arguments as `Trainer`, with `mix=` in place of `dataset=`, and `balance_ranks=True` to even out the ranks' work (below).

## The clean recipe of December 2026

The five clean forks in the hub project `proxy-recipe` (`pools/provisional/clean-*`, tag `clean`): Dolmino, DCLM, FineWeb-Edu and Ultra-FineWeb with rows that repeat an earlier source's text removed, and Traditional Chinese without HPLT and without exam-hit rows. These are hub datasets, not the local mix built for the first 2T run. With these passes the recipe is 2,156,033,602 rows, about 2.07T Llama 3.2 targets (Chinese about 5.5 percent):

| Source | Rows | Passes | Column |
| --- | ---: | ---: | --- |
| `clean-dolmino` | 222,001,823 | 2 | `text` |
| `clean-dclm` | 619,191,709 | 1 | `text` |
| `clean-fineweb-edu` | 279,457,594 | 2 | `text` |
| `clean-ultra-fineweb` | 220,080,874 | 2 | `content` |
| `clean-tc` | 93,761,311 | 1 | `text` |

```python
from flock.training import DatasetConfig
from flock.training.experiments.mix import MixSource, MixStreamConfig, open_stream

HUB = "s3://flock-datasets/-projects/27/pools/provisional"
RECIPE = MixStreamConfig(
    sources=(
        MixSource(dataset=DatasetConfig(uri=f"{HUB}/clean-dolmino", version="clean"), passes=2),
        MixSource(dataset=DatasetConfig(uri=f"{HUB}/clean-dclm", version="clean")),
        MixSource(dataset=DatasetConfig(uri=f"{HUB}/clean-fineweb-edu", version="clean"), passes=2),
        MixSource(
            dataset=DatasetConfig(uri=f"{HUB}/clean-ultra-fineweb", version="clean"),
            passes=2,
            column="content",
        ),
        MixSource(dataset=DatasetConfig(uri=f"{HUB}/clean-tc", version="clean")),
    ),
)
mix = open_stream(RECIPE)  # len(mix) == 2_156_033_602
```

`open_stream` reads only the manifests (under a minute) and pins each tag to its version number.

## Pin a recipe to a manifest

A manifest is a JSON file that pins each source of a recipe to the version its tokens were counted at: per source the URI, tag and version, the kept rows, the passes and the column, and the tokens of its rows per tokenizer. From these it states the targets of the whole recipe and each source's share of them. A row of `n` tokens gives `n + 1` targets (BOS and EOS around the text, less one), whatever the context length; the core Trainer today cuts each row at the context, so it trains on fewer. Write a recipe against a manifest by taking its sources from the file:

```python
from flock.training.experiments.mix import MixManifest, MixStreamConfig, open_stream

manifest = MixManifest.load("manifest.json")
mix = open_stream(MixStreamConfig(sources=manifest.recipe), manifest=manifest)
```

`open_stream` refuses the manifest if the sources differ from `manifest.recipe`, if a tag now names another version, or if a version holds other kept rows, since the counts would no longer describe the rows read. `StreamTrainer` records `manifest.digest` in each checkpoint, where a resume under another manifest is refused, and in the tracker config as `mix_manifest`. Build a manifest with `MixManifest.pin(sources, counts=...)`, which derives the targets and shares; a file whose targets or shares differ from its counts is refused on load. Manifests apply to streamed recipes only, not to `open_mix`.

## Keep a source's rows by a stored label

A source can keep only the rows whose stored label passes a rule, such as a quality score at a threshold (as DataComp-LM and FineWeb-Edu cut by a classifier score) or a set of topics (as Essential-Web v1.0 filters by taxonomy codes). Nothing is computed or read from the labels at training time: the rule is resolved once into a mask, and the source becomes a clone of the dataset without the dropped rows.

```python
from flock.training.experiments.mix import LabelMask, LabelRule, ManifestSource, MixManifest

mask = LabelMask.resolve(
    "/work/<pools>/clean-dclm",
    1,
    labels="/work/<pools>/clean-dclm-labels",
    rule=LabelRule(column="dclm_fasttext_score", op=">=", value=0.1),
    exclude="/work/<masks>/clean-dclm-fasttext-0.1.npy",
)
source = ManifestSource.masked(
    mask,
    dest="/work/<sources>/clean-dclm-fasttext-0.1",
    counts="/work/<pools>/clean-dclm.counts",
    tokenizers={"meta-llama/Llama-3.2-1B@4e20de36": "llama"},
)
manifest = MixManifest.pin((source, ...), counts="...")
```

- **The rule** (`LabelRule`) names a column of the label table and either a comparison with a number (`op` and `value`, made in FP64, so a cut at 0.1 means 0.1) or the values kept (`values`). A row whose label is null fails every rule.
- **The mask** (`LabelMask.resolve`) is a `.npy` of the dropped rows' ordinals, ascending, with its record beside it as `.json`: the dataset and version, the label table and the SHA-256 of its `receipt.json`, the rule, the file's SHA-256 and the rows kept. An ordinal is a row's position among the dataset's kept rows in stored fragment order, the key of the label and counts tables. A label table's `receipt.json` names the dataset and version it labels (`copy`, `copy_version`) and each file's SHA-256 (`files`); a mask is resolved only against that version. A data comparison's `exclude` reads the same file, so one mask also leaves those rows out of a comparison's draws.
- **The source** (`ManifestSource.masked`) is a shallow clone of the dataset with the dropped rows deleted (`drop_rows`): deletion files only, kept rows in their stored order, reading the original's data files, which must stay while the clone exists. Its rows and tokens are summed over the kept rows of the counts table (whose `receipt.json` must name the same dataset and version as `local` and `local_version`), not estimated, and the reader needs no change. The deletion records the mask's SHA-256 as its predicate. `drop_rows(..., keep=True)` keeps only the listed rows instead, for a caller that draws a few rows of a large dataset.
- **Checks.** `open_stream` refuses a manifest whose mask record, label receipt or mask file changed since the mask was resolved, or whose source at its pinned version is not the deletion that mask made over a clone of its dataset; a rule edited in the manifest no longer matches the record beside the mask. A resume under another rule is refused, since the manifest's digest differs. A manifest without masks keeps the digest it had before masks existed.
- **Local only.** Label tables are local, so a mask is resolved against a local copy and the clone is written locally; a dataset on object storage is refused. A labelled source on the hub needs its label table and its clone on the hub first.

## The first batch takes minutes

Each loader worker reads a whole block of `block_rows` rows from the hub before its first batch. With the default 262,144 rows that took 7.5 to 9 minutes on one H200 node (4 workers, three of these sources, under the load of about 75 other jobs reading the hub). A resume waits the same again, since each stream rereads the block it stopped in. After that the reads keep ahead: the loader fed about 760,000 targets per second per rank, far above what a training step consumes, and the 200M test run waited on data for under 0.1 percent of its steps. A smaller `block_rows` shortens the wait in proportion (a quarter of the rows, about a quarter of the wait; not measured) at the cost of a coarser shuffle. With many ranks starting at once, all streams fill their first blocks together, which has not been measured beyond one node.

## How a streamed recipe reads

- **Streams.** Each rank's loader workers read one stream each (one per rank with `dataloader_num_workers=0`). A stream reads its own slice of every pass of every source, so no row is read twice within a pass.
- **Order.** Each pass visits a source's fragments in a new order seeded by the Trainer's `seed`. A stream takes rows from its sources in proportion to what it has left of each, so every source ends with the run, and shuffles rows in blocks of `block_rows` (default 262,144, MosaicML Streaming's floor for its shuffle block). Rows meet only rows of their block, not the whole recipe.
- **Fragments in a block.** A stream reads its own stretch of every fragment and cuts its pass into `fragment_lanes` parts (default 16) read side by side, so each block takes a source's rows from that many places, most often that many fragments, rather than from one fragment for hundreds of steps. Set `fragment_lanes=1` for the reading of the first version (one fragment at a time per stream).
- **Memory.** Each worker holds two blocks of text: the one it serves and the next, read by a thread.
- **Tail.** Every stream yields as many whole batches as the shortest one, so ranks take the same number of steps. The rows left over (under one batch and a few rows per stream) are not read; the count is logged.
- **Resume.** As for `Trainer`, plus the same sources in the same order (tags resolve to the same versions), `dataloader_num_workers`, `block_rows` and `fragment_lanes`; a checkpoint that differs is refused. A checkpoint from before `fragment_lanes` existed split the streams otherwise and is refused: finish such a run on the code it started with. A resume rereads the block each stream stopped in and continues with the rows an uninterrupted run reads.

## Balanced ranks

Equal rows give ranks unequal tokens, and a synchronous update waits for its busiest rank. With `balance_ranks=True` (off by default, packed batches only) the ranks trade whole tokenized documents just before each update: they gather every document's length, split the documents longest first by model FLOPs, and send each to the rank that trains on it.

- **What stays.** An update holds exactly the documents it held before, so its targets, its mean loss and gradient (up to rounding) and the checkpoint's cursor are unchanged, and a run may switch the option at a resume. The split is made one update ahead, on a thread, and nothing is stored.
- **How the loss is weighted.** As before: the Trainer scales each rank's mean loss by its share of the update's valid targets, so the gradient is the mean over all targets whichever rank holds them.
- **What changes in the logs.** `train/loss_window_max` is the largest mean loss of one rank's batch, and the batches are now composed otherwise.
- **Several nodes.** The exchange is between hosts over Gloo (TCP), which picks its network interface by the hostname. Where that is not the one the nodes reach each other on, set `GLOO_SOCKET_IFNAME`. Only one node has been tried.

## What it relies on in the core

`StreamTrainer` subclasses `Trainer`. It passes the core a stand-in dataset whose length is the rows the streams yield (the core plans its schedule from `len(dataset)` and uses the dataset only for that and its loader), overrides `_get_training_dataloader` and wraps `_inner_training_loop` (for balanced ranks), and adds four keys to the checkpoint's `config` through `state_dict` and `validate_state_dict`.


## Known limits

- **Rows near a pass end.** A stream's lanes advance together over all passes of a source. Where the lanes of one pass differ in length by a row, a lane can start the next pass while another still holds rows of the current one, so near the end of each pass up to `fragment_lanes - 1` rows per stream (15 by default) are read as part of the next pass. Over the whole run each row is still read `passes` times, apart from the rows the tail drops. A pass end is not a boundary in what training sees anyway: rows are shuffled within blocks, and a block can span the end of a pass. A run stopped at a nominal pass end may therefore have seen some rows twice and missed as many.
- **Sources stored in long runs of one kind.** The reader mixes a source only by shuffling its fragment order once per pass, giving each stream its own slice of every fragment, and shuffling rows within a block. Rows inside a fragment are read front to back. A source stored subset by subset therefore reaches training in stretches of one subset. The clean Dolmino fork is such a source: 314 subsets, each in one contiguous stretch of fragments. Its two `reddit_to_flashcards` subsets hold 45 percent of its rows but 6 percent of its tokens. With few streams, the mean row length of what is read drifts: a simulation of the reader on Dolmino's fragment metadata puts the drift at about 10 percent at 8 streams and 1 percent at 256. More streams, or a source rewritten in shuffled order, reduce it.
