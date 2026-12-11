# Install Flock

Install the workspace to get the `flock` command and the Python modules used by these guides.

## Before you start

You need Git, Python 3.14 and [uv](https://docs.astral.sh/uv/). Model evaluation also needs enough memory for the model and its scoring batches. You do not need to deploy the app to use Cerulean's existing service.

## Install the workspace

1. Clone the repository and enter its root:

   ```bash
   git clone https://github.com/cerulean-works/flock.git
   cd flock
   ```

2. Install the locked workspace dependencies:

   ```bash
   uv sync --all-packages --locked
   ```

3. Verify the entry point:

   ```bash
   uv run flock --help
   uv run flock eval --help
   ```

Run the commands in these docs from the repository root. `uv run flock` uses the workspace environment; after activating `.venv`, you can use `flock` directly.

## Use Flock from another project

Flock is published to PyPI as [`cerulean-flock`](https://pypi.org/project/cerulean-flock/), because the name `flock` belongs to another project. The modules you import and the command it installs are still `flock`. Add a release listed on the [Releases page](https://github.com/cerulean-works/flock/releases) to a project of your own:

```bash
uv add "cerulean-flock==<version>"
```

To use the `flock` command without a project, install it as a tool, and upgrade it later:

```bash
uv tool install cerulean-flock
uv tool upgrade cerulean-flock
```

Either way you get the `flock` command and the `flock.eval`, `flock.hub` and `flock.training` modules, with everything they need. For changes not released yet, depend on a commit from Git instead:

```toml
[project]
dependencies = ["cerulean-flock"]

[tool.uv.sources]
cerulean-flock = { git = "https://github.com/cerulean-works/flock.git", rev = "<commit>" }
```

The app is not part of the package: [run it from the repository](app/run-locally).

## Releases

A maintainer publishes a release with the `Release` workflow (`.github/workflows/release.yml`). It never pushes to `main`: every version change is a reviewed pull request.

1. **Prepare.** Run the workflow by hand on `main` with a bump (`patch`, `minor`, `major`) or an exact version. It opens a pull request from `release/v<version>` that sets `version` in `pyproject.toml` and `uv.lock`.
2. **Tag.** Merging that pull request tags the merge commit `v<version>`. A maintainer can also push a `v<version>` tag on a commit of `main` that already names that version.
3. **Publish.** The tag's run refuses a tag whose commit is not on `main` or names another version, waits for every other check on that commit to pass, and, once the `pypi` environment's reviewers approve, publishes the wheel and sdist to PyPI and as a GitHub Release.

The setup it needs (the PyPI trusted publisher, the `pypi` environment and the GitHub App that opens the pull request and pushes the tag) is described at the top of the workflow file.

`main` names `0.1.0` and has no release yet: push the tag `v0.1.0` on a commit of `main` to publish it as the first release.

### Moving from a Git install

A project that depends on `flock` from Git must remove it before adding `cerulean-flock`: both install the same `flock` modules and command. Run `uv remove flock`, then `uv add "cerulean-flock==<version>"`.

## Choose your next task

- [Sign in](cli/sign-in) for account and storage commands.
- [Run an evaluation](evals/run-evaluation) for local model scoring. A Flock account is needed only if you also log results to its tracker.
- [Run the app locally](app/run-locally) only when developing Flock itself.
