"""Copies of pinned Hugging Face datasets on the Flock hub, and the staged copies jobs read."""

# `lance`, `datasets` and `flock.hub` are imported where they're used: `flock eval` loads this
# module for every command, and `lance` and `datasets` each take about a second to import.

import contextlib
import fcntl
import functools
import json
import os
import re
import shlex
import shutil
import stat
import tempfile
from collections.abc import Generator, Iterable, Iterator, Mapping
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import datasets
    import lance

# A full commit hash: the only revision a hub copy is staged and read by, since a branch or tag
# moves.
COMMIT = re.compile(r"[0-9a-f]{40}")

# The variable naming the staging root jobs read every dataset from. Unset or empty, they read
# the Hugging Face Hub.
ROOT = "FLOCK_EVAL_HUB"

# The dataset bucket of the org a pull or the mirror is signed in to.
BUCKET = "s3://flock-datasets"


# A configuration (`None` for none) and a split of a Hugging Face repo.
type Pair = tuple[str | None, str]


@dataclass(frozen=True, slots=True)
class StoredPair:
    """
    One configuration and split of a repo, as a hub copy records it beside its rows.

    Args:
        subset (`str`, *optional*):
            The configuration, `None` for a repo without one.
        split (`str`):
            The split.
        rows (`int`):
            How many rows the copy holds for the pair, after the rows of the pairs recorded before it.
        columns (`dict[str, str]`):
            The pair's columns, by the name each is stored under.
        features (`dict[str, Any]`):
            The pair's `datasets` features, as `Features.to_dict` gives them.
    """

    subset: str | None
    split: str
    rows: int
    columns: dict[str, str]
    features: dict[str, Any]

    @property
    def key(self) -> Pair:
        """The configuration and split a task names the pair by."""
        return (self.subset, self.split)


def root() -> Path | None:
    """The staging root `$FLOCK_EVAL_HUB` names, made absolute, or `None` if it is unset or empty. A relative root would follow a job into whatever folder it starts in."""
    value = os.environ.get(ROOT)
    return Path(value).absolute() if value else None


def path(repo: str) -> str:
    """The path of `repo`'s hub copy in an org's bucket (stage file 034, 034.D2)."""
    return f"eval/{repo}"


def check(
    properties: Mapping[str, str], repo: str, revision: str, where: str
) -> tuple[StoredPair, ...]:
    """
    The pairs a copy at `where` records, in the order their rows are stored, after checking that it is a copy of `repo` at `revision`.

    Raises:
        `ValueError`: if the copy records another repo or revision, no pairs, or pairs in a form this version doesn't read.
    """
    source = (properties.get("source_repo"), properties.get("source_revision"))
    if source != (repo, revision):
        raise ValueError(f"{where} holds {source[0]}@{source[1]}, not {repo}@{revision}")
    if "pairs" not in properties:
        raise ValueError(f"{where} records no pairs")
    # Not JSON, not a list, a pair with other fields than `StoredPair`'s, or a field of another
    # type. A row count is a count: `true` is a `bool`, which Python counts as an `int`.
    try:
        pairs = _stored_pairs(properties["pairs"])
        readable = all(
            isinstance(pair.subset, str | None)
            and isinstance(pair.split, str)
            and type(pair.rows) is int
            and pair.rows >= 0
            and isinstance(pair.columns, dict)
            and isinstance(pair.features, dict)
            for pair in pairs
        )
    except TypeError, ValueError:
        readable = False
    if not readable:
        raise ValueError(f"{where} records pairs in a form this version doesn't read")
    return pairs


@functools.cache
def _stored_pairs(text: str) -> tuple[StoredPair, ...]:
    """The pairs a copy records as `text`, parsed once per process however many tasks read it: a copy holds up to 132 pairs, and each of their tasks reads two."""
    parsed = json.loads(text)
    # `{}` and `""` parse to empty values that aren't a list of pairs.
    if not isinstance(parsed, list):
        raise TypeError(f"pairs are a {type(parsed).__name__}, not a list")
    return tuple(StoredPair(**pair) for pair in parsed)


def recorded(dataset: lance.LanceDataset) -> dict[str, str]:
    """The transaction properties of the Lance version `dataset` is open at, empty if it has none."""
    transaction = dataset.read_transaction(dataset.version)
    return dict(transaction.transaction_properties or {}) if transaction else {}


