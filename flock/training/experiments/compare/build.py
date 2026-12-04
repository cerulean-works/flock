import hashlib
import logging
import shutil
from pathlib import Path

import lance
import numpy as np

from flock.training.experiments.compare.config import CompareConfig
from flock.training.experiments.compare.plan import Plan
from flock.training.experiments.mix import ManifestSource, MixManifest, MixStreamConfig, open_stream

logger = logging.getLogger(__name__)


def build(config: CompareConfig) -> None:
    """Give every planned arm a zero-copy source per cell and a manifest pinning them.

    A cell's source is a Lance shallow clone of its dataset with every row the arm did not draw deleted: deletion files only, no row copied, so the clone reads the original's data files, which must stay while it exists. Kept rows keep their stored order. A cell whose clone already holds its drawn rows is kept, so an interrupted build resumes. Each arm's manifest lands at `arms/<size>/<arm>/manifest.json`, and the reader opened on it must give at least the size's updates.

    Raises:
        `ValueError`: If the plan was drawn from another config, a drawn file changed, a clone does not hold its drawn rows or the source's column, or the reader gives fewer updates than planned.
    """
    plan = Plan.load(config)
    workdir = Path(config.workdir)
    for arm in plan.arms:
        root = workdir / "arms" / arm.size / arm.arm
        pinned = []
        for source_name, cell in arm.cells.items():
            source = config.sources[source_name]
            raw = (workdir / cell.picked).read_bytes()
            if hashlib.sha256(raw).hexdigest() != cell.picked_sha256:
                raise ValueError(f"{cell.picked} is not the file the plan drew")
            picked = np.load(workdir / cell.picked)
            dest = root / source_name
            done = dest / "_compare_done"
            if not done.exists():
                if dest.exists():
                    shutil.rmtree(dest)
                original = lance.dataset(source.uri, version=plan.versions[source_name])
                clone = original.shallow_clone(str(dest), original.version)
                updated, emptied, start = [], [], 0
                for fragment in clone.get_fragments():
                    count = fragment.count_rows()
                    # Picks are sorted: this fragment's are one slice of them.
                    low, high = np.searchsorted(picked, [start, start + count])
                    chosen = picked[low:high] - start
                    start += count
                    if not len(chosen):
                        emptied.append(fragment.fragment_id)
                        continue
                    # Ordinals count kept rows; a deletion takes physical offsets, the low 32
                    # bits of each kept row's address.
                    offsets = fragment.to_table(columns=[], with_row_address=True)["_rowaddr"]
                    offsets = offsets.to_numpy() & 0xFFFFFFFF
                    dead = np.delete(offsets, chosen)
                    if len(dead):
                        updated.append(fragment.delete_rows(dead.tolist()))
                if start != original.count_rows():
                    raise ValueError(f"{source.uri} changed while it was cloned")
                lance.LanceDataset.commit(
                    str(dest),
                    lance.LanceOperation.Delete(updated, emptied, "compare"),
                    read_version=clone.version,
                )
                done.write_text(str(lance.dataset(str(dest)).version))
            # Reopen the version verified against the draw, never a later one.
            built = lance.dataset(str(dest), version=int(done.read_text()))
            if built.count_rows() != cell.rows:
                raise ValueError(f"{dest} holds {built.count_rows()} rows, the plan {cell.rows}")
            if source.column not in built.schema.names:
                raise ValueError(f"{source.uri} has no column {source.column!r}")
            pinned.append(
                ManifestSource(
                    uri=str(dest),
                    version=built.version,
                    rows=cell.rows,
                    passes=cell.passes,
                    column=source.column,
                    tokens={config.bench.tokenizer: cell.tokens},
                )
            )

        manifest = MixManifest.pin(tuple(pinned), counts=f"plan {plan.config_sha256}")
        mix = open_stream(
            MixStreamConfig(
                sources=manifest.recipe,
                block_rows=config.bench.block_rows,
                fragment_lanes=config.bench.fragment_lanes,
            ),
            manifest=manifest,
        )
        size = config.sizes[arm.size]
        steps = mix.steps(arm.batch_rows, size.gpus, config.bench.workers)
        if steps < size.updates:
            raise ValueError(f"{arm.arm} at {arm.size} gives {steps} updates, not {size.updates}")
        (root / "manifest.json").write_text(manifest.model_dump_json(indent=1) + "\n")
        logger.info(f"Built {arm.arm} at {arm.size}: {arm.rows:,} rows, {steps} updates")
