import fcntl
import hashlib
import json
import math
import shutil
import statistics
import subprocess
from dataclasses import replace
from pathlib import Path

import lance
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
import torch
from pydantic import ValidationError
from transformers import LlamaForCausalLM, TokenizersBackend

from flock.eval.model import folder_digest
from flock.hub.models.files import write_model
from flock.training.core.lr_scheduler import LRSchedulerConfig, LRScheduleSegment
from flock.training.core.models import LLAMA32_1B_CONFIG, Llama32
from flock.training.core.models.olmo2 import Olmo2, Olmo2Config
from flock.training.core.optimizers import AdamWConfig
from flock.training.core.trainer import TrainerConfig
from flock.training.experiments.compare import CompareConfig, Plan, plan, train
from flock.training.experiments.compare.build import build
from flock.training.experiments.compare.jobs import submit, watch
from flock.training.experiments.compare.plan import save_digest
from flock.training.experiments.compare.readout import (
    INSTRUMENT,
    fit,
    ranked,
    readout,
    score_of,
)
from flock.training.experiments.mix import MixManifest
from tests.training.test_mix_experiment import letters_mix


def write_source(root: Path, name: str, tokens: list[int], drop: tuple[int, ...] = ()) -> dict:
    """A Lance source of rows `<name>-<i>` (deleting `drop` first, as a clean fork does) and its counts table."""
    uri = root / name
    lance.write_dataset(pa.table({"text": [f"{name}-{i}" for i in range(len(tokens))]}), uri)
    if drop:
        lance.dataset(uri).delete(f"text IN ({', '.join(repr(f'{name}-{i}') for i in drop)})")
    kept = [t for i, t in enumerate(tokens) if i not in drop]
    counts = root / f"{name}.counts" / "fragments"
    counts.mkdir(parents=True)
    # Two counts files, as the counter writes one per fragment group.
    half = len(kept) // 2
    for index, (start, stop) in enumerate(((0, half), (half, len(kept)))):
        pq.write_table(
            pa.table(
                {"row": np.arange(start, stop), "llama": np.array(kept[start:stop], np.int32)}
            ),
            counts / f"{index:06d}.parquet",
        )
    return {"uri": str(uri), "version": lance.dataset(uri).version, "counts": str(counts.parent)}


def make_config(tmp_path: Path, **changes: object) -> CompareConfig:
    data = tmp_path / "data"
    if not data.exists():
        data.mkdir(parents=True)
        write_source(data, "en", [10] * 400, drop=(0, 5, 7))
        write_source(data, "zh", [30] * 100 + [5000] * 20)
        np.save(data / "zh-exclude.npy", np.arange(0, 100, 2))
    sources = {
        "en": {"uri": str(data / "en"), "version": 2, "counts": str(data / "en.counts")},
        "zh": {
            "uri": str(data / "zh"),
            "version": 1,
            "counts": str(data / "zh.counts"),
            "exclude": str(data / "zh-exclude.npy"),
        },
    }
    fields = {
        "name": "toy",
        "workdir": str(tmp_path / "work"),
        "sources": sources,
        "sizes": {
            "tiny": {
                "model": {
                    "hidden_size": 64,
                    "intermediate_size": 128,
                    "num_hidden_layers": 2,
                    "num_attention_heads": 4,
                    "num_key_value_heads": 2,
                },
                "updates": 4,
                "tokens_per_update": 400,
                "gpus": 1,
                "seeds": [0, 1, 2],
                "h200_hours_per_run": 2.0,
            }
        },
        "arms": {
            "base": {"shares": {"en": 0.9, "zh": 0.1}},
            "more": {"shares": {"en": 0.7, "zh": 0.3}},
            "rep": {"shares": {"en": 0.7, "zh": 0.3}, "passes": {"zh": 3}, "base": "more"},
        },
        # Four updates need wide schedule phases, and toy arms leave many rows unread.
        "bench": {
            "workers": 1,
            "block_rows": 16,
            "fragment_lanes": 2,
            "warmup": 0.25,
            "decay": 0.25,
            "min_read": 0.5,
        },
        "base": "base",
        "metrics": ["tw_text", "fineweb_en"],
        "budget_h200h": 17.0,
        "submit": "echo submitted {name} {gpus} {hours} {command}",
        "score": "echo {workdir} {runs}",
        "results": str(tmp_path / "results.jsonl"),
    }
    (tmp_path / "work").mkdir(parents=True, exist_ok=True)
    return CompareConfig.model_validate(fields | changes)


def test_config_refuses_shares_off_one_unknown_sources_and_a_base_that_is_no_arm(
    tmp_path: Path,
) -> None:
    with pytest.raises(ValidationError, match="sum to"):
        make_config(tmp_path, arms={"a": {"shares": {"en": 0.5, "zh": 0.4}}}, base=None)
    with pytest.raises(ValidationError, match="unknown sources"):
        make_config(tmp_path, arms={"a": {"shares": {"en": 0.5, "de": 0.5}}}, base=None)
    with pytest.raises(ValidationError, match="not an arm"):
        make_config(tmp_path, base="missing")
    with pytest.raises(ValidationError, match="no share"):
        make_config(tmp_path, arms={"a": {"shares": {"en": 1.0}, "passes": {"zh": 2}}}, base=None)
    with pytest.raises(ValidationError, match="pattern"):
        make_config(tmp_path, arms={"../a": {"shares": {"en": 1.0}}}, base=None)


def test_config_refuses_runs_it_could_not_launch_or_tell_apart(tmp_path: Path) -> None:
    size = make_config(tmp_path).sizes["tiny"]
    with pytest.raises(ValidationError, match="share a name"):
        make_config(
            tmp_path,
            arms={"a-b": {"shares": {"en": 1.0}}, "a": {"shares": {"en": 1.0}}},
            sizes={"c": size, "b-c": size},
            base=None,
        )
    with pytest.raises(ValidationError, match="so whole nodes"):
        make_config(tmp_path, sizes={"tiny": size.model_dump() | {"gpus": 9}})
    with pytest.raises(ValidationError, match="schedule phase empty"):
        make_config(tmp_path, bench={"warmup": 0.01})
    with pytest.raises(ValidationError, match="warmup and decay overlap"):
        make_config(tmp_path, bench={"warmup": 0.5, "decay": 0.75})
    # A phase of no width is left out: a warm-up alone ends at the peak.
    alone = make_config(tmp_path, bench={"warmup": 1.0, "decay": 0.0}).bench
    assert alone.phases == [(0.0, 1.0, 0.0, 1.0)]
    assert make_config(tmp_path, bench={"warmup": 0.5, "decay": 0.5}).bench.phases == [
        (0.0, 0.5, 0.0, 1.0),
        (0.5, 1.0, 1.0, 0.0),
    ]
    # Summing to 1 in floating point leaves no sliver of a hold and no overlap.
    for warmup in (0.2, 0.3):
        ten = {"tiny": size.model_dump() | {"updates": 10}}
        schedule = {"warmup": warmup, "decay": 1 - warmup}
        bench = make_config(tmp_path, sizes=ten, bench=schedule).bench
        assert [phase[2:] for phase in bench.phases] == [(0.0, 1.0), (1.0, 0.0)]
    with pytest.raises(ValidationError, match="must set exactly"):
        make_config(tmp_path, sizes={"tiny": size.model_dump() | {"model": {"hidden_size": 8}}})
    with pytest.raises(ValidationError, match="even head width"):
        model = size.model | {"hidden_size": 12, "num_attention_heads": 4, "num_key_value_heads": 2}
        make_config(tmp_path, sizes={"tiny": size.model_dump() | {"model": model}})
    with pytest.raises(ValidationError, match="must be positive"):
        model = size.model | {"num_hidden_layers": 0}
        make_config(tmp_path, sizes={"tiny": size.model_dump() | {"model": model}})
    with pytest.raises(ValidationError, match="heads must divide"):
        model = size.model | {"hidden_size": 65}
        make_config(tmp_path, sizes={"tiny": size.model_dump() | {"model": model}})
    # A kept save must be one the Trainer makes, and the final save is the export already.
    bench = make_config(tmp_path).bench.model_dump() | {"save_steps": 2}
    kept = make_config(tmp_path, bench=bench, sizes={"tiny": size.model_dump() | {"keep": [2]}})
    assert kept.sizes["tiny"].keep == (2,)
    for keep in ([3], [4], [0]):
        with pytest.raises(ValidationError, match="must be a multiple of 2 below 4"):
            make_config(tmp_path, bench=bench, sizes={"tiny": size.model_dump() | {"keep": keep}})
    with pytest.raises(ValidationError, match="once, in order"):
        make_config(tmp_path, bench=bench, sizes={"tiny": size.model_dump() | {"keep": [2, 2]}})


