"""A blend's column map is refused with its problems, or gives a dataset that reads back as the map
says: a map once passed the check and then made a dataset nothing could read."""

from pathlib import Path
from typing import Any

import lance
import pyarrow as pa
import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st

from flock.hub.datasets._blend import SourceInfo, build, check_map

ROWS = {
    "x": {"id": [1, 2, 3], "small": [4, 5, None], "text": ["a", None, "c"]},
    "y": {"id": [6, 7], "small": [8, 9], "text": ["d", "e"]},
}
SCHEMA = pa.schema(
    [
        pa.field("id", pa.int64(), nullable=False),
        pa.field("small", pa.int32()),
        pa.field("text", pa.string()),
    ]
)


@pytest.fixture(scope="module")
def sources(tmp_path_factory: pytest.TempPathFactory) -> list[SourceInfo]:
    folder = tmp_path_factory.mktemp("sources")
    return [
        SourceInfo(
            path,
            lance.write_dataset(pa.table(rows, schema=SCHEMA), str(folder / path)),
            rows=len(rows["id"]),
        )
        for path, rows in ROWS.items()
    ]


ways = (
    st.sampled_from(["id", "small", "text", "missing"]).map(lambda name: {"column": name})
    | st.just({"null": True})
    | st.sampled_from([1, "v", None]).map(lambda value: {"value": value})
)
columns = st.lists(
    st.fixed_dictionaries(
        {
            "name": st.sampled_from(["id", "small", "text", "new"]),
            "type": st.sampled_from(["int64", "int32", "string"]),
            "nullable": st.booleans(),
            "from": st.fixed_dictionaries({"x": ways, "y": ways}),
        }
    ),
    max_size=4,
)


def column(name: str, kind: str, x: dict[str, Any], y: dict[str, Any], null: bool = True) -> Any:
    return {"name": name, "type": kind, "nullable": null, "from": {"x": x, "y": y}}


ID, SMALL = {"column": "id"}, {"column": "small"}


@settings(max_examples=150)
@given(columns)
@example([column("id", "int64", ID, ID), column("new", "int64", ID, ID)])  # one column, twice
@example([column("small", "int32", SMALL, SMALL, null=False)])  # nulls in a column without them
@example([column("id", "int64", ID, {"value": None}, null=False)])  # a null by another name
@example([column("id", "int64", ID, {"null": True})])  # nothing but nulls from one source
def test_a_map_is_refused_or_reads_back_as_it_says(
    tmp_path_factory: pytest.TempPathFactory,
    sources: list[SourceInfo],
    columns: list[dict[str, Any]],
) -> None:
    if check_map(sources, columns).problems:
        return
    dest: Path = tmp_path_factory.mktemp("blend") / "made"
    build(sources, columns, str(dest), seed=1)

    def cell(spec: dict[str, Any], path: str, row: int) -> Any:
        return ROWS[path][spec["column"]][row] if "column" in spec else spec.get("value")

    expected = [
        {c["name"]: cell(c["from"][path], path, row) for c in columns}
        for path, rows in ROWS.items()
        for row in range(len(rows["id"]))
    ]
    found = lance.dataset(str(dest)).to_table()
    assert [(f.name, str(f.type), f.nullable) for f in found.schema] == [
        (c["name"], c["type"], c["nullable"]) for c in columns
    ]
    assert sorted(map(repr, found.to_pylist())) == sorted(map(repr, expected))
