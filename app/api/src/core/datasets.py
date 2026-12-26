"""Datasets (013, D85-D96): the Lance datasets in each org's ``flock-datasets`` bucket.

Nothing here keeps a table of datasets: a dataset is any folder holding a ``_versions/`` folder
(D87), found by listing the bucket. Lance reads go straight to the S3 server with the global key
(D94), in threads, through a small cache of opened datasets. Deleting moves a dataset or a
folder to a trash bucket outside every org (D93, D132), renaming and moving copy it within the
bucket (D95, D131), and tags are Lance's own (D96).
"""

import asyncio
import base64
import contextlib
import datetime as dt
import decimal
import math
import re
import threading
import time
from collections import OrderedDict
from collections.abc import AsyncGenerator, Awaitable, Callable, Generator, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from typing import TYPE_CHECKING, Any, ClassVar

import httpx
import orjson

from app.api.src import metrics, telemetry
from app.api.src.core.errors import BadGateway, Conflict, Invalid, NotFound
from app.api.src.core.forks import PIN
from app.api.src.db.timeouts import lift_idle_timeout
from app.api.src.s3_proxy.upstream import DELETE_BATCH, ListedObject, Upstream, UpstreamError

if TYPE_CHECKING:
    import asyncpg

    from app.api.src.core.accounts import User
    from app.api.src.core.s3 import Bucket
    from app.api.src.core.store import Org, Store

log = telemetry.logger(__name__)

MIB = 1024 * 1024
GIB = 1024 * MIB
MAX_U64 = 2**64 - 1
VERSIONS = "_versions/"
# Lance's default manifest names (V2 paths): ``u64::MAX - version``, 20 digits, so a listing
# sorts newest first. The older naming is ``{version}.manifest``.
V2_MANIFEST = re.compile(r"(\d{20})\.manifest")
OLD_MANIFEST = re.compile(r"(\d+)\.manifest")
# A new dataset path (D95): segments of letters, digits, `.`, `-` and `_`, joined by `/`.
SEGMENT = re.compile(r"[A-Za-z0-9._-]+")
# Tag names (D96): ASCII only, since pylance 14 can't list tags once one isn't.
TAG = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")
IMAGE_MAGIC: tuple[tuple[bytes, str], ...] = (
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
)


@dataclass(frozen=True)
class Version:
    """A version of a dataset, and its manifest's ETag and time (from S3)."""

    number: int
    etag: str
    modified: float


class TooLarge(Exception):
    """A delete or rename over the limits (HTTP 409), with the command to run instead."""

    def __init__(self, message: str, command: str) -> None:
        super().__init__(message)
        self.message = message
        self.command = command


class Taken(Conflict):
    """Something already exists at the path a dataset would move to (HTTP 409)."""


class TagTaken(Conflict):
    """The tag is already on another version (HTTP 409); ``version`` is that one."""

    def __init__(self, tag: str, version: int) -> None:
        super().__init__(f"{tag} is on version {version}.")
        self.version = version


class LanceFailed(BadGateway):
    """Lance couldn't read or write the dataset (a corrupt manifest, a missing file): 502."""


def newest(found: tuple[ListedObject] | tuple[()] | None) -> int | None:
    """The version the newest manifest of a ``Datasets.latest`` answer names, when the dataset
    uses Lance's default naming (None for the older one, whose listing isn't newest first)."""
    if not found or not V2_MANIFEST.fullmatch(found[0].key.rpartition("/")[2]):
        return None
    return manifest_version(found[0].key)


def manifest_version(key: str) -> int | None:
    """The version a ``_versions/`` key names, or None if it isn't a manifest."""
    name = key.rpartition("/")[2]
    if m := V2_MANIFEST.fullmatch(name):
        return MAX_U64 - int(m[1])
    if m := OLD_MANIFEST.fullmatch(name):
        return int(m[1])
    return None


def listed_version(found: tuple[ListedObject] | tuple[()] | None) -> Version | None:
    """The version of a ``Datasets.latest`` answer's newest manifest, with its ETag and time,
    when it uses Lance's default naming (None for the older one)."""
    number = newest(found)
    if not found or number is None:
        return None
    return Version(number, found[0].etag.strip('"'), found[0].last_modified)


def data_size(fragments: Iterable[Any]) -> int:
    """Bytes of a version's data files (deletion files and indices aren't counted)."""
    return sum(f.file_size_bytes or 0 for fragment in fragments for f in fragment.metadata.files)


def dataset_folders(keys: Iterable[str], prefix: str) -> list[str]:
    """Every dataset folder relative to ``prefix``, including nested datasets (D156)."""
    found: set[str] = set()
    for key in keys:
        parts = key.removeprefix(prefix).split("/")
        for at, part in enumerate(parts[:-1]):
            if part == VERSIONS.removesuffix("/"):
                found.add("/".join(parts[:at]) + "/" if at else "")
    return sorted(found)


def check_path(path: str) -> None:
    """Raises ``Invalid`` unless ``path`` names a folder of the bucket (not its root)."""
    if not path or len(path.encode()) > 1024:
        raise Invalid("dataset paths are 1 to 1024 bytes")
    if path.startswith("/") or path.endswith("/") or "//" in path:
        raise Invalid("dataset paths don't start or end with /")
    if any(segment in (".", "..") for segment in path.split("/")):
        raise Invalid("dataset paths cannot contain . or .. segments")
    if any(ord(c) < 32 or ord(c) == 127 for c in path):
        raise Invalid("dataset paths can't hold control characters")


def check_new_path(path: str) -> None:
    """Raises ``Invalid`` unless ``path`` is a path a dataset may be moved to (D95)."""
    if not path or len(path) > 512:
        raise Invalid("Paths are 1 to 512 characters.")
    segments = path.split("/")
    if any(not SEGMENT.fullmatch(s) or s in (".", "..") for s in segments):
        raise Invalid(
            "Paths are folder names of letters, digits, dots, hyphens and underscores, joined by /."
        )
    if "_versions" in segments:
        raise Invalid("Paths can't hold a folder named _versions.")


def check_tag(tag: str) -> None:
    if not TAG.fullmatch(tag):
        raise Invalid(
            "Tag names are up to 100 letters, digits, dots, hyphens and underscores, starting "
            "with a letter or digit."
        )
    if tag.isdigit():
        raise Invalid("Tag names can't be only digits, since those are version numbers.")


def check_not_pin(tag: str) -> None:
    """Tags starting with ``flock-ref-`` keep a version for the datasets reading it (023,
    D173), so only Flock adds or removes them."""
    if tag.startswith(PIN):
        raise Invalid(f"Tags starting with {PIN} keep a version for the datasets that read it.")


def visible_tags(tags: dict[str, Any]) -> dict[str, Any]:
    """A dataset's tags without Flock's pins (D179)."""
    return {name: info for name, info in tags.items() if not name.startswith(PIN)}


# The folder of flock-datasets and flock-models that holds projects' datasets and models, one
# folder per project pk (D160, D161). Reserved in the global scope.
PROJECTS = "-projects"


@dataclass(frozen=True)
class Scope:
    """Where datasets and models live (D159): the org's (global, ``pk`` None) or one project's.
    A project's datasets are under ``-projects/{pk}/`` of flock-datasets (D160): paths in
    requests and answers are relative to the scope, and ``key`` gives the bucket's key."""

    pk: int | None = None  # the project's
    name: str | None = None

    @property
    def root(self) -> str:
        return f"{PROJECTS}/{self.pk}/" if self.pk is not None else ""

    def key(self, path: str) -> str:
        """The bucket key of ``path``; ``""`` is the scope's root folder, without its slash."""
        return self.root + path if path else self.root.removesuffix("/")

    def rel(self, key: str) -> str:
        """``key``'s path in the scope."""
        return key.removeprefix(self.root)

    def clean(self, text: str) -> str:
        """``text`` with the scope's root taken out of the keys it names."""
        return text.replace(self.root, "") if self.root else text

    def _global_check(self, path: str) -> None:
        if self.pk is None and path.split("/", 1)[0] == PROJECTS:
            raise Invalid(f"{PROJECTS} is where Flock keeps projects' datasets.")

    def check(self, path: str) -> None:
        """Raises ``Invalid`` unless ``path`` names a folder of the scope (not its root)."""
        check_path(path)
        self._global_check(path)

    def check_new(self, path: str) -> None:
        """``check_new_path`` in the scope."""
        check_new_path(path)
        self._global_check(path)

    @contextlib.contextmanager
    def errors(self) -> Generator[None]:
        """Errors raised inside name paths of the scope, not bucket keys."""
        try:
            yield
        except Exception as e:
            # A refusal over the limits keeps its keys: its command must name the real objects.
            if self.root and not isinstance(e, TooLarge):
                if isinstance(message := getattr(e, "message", None), str):
                    vars(e)["message"] = self.clean(message)
                if e.args and isinstance(e.args[0], str):
                    e.args = (self.clean(e.args[0]), *e.args[1:])
            raise


GLOBAL = Scope()