def test_sampled_arms_are_seeded_sum_to_one_and_leave_zero_centers_out(tmp_path: Path) -> None:
    sample = {
        "center": {"en": 0.8, "zh": 0.2, "de": 0.0},
        "concentration": 10,
        "count": 12,
        "seed": 3,
    }
    sources = make_config(tmp_path).sources | {"de": make_config(tmp_path).sources["en"]}
    config = make_config(tmp_path, sample=sample, sources=sources)
    again = make_config(tmp_path, sample=sample, sources=sources)

    arms = config.all_arms
    assert list(arms)[3:] == [f"s{k:02d}" for k in range(12)]
    assert arms == again.all_arms
    for arm in list(arms.values())[3:]:
        assert set(arm.shares) == {"en", "zh"}
        assert math.isclose(sum(arm.shares.values()), 1)


def test_digest_ignores_key_order_and_operational_fields(tmp_path: Path) -> None:
    config = make_config(tmp_path)
    reordered = CompareConfig.model_validate(dict(reversed(config.model_dump().items())))
    assert reordered.digest == config.digest
    assert make_config(tmp_path, budget_h200h=18.0).digest == config.digest  # operational
    assert make_config(tmp_path, metrics=["tw_text"]).digest != config.digest

    # Kept saves are in the digest; with none it hashes as before (the leave-one-out test).
    bench = config.bench.model_dump() | {"save_steps": 2}
    sizes = {"tiny": config.sizes["tiny"].model_dump() | {"keep": [2]}}
    assert (
        make_config(tmp_path, bench=bench, sizes=sizes).digest
        != make_config(tmp_path, bench=bench).digest
    )


def test_plan_draws_nested_rows_holding_each_share_and_skips_excluded_rows(tmp_path: Path) -> None:
    config = make_config(tmp_path)
    planned = plan(config)
    workdir = Path(config.workdir)

    targets = 4 * 400
    for arm in planned.arms:
        shares = config.arms[arm.arm].shares
        for source, cell in arm.cells.items():
            need = math.ceil(shares[source] * targets / cell.passes)
            # The shortest prefix of the draw order holding the share: reached by its last row.
            assert cell.targets >= need
            picked = np.load(workdir / cell.picked)
            assert len(picked) == cell.rows and np.all(np.diff(picked) > 0)
    zh = {a.arm: set(np.load(workdir / a.cells["zh"].picked).tolist()) for a in planned.arms}
    assert zh["base"] <= zh["rep"] <= zh["more"]  # every arm takes a prefix of one order
    assert not any(row % 2 == 0 and row < 100 for rows in zh.values() for row in rows)
    # Rows over the context train 4,095 targets.
    assert planned.supply["zh"] == 50 * 31 + 20 * 4095
    assert planned.arm("rep", "tiny").cells["zh"].passes == 3
    # Each source's version is pinned to a number, whatever the config named.
    for name, source in config.sources.items():
        assert planned.versions[name] == lance.dataset(source.uri).version
    assert math.isclose(sum(planned.arm("more", "tiny").shares.values()), 1)


def test_plan_refuses_short_supply_and_a_workdir_planned_from_another_config(
    tmp_path: Path,
) -> None:
    plan(make_config(tmp_path))
    with pytest.raises(ValueError, match="planned from config"):
        plan(
            make_config(tmp_path, bench=make_config(tmp_path).bench.model_dump() | {"draw_seed": 1})
        )

    short = make_config(
        tmp_path / "short",
        sizes={
            "big": make_config(tmp_path)
            .sizes["tiny"]
            .model_copy(update={"tokens_per_update": 10**6})
        },
    )
    with pytest.raises(ValueError, match="holds"):
        plan(short)

    # A counts table missing its last file leaves rows out of every draw: refused.
    partial = make_config(tmp_path / "partial")
    (Path(partial.sources["en"].counts) / "fragments" / "000001.parquet").unlink()
    with pytest.raises(ValueError, match=r"counts \d+ rows, .* holds 397"):
        plan(partial)

    # A counts file past the source's last row: refused before any row is drawn.
    extra = make_config(tmp_path / "extra")
    fragments = Path(extra.sources["en"].counts) / "fragments"
    last = pq.read_table(fragments / "000001.parquet")
    past = pa.table({"row": np.arange(397, 400), "llama": last["llama"][:3]})
    pq.write_table(past, fragments / "000002.parquet")
    with pytest.raises(ValueError, match="counts rows past the 397"):
        plan(extra)

    # An exclusion naming no row of the source: a lookup would wrap -1 to the last row.
    for name, ordinals in [("negative", [-1, 4]), ("past", [4, 120]), ("float", [4.0])]:
        wrong = make_config(tmp_path / name)
        np.save(tmp_path / name / "data" / "zh-exclude.npy", np.array(ordinals))
        with pytest.raises(ValueError, match="ordinals outside the 120 rows"):
            plan(wrong)
    # An empty one, saved as FP64 by default, excludes nothing.
    empty = make_config(tmp_path / "empty")
    np.save(tmp_path / "empty" / "data" / "zh-exclude.npy", np.array([]))
    assert plan(empty).supply["zh"] == 100 * 31 + 20 * 4095

    strict = make_config(tmp_path / "strict")
    strict = strict.model_copy(update={"bench": strict.bench.model_copy(update={"min_read": 0.99})})
    with pytest.raises(ValueError, match="reads"):
        plan(strict)


def write_labels(source: dict, columns: dict[str, list[str]]) -> str:
    """A label table of `source`'s rows in the layout `LabelMask.resolve` reads."""
    root = Path(f"{source['uri']}-labels")
    root.mkdir()
    rows = len(next(iter(columns.values())))
    pq.write_table(pa.table({"row": np.arange(rows)} | columns), root / "00000.parquet")
    digest = hashlib.sha256((root / "00000.parquet").read_bytes()).hexdigest()
    receipt = {"copy": source["uri"], "copy_version": source["version"]}
    (root / "receipt.json").write_text(json.dumps(receipt | {"files": {"00000.parquet": digest}}))
    return str(root)


