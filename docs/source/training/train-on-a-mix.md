# Train on a mix recipe

A mix recipe trains on several pinned Lance datasets at once, each read a whole number of times, without building a mixed copy first. This page shows you how to write a recipe, pin it to a manifest of counted tokens, and train on it from the hub with `StreamTrainer`. [Mixes and streams](mixes-and-streams) lists every class, file format and check.

The mix lives in `flock.training.experiments.mix`, an experiment outside the shared training core. To blend datasets into a new hub dataset instead, see [Blend datasets](../hub/blend-datasets).

## Choose a reader

A recipe is read in one of two ways:

| Reader | Reads | Use it for |
|---|---|---|
| `MixStreamConfig`, `open_stream` and `StreamTrainer` | each fragment front to back, shuffled in blocks | training straight from hub URIs |
| `MixConfig` and `open_mix` | rows at random positions, shuffled across the whole mix | local copies |

Object storage serves random reads slowly, so a run from the hub streams. The rest of this page uses the streamed reader. [Train on local copies](#train-on-local-copies) covers `open_mix`.

## Try a local run

This example writes two tiny local datasets, reads the second one twice, pins the recipe to a manifest and trains a tiny model on it with `StreamTrainer`. It needs the [installed workspace](../installation) but no sign-in, GPU or download.

```python runnable:local-mix
from pathlib import Path
from tempfile import TemporaryDirectory

import lance
import pyarrow as pa
import torch
from tokenizers import Tokenizer, models, pre_tokenizers
from transformers import TokenizersBackend

from flock.training import AdamWConfig, LRSchedulerConfig, LRScheduleSegment
from flock.training import Olmo2Config, TrainerConfig
from flock.training.core.models import Olmo2
from flock.training.experiments.mix import (
    ManifestSource,
    MixManifest,
    MixStreamConfig,
    StreamTrainer,
    open_stream,
)

TOKENIZER = "acme/word-level@1"


def main() -> None:
    backend = Tokenizer(
        models.WordLevel({"[UNK]": 0, "[PAD]": 1, "a": 2, "b": 3, "c": 4}, unk_token="[UNK]")
    )
    backend.pre_tokenizer = pre_tokenizers.Whitespace()
    tokenizer = TokenizersBackend(
        tokenizer_object=backend,
        unk_token="[UNK]",
        pad_token="[PAD]",
        padding_side="left",
        model_max_length=16,
    )
    with TemporaryDirectory() as temporary:
        root = Path(temporary)
        web, code = str(root / "web.lance"), str(root / "code.lance")
        lance.write_dataset(pa.table({"text": ["a b c", "b c", "c a b", "a a"]}), web)
        lance.write_dataset(pa.table({"content": ["c c", "b a"]}), code)

        # Tokens of every kept row, counted with the run's tokenizer.
        manifest = MixManifest.pin(
            (
                ManifestSource(uri=web, version=1, rows=4, tokens={TOKENIZER: 10}),
                ManifestSource(
                    uri=code, version=1, rows=2, passes=2, column="content", tokens={TOKENIZER: 4}
                ),
            ),
            counts="counted by hand",
        )
        mix = open_stream(MixStreamConfig(sources=manifest.recipe), manifest=manifest)
        print(f"{len(mix)} rows, {manifest.shares[TOKENIZER][1]:.0%} of the targets from code")

        config = TrainerConfig(
            run_name="local-mix",
            input_column="text",
            batch_size=2,
            # SDPA can't keep packed documents apart, so pad instead.
            pack_sequences=False,
            optimizer_config=AdamWConfig(lr=1e-3, betas=(0.9, 0.95)),
            lr_scheduler_config=LRSchedulerConfig(
                schedule=[LRScheduleSegment(start=0, end=1.0, start_ratio=1, end_ratio=0.1)]
            ),
            dataloader_num_workers=0,
            dataloader_prefetch_factor=None,
            wandb_project="local-mix",
            wandb_mode="disabled",
            model_dtype=torch.float32,
            output_dir=str(root / "checkpoints"),
        )
        model = Olmo2(
            Olmo2Config(
                vocab_size=5,
                hidden_size=16,
                intermediate_size=32,
                num_hidden_layers=1,
                num_attention_heads=2,
                num_key_value_heads=2,
                max_position_embeddings=16,
            )
        )
        trainer = StreamTrainer(config=config, model=model, tokenizer=tokenizer, mix=mix)
        try:
            trainer.train()
            assert int(trainer.state.step.item()) == 4  # doc-builder: hide
            print(f"Completed {int(trainer.state.step.item())} updates")
        finally:
            if trainer.run is not None:
                trainer.run.finish()


if __name__ == "__main__":
    main()
```

It prints `8 rows, 46% of the targets from code` and `Completed 4 updates`. The code source's two rows are read twice, so the mix holds eight rows, which make four batches of two. Its share is `2 * (4 + 2)` targets of the mix's 26: a row of `n` tokens gives `n + 1` targets, and each pass counts. Each row returns its text under `text`, whatever its source's column is called, so `input_column` is always `text`.

## Launch a run from the hub

### Before you start

You need:

- **The training setup** of [Launch a pretraining run](trainer#launch-distributed-training): GPUs, the installed workspace and a sign-in on every host.
- **Each source's tokens**, counted with the run's tokenizer at the version the recipe reads. Flock doesn't count them for you. The manifest uses them to state the recipe's targets and each source's share.

The examples use two datasets: `web/fineweb-edu/train`, with a `text` column, and `code/stack-v2/train`, with the same text in a `content` column.

### Pin the recipe to a manifest

A manifest is a JSON file that pins each source to the version its tokens were counted at. Build it once with `MixManifest.pin` and keep it with the run:

```python
from pathlib import Path

from flock.training.experiments.mix import ManifestSource, MixManifest

LLAMA = "meta-llama/Llama-3.2-1B@4e20de362430cd3b72f300e6b0f18e50e7166e08"

manifest = MixManifest.pin(
    (
        ManifestSource(
            uri="s3://flock-datasets/web/fineweb-edu/train",
            tag="clean",
            version=4,
            rows=9_672_101,
            tokens={LLAMA: 9_745_335_062},
        ),
        ManifestSource(
            uri="s3://flock-datasets/code/stack-v2/train",
            tag="clean",
            version=2,
            rows=3_120_557,
            passes=2,
            column="content",
            tokens={LLAMA: 4_011_902_118},
        ),
    ),
    counts="token counts of 2026-12-01",
)
Path("manifest.json").write_text(manifest.model_dump_json(indent=1))
print(manifest.targets[LLAMA], manifest.shares[LLAMA])
```

- **`tag`** is optional. With a tag, the recipe reads the tag, and the run is refused if the tag has since moved to another version. Without one, it reads `version` itself.
- **`rows`** is the version's kept rows. A row of `n` tokens gives `n + 1` targets (BOS and EOS around the text, less one), so a source gives `passes * (tokens + rows)` targets.
- **`counts`** is free text that says where the counts come from, such as the digests of their receipts.

`targets` and `shares` are derived from the sources. A manifest file whose totals or shares differ from its sources is refused when it loads.

### Write the training script

Save this as `train.py`. It follows the [pretraining script](trainer#write-the-training-script), shortened, with the dataset replaced by the manifest's recipe:

```python
from dataclasses import replace

from flock.training import AdamWConfig, LRSchedulerConfig, LRScheduleSegment, TrainerConfig
from flock.training.core.distributed import distributed_run
from flock.training.core.models import LLAMA32_1B_CONFIG, Llama32
from flock.training.experiments.mix import MixManifest, MixStreamConfig, StreamTrainer, open_stream


def main() -> None:
    manifest = MixManifest.load("manifest.json")
    mix = open_stream(MixStreamConfig(sources=manifest.recipe), manifest=manifest)
    with distributed_run() as runtime:
        model = Llama32(replace(LLAMA32_1B_CONFIG, attn_implementation="flash_attention_3"))
        tokenizer = model.get_hf_tokenizer()
        assert tokenizer is not None
        tokenizer.model_max_length = 4096
        config = TrainerConfig(
            run_name="llama32-1b-mix",
            input_column="text",
            batch_size=128,
            optimizer_config=AdamWConfig(lr=3e-3, betas=(0.9, 0.99)),
            lr_scheduler_config=LRSchedulerConfig(
                schedule=[LRScheduleSegment(start=0, end=1.0, start_ratio=1, end_ratio=0)]
            ),
            dataloader_num_workers=4,
            wandb_project="pretrain",
            output_dir="/shared/checkpoints/llama32-1b-mix",
            save_steps=1000,
        )
        trainer = StreamTrainer(
            config=config, model=model, tokenizer=tokenizer, mix=mix, runtime=runtime
        )
        try:
            trainer.train()
        finally:
            if trainer.run is not None:
                trainer.run.finish()


# Spawned loader workers import this script again: only the main process trains.
if __name__ == "__main__":
    main()
```

`StreamTrainer` takes the same arguments as `Trainer`, with `mix=` in place of `dataset=`. Start it as any run, for example `uv run torchrun --standalone --nproc-per-node=8 train.py`.

- **`open_stream` reads only the datasets' manifests,** not their rows, and resolves each tag to its version number so every loader worker opens the same fragments. It sets up read-only S3 credentials for `cerulean-labs` by itself.
- **The manifest is checked before training.** `open_stream` refuses it if the sources differ from `manifest.recipe`, if a tag now names another version, or if a version holds other kept rows, since the counts would no longer describe the rows read.
- **`batch_size` counts rows per rank,** as for `Trainer`. The run's length is the rows the streams yield. See [How the stream is planned](mixes-and-streams#how-the-stream-is-planned).

### Check that it started

Each rank logs how the mix was split before training starts:

```text
Mix stream: 32 streams of 3885 batches; 255 of 15913215 rows fill no whole batch and are not read
```

This is the manifest above on 8 ranks with a `batch_size` of 128. Every loader worker reads one stream, so 4 workers on 8 ranks make 32 streams. Every stream yields as many whole batches as the shortest one, so the ranks take the same number of steps, and the rows left over aren't read.

The first batch takes minutes. Each loader worker reads a whole block of `block_rows` rows (262,144 by default) from the hub before it yields anything. After that, a thread reads the next block while the current one is served. A smaller `block_rows` shortens the wait, at the cost of a coarser shuffle.

The tracker config records the manifest's digest as `mix_manifest`, so you can tell which recipe a run trained on.

## Resume after a failure

Resume as for `Trainer`, with `trainer.train(resume_from_checkpoint=True)`. Each stream rereads the block it stopped in, so the first batch takes as long again, then continues with the rows an uninterrupted run reads.

Besides what [`Trainer` checks](trainer#save-and-resume-training), a checkpoint records the manifest's digest, the sources in order at their resolved versions with their columns and passes, `dataloader_num_workers`, `block_rows` and `fragment_lanes`. A resume that changes any of them is refused, since each decides which rows a step reads. Keep the manifest file and the tags unchanged until the run ends.

## Train on local copies[[train-on-local-copies]]

For local datasets, `open_mix` returns a regular dataset that you pass to `Trainer` as `dataset`. The Trainer's sampler shuffles all rows of all passes together:

```python
from flock.training import DatasetConfig, Trainer
from flock.training.experiments.mix import MixConfig, MixSource, open_mix

dataset = open_mix(
    MixConfig(
        sources=(
            MixSource(dataset=DatasetConfig(uri="/data/fineweb-edu", version=4)),
            MixSource(
                dataset=DatasetConfig(uri="/data/stack-v2", version=2),
                passes=2,
                column="content",
            ),
        )
    )
)
trainer = Trainer(config=config, model=model, tokenizer=tokenizer, dataset=dataset)
```

`open_mix` takes no manifest, so nothing checks the recipe's counts. It resolves each tag to its version number when it opens the mix.

## Keep a source's rows by a label

A source can keep only the rows whose stored label passes a rule, such as a quality score at a threshold. The rule is resolved once into a mask, and the source becomes a clone of the dataset without the dropped rows, so nothing is computed at training time:

```python
from flock.training.experiments.mix import LabelMask, LabelRule, ManifestSource

LLAMA = "meta-llama/Llama-3.2-1B@4e20de362430cd3b72f300e6b0f18e50e7166e08"

mask = LabelMask.resolve(
    "/data/dclm",
    3,
    labels="/data/dclm-labels",
    rule=LabelRule(column="fasttext_score", op=">=", value=0.1),
    exclude="/data/masks/dclm-fasttext-0.1.npy",
)
source = ManifestSource.masked(
    mask,
    dest="/data/sources/dclm-fasttext-0.1",
    counts="/data/dclm.counts",
    tokenizers={LLAMA: "llama"},
)
```

Pass `source` to `MixManifest.pin` with the recipe's other sources. Masks work on local copies only, and need a label table and a counts table in the layouts that [Label masks](mixes-and-streams#label-masks) describes.
