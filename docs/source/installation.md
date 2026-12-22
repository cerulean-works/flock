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

A maintainer publishes a release with the `Release` workflow (`.github/workflows/release.yml`). It runs only by hand (*Actions* > *Release* > *Run workflow*, on `main`): no push, merge or tag starts it, and it never pushes to `main`. It has two actions.

1. **`prepare`** takes a bump (`patch`, `minor` or `major`) or an exact version. It sets `version` in `pyproject.toml` and `uv.lock` with `uv version`, pushes the result as the branch `release/v<version>`, opens its pull request into `main`, and stops. `GITHUB_TOKEN` opens the pull request, so no checks run on it: it only changes the version, and `main`'s checks run on the merge commit, which `publish` requires. It needs the usual review, and a maintainer merges it. Merging it publishes nothing.
2. **`publish`** takes the version and the full SHA of the commit to publish. It refuses unless the run is on `main`, the SHA is main's head, `pyproject.toml` at the SHA names the version, the tag `v<version>` does not exist yet or already names the SHA, and every required workflow has a `push` run on the SHA on `main` that succeeded. The required workflows are `REQUIRED_WORKFLOWS` in `scripts/release/release_checks.py`: `Flock docs` and `Publish images`, the workflows that run on every push to `main`. A missing, unfinished, skipped or neutral run blocks publishing. Then it builds the wheel and sdist from the SHA and checks them. The `pypi` environment's job checks main's head and the required workflows again, tags the SHA `v<version>` (never moving a tag) and uploads the files PyPI doesn't have yet. Last come the GitHub Release, with the files' sha256 digests, and the docs for the tag.

A re-run of `publish` for the same SHA and version finishes what is missing: it skips files PyPI already has with the same sha256, and fails if PyPI has a file with another sha256 or the tag names another commit.

`main` names `0.1.0` and has no release yet: run `publish` with the version `0.1.0` and main's head SHA to publish it as the first release, without `prepare`.

**Set up by the maintainer, before the first run.** The workflow does not create, change or check these settings:

1. A GitHub environment named `pypi`, with the protection the maintainer decides: required reviewers who approve each publish, and deployments only from `main`.
2. On PyPI, a trusted publisher for `cerulean-flock` bound to this repository, the workflow file `release.yml` and the environment `pypi` (a *pending publisher* until the first upload).
3. Under *Settings* > *Actions* > *General*, *Allow GitHub Actions to create and approve pull requests*, so that `prepare` can open the release pull request. No job of the workflow approves or merges a pull request.

The workflow needs no ruleset bypass.

### Moving from a Git install

A project that depends on `flock` from Git must remove it before adding `cerulean-flock`: both install the same `flock` modules and command. Run `uv remove flock`, then `uv add "cerulean-flock==<version>"`.

## Choose your next task

- [Sign in](cli/sign-in) for account and storage commands.
- [Run an evaluation](evals/run-evaluation) for local model scoring. A Flock account is needed only if you also log results to its tracker.
- [Run the app locally](app/run-locally) only when developing Flock itself.