def write(uri: str, repo: str, revision: str, splits: Mapping[Pair, datasets.Dataset]) -> int:
    """
    Writes the `(subset, split)` tables of `repo` at `revision` as one new Lance version at `uri`, with the provenance [`staged_rows`] checks in its transaction properties.

    Rows keep their split's order and gain `hf_subset` and `hf_split` columns (stage file 034, 034.D3: HellaSwag has a `split` of its own). Pairs are written one after another, and each pair's row count, columns and features are recorded, so a reader gets back the rows `datasets` gives for that pair, even where pairs have different columns or one column of different types.

    Returns:
        `int`: the version written.

    Raises:
        `ValueError`: if a table already has an `hf_subset` or `hf_split` column.
    """
    import lance
    import pyarrow as pa

    # One table for every pair. A column a pair lacks is null in its rows. A column whose type
    # differs between pairs (Paloma's `timestamp` is a time in some sources and text in others)
    # is stored once per type, as `name`, `name__1` and so on, and each pair records which of
    # the stored columns are its own, under which name.
    fields = {name: pa.field(name, pa.string()) for name in ("hf_subset", "hf_split")}
    pairs: list[StoredPair] = []
    for (subset, split), rows in splits.items():
        clash = {"hf_subset", "hf_split"} & set(rows.column_names)
        if clash:
            raise ValueError(f"{repo} {subset or ''} {split}: the rows have a {clash} column")

        columns = {}
        for field in rows.data.schema:
            stored = field.name
            copy = 0
            while stored in columns or (stored in fields and fields[stored].type != field.type):
                copy += 1
                stored = f"{field.name}__{copy}"
            fields.setdefault(stored, pa.field(stored, field.type))
            columns[stored] = field.name
        pairs.append(
            StoredPair(
                subset=subset,
                split=split,
                rows=rows.num_rows,
                columns=columns,
                features=rows.features.to_dict(),
            )
        )
    schema = pa.schema(list(fields.values()))

    # One pair's batches at a time, so a repo of a hundred splits isn't held in memory at once. A
    # filtered or shuffled `datasets.Dataset` keeps its rows behind an index, and `iter` gives
    # the rows it gives, in its order.
    def batches() -> Iterator[pa.RecordBatch]:
        for pair, rows in zip(pairs, splits.values(), strict=True):
            for table in rows.with_format("arrow").iter(batch_size=10_000):
                length = table.num_rows
                columns = {
                    "hf_subset": pa.array([pair.subset] * length, pa.string()),
                    "hf_split": pa.array([pair.split] * length, pa.string()),
                }
                for field in schema:
                    if field.name in pair.columns:
                        columns[field.name] = table.column(pair.columns[field.name])
                    elif field.name not in columns:
                        columns[field.name] = pa.nulls(length, field.type)
                yield from pa.Table.from_pydict(columns, schema=schema).to_batches()

    written = lance.write_dataset(
        pa.RecordBatchReader.from_batches(schema, batches()),
        uri,
        mode="overwrite",
        transaction_properties={
            "source_repo": repo,
            "source_revision": revision,
            "pairs": json.dumps([asdict(pair) for pair in pairs], ensure_ascii=False),
        },
    )
    return written.version


def pull(root: Path, org: str, repo: str, revision: str) -> Path:
    """
    Stages the version of `org`'s hub copy of `repo` tagged `revision` under `root`, where [`staged_rows`] finds it, and returns its folder.

    The copy is written to a temporary folder and renamed, so an interrupted pull leaves nothing a job could read, and a failed one removes its temporary folder. Pulls of one repo into one root take turns, under a lock on the repo's folder. A staged copy that records the same source and pairs is kept, since those decide its rows, whichever org or version it came from. One staged from an earlier version under the tag, before a split was added, one that holds another number of rows than it records, or one that can't be read, is replaced; a job reading it then fails.

    The staging root's permissions decide who reads every copy in it, private sets included, whatever the umask: folders between the root and a copy take the root's mode, and a copy's folders and files take it without anyone's write bits but the owner's (and files without execute bits), so nobody the root lets only read a copy can change it. A root others can write to must have the sticky bit, as must every folder below it that others can write to, so a copy can be renamed or replaced only by its owner and the owners of the folders above it, up to the root. A missing `root` is made readable by its owner only.

    Signs in to `org` with read-only keys first, so the copy recorded as `org`'s is read from `org`'s bucket.

    Raises:
        `ValueError`: if `repo` isn't `<owner>/<name>`, `revision` isn't a commit hash, the staging root or a folder below it is writable by others without the sticky bit, a folder below it is a link, or the tagged version records another repo or revision, no pairs, or pairs in a form this version doesn't read.
        [`~hub.s3.S3Error`]: if the sign-in to `org` fails.
        `PermissionError`: if a copy to replace is another user's.
        `OSError`: if the staging folder can't be written.
    """
    import lance

    from flock.hub import s3

    # `<owner>/<name>`, neither part starting with a dot, so the copy never leaves the folder
    # the repo is joined to.
    if not re.fullmatch(r"[A-Za-z0-9][\w.-]*/[A-Za-z0-9][\w.-]*", repo):
        raise ValueError(f"expected a repo OWNER/NAME, got {repo!r}")
    # A staged copy is read by the commit a task pins, never by a branch or tag that moves.
    if not COMMIT.fullmatch(revision):
        raise ValueError(f"{repo}: a staged copy needs a commit hash, not {revision!r}")

    s3.get_process(org, read_only=True)
    uri = f"{BUCKET}/{path(repo)}"
    source = lance.dataset(uri, version=revision)
    properties = recorded(source)
    check(properties, repo, revision, f"{uri} tag {revision} (version {source.version})")

    # The folders are checked even when the copy is already there, so a root others could write
    # to is refused whether or not this pull writes anything.
    folder = root / repo / revision
    mode = _make_folders(root, folder.parent)
    if _holds(folder, properties):
        return folder

    with _locked(folder.parent):
        # Another pull may have staged the same rows while this one waited.
        if _holds(folder, properties):
            return folder
        partial = Path(
            tempfile.mkdtemp(dir=folder.parent, prefix=f".{revision}.", suffix=".partial")
        )
        try:
            lance.write_dataset(
                source.to_batches(),
                str(partial),
                schema=source.schema,
                mode="overwrite",
                transaction_properties={
                    **properties,
                    "hub_org": org,
                    "hub_uri": uri,
                    "hub_version": str(source.version),
                },
            )
            _protect(partial, mode)
            _replace(folder, partial)
        finally:
            shutil.rmtree(partial, ignore_errors=True)
    return folder


