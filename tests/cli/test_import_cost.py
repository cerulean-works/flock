"""`flock` starts quickly: without the slow libraries only some commands use, and within a budget."""

import os
import subprocess
import sys

# Each takes from a few hundred milliseconds to seconds to import.
HEAVY = ("datasets", "lance", "pandas", "torch", "transformers", "wandb")

# Listing or resolving commands needs no HTTP client. It takes about 100 ms to import.
HTTP = ("httpx",)

# What httpx's own command line imports, about 60 ms that no `flock` command needs.
HTTPX_CLI = ("pygments", "rich")

START_BUDGET = 0.5
"""CPU seconds `flock --help` may take, the best of three runs. It took 0.12 when this was set, so
a slow CI machine passes and one eager import of a library in `HEAVY` doesn't."""

# Imports the CLI and asks click for every command and subcommand, as `--help` and running a
# command do, then prints which of the libraries above that imported, without and with httpx. Run
# in a new interpreter, since this test's own process has imported them already.
WALK = f"""
import sys

import click

from flock.cli.main import main


def walk(group, ctx):
    for name in group.list_commands(ctx):
        command = group.get_command(ctx, name)
        if isinstance(command, click.Group):
            walk(command, click.Context(command, parent=ctx, info_name=name))


walk(main, click.Context(main, info_name="flock"))
print("resolved", *sorted(set({HEAVY + HTTP + HTTPX_CLI!r}) & set(sys.modules)))

import httpx

print("called", *sorted(set({HTTPX_CLI!r}) & set(sys.modules)))
"""


def test_commands_import_no_heavy_libraries() -> None:
    result = subprocess.run(
        [sys.executable, "-c", WALK], capture_output=True, text=True, check=True
    )
    assert result.stdout.splitlines() == ["resolved", "called"]


def test_help_starts_within_its_budget() -> None:
    took = []
    for _ in range(3):
        before = os.times()
        subprocess.run(
            [sys.executable, "-c", "from flock.cli.main import main; main(['--help'])"],
            capture_output=True,
            check=True,
        )
        after = os.times()
        took.append(
            after.children_user
            + after.children_system
            - before.children_user
            - before.children_system
        )
    assert min(took) < START_BUDGET