def test_leave_one_out_arms_drop_one_writer_refill_pro_rata_and_nest_with_the_base(
    tmp_path: Path,
) -> None:
    # 6,000 one-token rows (two targets each) by three writers at 50, 30 and 20 percent; the
    # format column follows the writer as the cohort's does (c writes only qa).
    writers = ["a"] * 3000 + ["b"] * 1800 + ["c"] * 1200
    formats = ["qa" if w == "c" or i % 2 else "faq" for i, w in enumerate(writers)]
    data = tmp_path / "labelled"
    data.mkdir()
    syn = write_source(data, "syn", [1] * len(writers))
    syn["labels"] = write_labels(syn, {"writer": writers, "format": formats})
    np.save(data / "syn-exclude.npy", np.arange(0, 6000, 7))
    syn["exclude"] = str(data / "syn-exclude.npy")
    sources = make_config(tmp_path).sources | {"syn": syn}
    base = {"en": 0.25, "syn": 0.75}
    loo = {"base": "base", "source": "syn", "column": "writer", "values": ["a", "b", "c"]}
    config = make_config(
        tmp_path, sources=sources, arms={"base": {"shares": base}}, leave_one_out=loo
    )

    arms = config.all_arms
    assert list(arms) == ["base", "no-a", "no-b", "no-c"]
    for value in "abc":
        arm = arms[f"no-{value}"]
        assert (arm.shares, config.base_of(f"no-{value}")) == (base, "base")
        assert set(arm.keep["syn"].values or ()) == set("abc") - {value}

    planned = plan(config)
    workdir = Path(config.workdir)
    labels = np.array(writers)
    drawn = {}
    for arm in planned.arms:
        drawn[arm.arm] = np.load(workdir / arm.cells["syn"].picked)
    assert not np.isin(drawn["base"], np.arange(0, 6000, 7)).any()
    natural = {w: writers.count(w) / len(writers) for w in "abc"}
    for value in "abc":
        rows = drawn[f"no-{value}"]
        # No row of the dropped writer, the same share of the trained targets as the base ...
        assert value not in set(labels[rows])
        cell, base_cell = (
            planned.arm(f"no-{value}", "tiny").cells["syn"],
            planned.arm("base", "tiny").cells["syn"],
        )
        assert math.ceil(0.75 * 1600) <= cell.targets <= base_cell.targets + 2
        # ... every base row of the other writers, since both take one order ...
        others = drawn["base"][labels[drawn["base"]] != value]
        assert set(others.tolist()) <= set(rows.tolist())
        # ... and the others in the proportions they held in the base, uniform draws apart.
        left = {w: natural[w] / (1 - natural[value]) for w in "abc" if w != value}
        for writer, share in left.items():
            assert abs(np.mean(labels[rows] == writer) - share) < 0.08
    assert len(list((workdir / "plan" / "masks").glob("syn-*.npy"))) == 4  # three arms, a check

    # The build keeps only the drawn rows, so a clone holds no row of the dropped writer.
    build(config)
    manifest = MixManifest.load(workdir / "arms" / "tiny" / "no-a" / "manifest.json")
    (clone,) = [s for s in manifest.sources if s.uri.endswith("syn")]
    texts = lance.dataset(clone.uri, version=clone.version).to_table()["text"].to_pylist()
    assert {writers[int(text.split("-")[1])] for text in texts} == {"b", "c"}

    # The block is in the digest; a config without the new fields hashes as it did.
    assert (
        config.digest
        != make_config(tmp_path, sources=sources, arms={"base": {"shares": base}}).digest
    )
    other = make_config(
        tmp_path,
        sources=sources,
        arms={"base": {"shares": base}},
        leave_one_out=loo | {"values": ["c", "b", "a"]},
    )
    assert other.digest != config.digest
    plain = make_config(tmp_path / "plain")
    operational = {"budget_h200h", "submit", "node_gpus", "score", "results"}
    dump = plain.model_dump(mode="json", exclude=operational)
    del dump["leave_one_out"], dump["start"]
    for source in dump["sources"].values():
        del source["labels"]
    for arm in dump["arms"].values():
        del arm["keep"], arm["precision"]
    for size in dump["sizes"].values():
        del size["keep"]
    assert plain.digest == hashlib.sha256(json.dumps(dump, sort_keys=True).encode()).hexdigest()

    # The same block leaves one format out with no other change.
    formats_loo = loo | {"column": "format", "values": ["faq", "qa"]}
    by_format = make_config(
        tmp_path / "format",
        sources=sources,
        arms={"base": {"shares": base}},
        leave_one_out=formats_loo,
    )
    picked = plan(by_format).arm("no-qa", "tiny").cells["syn"].picked
    assert set(np.array(formats)[np.load(Path(by_format.workdir) / picked)]) == {"faq"}


def test_leave_one_out_keeps_the_base_filter_on_another_source(tmp_path: Path) -> None:
    data = tmp_path / "labelled"
    data.mkdir()
    syn = write_source(data, "syn", [1] * 600)
    syn["labels"] = write_labels(syn, {"writer": ["a", "b"] * 300})
    tag = write_source(data, "tag", [1] * 1800)
    tag["labels"] = write_labels(tag, {"kind": ["x", "y", "z"] * 600})
    sources = make_config(tmp_path).sources | {"syn": syn, "tag": tag}
    shares = {"en": 0.4, "syn": 0.3, "tag": 0.3}
    only_x = {"column": "kind", "values": ["x"]}
    loo = {"base": "base", "source": "syn", "column": "writer", "values": ["a", "b"]}
    config = make_config(
        tmp_path,
        sources=sources,
        arms={"base": {"shares": shares, "keep": {"tag": only_x}}},
        leave_one_out=loo,
    )

    planned = plan(config)
    workdir = Path(config.workdir)
    base_tag = np.load(workdir / planned.arm("base", "tiny").cells["tag"].picked)
    assert set(base_tag % 3) == {0}
    for arm in ("no-a", "no-b"):
        assert config.all_arms[arm].keep["tag"] == config.arms["base"].keep["tag"]
        # Only the left-out writer differs: the other source draws the base's rows.
        tag_rows = np.load(workdir / planned.arm(arm, "tiny").cells["tag"].picked)
        assert np.array_equal(tag_rows, base_tag)

    # A listed value no drawable row holds would make its arm the base under another name.
    extra = make_config(
        tmp_path / "extra",
        sources=sources,
        arms={"base": {"shares": shares}},
        leave_one_out=loo | {"values": ["a", "b", "c"]},
    )
    with pytest.raises(ValueError, match="drops no drawable row"):
        plan(extra)


def planned_rows_digest(tmp_path: Path) -> str:
    """Plan arms with an exclusion, a keep rule and left-out writers; digest every picked row."""
    data = tmp_path / "pinned"
    data.mkdir()
    syn = write_source(data, "syn", [1] * 600)
    syn["labels"] = write_labels(syn, {"writer": ["a", "b"] * 300})
    tag = write_source(data, "tag", [1] * 1800)
    tag["labels"] = write_labels(tag, {"kind": ["x", "y", "z"] * 600})
    sources = make_config(tmp_path).sources | {"syn": syn, "tag": tag}
    shares = {"en": 0.3, "zh": 0.1, "syn": 0.3, "tag": 0.3}
    loo = {"base": "base", "source": "syn", "column": "writer", "values": ["a", "b"]}
    only_x = {"column": "kind", "values": ["x"]}
    config = make_config(
        tmp_path,
        sources=sources,
        arms={"base": {"shares": shares, "keep": {"tag": only_x}}},
        leave_one_out=loo,
    )
    planned = plan(config)
    digest = hashlib.sha256()
    for arm in planned.arms:
        for source in sorted(arm.cells):
            picked = np.load(Path(config.workdir) / arm.cells[source].picked)
            digest.update(f"{arm.arm} {source} ".encode() + picked.astype(np.int64).tobytes())
    return digest.hexdigest()


def test_plan_draws_the_rows_it_drew_before_masks_were_looked_up(tmp_path: Path) -> None:
    # Computed with the planner that searched each mask with `np.isin`.
    assert planned_rows_digest(tmp_path) == (
        "0b0b5f8e1015074e7cb399a928a21c260a8905cad8d86a975f73ae53e5257f5c"
    )


