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

A maintainer publishes a release with the `Release` workflow (`.github/workflows/release.yml`). It never pushes to `main`: every version change is a pull request.

1. **Prepare.** Run the workflow by hand on `main` with a bump (`patch`, `minor`, `major`) or an exact version. It opens a pull request from `release/v<version>` that sets `version` in `pyproject.toml` and `uv.lock`. `GITHUB_TOKEN` opens it, so no checks run on it: an admin reviews it and merges it with the ruleset bypass.
2. **Publish.** The merge's own run waits for every other check on the merge commit on `main` to pass. Then, once the `pypi` environment's reviewers approve, it publishes the wheel and sdist to PyPI and as a GitHub Release, which creates the tag `v<version>`, and rebuilds the docs for that tag.
3. **Or tag by hand.** A maintainer can push `v<version>` on a commit of `main` that already names that version; the tag's run checks and publishes it the same way. A tag that is not on `main` or names another version is refused.

Setup, once: a PyPI trusted publisher for `cerulean-flock` (workflow `release.yml`, environment `pypi`), the `pypi` environment with required reviewers, *Allow GitHub Actions to create and approve pull requests* under *Settings* > *Actions* > *General*, and *Repository admin* as a bypass actor (for pull requests only) in the rulesets of `main`.

`main` names `0.1.0` and has no release yet: push the tag `v0.1.0` on a commit of `main` to publish it as the first release.

### Moving from a Git install

A project that depends on `flock` from Git must remove it before adding `cerulean-flock`: both install the same `flock` modules and command. Run `uv remove flock`, then `uv add "cerulean-flock==<version>"`.

## Choose your next task

- [Sign in](cli/sign-in) for account and storage commands.
- [Run an evaluation](evals/run-evaluation) for local model scoring. A Flock account is needed only if you also log results to its tracker.
- [Run the app locally](app/run-locally) only when developing Flock itself.