@contextlib.contextmanager
def _locked(folder: Path) -> Generator[None]:
    """Holds an exclusive `flock()` lock on `folder`, so pulls on one machine take turns, and pulls on several do too where the filesystem shares `flock()` locks between machines. The folder itself is locked, so no lock file sits beside the copies."""
    descriptor = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        yield
    finally:
        os.close(descriptor)  # closing releases the lock


def _replace(folder: Path, partial: Path) -> None:
    """Renames `partial` to `folder`, moving a copy already there aside first and deleting it only once the new one is in place. If the rename fails, the old copy is moved back."""
    stale = partial.with_suffix(".stale")
    if folder.exists():
        try:
            folder.rename(stale)
        except PermissionError as error:
            raise PermissionError(
                f"{folder} is {_owner(folder)}'s and you can't replace it ({error.strerror}): "
                f"ask them to pull it again, or stage elsewhere"
            ) from None
    try:
        partial.rename(folder)
    except OSError:
        if stale.exists():
            stale.rename(folder)
        raise
    shutil.rmtree(stale, ignore_errors=True)


def _open(folder: Path) -> lance.LanceDataset | None:
    """The Lance dataset in `folder`, or `None` if nothing is there. Something there that can't be read as a copy, a broken one or another user's, raises `OSError`."""
    import lance

    try:
        folder.stat()
        return lance.dataset(str(folder))
    except FileNotFoundError:
        return None
    except (ValueError, OSError) as error:
        raise OSError(f"{folder} is there but can't be read as a staged copy: {error}") from None


def _holds(folder: Path, properties: Mapping[str, str]) -> bool:
    """Whether the copy in `folder` records every one of `properties` and holds as many rows as they record; `False` if it can't be read, so a pull replaces it."""
    try:
        table = _open(folder)
    except OSError:
        return False
    if table is None:
        return False
    staged = recorded(table)
    if any(staged.get(key) != value for key, value in properties.items()):
        return False
    return table.count_rows() == sum(pair.rows for pair in _stored_pairs(properties["pairs"]))


def _make_folders(root: Path, folder: Path) -> int:
    """Makes a repo's `folder`, `<root>/<owner>/<name>`, and its owner's folder with `root`'s mode, setgid and sticky bits included, and returns that mode. A missing `root` is made with mode 0o700, and a new folder is made owner-only before it takes the mode, so it is never open to others' writes without the sticky bit."""
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    mode = _guarded_mode(root)
    for made in (folder.parent, folder):
        try:
            made.mkdir(mode=0o700)
            made.chmod(mode)
        except FileExistsError:
            # Made by another pull or by hand. A link would take the copy out of the root.
            if made.is_symlink():
                raise ValueError(f"the staging folder {made} is a link: stage elsewhere") from None
            _guarded_mode(made)
    return mode


def _guarded_mode(folder: Path) -> int:
    """The permission bits of `folder`, which raises `ValueError` if others can write to it without the sticky bit, since they could then replace any copy below it."""
    mode = stat.S_IMODE(folder.stat().st_mode)
    if mode & 0o022 and not mode & stat.S_ISVTX:
        raise ValueError(
            f"others can write to the staging folder {folder}, so they could replace a copy: "
            f"set its sticky bit (chmod +t) or stage elsewhere"
        )
    return mode