def image_type(data: bytes) -> str | None:
    """The image type of ``data`` by its first bytes: PNG, JPEG, GIF or WebP."""
    for magic, mime in IMAGE_MAGIC:
        if data.startswith(magic):
            return mime
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def jsonable(value: Any) -> Any:
    """A Python value from Arrow as JSON can hold it: bytes as their size, times as ISO 8601."""
    if isinstance(value, dict):
        return {str(k): jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [jsonable(v) for v in value]
    if isinstance(value, (bytes, bytearray, memoryview)):
        return f"<{len(value)} bytes>"
    if isinstance(value, (dt.datetime, dt.date, dt.time)):
        return value.isoformat()
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    if isinstance(value, (decimal.Decimal, dt.timedelta)):
        return str(value)
    return value


def is_blob(field: Any) -> bool:
    """A Lance blob column, which Lance reads as descriptions (position and size)."""
    name = getattr(field.type, "extension_name", "") or ""
    metadata = field.metadata or {}
    return name.startswith("lance.blob") or metadata.get(b"lance-encoding:blob") == b"true"


def is_binary(typ: Any) -> bool:
    import pyarrow as pa

    return (
        pa.types.is_binary(typ)
        or pa.types.is_large_binary(typ)
        or pa.types.is_fixed_size_binary(typ)
        or pa.types.is_binary_view(typ)
    )


def is_image_struct(typ: Any) -> bool:
    """A struct of ``{bytes, path}``, which is how HF ``datasets`` stores its ``Image``."""
    import pyarrow as pa

    if not pa.types.is_struct(typ):
        return False
    names = {typ.field(i).name: typ.field(i).type for i in range(typ.num_fields)}
    return set(names) == {"bytes", "path"} and is_binary(names["bytes"])


def has_binary(typ: Any) -> bool:
    """Whether a column's cells may hold binary data (images), for the page size."""
    import pyarrow as pa

    if is_binary(typ):
        return True
    if pa.types.is_struct(typ):
        return any(has_binary(typ.field(i).type) for i in range(typ.num_fields))
    if pa.types.is_list(typ) or pa.types.is_large_list(typ) or pa.types.is_fixed_size_list(typ):
        return has_binary(typ.value_type)
    return False


def type_name(field: Any) -> str:
    return "blob" if is_blob(field) else str(field.type)


def field_tree(field: Any) -> dict[str, Any]:
    """A schema field as the Schema tab shows it, children included (D91)."""
    import pyarrow as pa

    typ = field.type
    children: list[Any] = []
    if is_blob(field):
        pass
    elif pa.types.is_struct(typ):
        children = [typ.field(i) for i in range(typ.num_fields)]
    elif pa.types.is_list(typ) or pa.types.is_large_list(typ) or pa.types.is_fixed_size_list(typ):
        children = [typ.value_field]
    elif pa.types.is_map(typ):
        children = [typ.key_field, typ.item_field]
    return {
        "name": field.name,
        "type": type_name(field),
        "nullable": field.nullable,
        "metadata": decoded(field.metadata),
        "children": [field_tree(child) for child in children],
    }


def decoded(metadata: dict[bytes, bytes] | None) -> dict[str, str]:
    return {
        k.decode(errors="replace"): v.decode(errors="replace") for k, v in (metadata or {}).items()
    }


def hf_features(schema: Any) -> dict[str, Any]:
    """The HF ``datasets`` features in the schema's metadata (``huggingface``), by column."""
    raw = (schema.metadata or {}).get(b"huggingface")
    if not raw:
        return {}
    try:
        features = orjson.loads(raw).get("info", {}).get("features", {})
    except orjson.JSONDecodeError, AttributeError:
        return {}
    return features if isinstance(features, dict) else {}


def written(ds: Any, fallback: float) -> float:
    """When the version ``ds`` is opened at was written, as its manifest says (S3's time of the
    manifest changes when a dataset is copied, as renames and restores do)."""
    try:
        stamp = ds.get_version()["timestamp"]
    except KeyError, TypeError, ValueError:
        return fallback
    # Lance gives naive local times; ``timestamp()`` reads a naive time as local.
    return stamp.timestamp() if isinstance(stamp, dt.datetime) else fallback


def index_type(type_url: str) -> str:
    """``/lance.table.BTreeIndexDetails`` as ``BTree``."""
    name = type_url.rpartition(".")[2] or type_url
    return name.removesuffix("IndexDetails") or name


def column_heads(fields: list[Any], features: dict[str, Any]) -> list[dict[str, Any]]:
    """The name and type of each column shown, with its Hugging Face feature where it has one."""
    heads = []
    for field in fields:
        head = {"name": field.name, "type": type_name(field)}
        feature = features.get(field.name)
        if isinstance(feature, dict):
            head["feature"] = feature.get("_type")
        heads.append(head)
    return heads


# The indexes that find a value's rows without reading the column.
LOOKUP_INDEXES = ("BTree", "Bitmap")


def lookup_filter(ds: Any, column: str, value: str) -> str:
    """The Lance filter for the rows of ``ds`` whose ``column`` is ``value``. Raises ``Invalid``
    unless the column has an index for it and holds text or whole numbers."""
    import pyarrow as pa

    indexed = any(
        list(i.field_names) == [column] and index_type(i.type_url) in LOOKUP_INDEXES
        for i in ds.describe_indices()
    )
    if not indexed or "`" in column:
        raise Invalid(f"{column} has no index to look rows up by")
    typ = ds.schema.field(column).type
    if pa.types.is_string(typ) or pa.types.is_large_string(typ):
        literal = "'" + value.replace("'", "''") + "'"
    elif pa.types.is_integer(typ):
        try:
            literal = str(int(value))
        except ValueError as e:
            raise Invalid(f"{column} holds whole numbers") from e
    else:
        raise Invalid(f"{column} holds neither text nor whole numbers")
    return f"`{column}` = {literal}"


class Renderer:
    """Turns Arrow cells into the plain JSON the row viewer shows (D90). ``budget`` is how many
    bytes of binary cells a page may still send; past it they show only their size."""

    def __init__(self, text: int, image: int, budget: int, head: int) -> None:
        self.text = text
        self.image = image
        self.budget = budget
        self.head = head

    def string(self, value: str) -> dict[str, Any]:
        if len(value) > self.text:
            return {"k": "str", "v": value[: self.text], "len": len(value)}
        return {"k": "str", "v": value}

    def binary(self, data: bytes) -> dict[str, Any]:
        size = len(data)
        mime = image_type(data) if size <= self.image else None
        if mime is not None and size <= self.budget:
            self.budget -= size
            return {
                "k": "image",
                "mime": mime,
                "size": size,
                "data": base64.b64encode(data).decode(),
            }
        return {"k": "bin", "size": size}

    def json(self, value: Any) -> dict[str, Any]:
        text = orjson.dumps(jsonable(value)).decode()
        if len(text) > self.text:
            return {"k": "json", "v": text[: self.text], "len": len(text)}
        return {"k": "json", "v": text}

    def cell(self, field: Any, value: Any, feature: Any = None) -> dict[str, Any]:
        import pyarrow as pa

        if value is None:
            return {"k": "null"}
        if is_blob(field):
            return {"k": "blob", "size": value.get("size") if isinstance(value, dict) else None}
        typ = field.type
        if pa.types.is_dictionary(typ):
            typ = typ.value_type
        if pa.types.is_boolean(typ):
            return {"k": "bool", "v": value}
        if pa.types.is_integer(typ):
            out: dict[str, Any] = {"k": "num", "v": value if abs(value) < 2**53 else str(value)}
            names = feature.get("names") if isinstance(feature, dict) else None
            if (
                isinstance(feature, dict)
                and feature.get("_type") == "ClassLabel"
                and isinstance(names, list)
                and 0 <= value < len(names)
            ):
                out["label"] = str(names[value])
            return out
        if pa.types.is_floating(typ):
            return {"k": "num", "v": value if math.isfinite(value) else str(value)}
        if pa.types.is_decimal(typ):
            return {"k": "num", "v": str(value)}
        if pa.types.is_string(typ) or pa.types.is_large_string(typ) or pa.types.is_string_view(typ):
            return self.string(value)
        if pa.types.is_temporal(typ) and not pa.types.is_duration(typ):
            return {"k": "time", "v": value.isoformat()}
        if is_binary(typ):
            return self.binary(value)
        if is_image_struct(typ):
            data = value.get("bytes")
            if data is None:
                return self.string(value.get("path") or "") if value.get("path") else {"k": "null"}
            return self.binary(data)
        if pa.types.is_fixed_size_list(typ) and pa.types.is_floating(typ.value_type):
            head = [v if v is None or math.isfinite(v) else str(v) for v in value[: self.head]]
            return {"k": "vec", "dtype": str(typ.value_type), "len": typ.list_size, "head": head}
        if pa.types.is_nested(typ):
            return self.json(value)
        return self.string(str(jsonable(value)))


class Datasets:
    """The Datasets tab's reads and writes."""

    PAGE: ClassVar[int] = 100  # folder entries per page (D87)
    DETECT_AT_ONCE: ClassVar[int] = 16
    ROW_PAGE: ClassVar[int] = 50  # rows per page (D90), or BINARY_ROW_PAGE with binary columns
    BINARY_ROW_PAGE: ClassVar[int] = 10
    MAX_ROW_PAGE: ClassVar[int] = 100
    CELL_TEXT: ClassVar[int] = 500  # characters of a string or JSON cell in a page
    CELL_FULL: ClassVar[int] = MIB  # of a cell in an opened row
    IMAGE_LIMIT: ClassVar[int] = MIB  # images larger than this show their size
    PAGE_BYTES: ClassVar[int] = 64 * MIB  # binary cell data per page
    VECTOR_HEAD: ClassVar[int] = 8
    FOUND_ROWS: ClassVar[int] = 200  # rows a lookup answers with
    FOUND_BYTES: ClassVar[int] = 16 * MIB  # it reads no more rows once those read hold this much
    FIND_AT_ONCE: ClassVar[int] = 4  # lookups that go past the index
    FIND_WAIT: ClassVar[float] = 20.0  # seconds one waits for its turn
    VERSION_PAGE: ClassVar[int] = 50
    README_BYTES: ClassVar[int] = MIB
    CACHE: ClassVar[int] = 32  # opened datasets (D94)
    SIZES: ClassVar[int] = 4096  # data sizes for folder listings, by manifest ETag (D87)
    COPY_AT_ONCE: ClassVar[int] = 16
    MOVE_OBJECTS: ClassVar[int] = 10_000  # a delete's or rename's limits (D93, D95)
    MOVE_BYTES: ClassVar[int] = 100 * GIB
    COPY_LIMIT: ClassVar[int] = 5 * GIB  # larger objects are copied in parts
    COPY_PART: ClassVar[int] = 512 * MIB
    TRASH_DAYS: ClassVar[int] = 14
    SWEEP_INTERVAL: ClassVar[float] = 600.0
    STUCK_AFTER: ClassVar[float] = 3600.0  # a move left unfinished this long is settled
    ORPHAN_AFTER: ClassVar[float] = 86400.0  # trash prefixes with no row, removed after this

    def __init__(self, store: Store) -> None:
        self.store = store
        self.settings = store.settings
        self._cache: OrderedDict[tuple[str, str, int, str], Any] = OrderedDict()
        self._finding = asyncio.Semaphore(self.FIND_AT_ONCE)
        self._cache_lock = threading.Lock()
        self._sizes: OrderedDict[tuple[str, str, int, str], int] = OrderedDict()
        self._trash_ready = False
        self._tasks: set[asyncio.Task] = set()

    # ------------------------------------------------------------------ lifecycle

    @property
    def trash(self) -> str:
        """The trash bucket upstream (D93): no row in ``s3_buckets``, so no key reaches it."""
        prefix = self.settings.s3_bucket_prefix
        return self.settings.s3_trash_bucket or f"{prefix}flock-trash"

    async def load(self) -> None:
        self._spawn(self._startup())
        self._spawn(self._sweep_loop())

    async def close(self) -> None:
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        for task in tasks:
            with contextlib.suppress(asyncio.CancelledError):
                await task
        self._tasks.clear()
        with self._cache_lock:
            self._cache.clear()
            self._sizes.clear()

    def _spawn(self, coro: Awaitable[Any]) -> None:
        async def run() -> None:
            await coro

        task = asyncio.create_task(run())
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _startup(self) -> None:
        """The trash bucket and every org's managed buckets, if missing (D85, D93, D97)."""
        try:
            await self._ensure_trash()
        except Exception:
            log.exception("could not create the trash bucket", bucket=self.trash)
        await self.store.s3.ensure_all_managed()

    async def _ensure_trash(self) -> str:
        upstream = self._upstream()
        if not self._trash_ready:
            if not await upstream.bucket_exists(self.trash):
                try:
                    await upstream.create_bucket(self.trash)
                    log.info("trash bucket created", bucket=self.trash)
                except UpstreamError as e:
                    if e.code not in ("BucketAlreadyExists", "BucketAlreadyOwnedByYou"):
                        raise
            self._trash_ready = True
        return self.trash

    def _upstream(self) -> Upstream:
        return self.store.s3.upstream

    @staticmethod
    async def _call[T](call: Awaitable[T]) -> T:
        """An upstream call, its failures as ``BadGateway``."""
        try:
            return await call
        except UpstreamError as e:
            raise BadGateway(f"the S3 server refused: {e}") from None
        except httpx.HTTPError as e:
            raise BadGateway(f"the S3 server couldn't be reached: {e}") from None

    async def bucket(self, org: Org, ensure: bool = False) -> Bucket:
        """The org's flock-datasets; with ``ensure``, created if it has none (the Datasets tab
        heals a failed creation, D85)."""
        s3 = self.store.s3
        found = await s3.managed_bucket(org)
        if found is None and ensure:
            try:
                found = await s3.ensure_managed(org)
            except (Conflict, BadGateway, Invalid) as e:
                log.warning(
                    "could not create a managed bucket", org=org.name, bucket=s3.DATASETS, error=e
                )
                raise BadGateway(f"The {s3.DATASETS} bucket couldn't be created. {e}") from None
        if found is None:
            raise NotFound(f"{s3.DATASETS} doesn't exist yet")
        return found

    # ------------------------------------------------------------------ Lance (D94)

    def storage_options(self) -> dict[str, str]:
        """Lance's options for reaching the S3 server directly, with the global key."""
        settings = self.settings
        endpoint = settings.s3_upstream_endpoint or ""
        if "://" not in endpoint:
            endpoint = f"https://{endpoint}"
        options = {
            "aws_endpoint": endpoint,
            "aws_access_key_id": settings.s3_upstream_access_key_id or "",
            "aws_secret_access_key": settings.s3_upstream_secret_access_key or "",
            "aws_region": settings.s3_upstream_region,
            "aws_virtual_hosted_style_request": "false",
        }
        if endpoint.startswith("http://"):
            options["allow_http"] = "true"
        return options

    @staticmethod
    def uri(bucket: str, path: str) -> str:
        return f"s3://{bucket}/{path}"

    def _open(self, bucket: str, path: str, version: Version) -> Any:
        """The dataset at ``version``, from the cache or opened now (in a thread). The cache is
        keyed by the manifest's ETag too, so a dataset written again at the same path and
        version number isn't mistaken for the old one."""
        import lance

        key = (bucket, path, version.number, version.etag)
        with self._cache_lock:
            if key in self._cache:
                self._cache.move_to_end(key)
                return self._cache[key]
        ds = lance.dataset(
            self.uri(bucket, path), version=version.number, storage_options=self.storage_options()
        )
        with self._cache_lock:
            self._cache[key] = ds
            while len(self._cache) > self.CACHE:
                self._cache.popitem(last=False)
        return ds

    def _forget(self, bucket: str, path: str) -> None:
        """Drop cached versions of ``path`` and of any dataset under it (after it was deleted or
        renamed)."""
        with self._cache_lock:
            for cache in (self._cache, self._sizes):
                for key in [
                    k
                    for k in cache
                    if k[0] == bucket and (k[1] == path or k[1].startswith(f"{path}/"))
                ]:
                    del cache[key]

    @staticmethod
    async def _lance[T](call: Callable[[], T]) -> T:
        """A Lance call in a thread; its failures (other than ours) as 502 with its message."""
        try:
            with telemetry.span("lance"):
                return await asyncio.to_thread(call)
        except NotFound, Conflict, Invalid, BadGateway:
            raise
        except Exception as e:  # noqa: BLE001 - raised as Flock's own
            error = LanceFailed(f"Lance couldn't read the dataset: {e}")
            error.loggable = f"Lance couldn't read the dataset ({type(e).__name__})"
            raise error from None  # a traceback would show Lance's own text

    async def latest(self, bucket: str, path: str) -> tuple[ListedObject] | tuple[()] | None:
        """The newest manifest of ``path`` from one LIST (D87): ``(object,)``, or ``()`` when
        the folder has ``_versions/`` without a manifest first, None if it isn't a dataset."""
        listing = await self._call(
            self._upstream().list_objects(bucket, f"{path}/{VERSIONS}", None, None, 1)
        )
        if not listing.objects:
            return None
        first = listing.objects[0]
        return (first,) if manifest_version(first.key) is not None else ()

    async def latest_version(self, bucket: str, path: str) -> int | None:
        """The latest version from one LIST, or None when its manifests use the older naming
        (whose listing doesn't sort newest first). Raises ``NotFound`` if not a dataset."""
        found = await self.latest(bucket, path)
        if found is None:
            raise NotFound(f"dataset {path} not found")
        return newest(found)

    async def _manifest(self, bucket: str, path: str, number: int) -> Version | None:
        upstream = self._upstream()
        for name in (f"{MAX_U64 - number:020d}.manifest", f"{number}.manifest"):
            response = await self._call(upstream.head(bucket, f"{path}/{VERSIONS}{name}"))
            if response is not None:
                modified = response.headers.get("last-modified")
                return Version(
                    number,
                    response.headers.get("etag", "").strip('"'),
                    parsedate_to_datetime(modified).timestamp() if modified else 0.0,
                )
        return None

    async def resolve(self, bucket: str, path: str, version: str | None) -> Version:
        """``version`` (a number, a tag, or None for the latest) of the dataset at ``path``.
        The latest is always asked of S3 (D94)."""
        if version is None or version == "":
            found = await self.latest(bucket, path)
            if found is None:
                raise NotFound(f"dataset {path} not found")
            if listed := listed_version(found):
                return listed
            # The older naming: ask Lance which version is the latest.
            import lance

            uri, options = self.uri(bucket, path), self.storage_options()
            number = await self._lance(lambda: lance.dataset(uri, storage_options=options).version)
            got = await self._manifest(bucket, path, number)
            if got is None:
                raise NotFound(f"dataset {path} not found")
            return got
        if version.isdigit():
            got = await self._manifest(bucket, path, int(version))
            if got is None:
                if await self.latest(bucket, path) is None:
                    raise NotFound(f"dataset {path} not found")
                raise NotFound(f"version {version} of {path} not found")
            return got
        latest = await self.resolve(bucket, path, None)
        ds = await self._lance(lambda: self._open(bucket, path, latest))

        def tagged() -> int | None:
            tags = ds.tags.list()
            return tags[version]["version"] if version in tags else None

        number = await self._lance(tagged)
        if number is None:
            raise NotFound(f"tag {version} of {path} not found")
        got = await self._manifest(bucket, path, number)
        if got is None:
            raise NotFound(f"version {number} of {path} not found")
        return got

    # ------------------------------------------------------------------ folders (D87)

    async def _size(self, bucket: str, path: str, version: Version) -> int:
        """The data size of ``path`` at ``version``, cached by the manifest's ETag, so it never
        goes stale. A miss opens the dataset outside ``_open``'s cache, which folder listings
        would otherwise churn through."""
        key = (bucket, path, version.number, version.etag)
        with self._cache_lock:
            if key in self._sizes:
                self._sizes.move_to_end(key)
                return self._sizes[key]
        import lance

        uri, options = self.uri(bucket, path), self.storage_options()
        size = await self._lance(
            lambda: data_size(
                lance.dataset(uri, version=version.number, storage_options=options).get_fragments()
            )
        )
        with self._cache_lock:
            self._sizes[key] = size
            while len(self._sizes) > self.SIZES:
                self._sizes.popitem(last=False)
        return size

    async def _details(
        self, bucket: str, datasets: list[tuple[dict[str, Any], tuple[ListedObject] | tuple[()]]]
    ) -> None:
        """Each dataset's ``size``, and its ``version`` when the listing can't tell it (the
        older naming), filled in place. One that can't be read keeps ``size: None``."""
        limit = asyncio.Semaphore(self.DETECT_AT_ONCE)

        async def fill(entry: dict[str, Any], found: tuple[ListedObject] | tuple[()]) -> None:
            entry["size"] = None
            async with limit:
                try:
                    version = listed_version(found) or await self.resolve(
                        bucket, entry["path"], None
                    )
                    entry["version"] = version.number
                    entry["size"] = await self._size(bucket, entry["path"], version)
                except NotFound, BadGateway, Invalid, Conflict:
                    log.warning(
                        "could not read a dataset's size",
                        dataset=entry["path"],
                        bucket=bucket,
                        exc_info=True,
                    )

        await asyncio.gather(*(fill(entry, found) for entry, found in datasets))

    async def at(
        self,
        org: Org,
        path: str,
        cursor: str | None,
        details: bool = False,
        scope: Scope = GLOBAL,
    ) -> dict[str, Any]:
        """A folder's listing, one level, or ``{kind: "dataset"}`` when ``path`` is one. With
        ``details``, each dataset also has its data size and always its version. Paths are in
        ``scope``; files keep their bucket ``key``."""
        bucket = await self.bucket(org, ensure=True)
        name = bucket.upstream_name
        rel = path
        if path:
            scope.check(path)
            path = scope.key(path)
            found = await self.latest(name, path)
            if found is not None:
                return {
                    "kind": "dataset",
                    "path": rel,
                    "version": newest(found),
                    "updated_at": found[0].last_modified if found else None,
                }
            # Inside a dataset, the browser doesn't descend (its data/, _versions/ and the rest
            # are only in Storage).
            parts = rel.split("/")
            ancestors = [scope.key("/".join(parts[:i])) for i in range(1, len(parts))]
            inside = await asyncio.gather(*(self.latest(name, a) for a in ancestors))
            if any(found is not None for found in inside):
                raise NotFound(f"folder {rel} not found")
        prefix = f"{path}/" if path else scope.root
        listing = await self._call(
            self._upstream().list_objects(name, prefix, "/", cursor, self.PAGE)
        )
        limit = asyncio.Semaphore(self.DETECT_AT_ONCE)

        async def detect(folder: str) -> tuple[ListedObject] | tuple[()] | None:
            async with limit:
                return await self.latest(name, folder.removesuffix("/"))

        detected = await asyncio.gather(*(detect(f) for f in listing.prefixes))
        datasets: list[dict[str, Any]] = []
        folders: list[dict[str, Any]] = []
        manifests: list[tuple[dict[str, Any], tuple[ListedObject] | tuple[()]]] = []
        for folder, found in zip(listing.prefixes, detected, strict=True):
            if scope.pk is None and folder == f"{PROJECTS}/":
                continue  # projects' datasets (D160)
            sub = folder.removesuffix("/")
            entry = {"name": sub.rpartition("/")[2], "path": sub}
            if found is None:
                folders.append(entry)
                continue
            dataset = {
                **entry,
                "version": newest(found),
                "updated_at": found[0].last_modified if found else None,
            }
            datasets.append(dataset)
            manifests.append((dataset, found))
        if details:
            await self._details(name, manifests)
        kinds = await self.store.forks.kinds(org, [d["path"] for d in datasets])
        for dataset in datasets:
            dataset["origin"] = kinds.get(dataset["path"])
        files = [
            {
                "name": o.key.rpartition("/")[2],
                "key": o.key,
                "size": o.size,
                "last_modified": o.last_modified,
            }
            for o in listing.objects
            if o.key != prefix
        ]
        marker = any(o.key == prefix for o in listing.objects)
        if path and not cursor and not (datasets or folders or files or marker):
            raise NotFound(f"folder {rel} not found")
        for entry in datasets + folders:  # after ``_details``, which reads by key
            entry["path"] = scope.rel(entry["path"])
        return {
            "kind": "folder",
            "path": rel,
            "datasets": datasets,
            "folders": folders,
            "files": files,
            "cursor": listing.cursor,
        }

    # ------------------------------------------------------------------ the dataset page

    async def info(
        self, org: Org, path: str, version: str | None, scope: Scope = GLOBAL
    ) -> dict[str, Any]:
        """The header's numbers, the schema and details of ``path`` at ``version`` (D88, D91)."""
        bucket = await self.bucket(org)
        name = bucket.upstream_name
        scope.check(path)
        rel, path = path, scope.key(path)
        resolved = await self.resolve(name, path, version)
        latest = await self.latest_version(name, path)

        def read() -> dict[str, Any]:
            ds = self._open(name, path, resolved)
            schema = ds.schema
            fragments = ds.get_fragments()
            tags = sorted(
                (
                    {"name": tag, "version": info["version"]}
                    for tag, info in visible_tags(ds.tags.list()).items()
                ),
                key=lambda t: (-int(t["version"]), t["name"]),
            )
            indices = [
                {"name": i.name, "type": index_type(i.type_url), "columns": list(i.field_names)}
                for i in ds.describe_indices()
            ]
            return {
                "timestamp": written(ds, resolved.modified),
                "rows": ds.count_rows(),
                "columns": len(schema),
                "fragments": len(fragments),
                "data_size": data_size(fragments),
                "schema": [field_tree(field) for field in schema],
                "metadata": decoded(schema.metadata),
                "binary": any(has_binary(f.type) and not is_blob(f) for f in schema),
                "details": {
                    "data_storage_version": ds.data_storage_version,
                    "stable_row_ids": bool(ds.has_stable_row_ids),
                    "fragments": len(fragments),
                    "indices": indices,
                },
                "tags": tags,
            }

        info = await self._lance(read)
        return {
            "path": rel,
            "version": resolved.number,
            "latest_version": latest,
            **info,
        }

    async def rows(
        self,
        org: Org,
        path: str,
        version: str | None,
        offset: int,
        limit: int | None,
        columns: list[str] | None,
        scope: Scope = GLOBAL,
    ) -> dict[str, Any]:
        """One page of rendered cells (D90): hidden columns aren't read."""
        bucket = await self.bucket(org)
        name = bucket.upstream_name
        scope.check(path)
        path = scope.key(path)
        resolved = await self.resolve(name, path, version)

        def read() -> dict[str, Any]:
            ds = self._open(name, path, resolved)
            schema = ds.schema
            names = columns or schema.names
            unknown = [c for c in names if c not in schema.names]
            if unknown:
                raise Invalid(f"no column {unknown[0]}")
            fields = [schema.field(c) for c in names]
            binary = any(has_binary(f.type) and not is_blob(f) for f in fields)
            size = limit or (self.BINARY_ROW_PAGE if binary else self.ROW_PAGE)
            size = min(size, self.MAX_ROW_PAGE)
            total = ds.count_rows()
            features = hf_features(schema)
            renderer = Renderer(self.CELL_TEXT, self.IMAGE_LIMIT, self.PAGE_BYTES, self.VECTOR_HEAD)
            out: list[list[dict[str, Any]]] = []
            if offset < total:
                # One row at a time when cells may be large, so a page never holds more than
                # one row's bytes beyond what it sends.
                scanner = ds.scanner(
                    columns=names, offset=offset, limit=size, batch_size=1 if binary else None
                )
                for batch in scanner.to_batches():
                    values = [batch.column(i).to_pylist() for i in range(batch.num_columns)]
                    for row in range(batch.num_rows):
                        out.append(
                            [
                                renderer.cell(f, values[i][row], features.get(f.name))
                                for i, f in enumerate(fields)
                            ]
                        )
            return {
                "version": resolved.number,
                "offset": offset,
                "limit": size,
                "total": total,
                "columns": column_heads(fields, features),
                "rows": out,
            }

        return await self._lance(read)

    async def find(
        self,
        org: Org,
        path: str,
        version: str | None,
        column: str,
        value: str,
        indexed_only: bool,
        scope: Scope = GLOBAL,
    ) -> dict[str, Any]:
        """The rows whose ``column`` is ``value``, their cells in full. Only a column of text or
        whole numbers with an index can be looked up: any other would read the whole dataset.
        ``indexed_only`` leaves out rows written since the index was last brought up to date,
        which take seconds to go through when there are millions. ``more`` says rows were left
        out: past ``FOUND_ROWS``, or past ``FOUND_BYTES`` of them."""
        bucket = await self.bucket(org)
        name = bucket.upstream_name
        scope.check(path)
        path = scope.key(path)
        resolved = await self.resolve(name, path, version)

        def read() -> dict[str, Any]:
            ds = self._open(name, path, resolved)
            schema = ds.schema
            # The column alone first: rows the index doesn't cover are read one by one, and their
            # other columns may be large.
            ids = ds.scanner(
                columns=[column],
                filter=lookup_filter(ds, column, value),
                with_row_id=True,
                limit=self.FOUND_ROWS + 1,
                fast_search=indexed_only,
            ).to_table()["_rowid"]
            wanted = ", ".join(str(i) for i in ids.to_pylist()[: self.FOUND_ROWS])
            features = hf_features(schema)
            renderer = Renderer(self.CELL_FULL, self.IMAGE_LIMIT, self.PAGE_BYTES, self.VECTOR_HEAD)
            out: list[list[dict[str, Any]]] = []
            held = 0
            if wanted:
                # A row at a time: its cells may be large.
                rows = ds.scanner(
                    filter=f"_rowid IN ({wanted})",
                    batch_size=1,
                    batch_readahead=1,
                    fragment_readahead=1,
                )
                for batch in rows.to_batches():
                    out += [
                        [renderer.cell(f, row[f.name], features.get(f.name)) for f in schema]
                        for row in batch.to_pylist()
                    ]
                    held += batch.nbytes
                    if held > self.FOUND_BYTES:
                        break
            return {
                "version": resolved.number,
                "columns": column_heads(list(schema), features),
                "rows": out,
                "more": len(ids) > len(out),
            }

        if indexed_only:
            return await self._lance(read)
        try:
            await asyncio.wait_for(self._finding.acquire(), self.FIND_WAIT)
        except TimeoutError as e:
            raise BadGateway("too many lookups are running: try again in a moment") from e
        try:
            return await self._lance(read)
        finally:
            self._finding.release()

    async def cell(
        self,
        org: Org,
        path: str,
        version: str | None,
        row: int,
        column: str,
        scope: Scope = GLOBAL,
    ) -> dict[str, Any]:
        """One cell in full, up to 1 MiB, for an opened row."""
        bucket = await self.bucket(org)
        name = bucket.upstream_name
        scope.check(path)
        path = scope.key(path)
        resolved = await self.resolve(name, path, version)

        def read() -> dict[str, Any]:
            ds = self._open(name, path, resolved)
            schema = ds.schema
            if column not in schema.names:
                raise NotFound(f"no column {column}")
            if row >= ds.count_rows():
                raise NotFound(f"no row {row}")
            field = schema.field(column)
            table = ds.scanner(columns=[column], offset=row, limit=1).to_table()
            value = table.column(0).to_pylist()[0]
            features = hf_features(schema)
            renderer = Renderer(self.CELL_FULL, self.IMAGE_LIMIT, self.IMAGE_LIMIT, 64)
            cell = renderer.cell(field, value, features.get(column))
            if cell["k"] == "vec":  # the whole vector, as JSON
                cell = renderer.json(value)
            return {"row": row, "column": column, "type": type_name(field), "cell": cell}

        return await self._lance(read)

    async def versions(
        self, org: Org, path: str, cursor: int | None, scope: Scope = GLOBAL
    ) -> dict[str, Any]:
        """The history, newest first, 50 a page (D89). ``cursor`` is the version to continue
        below; the next page's is in the answer, null on the last."""
        bucket = await self.bucket(org)
        name = bucket.upstream_name
        scope.check(path)
        path = scope.key(path)
        listed = await self._call(self._upstream().list_all(name, f"{path}/{VERSIONS}"))
        found: dict[int, ListedObject] = {}
        for o in listed:
            number = manifest_version(o.key)
            if number is not None:
                found[number] = o
        if not found:
            raise NotFound(f"dataset {path} not found")
        numbers = sorted(found, reverse=True)
        below = [n for n in numbers if cursor is None or n < cursor]
        page = below[: self.VERSION_PAGE]
        more = len(below) > len(page)
        older = below[len(page)] if more else None

        def version(n: int) -> Version:
            o = found[n]
            return Version(n, o.etag.strip('"'), o.last_modified)

        def read() -> dict[str, Any]:
            import lance

            options = self.storage_options()
            uri = self.uri(name, path)
            tags: dict[int, list[str]] = {}
            listed = self._open(name, path, version(numbers[0])).tags.list()
            for tag, info in visible_tags(listed).items():
                tags.setdefault(info["version"], []).append(tag)

            def detail(n: int) -> dict[str, Any]:
                ds = lance.dataset(uri, version=n, storage_options=options)
                transaction = ds.read_transaction(n)
                operation = (
                    type(transaction.operation).__name__ if transaction is not None else None
                )
                properties = dict(transaction.transaction_properties or {}) if transaction else {}
                return {
                    "rows": ds.count_rows(),
                    "operation": operation,
                    "properties": properties,
                    "timestamp": written(ds, found[n].last_modified),
                }

            wanted = page + ([older] if older is not None else [])
            with ThreadPoolExecutor(8) as pool:
                details = dict(zip(wanted, pool.map(detail, wanted), strict=True))
            out = []
            for i, n in enumerate(page):
                d = details[n]
                previous = page[i + 1] if i + 1 < len(page) else older
                delta = d["rows"] - details[previous]["rows"] if previous is not None else None
                out.append(
                    {
                        "version": n,
                        "timestamp": d["timestamp"],
                        "tags": sorted(tags.get(n, [])),
                        "operation": d["operation"],
                        "rows": d["rows"],
                        "rows_delta": delta if previous == n - 1 else None,
                        "properties": d["properties"],
                    }
                )
            return {"versions": out, "latest": numbers[0], "cursor": page[-1] if more else None}

        found_versions = await self._lance(read)
        kept = await self.store.forks.kept(org, path)
        for v in found_versions["versions"]:
            v["kept_for"] = kept.get(v["version"], 0)
        return found_versions

    async def readme(self, org: Org, path: str, scope: Scope = GLOBAL) -> dict[str, Any]:
        """The dataset's README.md, its first 1 MiB (D92)."""
        bucket = await self.bucket(org)
        name = bucket.upstream_name
        scope.check(path)
        path = scope.key(path)
        if await self.latest(name, path) is None:
            raise NotFound(f"dataset {path} not found")
        data = await self._call(
            self._upstream().get_range(name, f"{path}/README.md", self.README_BYTES + 1)
        )
        if data is None:
            raise NotFound("This dataset has no README.")
        truncated = len(data) > self.README_BYTES
        text = data[: self.README_BYTES].decode("utf-8", errors="replace")
        return {"text": text, "truncated": truncated}

    # ------------------------------------------------------------------ public datasets (D115)

    async def is_public(self, org: Org, path: str) -> bool:
        """Whether this exact path is public under the active visibility policy."""
        return await self.store.db.fetchval(
            "SELECT EXISTS (SELECT FROM public_datasets WHERE org_pk = $1 AND path = $2) "
            "AND NOT EXISTS (SELECT FROM private_datasets WHERE org_pk = $1 AND path = $2)",
            org.pk,
            path,
        )

    async def set_public(self, org: Org, path: str, public: bool, user: User) -> None:
        """Grant or revoke public access to exactly ``path``, including future versions."""
        bucket = await self.bucket(org)
        check_path(path)
        async with self._locked(bucket.upstream_name, [path]) as conn:
            was_public = await self.is_public(org, path)
            old, new = ("private", "public") if public else ("public", "private")
            if public:
                await conn.execute(
                    "DELETE FROM private_datasets WHERE org_pk = $1 AND path = $2",
                    org.pk,
                    path,
                )
                await conn.execute(
                    "INSERT INTO public_datasets (org_pk, path, made_by) VALUES ($1, $2, $3) "
                    "ON CONFLICT DO NOTHING",
                    org.pk,
                    path,
                    user.pk,
                )
            else:
                await conn.execute(
                    "DELETE FROM public_datasets WHERE org_pk = $1 AND path = $2",
                    org.pk,
                    path,
                )
                await conn.execute(
                    "INSERT INTO private_datasets (org_pk, path, made_by) VALUES ($1, $2, $3) "
                    "ON CONFLICT DO NOTHING",
                    org.pk,
                    path,
                    user.pk,
                )
            if was_public != public:
                await conn.execute(
                    "INSERT INTO visibility_events (org_pk, path, kind, from_visibility, "
                    "to_visibility, user_pk) VALUES ($1, $2, 'dataset_visibility', $3, $4, $5)",
                    org.pk,
                    path,
                    old,
                    new,
                    user.pk,
                )
        if was_public != public:
            log.info(
                "dataset visibility changed",
                org=org.name,
                dataset=path,
                visibility=new,
                user=user.pk,
            )

    async def _copy_private(self, org: Org, path: str, to: str) -> None:
        """Keep a private source private at its destination before copying any objects."""
        if not await self.is_public(org, path):
            await self.store.db.execute(
                "INSERT INTO private_datasets (org_pk, path) VALUES ($1, $2) "
                "ON CONFLICT DO NOTHING",
                org.pk,
                to,
            )

    async def _copy_public(
        self, conn: asyncpg.Connection, org: Org, path: str, to: str, folder: bool = False
    ) -> None:
        """Copy exact grants after object copying, without overriding private destinations."""
        await conn.execute(
            "INSERT INTO public_datasets (org_pk, path, made_by, created_at) "
            "SELECT g.org_pk, $3 || substr(g.path, length($2) + 1), g.made_by, g.created_at "
            "FROM public_datasets g WHERE g.org_pk = $1 "
            "AND (g.path = $2 OR ($4 AND left(g.path, length($2) + 1) = $2 || '/')) "
            "AND NOT EXISTS (SELECT FROM private_datasets p WHERE p.org_pk = $1 "
            "AND p.path IN (g.path, $3 || substr(g.path, length($2) + 1))) "
            "ON CONFLICT DO NOTHING",
            org.pk,
            path,
            to,
            folder,
        )

    async def _copy_private_folder(self, org: Org, path: str, to: str) -> None:
        """``_copy_private`` for a folder moving to ``to``: the flags at ``path`` and under it
        follow it, each to its new path."""
        await self.store.db.execute(
            "INSERT INTO private_datasets (org_pk, path, made_by, created_at) "
            "SELECT org_pk, $3 || substr(path, length($2) + 1), made_by, created_at "
            "FROM private_datasets WHERE org_pk = $1 "
            "AND (path = $2 OR left(path, length($2) + 1) = $2 || '/') ON CONFLICT DO NOTHING",
            org.pk,
            path,
            to,
        )

    # ------------------------------------------------------------------ moving objects

    @contextlib.asynccontextmanager
    async def _locked(
        self, bucket: str, paths: Iterable[str]
    ) -> AsyncGenerator[asyncpg.Connection]:
        """Hold the advisory locks of ``paths`` (D93, D95): renames, deletes and restores of
        the same path wait for each other. Yields the connection, in its transaction."""
        async with self.store.db.pool.acquire() as conn, conn.transaction():
            await lift_idle_timeout(conn)
            for path in sorted(set(paths)):
                await conn.execute(
                    "SELECT pg_advisory_xact_lock(hashtextextended($1::text, 0))",
                    f"dataset:{bucket}/{path}",
                )
            yield conn

    def _too_large(self, objects: list[ListedObject]) -> bool:
        total = sum(o.size for o in objects)
        return len(objects) > self.MOVE_OBJECTS or total > self.MOVE_BYTES

    def _check_size(
        self, objects: list[ListedObject], what: str, command: str, kind: str = "dataset"
    ) -> None:
        if self._too_large(objects):
            raise TooLarge(
                f"This {kind} is too large to {what} here (more than "
                f"{self.MOVE_OBJECTS:,} objects or {self.MOVE_BYTES // GIB} GiB). "
                f"Run {command} instead.",
                command,
            )

    async def _check_sizes(
        self, bucket: str, paths: list[str], what: str, command: Callable[[str], str]
    ) -> None:
        """D93's and D95's limits over a whole request (D131, D132): ``TooLarge`` before
        anything moves, with ``command`` for each path, one per line. Paths that aren't valid
        or hold nothing count for nothing (they fail on their own later)."""
        found: list[ListedObject] = []
        upstream = self._upstream()
        for path in dict.fromkeys(paths):
            try:
                check_path(path)
            except Invalid:
                continue
            left = self.MOVE_OBJECTS - len(found)
            found += await self._call(upstream.list_all(bucket, f"{path}/", max(left, 0)))
            if self._too_large(found):
                raise TooLarge(
                    f"Together these are too large to {what} here (more than "
                    f"{self.MOVE_OBJECTS:,} objects or {self.MOVE_BYTES // GIB} GiB). "
                    "Select fewer, or run the aws commands instead.",
                    "\n".join(command(p) for p in dict.fromkeys(paths)),
                )

    @staticmethod
    def _versions(keys: list[str], prefix: str) -> tuple[str, ...]:
        """The ``_versions/`` folders of the datasets among ``keys`` (under ``prefix``)."""
        return tuple(f"{prefix}{folder}{VERSIONS}" for folder in dataset_folders(keys, prefix))

    async def _copy_all(
        self,
        objects: list[ListedObject],
        source: str,
        source_prefix: str,
        target: str,
        target_prefix: str,
    ) -> None:
        """Copy ``objects`` (under ``source_prefix``) to ``target_prefix``, server side, 16 at a
        time: ``_versions/`` last, so the copy isn't a dataset until all its files are there.
        In a folder, that's every dataset's ``_versions/``, after everything else."""
        upstream = self._upstream()
        limit = asyncio.Semaphore(self.COPY_AT_ONCE)

        async def copy(o: ListedObject) -> None:
            key = target_prefix + o.key.removeprefix(source_prefix)
            async with limit:
                if o.size > self.COPY_LIMIT:
                    await upstream.copy_large(source, o.key, o.size, target, key, self.COPY_PART)
                else:
                    await upstream.copy_object(source, o.key, target, key)

        versions = self._versions([o.key for o in objects], source_prefix)
        rest = [o for o in objects if not o.key.startswith(versions)]
        last = [o for o in objects if o.key.startswith(versions)]
        for group in (rest, last):
            await self._call(asyncio.gather(*(copy(o) for o in group)))

    async def _delete_all(self, bucket: str, keys: list[str], prefix: str) -> None:
        """Delete ``keys`` (under ``prefix``), ``_versions/`` first: once those are gone, what's
        left is loose files, never a broken dataset. In a folder, every dataset's
        ``_versions/`` goes first."""
        upstream = self._upstream()
        versions = self._versions(keys, prefix)
        first = [k for k in keys if k.startswith(versions)]
        rest = [k for k in keys if not k.startswith(versions)]
        for group in (first, rest):
            for start in range(0, len(group), DELETE_BATCH):
                await self._call(upstream.delete_keys(bucket, group[start : start + DELETE_BATCH]))

    async def _remove_prefix(self, bucket: str, prefix: str, before: float | None = None) -> int:
        """Delete every object under ``prefix`` (only those older than ``before``, if given)."""
        objects = await self._call(self._upstream().list_all(bucket, prefix))
        keys = [o.key for o in objects if before is None or o.last_modified <= before]
        await self._delete_all(bucket, keys, prefix)
        return len(keys)

    async def _exists(self, bucket: str, path: str) -> bool:
        listing = await self._call(self._upstream().list_objects(bucket, f"{path}/", None, None, 1))
        return bool(listing.objects)

    async def _inside_dataset(self, bucket: str, path: str) -> bool:
        parts = path.split("/")
        ancestors = ["/".join(parts[:i]) for i in range(1, len(parts))]
        found = await asyncio.gather(*(self.latest(bucket, a) for a in ancestors))
        return any(f is not None for f in found)

    async def _check_target(self, bucket: str, path: str) -> None:
        """Raises unless a dataset may move to ``path``: nothing there, not inside a dataset."""
        if await self._exists(bucket, path):
            raise Taken(f"Something already exists at {path}.")
        if await self._inside_dataset(bucket, path):
            raise Invalid("The new path can't be inside another dataset.")

    # ------------------------------------------------------------------ moving (D95, D131)

    def _mv_command(self, path: str, to: str) -> str:
        return (
            f"aws s3 mv --recursive s3://{self.store.s3.DATASETS}/{path}/ "
            f"s3://{self.store.s3.DATASETS}/{to}/ --profile flock"
        )

    def _rm_command(self, path: str) -> str:
        return f"aws s3 rm --recursive s3://{self.store.s3.DATASETS}/{path}/ --profile flock"

    async def _kind(self, bucket: str, path: str) -> str:
        """What's at ``path``: a ``dataset``, or a ``folder`` (anything else with objects under
        it, outside every dataset). ``NotFound`` if there's nothing."""
        if await self.latest(bucket, path) is not None:
            return "dataset"
        if await self._exists(bucket, path) and not await self._inside_dataset(bucket, path):
            return "folder"
        raise NotFound(f"Nothing exists at {path}.")

    async def _states(self, bucket: str, paths: list[str]) -> list[Version | None]:
        """The latest version of each dataset at ``paths`` (None for one that's gone)."""
        limit = asyncio.Semaphore(self.DETECT_AT_ONCE)

        async def state(path: str) -> Version | None:
            async with limit:
                try:
                    return await self.resolve(bucket, path, None)
                except NotFound:
                    return None

        return list(await asyncio.gather(*map(state, paths)))

    async def rename(
        self,
        org: Org,
        path: str,
        to: str,
        scope: Scope = GLOBAL,
        to_scope: Scope | None = None,
    ) -> dict[str, Any]:
        """Move the dataset or folder at ``path`` to ``to`` (D95, D133), into ``to_scope`` if
        given (D166): both are in flock-datasets, so it's the same copy."""
        bucket = await self.bucket(org)
        target = scope if to_scope is None else to_scope
        with scope.errors(), target.errors():
            await self._rename(org, bucket.upstream_name, path, to, scope, target)
        return {"path": to, "project": target.name}

    async def _rename(
        self, org: Org, name: str, path: str, to: str, scope: Scope, target: Scope
    ) -> None:
        scope.check(path)
        target.check_new(to)
        path, to = scope.key(path), target.key(to)
        kind = await self._kind(name, path)
        if to == path or to.startswith(f"{path}/"):
            raise Invalid(f"The new path can't be inside the {kind}.")
        # Projects' datasets are never public (D165): grants don't follow one into a project.
        await self._rename_tree(org, name, path, to, kind, public=target.pk is None)
        self._forget(name, path)

    async def _rename_tree(
        self, org: Org, name: str, path: str, to: str, kind: str, public: bool = True
    ) -> None:
        """Move a dataset or folder tree, preserving each exact path's visibility."""
        started = time.perf_counter()
        upstream = self._upstream()
        prefix = f"{path}/"

        def inside(objects: list[ListedObject]) -> list[str]:
            found = dataset_folders((o.key for o in objects), prefix)
            return [f"{prefix}{folder}".removesuffix("/") for folder in found]

        # Its datasets wait for (and hold off) their own renames and deletes too.
        seen = inside(await self._call(upstream.list_all(name, prefix, self.MOVE_OBJECTS)))
        moved = [to + p.removeprefix(path) for p in seen]
        async with self._locked(name, [path, to, *seen, *moved]) as conn:
            objects = await self._call(upstream.list_all(name, prefix, self.MOVE_OBJECTS))
            if not objects:
                raise NotFound(f"Nothing exists at {path}.")
            self._check_size(objects, "move", self._mv_command(path, to), kind)
            await self.store.forks.refuse_sources(conn, org, path, kind == "folder", "moved")
            await self._check_target(name, to)
            datasets = inside(objects)
            before = await self._states(name, datasets)
            # Protect every exact dataset path before any copied object becomes readable.
            await self._copy_private_folder(org, path, to)
            for source in datasets:
                await self._copy_private(org, source, to + source.removeprefix(path))
            await conn.execute(
                "DELETE FROM private_datasets WHERE org_pk = $1 "
                "AND (path = $2 OR left(path, length($2) + 1) = $2 || '/')",
                org.pk,
                path,
            )
            await self._copy_all(objects, name, prefix, name, f"{to}/")
            if await self._states(name, datasets) != before:
                await self._remove_prefix(name, f"{to}/")
                message = (
                    "The dataset changed while it was being renamed. Try again."
                    if kind == "dataset"
                    else "A dataset in the folder changed while it was being moved. Try again."
                )
                raise Conflict(message)
            await self._delete_all(name, [o.key for o in objects], prefix)
            await self.store.forks.renamed(conn, org, path, to)
            if public:
                await self._copy_public(conn, org, path, to, folder=True)
            await conn.execute(
                "DELETE FROM public_datasets WHERE org_pk = $1 "
                "AND (path = $2 OR left(path, length($2) + 1) = $2 || '/')",
                org.pk,
                path,
            )
        log.info(
            "dataset or folder moved",
            org=org.name,
            dataset=path,
            to=to,
            kind=kind,
            count=len(objects),
            bytes=sum(o.size for o in objects),
            duration_ms=telemetry.since(started),
        )

    async def move(
        self,
        org: Org,
        paths: list[str],
        to: str,
        scope: Scope = GLOBAL,
        to_scope: Scope | None = None,
    ) -> list[dict[str, Any]]:
        """Move each dataset or folder of ``paths`` into the folder ``to`` (``""``: the
        scope's root) of ``to_scope`` (default: the same scope, D166), keeping its last name
        (D131). The limits count every path, and refuse (``TooLarge``) before anything moves.
        Then each moves as a rename would, one at a time, and one that fails doesn't stop the
        rest: the answer says, for each, where it went (``to``), whether it ``moved``, and if
        not, the ``error`` (``taken`` when something already exists there)."""
        bucket = await self.bucket(org)
        name = bucket.upstream_name
        target_scope = scope if to_scope is None else to_scope
        same = target_scope == scope
        if to:
            target_scope.check_new(to)

        def target(path: str) -> str:
            last = path.rpartition("/")[2]
            return f"{to}/{last}" if to else last

        with scope.errors(), target_scope.errors():
            await self._check_sizes(
                name,
                [scope.key(p) if p else p for p in paths],
                "move",
                lambda key: self._mv_command(key, target_scope.key(target(scope.rel(key)))),
            )
        results = []
        for path in paths:
            result: dict[str, Any] = {
                "path": path,
                "to": target(path),
                "project": target_scope.name,
                "moved": False,
                "error": None,
                "taken": False,
            }
            try:
                with scope.errors(), target_scope.errors():
                    if same and (to == path or to.startswith(f"{path}/")):
                        raise Invalid(f"{path} can't move into itself.")
                    if same and target(path) == path:
                        raise Invalid(f"{path} is already in {to or 'the top folder'}.")
                    await self._rename(org, name, path, target(path), scope, target_scope)
                result["moved"] = True
            except Taken as e:
                result.update(error=e.message, taken=True)
            except (Conflict, TooLarge) as e:
                result["error"] = e.message
            except (NotFound, Invalid, BadGateway) as e:
                result["error"] = str(e)
            results.append(result)
        return results

    # ------------------------------------------------------------------ tags (D96)

    async def set_tag(
        self, org: Org, path: str, tag: str, version: int, move: bool, scope: Scope = GLOBAL
    ) -> dict[str, Any]:
        """Put ``tag`` on ``version``. If it's on another version, it moves only with ``move``;
        otherwise ``TagTaken`` says where it is."""
        bucket = await self.bucket(org)
        name = bucket.upstream_name
        scope.check(path)
        path = scope.key(path)
        check_tag(tag)
        check_not_pin(tag)
        await self.resolve(name, path, str(version))
        import lance

        uri, options = self.uri(name, path), self.storage_options()

        def write() -> bool:
            ds = lance.dataset(uri, storage_options=options)
            tags = ds.tags.list()
            if tag in tags:
                current = tags[tag]["version"]
                if current == version:
                    return False
                if not move:
                    raise TagTaken(tag, current)
                ds.tags.update(tag, version)
                return True
            try:
                ds.tags.create(tag, version)
            except ValueError as e:
                if "already exists" not in str(e):
                    raise
                now = lance.dataset(uri, storage_options=options).tags.list()
                raise TagTaken(tag, now[tag]["version"] if tag in now else version) from None
            return True

        if await self._lance(write):
            log.info(
                "dataset tagged",
                org=org.name,
                project=scope.name,
                dataset=path,
                tag=tag,
                version=version,
            )
        return {"tag": tag, "version": version}

    async def delete_tag(self, org: Org, path: str, tag: str, scope: Scope = GLOBAL) -> None:
        bucket = await self.bucket(org)
        name = bucket.upstream_name
        scope.check(path)
        path = scope.key(path)
        check_not_pin(tag)
        if await self.latest(name, path) is None:
            raise NotFound(f"dataset {path} not found")
        import lance

        uri, options = self.uri(name, path), self.storage_options()

        def write() -> None:
            ds = lance.dataset(uri, storage_options=options)
            if tag not in ds.tags.list():
                raise NotFound(f"tag {tag} not found")
            ds.tags.delete(tag)

        await self._lance(write)
        log.info("dataset tag removed", org=org.name, project=scope.name, dataset=path, tag=tag)

    # ------------------------------------------------------------------ the trash (D93, D132)

    def _trash_prefix(self, org_pk: int, pk: int) -> str:
        return f"{org_pk:05d}/{pk}/"

    TRASH_COLUMNS: ClassVar[str] = (
        "pk, path, deleted_by, extract(epoch FROM deleted_at)::float8, "
        "extract(epoch FROM moved_at)::float8, latest_version, objects, bytes, kind, "
        "project_pk, (SELECT name FROM projects WHERE pk = project_pk)"
    )

    def _entry(self, record: Any) -> dict[str, Any]:
        pk, path, deleted_by, deleted_at, moved_at, latest, objects, size, kind = record[:9]
        project_pk, project = record[9:11]
        return {
            "id": pk,
            "kind": kind,
            "path": Scope(project_pk, project).rel(path),
            "project": project,
            "deleted_by": deleted_by,
            "deleted_at": deleted_at,
            "moved_at": moved_at,
            "expires_at": deleted_at + self.TRASH_DAYS * 86400,
            "latest_version": latest,
            "objects": objects,
            "bytes": size,
        }

    async def delete(
        self, org: Org, path: str, user: User, scope: Scope = GLOBAL
    ) -> dict[str, Any]:
        """Move the dataset or folder at ``path`` to the trash (D93, D132): its row first, then
        the copy (``_versions/`` last), then the original's deletion (``_versions/`` first). A
        folder is one entry, with everything under it."""
        bucket = await self.bucket(org)
        with scope.errors():
            return await self._delete(org, bucket.upstream_name, path, user, scope)

    async def delete_many(
        self, org: Org, paths: list[str], user: User, scope: Scope = GLOBAL
    ) -> list[dict[str, Any]]:
        """Move each dataset or folder of ``paths`` to the trash (D132). The limits count every
        path, and refuse (``TooLarge``) before anything moves. Then each goes as ``delete``
        would, one at a time, and one that fails doesn't stop the rest: the answer says, for
        each, whether it was ``deleted`` and its trash ``entry``, or the ``error``."""
        bucket = await self.bucket(org)
        name = bucket.upstream_name
        await self._check_sizes(
            name, [scope.key(p) if p else p for p in paths], "delete", self._rm_command
        )
        results = []
        for path in paths:
            result: dict[str, Any] = {"path": path, "deleted": False, "error": None, "entry": None}
            try:
                with scope.errors():
                    result["entry"] = await self._delete(org, name, path, user, scope)
                result["deleted"] = True
            except (Conflict, TooLarge) as e:
                result["error"] = e.message
            except (NotFound, Invalid, BadGateway) as e:
                result["error"] = str(e)
            results.append(result)
        return results

    async def _delete(
        self, org: Org, name: str, path: str, user: User, scope: Scope
    ) -> dict[str, Any]:
        started = time.perf_counter()
        scope.check(path)
        path = scope.key(path)
        if await self._kind(name, path) == "folder":
            return await self._delete_folder(org, name, path, user, scope)
        async with self._locked(name, [path]) as conn:
            found = await self.latest(name, path)
            if found is None:
                raise NotFound(f"dataset {path} not found")
            objects = await self._call(
                self._upstream().list_all(name, f"{path}/", self.MOVE_OBJECTS)
            )
            self._check_size(objects, "delete", self._rm_command(path))
            await self.store.forks.refuse_sources(conn, org, path, False, "deleted")
            latest = newest(found) if found else None
            if latest is None:
                latest = (await self.resolve(name, path, None)).number
            record = await self._to_trash(
                conn, org, name, path, user, "dataset", latest, objects, scope
            )
            await self.store.forks.trashed(conn, org, path, record[0])
        self._forget(name, path)
        self._log_deleted(org, path, user, record, started)
        return self._entry(record)

    async def _delete_folder(
        self, org: Org, name: str, path: str, user: User, scope: Scope
    ) -> dict[str, Any]:
        """Move the folder at ``path`` to the trash as one entry (D132), its datasets each in
        D93's order, so none is ever broken."""
        started = time.perf_counter()
        upstream = self._upstream()
        prefix = f"{path}/"
        seen = await self._call(upstream.list_all(name, prefix, self.MOVE_OBJECTS))
        inside = [
            f"{prefix}{folder}".removesuffix("/")
            for folder in dataset_folders((o.key for o in seen), prefix)
        ]
        async with self._locked(name, [path, *inside]) as conn:
            objects = await self._call(upstream.list_all(name, prefix, self.MOVE_OBJECTS))
            if not objects:
                raise NotFound(f"Nothing exists at {path}.")
            self._check_size(objects, "delete", self._rm_command(path), "folder")
            await self.store.forks.refuse_sources(conn, org, path, True, "deleted")
            record = await self._to_trash(
                conn, org, name, path, user, "folder", None, objects, scope
            )
            await self.store.forks.trashed(conn, org, path, record[0])
        self._forget(name, path)
        self._log_deleted(org, path, user, record, started)
        return self._entry(record)

    @staticmethod
    def _log_deleted(org: Org, path: str, user: User, record: Any, started: float) -> None:
        log.info(
            "dataset or folder deleted",
            org=org.name,
            project=record[10],
            dataset=path,
            kind=record[8],
            trash_pk=record[0],
            count=record[6],
            bytes=record[7],
            user=user.pk,
            duration_ms=telemetry.since(started),
        )

    async def _to_trash(
        self,
        conn: asyncpg.Connection,
        org: Org,
        name: str,
        path: str,
        user: User,
        kind: str,
        latest: int | None,
        objects: list[ListedObject],
        scope: Scope,
    ) -> Any:
        """With ``path``'s lock held: the trash row, the copy and the original's deletion.
        Returns the row, moved."""
        trash = await self._call(self._ensure_trash())
        # Committed at once, so the sweep sees the move even if this request dies; the row
        # stays locked meanwhile, so the sweep leaves a running move alone.
        pk = await self.store.db.fetchval(
            "INSERT INTO dataset_trash (org_pk, path, deleted_by, deleted_at, latest_version, "
            "objects, bytes, kind, project_pk) VALUES ($1, $2, $3, now(), $4, $5, $6, $7, $8) "
            "RETURNING pk",
            org.pk,
            path,
            user.pk,
            latest,
            len(objects),
            sum(o.size for o in objects),
            kind,
            scope.pk,
        )
        await conn.execute("SELECT 1 FROM dataset_trash WHERE pk = $1 FOR UPDATE", pk)
        # A private flag stays at ``path`` (D115): the dataset comes back private, and
        # whatever is written there meanwhile starts private.
        prefix = self._trash_prefix(org.pk, pk)
        await self._copy_all(objects, name, f"{path}/", trash, prefix)
        await self._delete_all(name, [o.key for o in objects], f"{path}/")
        return await conn.fetchrow(
            f"UPDATE dataset_trash SET moved_at = now() WHERE pk = $1 RETURNING {self.TRASH_COLUMNS}",
            pk,
        )

    async def trash_entries(self, org: Org) -> list[dict[str, Any]]:
        """The org's deleted datasets and folders, newest first."""
        records = await self.store.db.fetch(
            f"SELECT {self.TRASH_COLUMNS} FROM dataset_trash WHERE org_pk = $1 "
            "ORDER BY deleted_at DESC, pk DESC",
            org.pk,
        )
        return [self._entry(r) for r in records]

    async def _claim(self, conn: asyncpg.Connection, org: Org, pk: int) -> Any:
        """The trash row ``pk`` of ``org``, locked for this transaction."""
        try:
            record = await conn.fetchrow(
                f"SELECT {self.TRASH_COLUMNS} FROM dataset_trash WHERE pk = $1 AND org_pk = $2 "
                "FOR UPDATE NOWAIT",
                pk,
                org.pk,
            )
        except Exception as e:  # asyncpg's LockNotAvailableError
            if type(e).__name__ == "LockNotAvailableError":
                raise Conflict("This dataset is still being moved. Try again later.") from None
            raise
        if record is None:
            raise NotFound(f"deleted dataset {pk} not found")
        if record[4] is None:
            raise Conflict("This dataset is still being moved. Try again later.")
        return record

    async def restore(self, org: Org, pk: int, to: str | None) -> dict[str, Any]:
        """Copy a deleted dataset or folder back to its path, or to ``to`` (``_versions/``
        last), then remove it from the trash. A folder comes back as a whole (D132). ``Taken``
        if something now exists at the path."""
        started = time.perf_counter()
        bucket = await self.bucket(org)
        name = bucket.upstream_name
        trash = await self._call(self._ensure_trash())
        async with self.store.db.pool.acquire() as conn, conn.transaction():
            await lift_idle_timeout(conn)
            record = await self._claim(conn, org, pk)
            path = record[1]
            # Back into its own scope (D168), at its path or at ``to`` in the same scope.
            scope = Scope(record[9], record[10])
            if to is not None:
                scope.check_new(to)
            target = scope.key(to) if to is not None else path
            prefix = self._trash_prefix(org.pk, pk)
            objects = await self._call(self._upstream().list_all(trash, prefix))
            inside = [
                f"{target}/{folder}".removesuffix("/")
                for folder in dataset_folders((o.key for o in objects), prefix)
            ]
            async with self._locked(name, [target, *inside]):
                with scope.errors():
                    await self._check_target(name, target)
                # Committed before any object lands at ``target`` (D115).
                await self._copy_private_folder(org, path, target)
                for destination in inside:
                    source = path + destination.removeprefix(target)
                    await self._copy_private(org, source, destination)
                await self._copy_all(objects, trash, prefix, name, f"{target}/")
                await self._delete_all(trash, [o.key for o in objects], prefix)
                await self.store.forks.restored(conn, org, path, target, pk)
                await self._copy_public(conn, org, path, target, folder=True)
            await conn.execute("DELETE FROM dataset_trash WHERE pk = $1", pk)
        self._forget(name, target)
        log.info(
            "dataset or folder restored",
            org=org.name,
            project=scope.name,
            dataset=target,
            kind=record[8],
            trash_pk=pk,
            count=len(objects),
            bytes=record[7],
            duration_ms=telemetry.since(started),
        )
        return {"path": scope.rel(target), "project": scope.name}

    async def delete_now(self, org: Org, pk: int) -> None:
        """Remove a deleted dataset from the trash for good."""
        trash = await self._call(self._ensure_trash())
        async with self.store.db.pool.acquire() as conn, conn.transaction():
            await lift_idle_timeout(conn)
            record = await self._claim(conn, org, pk)
            count = await self._remove_prefix(trash, self._trash_prefix(org.pk, pk))
            await conn.execute("DELETE FROM dataset_trash WHERE pk = $1", pk)
        log.info(
            "deleted dataset or folder removed for good",
            org=org.name,
            project=record[10],
            dataset=record[1],
            trash_pk=pk,
            count=count,
            bytes=record[7],
        )
        await self.store.forks.purged(org.pk, pk)

    async def purge_project(self, org_pk: int, project_pk: int) -> None:
        """A deleted project's datasets, for good (D167): its trash entries' copies and rows,
        and everything under ``-projects/{pk}/`` of the org's flock-datasets. The proxy has
        refused writes there since the project was deleted (D160)."""
        # Before the files go, so the sources outside it can still be untagged (023, D173).
        await self.store.forks.project_purged(org_pk, Scope(project_pk).root)
        trash = await self._ensure_trash()
        count = 0
        for (pk,) in await self.store.db.fetch(
            "SELECT pk FROM dataset_trash WHERE project_pk = $1", project_pk
        ):
            count += await self._remove_prefix(trash, self._trash_prefix(org_pk, pk))
            await self.store.db.execute("DELETE FROM dataset_trash WHERE pk = $1", pk)
        bucket = await self.store.db.fetchval(
            "SELECT upstream_name FROM s3_buckets WHERE org_pk = $1 AND managed = 'datasets' "
            "AND deleted_at IS NULL",
            org_pk,
        )
        if bucket is not None:
            count += await self._remove_prefix(bucket, Scope(project_pk).root)
        if count:
            log.info(
                "deleted project's datasets removed for good",
                org_pk=org_pk,
                project_pk=project_pk,
                count=count,
            )

    async def project_storage(self, org: Org, project_pk: int) -> tuple[list[tuple[str, int]], int]:
        """A project's datasets with the bytes of each, by path, and the bytes under its
        folder (D167). An object counts toward the deepest dataset it's in."""
        bucket = await self.store.s3.managed_bucket(org)
        if bucket is None:
            return [], 0
        root = Scope(project_pk).root
        objects = await self._call(self._upstream().list_all(bucket.upstream_name, root))
        found = dataset_folders((o.key for o in objects), root)
        sizes = dict.fromkeys(found, 0)
        deepest = sorted(found, key=len, reverse=True)
        for o in objects:
            key = o.key.removeprefix(root)
            folder = next((f for f in deepest if key.startswith(f)), None)
            if folder is not None:
                sizes[folder] += o.size
        datasets = [(f.removesuffix("/"), size) for f, size in sizes.items()]
        return datasets, sum(o.size for o in objects)

    async def location(self, org: Org, path: str, scope: Scope = GLOBAL) -> dict[str, Any]:
        """Where the dataset at ``path`` is, or would be (D163): what a writer needs."""
        await self.bucket(org, ensure=True)
        scope.check(path)
        key = scope.key(path)
        datasets = self.store.s3.DATASETS
        return {
            "bucket": datasets,
            "key": key,
            "uri": self.uri(datasets, key),
            "path": path,
            "project": scope.name,
        }

    async def delete_org(self, conn: asyncpg.Connection, org: Org) -> None:
        """In the org's deletion's transaction: forget its trash entries. Call ``purge_org``
        after it commits, to remove their objects."""
        await conn.execute("DELETE FROM dataset_trash WHERE org_pk = $1", org.pk)

    def purge_org(self, org_pk: int) -> None:
        """Remove a deleted org's trash, in the background (the sweep's orphan pass is the
        fallback if this is cut short)."""

        async def purge() -> None:
            with telemetry.job("empty a deleted organization's trash", org_pk=org_pk) as span:
                started = time.perf_counter()
                try:
                    count = await self._remove_prefix(await self._ensure_trash(), f"{org_pk:05d}/")
                except Exception as e:
                    telemetry.failed(span, e)
                    log.exception("could not empty a deleted organization's trash")
                    return
                log.info(
                    "deleted organization's trash emptied",
                    count=count,
                    duration_ms=telemetry.since(started),
                )

        self._spawn(purge())

    async def sweep(self) -> dict[str, int]:
        """Remove entries deleted more than 14 days ago, settle moves left unfinished, and
        remove trash prefixes with no row (D93). Rows are claimed with ``SKIP LOCKED``, so any
        number of replicas can sweep at once."""
        trash = await self._ensure_trash()
        done = {"expired": 0, "settled": 0, "orphans": 0}
        while True:
            async with self.store.db.pool.acquire() as conn, conn.transaction():
                await lift_idle_timeout(conn)
                record = await conn.fetchrow(
                    "SELECT pk, org_pk, path, extract(epoch FROM deleted_at)::float8, "
                    "moved_at IS NOT NULL, kind, objects FROM dataset_trash "
                    "WHERE (moved_at IS NOT NULL AND deleted_at < now() - make_interval(days => $1)) "
                    "OR (moved_at IS NULL AND deleted_at < now() - make_interval(secs => $2)) "
                    "ORDER BY pk LIMIT 1 FOR UPDATE SKIP LOCKED",
                    self.TRASH_DAYS,
                    self.STUCK_AFTER,
                )
                if record is None:
                    break
                pk, org_pk, path, _, moved, _, _ = record
                fields = {"org_pk": org_pk, "dataset": path, "trash_pk": pk}
                prefix = self._trash_prefix(org_pk, pk)
                outcome = "removed"
                with telemetry.job("sweep the dataset trash", **fields):
                    if moved:
                        await self._remove_prefix(trash, prefix)
                        await conn.execute("DELETE FROM dataset_trash WHERE pk = $1", pk)
                        await self.store.forks.purged(org_pk, pk)
                    else:
                        outcome = await self._settle(conn, record, trash, prefix)
            if moved:
                done["expired"] += 1
                log.info("deleted dataset or folder expired", **fields)
            else:
                done["settled"] += 1
                log.info("unfinished delete settled", outcome=outcome, **fields)
        done["orphans"] = await self._sweep_orphans(trash)
        return done

    async def _settle(
        self,
        conn: asyncpg.Connection,
        record: Any,
        trash: str,
        prefix: str,
    ) -> str:
        """A move to the trash whose request died: if the dataset is still at its path, undo
        it (the copy and the row go); otherwise finish it. A folder's move is undone unless its
        copy is complete, since nothing is deleted from the folder until then. Returns which."""
        pk, org_pk, path, deleted_at, _, kind, count = record
        org = await self.store.org_by_pk(org_pk)
        bucket = await self.store.s3.managed_bucket(org) if org is not None else None
        if org is None or bucket is None:
            await self._remove_prefix(trash, prefix)
            await conn.execute("DELETE FROM dataset_trash WHERE pk = $1", pk)
            return "removed"
        name = bucket.upstream_name
        if kind == "folder":
            undo = len(await self._call(self._upstream().list_all(trash, prefix))) < count
        else:
            undo = await self.latest(name, path) is not None
        if undo:
            await self._remove_prefix(trash, prefix)
            await conn.execute("DELETE FROM dataset_trash WHERE pk = $1", pk)
            return "undone"
        # Only what was there when it was deleted: anything written since is someone else's.
        await self._remove_prefix(name, f"{path}/", before=deleted_at)
        await conn.execute("UPDATE dataset_trash SET moved_at = now() WHERE pk = $1", pk)
        await self.store.forks.trashed(conn, org, path, pk)
        self._forget(name, path)
        return "finished"

    async def _sweep_orphans(self, trash: str) -> int:
        """Remove trash prefixes with no row whose objects are all older than a day."""
        upstream = self._upstream()
        rows = {pk for (pk,) in await self.store.db.fetch("SELECT pk FROM dataset_trash")}
        removed = 0
        orgs = await self._call(upstream.list_objects(trash, "", "/"))
        cutoff = time.time() - self.ORPHAN_AFTER
        for org_prefix in orgs.prefixes:
            token = None
            while True:
                entries = await self._call(upstream.list_objects(trash, org_prefix, "/", token))
                for entry in entries.prefixes:
                    pk = entry.removeprefix(org_prefix).removesuffix("/")
                    # models/ holds the model trash (D109), which Models sweeps.
                    if (pk.isdigit() and int(pk) in rows) or pk == "models":
                        continue
                    objects = await self._call(upstream.list_all(trash, entry))
                    if objects and all(o.last_modified <= cutoff for o in objects):
                        with telemetry.job("remove orphaned trash", path=entry):
                            await self._delete_all(trash, [o.key for o in objects], entry)
                            log.info("orphaned trash removed", count=len(objects))
                        removed += 1
                token = entries.cursor
                if token is None:
                    break
        return removed

    async def _sweep_loop(self) -> None:
        rounds = metrics.Loop("sweep datasets", self.SWEEP_INTERVAL)
        while True:
            await asyncio.sleep(self.SWEEP_INTERVAL)
            started = time.perf_counter()
            try:
                done = await self.sweep()
                rounds.done()
                if any(done.values()):
                    log.info("dataset trash swept", **done, duration_ms=telemetry.since(started))
            except Exception:
                log.exception("could not sweep the dataset trash")
