"""Which tests a pull request runs (049), on this repository's own import graph."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from tests.affected import OTHER_FILES, affected, import_graph, source

if TYPE_CHECKING:
    from grimp import ImportGraph

EVERY = {str(path) for path in Path("tests").rglob("test_*.py")}


@pytest.fixture(scope="module")
def graph() -> ImportGraph:
    return import_graph()


@pytest.mark.parametrize(
    "file",
    ["uv.lock", "tests/conftest.py", ".github/workflows/pull-request.yaml", "unknown/file.toml"],
)
def test_what_can_affect_anything_runs_every_test(file: str, graph: ImportGraph) -> None:
    assert set(affected([file], graph)) == EVERY


@pytest.mark.parametrize("file", ["README.md", "docs/source/index.md", "app/web/src/app.html"])
def test_what_no_test_uses_runs_none(file: str, graph: ImportGraph) -> None:
    assert affected([file], graph) == []


@pytest.mark.parametrize(
    ("file", "runs", "leaves_out"),
    [
        ("tests/app/test_history.py", "tests/app/test_history.py", "tests/app/test_google.py"),
        ("app/api/src/core/store.py", "tests/app/test_history.py", "tests/training/test_nn.py"),
        ("app/api/src/db/migrations/new.sql", "tests/s3/test_proxy.py", "tests/hub/test_api_client.py"),
        ("app/s3-proxy/src/main.rs", "tests/cli/test_s3.py", "tests/training/test_nn.py"),
        # Loaded by name, by the CLI.
        ("flock/cli/account.py", "tests/cli/test_account.py", "tests/app/test_history.py"),
        # Run as a command, in a process of its own.
        ("flock/cli/main.py", "tests/s3/test_credential_process.py", "tests/training/test_nn.py"),
        # Run on import of anything in the package.
        ("flock/training/__init__.py", "tests/training/test_nn.py", "tests/hub/test_blend_properties.py"),
        # Deleted, or in a folder that isn't a package: whatever uses the package around it.
        ("app/api/src/core/deleted.py", "tests/app/test_history.py", "tests/training/test_nn.py"),
        ("app/api/scripts/seed_demo.py", "tests/app/test_demo_seeding.py", "tests/training/test_nn.py"),
    ],
)  # fmt: skip
def test_the_tests_that_depend_on_a_file_run(
    file: str, runs: str, leaves_out: str, graph: ImportGraph
) -> None:
    assert {runs, leaves_out} <= EVERY
    found = affected([file], graph)
    assert runs in found
    assert leaves_out not in found


def test_the_rules_name_modules_that_exist() -> None:
    assert all(source(module).exists() for rule in OTHER_FILES.values() for module in rule)
