"""`flock` starts without importing torch and the other slow libraries only some commands use."""

import subprocess
import sys

# Each takes from a few hundred milliseconds to seconds to import.
HEAVY = ("datasets", "lance", "pandas", "torch", "transformers", "wandb")

# Imports the CLI and asks click for every command and subcommand, as `--help` and running a
# command do, then prints which of HEAVY that imported. Run in a new interpreter, since this
# test's own process has imported them already.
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
print(" ".join(sorted(set({HEAVY!r}) & set(sys.modules))))
"""


def test_commands_import_no_heavy_libraries() -> None:
    result = subprocess.run(
        [sys.executable, "-c", WALK], capture_output=True, text=True, check=True
    )
    assert result.stdout.split() == []
