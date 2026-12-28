"""The `flock` command line."""

import importlib
import sys

import click

# Each command and the module:attribute that defines it. A command's module is imported only when
# click asks for that command (to run it, or to list it in `flock --help`), so `flock models`
# doesn't import `flock eval`'s torch and transformers, which take seconds.
COMMANDS = {
    "datasets": "flock.hub.datasets.cli:datasets_group",
    "eval": "flock.eval.cli:main",
    "login": "flock.cli.login:login",
    "logout": "flock.cli.login:logout",
    "models": "flock.hub.cli:models_group",
    "s3": "flock.hub.cli:s3_group",
    "token": "flock.cli.account:token",
    "whoami": "flock.cli.account:whoami",
}

# httpx imports its own command line when rich and pygments are installed, which takes as long as
# the rest of it. With the module marked as missing, httpx goes on without it.
sys.modules.setdefault("httpx._main", None)  # ty: ignore[no-matching-overload]


class LazyGroup(click.Group):
    """A group that imports each command in `COMMANDS` the first time click asks for it."""

    def list_commands(self, ctx: click.Context) -> list[str]:
        return sorted({*super().list_commands(ctx), *COMMANDS})

    def get_command(self, ctx: click.Context, cmd_name: str) -> click.Command | None:
        if cmd_name not in self.commands and cmd_name in COMMANDS:
            module, _, attribute = COMMANDS[cmd_name].partition(":")
            self.add_command(getattr(importlib.import_module(module), attribute), cmd_name)
        return super().get_command(ctx, cmd_name)


@click.group(cls=LazyGroup)
def main() -> None:
    """Flock from the command line."""
