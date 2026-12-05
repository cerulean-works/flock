import hashlib
import json
import operator
import uuid
from pathlib import Path
from typing import ClassVar, Literal, Self

import lance
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
from pydantic import BaseModel, ConfigDict, Field, model_validator


class LabelRule(BaseModel):
    """Keep the rows of a source whose stored label passes one test.

    Give either `op` and `value`, a comparison made in FP64 (a cut at 0.1 means 0.1, not the nearest FP32 value), or `values`, the label values kept. A row whose label is null fails every test.

    Args:
        column (`str`): Column of the source's label table.
        op (`str`, *optional*): One of `>=`, `>`, `<=`, `<`, `==` and `!=`.
        value (`float`, *optional*): What `op` compares each label with.
        values (`tuple[str, ...]` or `tuple[int, ...]`, *optional*): Label values kept, such as topic names.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    COMPARISONS: ClassVar = {
        ">=": operator.ge,
        ">": operator.gt,
        "<=": operator.le,
        "<": operator.lt,
        "==": operator.eq,
        "!=": operator.ne,
    }

    column: str
    op: Literal[">=", ">", "<=", "<", "==", "!="] | None = None
    value: float | None = Field(default=None, allow_inf_nan=False)
    values: tuple[str, ...] | tuple[int, ...] | None = Field(default=None, min_length=1)

    @model_validator(mode="after")
    def _one_test(self) -> Self:
        if (self.op is None) != (self.value is None) or (self.op is None) == (self.values is None):
            raise ValueError("a label rule takes either op and value, or values")
        return self

    def keep(self, table: pa.Table) -> np.ndarray:
        """Whether each row of a label table passes the rule."""
        labels = table[self.column]
        # Nulls turn into NaN or None below, and NaN passes `!=`: test presence on its own.
        present = ~labels.is_null().to_numpy(zero_copy_only=False)
        if self.op is not None and self.value is not None:
            # Unsafe: integers past 2**53 round to FP64, as the rule says, rather than raise.
            values = labels.cast(pa.float64(), safe=False).to_numpy(zero_copy_only=False)
            return present & self.COMPARISONS[self.op](values, self.value)
        # The validator leaves `values` set when there is no comparison. Only labels present are
        # compared, so integer labels stay integers rather than turning into FP64 around a NaN.
        passed = np.zeros(len(labels), dtype=bool)
        found = np.flatnonzero(present)
        passed[found] = np.isin(labels.take(found).to_numpy(), list(self.values or ()))
        return passed


class LabelMask(BaseModel):
    """A label rule resolved once over a dataset's label table: the rows it drops, as a `.npy` of ascending row ordinals (the format of a comparison source's `exclude`), with this record beside it as JSON.

    An ordinal is a row's position among the dataset's kept rows in stored fragment order. Build a mask with [`LabelMask.resolve`]; [`ManifestSource.masked`] turns it into a source without the dropped rows.

    Args:
        dataset (`str`): Local Lance dataset whose rows the label table holds.
        version (`int`): The version whose kept rows the ordinals count.
        labels (`str`): Label table directory.
        labels_sha256 (`str`): SHA-256 of its `receipt.json`.
        rule ([`LabelRule`]): The rule resolved.
        exclude (`str`): The `.npy` of dropped ordinals; the record sits beside it with the suffix `.json`.
        exclude_sha256 (`str`): SHA-256 of that file.
        rows (`int`): Rows of the label table, all of the dataset's kept rows.
        kept (`int`): Rows the rule keeps.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    dataset: str
    version: int = Field(ge=1)
    labels: str
    labels_sha256: str
    rule: LabelRule
    exclude: str
    exclude_sha256: str
    rows: int = Field(ge=0)
    kept: int = Field(ge=0)

    @classmethod
    def resolve(
        cls, dataset: str, version: int, labels: str, rule: LabelRule, exclude: str
    ) -> Self:
        """Apply `rule` to every row of a label table and write the ordinals it drops to `exclude`, with the record beside it.

        A label table is a directory of Parquet files, read in name order, that hold the dataset's rows in order with each row's ordinal in `row`, and a `receipt.json` naming the dataset and version it labels (`copy` and `copy_version`) and mapping each file name to its SHA-256 (`files`). Each file is checked against the receipt as it is read. Label tables are local, so the dataset must be a local copy.

        Raises:
            `ValueError`: If the dataset is on object storage, the receipt labels another dataset or version, a file differs from the receipt, the ordinals do not run from 0 in order, or the table and the dataset hold different numbers of rows.
        """
        if "://" in dataset:
            raise ValueError(f"label tables are local: resolve against a local copy, not {dataset}")
        if not exclude.endswith(".npy"):
            raise ValueError(f"an exclusion file is a .npy, not {exclude}")
        root = Path(labels)
        # The record beside the mask must not replace the receipt it cites.
        if Path(exclude).with_suffix(".json").resolve() == (root / "receipt.json").resolve():
            raise ValueError(f"{exclude} would write its record over {labels}/receipt.json")
        receipt = (root / "receipt.json").read_bytes()
        stated = json.loads(receipt)
        # Row counts alone cannot tell two versions apart, so the receipt must name this one.
        if (stated["copy"], stated["copy_version"]) != (dataset, version):
            raise ValueError(
                f"{labels} labels {stated['copy']} at version {stated['copy_version']}"
            )
        files = stated["files"]
        names = sorted(path.name for path in root.glob("*.parquet"))
        if names != sorted(files):
            raise ValueError(f"{labels} holds other Parquet files than its receipt lists")

        dropped, first = [np.empty(0, np.int64)], 0
        for name in names:
            # One read: the bytes checked are the bytes parsed.
            raw = (root / name).read_bytes()
            if hashlib.sha256(raw).hexdigest() != files[name]:
                raise ValueError(f"{root / name} differs from its receipt")
            table = pq.read_table(
                pa.BufferReader(raw), columns=list(dict.fromkeys(["row", rule.column]))
            )
            rows = table["row"].to_numpy()
            if not np.array_equal(rows, np.arange(first, first + len(rows))):
                raise ValueError(f"{root / name} does not continue the ordinals at row {first}")
            dropped.append(rows[~rule.keep(table)].astype(np.int64))
            first += len(rows)
        held = lance.dataset(dataset, version=version).count_rows()
        if first != held:
            raise ValueError(f"{labels} labels {first:,} rows, {dataset} holds {held:,}")

        # Written whole under a temporary name, so a reader never sees half a file.
        out = Path(exclude)
        staged = out.with_name(f".{out.name}-{uuid.uuid4().hex}.npy")
        np.save(staged, np.concatenate(dropped))
        with staged.open("rb") as handle:
            digest = hashlib.file_digest(handle, "sha256").hexdigest()
        mask = cls(
            dataset=dataset,
            version=version,
            labels=labels,
            labels_sha256=hashlib.sha256(receipt).hexdigest(),
            rule=rule,
            exclude=exclude,
            exclude_sha256=digest,
            rows=first,
            kept=first - sum(len(part) for part in dropped),
        )
        staged.rename(out)
        out.with_suffix(".json").write_text(mask.model_dump_json(indent=1) + "\n")
        return mask

    def check(self, clone: lance.LanceDataset | None = None) -> None:
        """Refuse a mask whose record, label table or exclusion file changed since it was resolved, or a clone it did not build.

        Args:
            clone (`lance.LanceDataset`, *optional*): A source said to hold the rows this mask keeps, opened at its pinned version.

        Raises:
            `ValueError`: If the record beside the exclusion file differs from this one, the label receipt or exclusion file has another SHA-256, or `clone` is not this mask's deletion over a clone of its dataset.
        """
        record = Path(self.exclude).with_suffix(".json")
        if type(self).model_validate_json(record.read_text()) != self:
            raise ValueError(f"{record} records another mask than this one")
        for path, digest in (
            (Path(self.labels) / "receipt.json", self.labels_sha256),
            (Path(self.exclude), self.exclude_sha256),
        ):
            with path.open("rb") as handle:
                if hashlib.file_digest(handle, "sha256").hexdigest() != digest:
                    raise ValueError(f"{path} changed since the mask was resolved")
        if clone is None:
            return
        # The pinned version must be the deletion `drop_rows` made for this mask, over a clone of
        # the masked dataset: another mask keeping as many rows would pass every count.
        deletion = clone.read_transaction(clone.version)
        base = clone.read_transaction(deletion.read_version) if deletion is not None else None
        built = (
            getattr(deletion and deletion.operation, "predicate", None),
            getattr(base and base.operation, "ref_path", None),
            getattr(base and base.operation, "ref_version", None),
        )
        if built != (f"label mask {self.exclude_sha256}", self.dataset, self.version):
            raise ValueError(f"{clone.uri} at version {clone.version} was not built by this mask")