def test_leave_one_out_refuses_values_that_miss_a_row_and_arms_it_cannot_name(
    tmp_path: Path,
) -> None:
    data = tmp_path / "labelled"
    data.mkdir()
    syn = write_source(data, "syn", [1] * 600)
    syn["labels"] = write_labels(syn, {"writer": ["a", "b", "c/d"] * 200})
    sources = make_config(tmp_path).sources | {"syn": syn}
    arms = {"base": {"shares": {"en": 0.5, "syn": 0.5}}}
    loo = {"base": "base", "source": "syn", "column": "writer", "values": ["a", "b"]}

    # A writer the block does not list would stay in the base and leave every arm: refused.
    with pytest.raises(ValueError, match="outside leave_one_out's values"):
        plan(make_config(tmp_path, sources=sources, arms=arms, leave_one_out=loo))
    with pytest.raises(ValidationError, match="pattern"):
        make_config(
            tmp_path, sources=sources, arms=arms, leave_one_out=loo | {"values": ["a", "c/d"]}
        )
    with pytest.raises(ValidationError, match="not a named arm"):
        make_config(tmp_path, sources=sources, arms=arms, leave_one_out=loo | {"base": "x"})
    with pytest.raises(ValidationError, match="label they lack"):
        make_config(
            tmp_path,
            sources=sources,
            arms={"base": {"shares": {"en": 0.5, "zh": 0.5}}},
            leave_one_out=loo | {"source": "zh"},
        )
    with pytest.raises(ValidationError, match="clashes"):
        make_config(
            tmp_path, sources=sources, arms=arms | {"no-a": arms["base"]}, leave_one_out=loo
        )
    with pytest.raises(ValidationError, match="repeat"):
        make_config(
            tmp_path, sources=sources, arms=arms, leave_one_out=loo | {"values": ["a", "a"]}
        )


def test_build_clones_hold_exactly_the_drawn_rows_and_a_rebuild_keeps_them(tmp_path: Path) -> None:
    config = make_config(tmp_path)
    planned = plan(config)
    build(config)
    workdir = Path(config.workdir)

    for arm in planned.arms:
        manifest = MixManifest.load(workdir / "arms" / arm.size / arm.arm / "manifest.json")
        for pinned, (source, cell) in zip(manifest.sources, arm.cells.items(), strict=True):
            original = lance.dataset(config.sources[source].uri).to_table()["text"].to_pylist()
            picked = np.load(workdir / cell.picked)
            clone = lance.dataset(pinned.uri, version=pinned.version).to_table()["text"]
            assert clone.to_pylist() == [original[row] for row in picked]
            assert (pinned.rows, pinned.passes) == (cell.rows, cell.passes)
            deletion = lance.dataset(pinned.uri).read_transaction(pinned.version)
            reason = getattr(deletion and deletion.operation, "predicate", None)
            assert reason == f"compare {planned.config_sha256}"

    # A drawn file replaced by other rows of the same length is refused.
    cell = planned.arm("base", "tiny").cells["en"]
    np.save(workdir / cell.picked, np.load(workdir / cell.picked) + 1)
    with pytest.raises(ValueError, match="not the file the plan drew"):
        build(config)
    np.save(workdir / cell.picked, np.load(workdir / cell.picked) - 1)

    before = {p: p.stat().st_mtime_ns for p in workdir.glob("arms/*/*/*/_compare_done")}
    build(config)
    assert before == {p: p.stat().st_mtime_ns for p in workdir.glob("arms/*/*/*/_compare_done")}


def test_build_refuses_a_text_column_the_source_lacks(tmp_path: Path) -> None:
    config = make_config(tmp_path)
    en = config.sources["en"].model_copy(update={"column": "content"})
    config = config.model_copy(update={"sources": {**config.sources, "en": en}})
    plan(config)
    with pytest.raises(ValueError, match="no column 'content'"):
        build(config)


