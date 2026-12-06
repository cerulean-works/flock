# Mixes and streams

`flock.training.experiments.mix` reads a recipe of pinned Lance datasets as one training set: the configs that describe it, the streamed reader and its trainer, manifests of counted tokens, and label masks that keep part of a source. [Train on a mix recipe](train-on-a-mix) shows how to use them.

## Recipes

A recipe is a tuple of `MixSource`, each a pinned dataset read a whole number of times. `MixConfig` reads it at random positions, for local copies. The classes are listed under [Python API](#python-api).

## Streams

`MixStreamConfig` reads the same recipe fragment by fragment, which object storage serves fast. `open_stream` plans it and `StreamTrainer` trains on it.

### How the stream is planned[[how-the-stream-is-planned]]

- **Streams.** Each loader worker of each rank reads one stream, so a run has `world_size * dataloader_num_workers` streams, or one per rank with `dataloader_num_workers=0`. A stream reads its own stretch of every fragment of every pass of every source, so no row is read twice within a pass. Stream totals differ by at most one row.
- **Order.** Each pass visits a source's fragments in a new order, seeded by the Trainer's `seed`, the source and the pass. Each stream starts at its own place in that order, so streams read different fragments at once.
- **Lanes.** A stream cuts its part of each source into `fragment_lanes` stretches (16 by default) read side by side. A block therefore takes a source's rows from that many places, most often that many fragments, rather than from one fragment for hundreds of steps. Rows inside a stretch are read front to back.
- **Blocks.** A stream cuts its rows into blocks of about `block_rows` (262,144 by default, MosaicML Streaming's floor for its shuffle block). A block holds each source's rows in proportion to what the stream has left of it, so every source ends with the run. Its rows are shuffled with a generator seeded by the seed, the stream and the block. Rows meet only rows of their own block, never the whole recipe.
- **Memory.** Each worker holds two blocks of text: the one it serves and the next, which a thread reads meanwhile.
- **Length.** `batch_size` counts rows per rank. Every stream yields as many whole batches as the shortest one, so all ranks take the same number of steps. The rows that fill no whole batch, under one batch and a few rows per stream, aren't read, and their count is logged. The core Trainer plans its schedule from this length.
- **Retries.** A failed read from object storage is retried from the row it reached, waiting 1, 2, 4 and up to 60 seconds, about six minutes in all.

### What a checkpoint records

`StreamTrainer` adds these keys to the checkpoint's `config`, besides the Trainer's own. A resume whose value differs for any of them is refused.

| Key | Holds |
|---|---|
| `dataloader_num_workers` | Loader workers per rank, which set the number of streams. |
| `stream_block_rows` | The mix's `block_rows`. |
| `stream_fragment_lanes` | The mix's `fragment_lanes`. |
| `stream_recipe` | SHA-256 of the sources in order, each as URI, resolved version number, column and passes. |
| `stream_manifest` | The manifest's `digest`, or `null` for a mix opened without one. |

The tracker config records the same digest as `mix_manifest`. In a distributed run, every rank resolves its own tags, and the run is refused if the ranks opened different versions.

## Manifests

A manifest pins each source of a streamed recipe to the version its tokens were counted at, and states the targets and shares its passes give.

### The manifest file

`MixManifest.model_dump_json()` writes the file and `MixManifest.load` reads it. A source with a mask also holds a `mask` object, the record of [`LabelMask`].

```json
{
 "sources": [
  {
   "uri": "s3://flock-datasets/web/fineweb-edu/train",
   "tag": "clean",
   "version": 4,
   "rows": 1000,
   "passes": 1,
   "column": "text",
   "mask": null,
   "tokens": {"meta-llama/Llama-3.2-1B@4e20de362430cd3b72f300e6b0f18e50e7166e08": 990000}
  }
 ],
 "targets": {"meta-llama/Llama-3.2-1B@4e20de362430cd3b72f300e6b0f18e50e7166e08": 991000},
 "shares": {"meta-llama/Llama-3.2-1B@4e20de362430cd3b72f300e6b0f18e50e7166e08": [1.0]},
 "counts": "token counts of 2026-12-01"
}
```

Unknown keys are refused. Every source must have counts for the same tokenizers, and the sources must hold at least one target.

### Checks

| When | Refused if |
|---|---|
| The file loads | `targets` or `shares` differ from what the sources give. |
| `open_stream(..., manifest=)` | The sources differ from `manifest.recipe`, a tag now names another version, a version holds another number of kept rows, or a source's mask, label receipt or exclusion file changed since the mask was resolved, or the source is not the clone that mask made. |
| A resume | The checkpoint was saved under another manifest digest. |

`digest` is the SHA-256 of the manifest's content, whatever the key order of the file. Manifests apply to streamed recipes only. `open_mix` takes none.

## Label masks[[label-masks]]

A label mask keeps the rows of a source whose stored label passes one rule. The rule is resolved once into a file of dropped rows, and the source becomes a shallow clone of the dataset without them. Nothing reads the labels at training time.

### Row ordinals

An ordinal is a row's position among a dataset version's kept rows, in stored fragment order, from 0. Label tables, counts tables and exclusion files all key rows by ordinal, so they hold only for the version they were made from.

### Label tables

A label table is a local directory:

| File | Holds |
|---|---|
| `*.parquet` | The dataset's rows in order, read in file-name order: the ordinal in `row` and one column per label. Ordinals run from 0 with no gap. |
| `receipt.json` | `copy` and `copy_version`, the dataset and version it labels, and `files`, each Parquet file's name mapped to its SHA-256. |

`LabelMask.resolve` checks every file against the receipt as it reads it, and refuses a table that holds other Parquet files than the receipt lists, or another number of rows than the dataset.

### Counts tables

`ManifestSource.masked` sums the kept rows' tokens from a counts table, also a local directory:

| File | Holds |
|---|---|
| `fragments/*.parquet` | The rows in order, in files whose names sort in row order (zero-padded numbers): the ordinal in `row` and each row's tokens, without special tokens, in one column per tokenizer. |
| `receipt.json` | `local` and `local_version`, the dataset and version it counted. |

### Exclusion files and their records

`LabelMask.resolve` writes the dropped ordinals, ascending, as a `.npy` file, and its record beside it with the suffix `.json`. The record holds the dataset and version, the label table and the SHA-256 of its `receipt.json`, the rule, the exclusion file and its SHA-256, the table's rows and the rows kept. A data comparison's [`exclude`](comparisons#sources) reads the same file format, so one mask can also keep those rows out of a comparison.

The clone `ManifestSource.masked` writes is a deletion over a shallow clone: no row is copied, the kept rows stay in their stored order, and the clone reads the original's data files, which must stay while the clone exists. The deletion records `label mask <SHA-256 of the exclusion file>` as its predicate, which is how `open_stream` tells that a source is that mask's clone.

## What isn't done

- **Rows past the context are cut.** The core Trainer truncates each row to the tokenizer's `model_max_length`, and the cut tail isn't trained. A manifest's targets count every token of every row, so they overstate what a run trains on when rows are longer than the context.
- **Rows near a pass end can fall in the next pass.** A stream's lanes advance together over all passes of a source. Where the lanes of one pass differ in length by a row, one lane can start the next pass while another still holds rows of the current one. Near the end of each pass, up to `fragment_lanes - 1` rows per stream (15 by default) are read as part of the next pass. Over the whole run each row is still read `passes` times, apart from the rows the tail drops, but a run stopped at a nominal pass end may have seen some rows twice and missed as many.
- **A source stored in long runs of one kind reaches training in stretches.** The reader mixes a source only by its per-pass fragment order, its lanes and its blocks. A source stored subset by subset, with each subset in one contiguous stretch of fragments, therefore reaches training a few subsets at a time, and the mean row length of what is read drifts over the run. More streams, or a source rewritten in shuffled order, reduce the drift.
- **Label tables are local.** A mask is resolved against a local copy, and its clone is written locally. A dataset on object storage is refused, so a labelled source on the hub needs its label table and its clone on the hub first.
- **`open_mix` checks no counts.** Manifests apply to the streamed reader only.

## Python API

### Recipes

[[autodoc]] training.experiments.mix.MixSource

[[autodoc]] training.experiments.mix.MixConfig

[[autodoc]] training.experiments.mix.open_mix

[[autodoc]] training.experiments.mix.MixDataset

### Streams

[[autodoc]] training.experiments.mix.MixStreamConfig

[[autodoc]] training.experiments.mix.open_stream

[[autodoc]] training.experiments.mix.MixStream
    - steps
    - batches

[[autodoc]] training.experiments.mix.StreamTrainer

### Manifests

[[autodoc]] training.experiments.mix.ManifestSource
    - masked

[[autodoc]] training.experiments.mix.MixManifest
    - pin
    - load
    - recipe
    - digest

### Label masks

[[autodoc]] training.experiments.mix.LabelRule
    - keep

[[autodoc]] training.experiments.mix.LabelMask
    - resolve
    - check

[[autodoc]] training.experiments.mix.drop_rows
