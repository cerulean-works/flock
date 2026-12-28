"""Print the test files that depend on what changed since a commit (049): python -m tests.affected COMMIT"""

from __future__ import annotations

import ast
import subprocess
import sys
from fnmatch import fnmatch
from pathlib import Path

import grimp

# What depends on a file that isn't Python: the first match counts, and `*` also matches `/`.
# Without a match, it's whatever depends on the package the file is in, or else every test.
OTHER_FILES = {
    "*.md": [],
    "app/web/src/lib/evals.ts": ["tests.app.test_evals"],
    "app/web/*": [],
    "app/s3-proxy/bench/*": [],
    "app/s3-proxy/tests/*": [],
    "app/s3-proxy/*": ["tests.app.s3_proxy"],
    "app/postgres-upgrade/*": [],
    "app/*compose*.yaml": ["tests.app.test_settings"],
    "app/*Dockerfile*": ["tests.app.test_settings"],
    "app/.env.example": ["tests.app.test_settings"],
    "docs/*": [],
    ".github/workflows/pull-request.yaml": ["tests"],
    ".github/*": [],
    ".agents/*": [],
    ".claude/*": [],
    ".gitignore": [],
}


def source(module: str) -> Path:
    path = Path(module.replace(".", "/"))
    return path / "__init__.py" if path.is_dir() else path.with_suffix(".py")


def import_graph() -> grimp.ImportGraph:
    """Which modules import which, with what pytest and Python load besides."""
    graph = grimp.build_graph(
        "app", "flock", "tests", cache_dir=None, exclude_type_checking_imports=True
    )
    # Only the `postgres` fixture does this, and the folders that use it import the same module.
    graph.remove_import(importer="tests.conftest", imported="tests.app.conftest")

    for module in graph.modules:
        # The packages it's in, and their conftest.py.
        loaded = {str(p).replace("/", ".") for p in Path(module.replace(".", "/")).parents}
        loaded |= {f"{package}.conftest" for package in loaded}
        # Modules loaded by name, such as the CLI's commands: "flock.cli.login:login".
        if source(module).exists():
            for node in ast.walk(ast.parse(source(module).read_text())):
                if isinstance(node, ast.Constant) and isinstance(node.value, str):
                    loaded.add(node.value.partition(":")[0])
        for name in loaded & graph.modules - {module}:
            graph.add_import(importer=module, imported=name)
    return graph


def affected(files: list[str], graph: grimp.ImportGraph) -> list[str]:
    """The test files that depend on any of ``files``."""
    changed: set[str] = set()
    for file in files:
        rule = next((modules for glob, modules in OTHER_FILES.items() if fnmatch(file, glob)), None)
        if rule is None:
            path = Path(file)
            # The module, or else the package the file is in. At the root that's every test.
            names = [path.with_suffix("") if path.suffix == ".py" else path, *path.parents]
            modules = (".".join(name.parts) for name in names)
            rule = [next((m for m in modules if m in graph.modules and "." in m), "tests")]
        changed.update(rule)
    found = changed.union(*(graph.find_downstream_modules(module) for module in changed))
    return sorted(str(source(m)) for m in found if m.rpartition(".")[2].startswith("test_"))


if __name__ == "__main__":
    diff = ["git", "diff", "--name-only", "--no-renames", "--merge-base", sys.argv[1]]
    files = subprocess.run(diff, check=True, capture_output=True, text=True).stdout.splitlines()
    print(*affected(files, import_graph()), sep="\n")