def test_submit_packs_runs_refuses_past_the_budget_and_never_resubmits(tmp_path: Path) -> None:
    config = make_config(tmp_path)
    plan(config)
    build(config)
    # A second submitter waits for the first rather than reading the same ledger.
    with open(Path(config.workdir) / "submit.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        with pytest.raises(ValueError, match="another submit"):
            submit(config)

    # Nine one-GPU runs at 2 H200-h each, eight to a node: the second job would pass 17.
    with pytest.raises(ValueError, match="past the budget"):
        submit(config)
    ledger = [json.loads(line) for line in (Path(config.workdir) / "ledger.jsonl").open()]
    assert [len(job["runs"]) for job in ledger] == [8]
    assert ledger[0]["answer"].startswith("submitted toy-tiny-000 8 3 bash ")
    script = (Path(config.workdir) / "jobs" / "toy-tiny-000.sh").read_text()
    # The script holds one torchrun line per run, each seeing only its own GPU.
    assert script.count("torchrun") == 8
    assert "CUDA_VISIBLE_DEVICES=${gpus[7]} torchrun " in script
    # Jobs train from a copy of the config with the planned digest, not the submitted file.
    snapshot = Path(config.workdir) / "jobs" / f"config-{config.digest[:16]}.json"
    assert str(snapshot) in script
    assert CompareConfig.model_validate_json(snapshot.read_text()).digest == config.digest

    # `arms` limits a submission to those arms: the one `rep` run left waits.
    submit(config.model_copy(update={"budget_h200h": 18.0}), arms=("base", "more"))
    ledger = [json.loads(line) for line in (Path(config.workdir) / "ledger.jsonl").open()]
    assert len(ledger) == 1 or all("rep" not in run for run in ledger[-1]["runs"])
    submit(config.model_copy(update={"budget_h200h": 18.0}))
    ledger = [json.loads(line) for line in (Path(config.workdir) / "ledger.jsonl").open()]
    assert sorted(run for job in ledger for run in job["runs"]) == sorted(
        config.run_name(a, "tiny", s) for a in ("base", "more", "rep") for s in (0, 1, 2)
    )


def test_a_job_packs_the_runs_one_node_holds(tmp_path: Path) -> None:
    config = make_config(tmp_path, node_gpus=4, budget_h200h=18.0)
    # The node's size is where the plan runs, not what it trains: the digest stays.
    assert config.digest == make_config(tmp_path).digest
    plan(config)
    build(config)
    submit(config)
    ledger = [json.loads(line) for line in (Path(config.workdir) / "ledger.jsonl").open()]
    assert [len(job["runs"]) for job in ledger] == [4, 4, 1]

    # Past one node a run spans whole nodes, and the submit line must say how many, per node.
    total = "sbatch --nodes {nodes} --gpus {gpus} {command}"
    typed = "sbatch --nodes {nodes} -G  'h200:{gpus}' {command}"
    for gpus, line, match in (
        (6, config.submit, "so whole nodes"), (8, config.submit, "no {nodes}"),
        (8, total, "--gpus-per-node"), (8, typed, "--gpus-per-node"),
    ):  # fmt: skip
        wide = config.sizes["tiny"].model_dump() | {"gpus": gpus}
        with pytest.raises(ValueError, match=match):
            make_config(tmp_path, node_gpus=4, submit=line, sizes={"tiny": wide})


def test_a_run_past_one_node_spans_whole_nodes_in_a_job_of_its_own(tmp_path: Path) -> None:
    tiny = make_config(tmp_path).sizes["tiny"].model_copy(update={"gpus": 4})
    spans = "echo submitted {name} {gpus} {nodes} {hours} {command}"
    config = make_config(
        tmp_path, node_gpus=2, budget_h200h=99.0, submit=spans, sizes={"tiny": tiny}
    )
    plan(config)
    build(config)
    with pytest.raises(ValueError, match="on 3 GPUs"):
        submit(config, shapes={"tiny": 3})
    submit(config, arms=("base",))
    ledger = [json.loads(line) for line in (Path(config.workdir) / "ledger.jsonl").open()]
    # One run a job, two GPUs on each of two nodes.
    assert [(len(job["runs"]), job["gpus_per_run"]) for job in ledger] == [(1, 4)] * 3
    assert ledger[0]["answer"].startswith("submitted toy-tiny-000 2 2 ")
    script = (Path(config.workdir) / "jobs" / "toy-tiny-000.sh").read_text()
    assert "srun --nodes=2 --ntasks=2 --ntasks-per-node=1 --gpus-per-node=2 " in script
    assert '--cpus-per-task="$SLURM_CPUS_ON_NODE" --propagate=CORE,NOFILE --export' in script
    assert " --export=ALL --cpu-bind=none --kill-on-bad-exit=1 --wait=0 bash -c " in script
    assert 'head="$SLURMD_NODENAME"' in script
    assert '\'exec torchrun --nnodes=2 --nproc-per-node=2 --node-rank="$SLURM_PROCID"' in script
    assert "--standalone" not in script and "CUDA_VISIBLE_DEVICES" not in script
    assert subprocess.run(["bash", "-n", "-c", script], check=False).returncode == 0

    # On one node's GPUs it packs as before, the other ranks as micro-batches.
    submit(config, arms=("more",), shapes={"tiny": 2})
    ledger = [json.loads(line) for line in (Path(config.workdir) / "ledger.jsonl").open()]
    assert [(len(job["runs"]), job["gpus_per_run"]) for job in ledger[3:]] == [(1, 2)] * 3
    assert ledger[3]["answer"].startswith("submitted toy-tiny-003 2 1 ")


def test_runs_on_fewer_gpus_pack_onto_one_node(tmp_path: Path) -> None:
    tiny = make_config(tmp_path).sizes["tiny"].model_copy(update={"gpus": 2})
    config = make_config(tmp_path, node_gpus=4, budget_h200h=99.0, sizes={"tiny": tiny})
    plan(config)
    build(config)
    submit(config, shapes={"tiny": 1})
    ledger = [json.loads(line) for line in (Path(config.workdir) / "ledger.jsonl").open()]
    assert [(len(job["runs"]), job["gpus_per_run"]) for job in ledger] == [(4, 1), (4, 1), (1, 1)]


def test_submit_puts_a_sizes_runs_on_fewer_gpus_with_the_same_plan(tmp_path: Path) -> None:
    # A size's name may hold a hyphen, as the anneal sizes' do.
    tiny = make_config(tmp_path).sizes["tiny"].model_copy(update={"gpus": 2})
    config = make_config(tmp_path, sizes={"tiny-a1": tiny}).model_copy(
        update={"budget_h200h": 99.0}
    )
    plan(config)
    build(config)
    for shapes, match in (({"tiny-a1": 3}, "on 3 GPUs"), ({"huge": 1}, "huge")):
        with pytest.raises(ValueError, match=match):
            submit(config, shapes=shapes)

    # Planned on two GPUs, run on one: eight runs to a node, each on its own GPU and with twice
    # the hours of a two-GPU run.
    submit(config, shapes={"tiny-a1": 1})
    ledger = [json.loads(line) for line in (Path(config.workdir) / "ledger.jsonl").open()]
    assert [(len(job["runs"]), job["gpus_per_run"]) for job in ledger] == [(8, 1), (1, 1)]
    assert ledger[0]["answer"].startswith("submitted toy-tiny-a1-000 8 3 bash ")
    script = (Path(config.workdir) / "jobs" / "toy-tiny-a1-000.sh").read_text()
    assert script.count("--nproc-per-node=1 ") == 8
    assert "CUDA_VISIBLE_DEVICES=${gpus[7]} torchrun " in script
    # A retried run with no saves may go back to its planned width; one with saves keeps theirs.
    run, unsaved = ledger[0]["runs"][:2]
    (Path(config.workdir) / "runs" / run / "checkpoints" / "checkpoint-5").mkdir(parents=True)
    with pytest.raises(ValueError, match="trained on 1 GPUs a run"):
        submit(config, retry=(run,))
    submit(config, retry=(unsaved,))
    submit(config, retry=(run,), shapes={"tiny-a1": 1})


def test_a_failed_submit_logs_what_the_command_printed_and_keeps_the_jobs_before_it(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    # Nine runs are two jobs; the cluster refuses the second.
    refuse = "case {name} in *-001) echo queue full >&2; exit 1;; esac; echo submitted {name}"
    config = make_config(tmp_path).model_copy(update={"budget_h200h": 18.0, "submit": refuse})
    plan(config)
    build(config)
    with pytest.raises(subprocess.CalledProcessError):
        submit(config)
    assert "toy-tiny-001 was not submitted:\nqueue full" in caplog.text
    ledger = [json.loads(line) for line in (Path(config.workdir) / "ledger.jsonl").open()]
    assert [job["job"] for job in ledger] == ["toy-tiny-000"]


def test_watch_reports_a_rise_past_the_limit_and_a_nonfinite_loss(tmp_path: Path) -> None:
    config = make_config(tmp_path)
    plan(config)
    runs = Path(config.workdir) / "runs"
    flat, rising, broken = (config.run_name("base", "tiny", s) for s in (0, 1, 2))
    resumed = config.run_name("more", "tiny", 0)

    def losses(spike: float, steps: range) -> list[str]:
        return [
            json.dumps(
                {
                    "global_step": step,
                    "train/loss_mean": 3.0
                    + (0.01 if step % 20 else -0.01)
                    + (spike if step > 2500 else 0.0),
                }
            )
            for step in steps
        ]

    logs = {
        flat: losses(0.0, range(10, 3010, 10)),
        rising: losses(0.45, range(10, 3010, 10)),
        broken: losses(math.nan, range(10, 3010, 10)),
        # A run that broke, then resumed from its save at 2,000: the abandoned tail is gone.
        resumed: losses(math.nan, range(10, 3010, 10)) + losses(0.0, range(2010, 2110, 10)),
        "not-planned": losses(math.nan, range(10, 3010, 10)),
    }
    for run, lines in logs.items():
        (runs / run).mkdir(parents=True)
        (runs / run / "loss.jsonl").write_text("\n".join(lines) + "\n")

    trips = watch(config)
    assert {t["run"] for t in trips} == {rising, broken}
    assert next(t for t in trips if t["run"] == broken)["kind"] == "nonfinite"
    first = next(t for t in trips if t["run"] == rising)
    assert first["kind"] == "rising" and first["update"] == 2570


def fake_scores(
    config: CompareConfig,
    values: dict[str, dict[str, list[float]]],
    local: tuple[str, ...] = (),
    size: str = "tiny",
) -> None:
    """Results files as 158's evaluator writes them, or as `flock eval` does for the `local` arms."""
    workdir = Path(config.workdir)
    for arm, metrics in values.items():
        for seed in (0, 1, 2):
            run = config.run_name(arm, size, seed)
            export = workdir / "runs" / run / "export-000004"
            export.mkdir(parents=True)
            (export / "model.safetensors").write_bytes(run.encode())
            contract = hashlib.sha256(run.encode()).hexdigest()
            card = {"contract": contract, "source": {"flock": {"flock_commit": "abc"}}}
            (export / "experiment.json").write_text(json.dumps(card))
            model = f"{export}@{contract[:40]}"
            if arm in local:
                model = f"local:{folder_digest(export)}"
            (workdir / "runs" / run / "loss.jsonl").write_text(
                json.dumps({"global_step": 4, "train/total_tokens": 1600}) + "\n"
            )
            settings = {key: "same" for key in INSTRUMENT}
            result = {
                "provenance": {**settings, "model": model, "flock_commit": "9819a46"},
                "suites": [
                    {
                        "suite": "tw_text",
                        "suite_hash": "t",
                        "metric": "bits_per_byte",
                        "score": metrics["tw_text"][seed],
                    },
                    {"suite": "tw_text:ly", "suite_hash": "l", "metric": "bpb", "score": 1.0},
                    {"suite": "zh_tw", "suite_hash": "z", "metric": None, "score": 0.25},
                ],
                "tasks": [
                    {
                        "task": "fineweb_en",
                        "task_hash": "f",
                        "limit": None,
                        "metrics": {"bits_per_byte": metrics["fineweb_en"][seed]},
                    }
                ],
            }
            (workdir / "runs" / "eval" / run).mkdir(parents=True)
            (workdir / "runs" / "eval" / run / "results.json").write_text(json.dumps(result))


def test_readout_judges_each_arm_against_the_base_once(tmp_path: Path) -> None:
    floors = tmp_path / "floors.json"
    floors.write_text(json.dumps({"floors": {"tw_text": {"pooled_sd": 0.01}}}))
    config = make_config(tmp_path)
    config = config.model_copy(
        update={"sizes": {"tiny": config.sizes["tiny"].model_copy(update={"floors": str(floors)})}}
    )
    plan(config)
    fake_scores(
        config,
        {
            "base": {"tw_text": [1.30, 1.31, 1.29], "fineweb_en": [0.80, 0.80, 0.80]},
            "more": {"tw_text": [1.20, 1.21, 1.19], "fineweb_en": [0.81, 0.82, 0.80]},
            "rep": {"tw_text": [1.31, 1.31, 1.31], "fineweb_en": [0.80, 0.81, 0.79]},
        },
        local=("rep",),
    )
    # The verdicts use the floors as planned, not as the file reads later.
    floors.write_text(json.dumps({"floors": {"tw_text": {"pooled_sd": 1.0}}}))

    # An arm scored before its base waits for it: `rep` waits for `more`, not yet whole.
    held = Path(config.workdir) / "runs" / "eval" / config.run_name("more", "tiny", 2)
    (held / "results.json").rename(held / "held.json")
    first = readout(config)
    assert [row["arm"] for row in first] == ["base"]
    (held / "held.json").rename(held / "results.json")

    rows = {row["arm"]: row for row in first + readout(config)}
    floor = 2 * 0.01 * math.sqrt(2 / 3)
    more = rows["more"]["against_base"]
    assert more["tw_text"]["verdict"] == "better"
    assert math.isclose(more["tw_text"]["floors"], 0.10 / floor)
    # `rep` names its own base: 1.31 against `more`'s 1.20 is worse.
    assert rows["rep"]["base"] == "more"
    assert rows["rep"]["against_base"]["tw_text"]["verdict"] == "worse"
    # Its own-SD pool is that base and the arms judged against it, not the comparison's base.
    assert rows["rep"]["against_base"]["tw_text"]["own_sd"]["arms"] == ["more", "rep"]
    assert more["tw_text"]["own_sd"]["arms"] == ["base", "more"]
    # A spread against none is more than sixfold: the larger SD's verdict is stated too.
    assert "with_larger_sd" in rows["rep"]["against_base"]["tw_text"]
    assert "with_larger_sd" not in more["tw_text"]
    assert more["fineweb_en"]["verdict"] == "no floor measured"
    assert rows["base"]["against_base"] is None
    assert "start" not in rows["base"]  # trained from initialization
    assert rows["rep"]["scores"]["tw_text:ly"]["mean"] == 1.0  # each source's suite is kept
    assert rows["rep"]["provenance"][config.run_name("rep", "tiny", 0)]["trained_tokens"] == 1600
    # An accuracy suite ranks the other way: it is refused, not read as bits per byte.
    with pytest.raises(ValueError, match="not bits per byte"):
        score_of(json.loads((held / "results.json").read_text()), "zh_tw")
    assert readout(config) == []  # already in the table
    assert [row["arm"] for _, row in ranked(Path(config.results), "tw_text")] == [
        "more",
        "base",
        "rep",
    ]


def test_readout_states_each_verdict_under_the_comparisons_own_pooled_sd(tmp_path: Path) -> None:
    floors = tmp_path / "floors.json"
    floors.write_text(json.dumps({"floors": {"tw_text": {"pooled_sd": 0.001}}}))
    shares = {"shares": {"en": 0.7, "zh": 0.3}}
    config = make_config(tmp_path, arms={"base": shares, "tight": shares, "wide": shares})
    tiny = config.sizes["tiny"].model_copy(update={"floors": str(floors)})
    config = config.model_copy(update={"sizes": {"tiny": tiny, "other": tiny}})
    plan(config)
    scores = {
        "base": {"tw_text": [1.30, 1.31, 1.29], "fineweb_en": [0.80, 0.80, 0.80]},
        "tight": {"tw_text": [1.29, 1.30, 1.28], "fineweb_en": [0.80, 0.80, 0.80]},
        "wide": {"tw_text": [1.20, 1.36, 1.28], "fineweb_en": [0.80, 0.80, 0.80]},
    }
    fake_scores(config, scores)
    # Another size's seeds spread a hundred times wider: a pool never crosses sizes.
    apart = {"tw_text": [1.0, 2.0, 3.0], "fineweb_en": [0.80, 0.80, 0.80]}
    fake_scores(config, {"base": apart, "tight": apart}, size="other")
    variance = {arm: statistics.variance(values["tw_text"]) for arm, values in scores.items()}

    # `wide` is not scored yet: the pool is the base and the one arm judged against it.
    held = Path(config.workdir) / "runs" / "eval" / config.run_name("wide", "tiny", 2)
    (held / "results.json").rename(held / "held.json")
    first = {(row["arm"], row["size"]): row for row in readout(config)}
    assert first["tight", "other"]["against_base"]["tw_text"]["own_sd"]["sd"] == 1.0
    tight = first["tight", "tiny"]["against_base"]["tw_text"]
    own = tight["own_sd"]
    assert own["arms"] == ["base", "tight"] and own["degrees_of_freedom"] == 4
    assert math.isclose(own["sd"], math.sqrt((variance["base"] + variance["tight"]) / 2))
    # 0.01 is past the size's floor and inside the comparison's own: both are stated.
    assert tight["verdict"] == "better" and own["verdict"] == "tie"
    assert math.isclose(own["floors"], 0.01 / (2 * own["sd"] * math.sqrt(2 / 3)))

    # Scored later, `wide` pools all three groups; `tight`'s row stays as written.
    (held / "held.json").rename(held / "results.json")
    (wide,) = readout(config)
    own = wide["against_base"]["tw_text"]["own_sd"]
    assert own["arms"] == ["base", "tight", "wide"] and own["degrees_of_freedom"] == 6
    assert math.isclose(own["sd"], math.sqrt(statistics.fmean(variance.values())))
    # Identical seeds pool to no spread: the floor is zero, so no difference in floors is stated.
    flat = wide["against_base"]["fineweb_en"]["own_sd"]
    assert flat["sd"] == 0 and flat["floors"] is None and flat["verdict"] == "tie"


def test_readout_states_no_own_sd_with_one_seed_a_group(tmp_path: Path) -> None:
    config = make_config(tmp_path)
    config = config.model_copy(
        update={"sizes": {"tiny": config.sizes["tiny"].model_copy(update={"seeds": (0,)})}}
    )
    plan(config)
    fake_scores(
        config,
        {
            arm: {"tw_text": [1.0, 1.0, 1.0], "fineweb_en": [1.0, 1.0, 1.0]}
            for arm in ("base", "more", "rep")
        },
    )
    rows = {row["arm"]: row for row in readout(config)}
    assert rows["more"]["against_base"]["tw_text"]["own_sd"] is None


def test_readout_refuses_results_of_another_export(tmp_path: Path) -> None:
    config = make_config(tmp_path)
    plan(config)
    fake_scores(config, {"base": {"tw_text": [1.0] * 3, "fineweb_en": [1.0] * 3}})
    run = config.run_name("base", "tiny", 1)
    results = Path(config.workdir) / "runs" / "eval" / run / "results.json"
    original = results.read_text()
    # Scored on fewer documents than the other runs: not one instrument.
    limited = json.loads(original)
    limited["tasks"][0]["limit"] = 100
    results.write_text(json.dumps(limited))
    with pytest.raises(ValueError, match="different evaluators, settings or documents"):
        readout(config)
    results.write_text(original)
    (Path(config.workdir) / "runs" / run / "export-000004" / "model.safetensors").write_bytes(b"x")
    with pytest.raises(ValueError, match="does not score"):
        readout(config)


def test_fit_recovers_a_log_linear_law_and_refuses_too_few_points(tmp_path: Path) -> None:
    rng = np.random.default_rng(0)
    results = tmp_path / "results.jsonl"
    with open(results, "w") as handle:
        for k in range(12):
            p = rng.dirichlet([2, 2, 2])
            y = 0.9 + math.exp(p @ np.array([-1.0, 0.2, -0.4]))
            row = {
                "size": "200m",
                "size_targets": 100,
                "shares": dict(zip("abc", p.tolist(), strict=True)),
                "scores": {"tw_text": {"mean": y}},
            }
            handle.write(json.dumps(row) + "\n")

    fitted = fit(results, "200m", 100, "tw_text", minimum=10)
    assert fitted["points"] == 12 and fitted["loo_spearman"] > 0.95
    with pytest.raises(ValueError, match="needs 13"):
        fit(results, "200m", 100, "tw_text", minimum=13)


def test_a_kept_save_outlives_retention_and_is_linked_once(tmp_path: Path) -> None:
    checkpoint = tmp_path / "checkpoints" / "checkpoint-2"
    checkpoint.mkdir(parents=True)
    (checkpoint / "model.safetensors").write_bytes(b"weights")
    early = tmp_path / "early"

    kept = train.keep_save(checkpoint, early)
    assert kept == early / "checkpoint-2"
    assert (kept / "model.safetensors").stat().st_ino == (
        checkpoint / "model.safetensors"
    ).stat().st_ino
    assert train.keep_save(checkpoint, early) == kept  # a restart finds it, links nothing twice

    shutil.rmtree(checkpoint)  # as retention prunes it
    assert (kept / "model.safetensors").read_bytes() == b"weights"


def test_export_gives_hugging_face_llama_the_trained_logits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Meta's config and tokenizer files stand in for the pinned snapshot: no download in tests.
    meta = tmp_path / "meta"
    meta.mkdir()
    # Meta's config.json at the pinned revision, as the export reads it.
    fields = {
        "architectures": ["LlamaForCausalLM"],
        "bos_token_id": 128000,
        "eos_token_id": 128001,
        "hidden_act": "silu",
        "hidden_size": 2048,
        "intermediate_size": 8192,
        "max_position_embeddings": 131072,
        "model_type": "llama",
        "num_attention_heads": 32,
        "num_hidden_layers": 16,
        "num_key_value_heads": 8,
        "rms_norm_eps": 1e-05,
        "rope_scaling": {
            "factor": 32.0,
            "high_freq_factor": 4.0,
            "low_freq_factor": 1.0,
            "original_max_position_embeddings": 8192,
            "rope_type": "llama3",
        },
        "rope_theta": 500000.0,
        "tie_word_embeddings": True,
        "vocab_size": 128256,
    }
    (meta / "config.json").write_text(json.dumps(fields))
    for name in ("tokenizer.json", "tokenizer_config.json", "special_tokens_map.json"):
        (meta / name).write_text("{}")
    monkeypatch.setattr(train, "snapshot_download", lambda *args, **kwargs: str(meta))

    shape = {"hidden_size": 16, "intermediate_size": 32, "num_hidden_layers": 2}
    shape |= {"num_attention_heads": 4, "num_key_value_heads": 2, "max_position_embeddings": 64}
    model = Llama32(replace(LLAMA32_1B_CONFIG, **shape, init_seed=5)).eval()
    checkpoint = tmp_path / "run" / "checkpoint-7"
    write_model(model, checkpoint, shard_size=2**30, run=None, step=7, training_state=None)

    export = train.export(checkpoint, tmp_path / "run", "meta-llama/Llama-3.2-1B@rev")
    assert export.name == "export-000007"
    card = json.loads((export / "experiment.json").read_text())
    weights = hashlib.sha256((export / "model.safetensors").read_bytes()).hexdigest()
    assert card["contract"] == weights

    exported = LlamaForCausalLM.from_pretrained(export, torch_dtype=torch.float32).eval()
    ids = torch.tensor([[1, 50, 9000, 128000, 7]])
    positions = torch.arange(ids.shape[1])[None]
    with torch.no_grad():
        ours = model(
            {"input_ids": ids, "attention_mask": torch.ones_like(ids), "position_ids": positions}
        )
        theirs = exported(input_ids=ids).logits
    assert torch.allclose(ours, theirs, atol=1e-5)
    assert train.export(checkpoint, tmp_path / "run", "x@y") == export  # kept, not rewritten


def first_stage(tmp_path: Path) -> Path:
    """A planned comparison of eight updates whose seeds kept saves at update 2, in its peak, and 7, in its decay; returns its config file."""
    toy = make_config(tmp_path)
    sizes = {"tiny": toy.sizes["tiny"].model_dump() | {"updates": 8, "tokens_per_update": 200}}
    sizes["tiny"] |= {"keep": [2, 7]}
    workdir = tmp_path / "first"
    workdir.mkdir()
    first = make_config(
        tmp_path,
        name="first",
        workdir=str(workdir),
        sizes=sizes,
        bench=toy.bench.model_dump() | {"save_steps": 1},
    )
    plan(first)
    for seed in (0, 1, 2):
        for update in (2, 7):
            save = workdir / "runs" / f"first.base-tiny-s{seed}" / "early" / f"checkpoint-{update}"
            (save / "training_state").mkdir(parents=True)
            (save / "model.safetensors").write_bytes(f"weights {seed} {update}".encode())
            (save / "training_state" / "optimizer_state_dict.safetensors").write_bytes(b"state")
        final = workdir / "runs" / f"first.base-tiny-s{seed}" / "checkpoints" / "checkpoint-8"
        final.mkdir(parents=True)
        (final / "model.safetensors").write_bytes(f"weights {seed} 8".encode())
    path = tmp_path / "first.json"
    path.write_text(first.model_dump_json())
    return path


def second_stage(tmp_path: Path, first: Path, name: str, **changes: object) -> CompareConfig:
    """A comparison continuing `first`'s `base` arm from its saves at update 2, in `<name>/`."""
    start = {"config": str(first), "arm": "base", "saves": {"tiny": {"size": "tiny", "update": 2}}}
    (tmp_path / name).mkdir()
    return make_config(tmp_path, **({"workdir": str(tmp_path / name), "start": start} | changes))


def test_a_second_stage_draws_fresh_rows_and_pins_the_save_each_seed_starts_from(
    tmp_path: Path,
) -> None:
    first = first_stage(tmp_path)
    second = second_stage(tmp_path, first, "second")
    planned = plan(second)

    earlier = CompareConfig.load(first)
    drawn = Plan.load(earlier).arm("base", "tiny")
    for arm in planned.arms:
        for source, cell in arm.cells.items():
            before = np.load(Path(earlier.workdir) / drawn.cells[source].picked)
            assert not set(np.load(Path(second.workdir) / cell.picked)) & set(before)
    # Fresh rows only: the earlier base arm's draws leave the sources' supply.
    assert planned.supply["en"] == plan(make_config(tmp_path / "alone")).supply["en"] - (
        drawn.cells["en"].targets
    )

    saves = {(save.size, save.seed): save for save in planned.saves}
    assert set(saves) == {("tiny", 0), ("tiny", 1), ("tiny", 2)}
    for seed in (0, 1, 2):
        save = Path(saves["tiny", seed].path)
        assert save == Path(earlier.workdir) / "runs" / f"first.base-tiny-s{seed}" / "early" / (
            "checkpoint-2"
        )
        assert saves["tiny", seed].sha256 == save_digest(save)
    assert save_digest(Path(saves["tiny", 0].path)) != save_digest(Path(saves["tiny", 1].path))

    # A start must name a kept save taken at the peak learning rate, of the same shape and seeds.
    start, size = second.model_dump()["start"], second.model_dump()["sizes"]["tiny"]
    refused = [
        ("outside its peak", start | {"saves": {"tiny": {"size": "tiny", "update": 7}}}, size),
        ("no save of update 3", start | {"saves": {"tiny": {"size": "tiny", "update": 3}}}, size),
        ("planned no arm", start | {"arm": "missing"}, size),
        (r"trained no seed \[3\]", start, size | {"seeds": [0, 1, 3]}),
        ("not of tiny's shape", start, size | {"model": size["model"] | {"num_hidden_layers": 3}}),
    ]
    for number, (match, start_fields, size_fields) in enumerate(refused):
        config = second_stage(
            tmp_path, first, f"refused-{number}", start=start_fields, sizes={"tiny": size_fields}
        )
        with pytest.raises(ValueError, match=match):
            plan(config)
    # The save loads only into the model and optimizer it was saved from.
    bench = second.bench.model_dump() | {"betas": (0.9, 0.95)}
    with pytest.raises(ValueError, match=r"bench's \['betas'\] differ"):
        plan(second_stage(tmp_path, first, "betas", bench=bench))
    # The start's draws are ordinals of the version it read, so another version is refused,
    # however its path is spelled.
    sources = second.model_dump()["sources"] | {"en": second.sources["en"].model_dump()}
    sources["en"] |= {"version": 1, "uri": sources["en"]["uri"].replace("/data/", "/data/./") + "/"}
    with pytest.raises(ValueError, match=r"en is version 1, the start drew \[2\]"):
        plan(second_stage(tmp_path, first, "version", sources=sources))
    # A start that continues another comparison itself is refused.
    (tmp_path / "second.json").write_text(second.model_dump_json())
    start = second.model_dump()["start"] | {"config": str(tmp_path / "second.json")}
    with pytest.raises(ValueError, match="continues another comparison itself"):
        plan(second_stage(tmp_path, first, "third", start=start))

    shutil.rmtree(Path(saves["tiny", 1].path))
    with pytest.raises(ValueError, match="is not kept yet"):
        plan(second_stage(tmp_path, first, "unkept"))

    # Each row names the saves its arm began at, so it is never read as a run from scratch.
    same = {"tw_text": [1.3, 1.3, 1.3], "fineweb_en": [0.8, 0.8, 0.8]}
    fake_scores(second, {"base": same, "more": same, "rep": same})
    for row in readout(second):
        assert row["start"] == [save.model_dump() for save in planned.saves]
    # A mixing law over shares cannot read them: they are the last stage's alone.
    with pytest.raises(ValueError, match="0 points"):
        fit(Path(second.results), "tiny", 1600, "tw_text", minimum=1)


def test_config_of_a_second_stage_names_each_size_once_and_only_decays(tmp_path: Path) -> None:
    first = first_stage(tmp_path)
    second = second_stage(tmp_path, first, "second")
    # The bench's warm-up and decay do not shape a continued run, so they need no whole update.
    assert second_stage(tmp_path, first, "short", bench={"warmup": 0.01}).start is not None
    with pytest.raises(ValidationError, match="schedule phase empty"):
        make_config(tmp_path, bench={"warmup": 0.01})
    with pytest.raises(ValidationError, match="name each size once"):
        start = second.model_dump()["start"] | {"saves": {"other": {"size": "tiny", "update": 2}}}
        second_stage(tmp_path, first, "unnamed", start=start)
    assert second.digest != make_config(tmp_path, sizes=second.model_dump()["sizes"]).digest


def test_a_start_from_weights_takes_any_kept_save_and_the_benchs_own_schedule(
    tmp_path: Path,
) -> None:
    first = first_stage(tmp_path)
    anneal = second_stage(tmp_path, first, "anneal")
    start = anneal.model_dump()["start"] | {"mode": "weights"}
    weights = second_stage(tmp_path, first, "weights", start=start)
    assert anneal.digest != weights.digest
    # Its runs warm up and decay as from initialization, so each phase needs a whole update.
    with pytest.raises(ValidationError, match="schedule phase empty"):
        second_stage(tmp_path, first, "short", start=start, bench={"warmup": 0.01})

    # Its save may sit in the earlier run's decay or be its last, and its optimizer settings
    # are its own, since it loads no moments.
    earlier = Path(CompareConfig.load(first).workdir) / "runs"
    for number, (update, kept) in enumerate([(7, "early"), (8, "checkpoints")]):
        saves = {"tiny": {"size": "tiny", "update": update}}
        bench = weights.bench.model_dump() | {"betas": (0.9, 0.95)}
        config = second_stage(
            tmp_path, first, f"save-{number}", start=start | {"saves": saves}, bench=bench
        )
        for save in plan(config).saves:
            run = f"first.base-tiny-s{save.seed}"
            assert Path(save.path) == earlier / run / kept / f"checkpoint-{update}"
            assert save.sha256 == save_digest(Path(save.path))
    # The model must still load it.
    with pytest.raises(ValueError, match=r"bench's \['context'\] differ"):
        plan(
            second_stage(
                tmp_path,
                first,
                "context",
                start=start,
                bench=weights.bench.model_dump() | {"context": 32},
            )
        )
    # A save neither kept nor last is refused; the last is not an anneal's peak.
    saves = {"tiny": {"size": "tiny", "update": 3}}
    with pytest.raises(ValueError, match="no save of update 3"):
        plan(second_stage(tmp_path, first, "unkept", start=start | {"saves": saves}))
    saves = {"tiny": {"size": "tiny", "update": 8}}
    with pytest.raises(ValueError, match="no save of update 8"):
        plan(
            second_stage(
                tmp_path, first, "last", start=anneal.model_dump()["start"] | {"saves": saves}
            )
        )


def test_a_continued_run_loads_the_saved_weights_and_moments_and_keeps_its_own_schedule(
    config: Olmo2Config,
    tokenizer: TokenizersBackend,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(torch.cuda, "is_available", lambda: False)
    mix = letters_mix(tmp_path)

    def trainer(name: str, end_ratio: float, betas: tuple[float, float]) -> train.CompareTrainer:
        return train.CompareTrainer(
            keep=(),
            config=TrainerConfig(
                run_name=name,
                input_column="text",
                batch_size=2,
                pack_sequences=False,
                optimizer_config=AdamWConfig(lr=0.01, betas=betas),
                lr_scheduler_config=LRSchedulerConfig(
                    schedule=[LRScheduleSegment(start=0, end=1, start_ratio=1, end_ratio=end_ratio)]
                ),
                dataloader_num_workers=0,
                dataloader_prefetch_factor=None,
                wandb_project="offline-test",
                wandb_mode="disabled",
                output_dir=str(tmp_path / name / "checkpoints"),
                save_steps=10,
            ),
            model=Olmo2(config),
            tokenizer=tokenizer,
            mix=mix,
        )

    first = trainer("first", end_ratio=0.5, betas=(0.9, 0.95))
    first.train()
    save = tmp_path / "first" / "checkpoints" / "checkpoint-10"
    trained = {name: value.clone() for name, value in first.model.state_dict().items()}
    moments = first.optimizer.state_dict()["state"]

    second = trainer("second", end_ratio=0.0, betas=(0.9, 0.95))
    assert not torch.equal(second.model.state_dict()["lm_head.weight"], trained["lm_head.weight"])
    second.start_from(save, save_digest(save))
    for name, value in second.model.state_dict().items():
        assert torch.equal(value, trained[name])
    loaded = second.optimizer.state_dict()["state"]
    assert loaded.keys() == moments.keys()
    for index, state in moments.items():
        assert all(torch.equal(value, loaded[index][key]) for key, value in state.items())
    # Its own rate and counters: the first run ended at half the peak, this one starts at it.
    assert first.optimizer.param_groups[0]["lr"] == pytest.approx(0.005, rel=0.2)
    assert second.optimizer.param_groups[0]["lr"] == 0.01
    second.train()
    assert int(second.state.step.item()) == 10

    with pytest.raises(ValueError, match="optimizer settings differ"):
        trainer("third", end_ratio=0.0, betas=(0.8, 0.95)).start_from(save, save_digest(save))
    with pytest.raises(ValueError, match="changed since it was planned"):
        trainer("fourth", end_ratio=0.0, betas=(0.9, 0.95)).start_from(save, "0" * 64)

    # From weights alone: the save's weights, no moments, whatever this optimizer's settings.
    fresh = trainer("fifth", end_ratio=0.0, betas=(0.8, 0.95))
    fresh.start_from(save, save_digest(save), moments=False)
    for name, value in fresh.model.state_dict().items():
        assert torch.equal(value, trained[name])
    assert not fresh.optimizer.state_dict()["state"]
    assert fresh.optimizer.param_groups[0]["lr"] == 0.01