def drop_rows(
    dataset: str, version: int, ordinals: np.ndarray, dest: str, reason: str, keep: bool = False
) -> int:
    """Clone a local Lance dataset at `version` to `dest` without the rows `ordinals` lists (or, with `keep`, with only those rows), and return the clone's version.

    The clone is shallow, with deletion files only: no row is copied, kept rows keep their stored order, and the clone reads the original's data files, which must stay while it exists.

    Args:
        dataset (`str`): Local Lance dataset.
        version (`int`): Its version whose kept rows the ordinals count.
        ordinals (`np.ndarray`): Ascending, distinct row ordinals to drop, or to keep with `keep`.
        dest (`str`): New local path of the clone.
        reason (`str`): Recorded as the deletion's predicate, such as `label mask <SHA-256>`.
        keep (`bool`, *optional*, defaults to `False`): Keep the rows `ordinals` lists and drop every other, which spares a caller drawing a few rows of a large dataset the array of all the rest.

    Raises:
        `ValueError`: If the ordinals are not a one-dimensional integer array, ascending, distinct and in range, or the clone does not hold the rows kept.
    """
    if "://" in dataset or "://" in dest:
        raise ValueError(f"drop_rows clones a local copy to a local path, not {dataset} to {dest}")
    original = lance.dataset(dataset, version=version)
    rows = original.count_rows()
    # Compared pairwise, not by `np.diff`, which wraps around on unsigned integers.
    if (
        ordinals.ndim != 1
        or not np.issubdtype(ordinals.dtype, np.integer)
        or (len(ordinals) and (ordinals[0] < 0 or ordinals[-1] >= rows))
        or np.any(ordinals[1:] <= ordinals[:-1])
    ):
        raise ValueError(f"ordinals must be distinct integers in [0, {rows}), ascending")
    # Narrow unsigned types would overflow below, where fragment starts are subtracted.
    ordinals = ordinals.astype(np.int64)
    clone = original.shallow_clone(dest, original.version)
    updated, emptied, start = [], [], 0
    for fragment in clone.get_fragments():
        count = fragment.count_rows()
        # Ordinals are ascending: this fragment's are one slice of them.
        low, high = np.searchsorted(ordinals, [start, start + count])
        chosen = ordinals[low:high] - start
        start += count
        dropped = count - len(chosen) if keep else len(chosen)
        if dropped == count:
            emptied.append(fragment.fragment_id)
        elif dropped:
            # Ordinals count kept rows; a deletion takes physical offsets, the low 32 bits of
            # each kept row's address.
            offsets = fragment.to_table(columns=[], with_row_address=True)["_rowaddr"]
            offsets = offsets.to_numpy() & 0xFFFFFFFF
            dead = np.delete(offsets, chosen) if keep else offsets[chosen]
            updated.append(fragment.delete_rows(dead.tolist()))
    built = lance.LanceDataset.commit(
        dest, lance.LanceOperation.Delete(updated, emptied, reason), read_version=clone.version
    )
    expected = len(ordinals) if keep else rows - len(ordinals)
    if built.count_rows() != expected:
        raise ValueError(f"{dest} holds {built.count_rows():,} rows, not {expected:,}")
    return built.version