def _protect(folder: Path, mode: int) -> None:
    """Gives `folder` and every folder in it `mode` without group and other write bits or the sticky bit, which nobody else's writes need, and every file in it `mode` without those or any execute bit."""
    folders = mode & ~0o022 & ~stat.S_ISVTX
    files = mode & 0o644
    for made in folder.rglob("*"):
        made.chmod(folders if made.is_dir() else files)
    # Last, so the copy stays its owner's alone until nothing in it is open to others' writes.
    folder.chmod(folders)


def _pull_command(root: Path, repo: str, revision: str) -> str:
    """The command that stages `repo` at `revision` under `root`, with the org left to fill in."""
    return f"flock eval hub pull <org>/{repo}@{revision} --to {shlex.quote(str(root))}"


def _owner(folder: Path) -> str:
    """The name of `folder`'s owner, or a description if it can't be found."""
    try:
        return folder.owner()
    except OSError, KeyError:
        return "another user"


def _copy(
    root: Path, repo: str, revision: str
) -> tuple[lance.LanceDataset, tuple[StoredPair, ...]]:
    """The copy of `repo` at `revision` staged under `root`, and the pairs it records. Raises as [`staged_rows`] does, and an unreadable folder names whose it is and the pull command that replaces it."""
    if not COMMIT.fullmatch(revision):
        raise ValueError(f"{repo}: a staged copy needs a commit hash, not {revision!r}")

    folder = root / repo / revision
    command = _pull_command(root, repo, revision)
    try:
        table = _open(folder)
    except OSError as error:
        raise OSError(
            f"{error}. It is {_owner(folder)}'s; if that is you, run `{command}` to replace it, "
            f"otherwise ask them or stage elsewhere"
        ) from None
    if table is None:
        raise FileNotFoundError(
            f"{repo}@{revision} isn't staged in {root}: run "
            f"`{command}` on a machine that reaches the hub"
        )
    pairs = check(recorded(table), repo, revision, str(folder))

    # A copy cut short, or one with rows added, would give other rows than the hub copy's.
    total = sum(pair.rows for pair in pairs)
    if table.count_rows() != total:
        raise ValueError(
            f"{folder} holds {table.count_rows()} rows, not the {total} it records: run "
            f"`{command}` to replace it"
        )
    return table, pairs


def check_staged(root: Path, pins: Mapping[tuple[str, str], Iterable[Pair]]) -> None:
    """
    Checks that each `(repo, revision)` pin is staged under `root` with every pair it maps to, so a run fails before its model loads instead of at its first unstaged task.

    Raises:
        `FileNotFoundError`: naming every pin that isn't staged or lacks a pair, each with its pull command.
        `OSError`: if a pin's folder is there but can't be read.
        `ValueError`: if a revision isn't a commit hash, or a copy records another repo or revision, or holds another number of rows than it records.
    """
    missing = []
    for (repo, revision), pairs in sorted(pins.items()):
        try:
            _, held = _copy(root, repo, revision)
        except FileNotFoundError:
            held = ()
        if not set(pairs) <= {pair.key for pair in held}:
            missing.append(_pull_command(root, repo, revision))
    if missing:
        raise FileNotFoundError(
            f"not staged in {root}, or staged without a split a task reads; on a machine that "
            f"reaches the hub, run:\n" + "\n".join(missing)
        )


def staged_rows(
    root: Path, repo: str, revision: str, subset: str | None, split: str
) -> datasets.Dataset:
    """
    The rows of one split of `repo` at `revision` from the copy staged under `root`, as `datasets` gives them from the Hugging Face Hub.

    Raises:
        `ValueError`: if `revision` isn't a commit hash, or the staged copy records another repo or revision, or holds another number of rows than it records.
        `FileNotFoundError`: if the pin isn't staged.
        `OSError`: if its folder is there but can't be read.
        `KeyError`: if the staged copy doesn't hold the split.
    """
    table, pairs = _copy(root, repo, revision)
    held = [pair.key for pair in pairs]
    if (subset, split) not in held:
        raise KeyError(f"{root / repo / revision} has no split {split!r} of subset {subset!r}")
    index = held.index((subset, split))
    pair = pairs[index]
    # `write` puts the pairs one after another, so a pair's rows start after the earlier pairs'.
    offset = sum(earlier.rows for earlier in pairs[:index])

    import datasets

    rows = table.to_table(columns=list(pair.columns), offset=offset, limit=pair.rows)
    features = datasets.Features.from_dict(pair.features)
    rows = rows.rename_columns(list(pair.columns.values())).select(list(features))
    rows = rows.cast(features.arrow_schema)
    return datasets.Dataset(rows, info=datasets.DatasetInfo(features=features))
