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

`StreamTrainer` takes the same arguments as `Trainer`, with `mix=` in place of `dataset=`.

## How a streamed recipe reads

- **Streams.** Each rank's loader workers read one stream each (one per rank with `dataloader_num_workers=0`). A stream reads its own slice of every pass of every source, so no row is read twice within a pass.
- **Order.** Each pass visits a source's fragments in a new order seeded by the Trainer's `seed`. A stream takes rows from its sources in proportion to what it has left of each, so every source ends with the run, and shuffles rows in blocks of `block_rows` (default 262,144, MosaicML Streaming's floor for its shuffle block). Rows meet only rows of their block, which comes from a few fragments, not from the whole recipe.
- **Memory.** Each worker holds two blocks of text: the one it serves and the next, read by a thread.
- **Tail.** Every stream yields as many whole batches as the shortest one, so ranks take the same number of steps. The rows left over (under one batch and a few rows per stream) are not read; the count is logged.
- **Resume.** As for `Trainer`, plus the same sources in the same order (tags resolve to the same versions), `dataloader_num_workers` and `block_rows`; a checkpoint that differs is refused. A resume rereads the block each stream stopped in and continues with the rows an uninterrupted run reads.

## What it relies on in the core

`StreamTrainer` subclasses `Trainer`. It passes the core a stand-in dataset whose length is the rows the streams yield (the core plans its schedule from `len(dataset)` and uses the dataset only for that and its loader), overrides `_get_training_dataloader`, and adds three keys to the checkpoint's `config` through `state_dict` and `validate_state_dict`.
