# 061: an eval from GitHub Actions on Nest

| | |
| --- | --- |
| Status | built |
| Date | 2026-12-08 |
| Builds on | [034](034-hub-copies.md) (eval copies on the hub, `flock eval hub pull`), [014](014-run-provenance.md) (`FLOCK_COMMIT`) |
| Keeps | every task, request, task hash, suite and score; `flock eval run` and its settings |
| Result | `.github/workflows/nest.yml` and `.github/scripts/nest_ci.py`: a workflow run by hand that says hello from one GPU, or scores one model on one suite, on Nest's Main deployment |

The decision numbers are provisional: `061.D1` to `061.D6` take the next free global numbers after every stage merged before it.

## 1. Goal

Scoring a model needs a GPU, and until now a GPU job needed a person signed in to the cluster. Nest can now run a call for a GitHub Actions job with no person behind it: the job trades the OIDC token GitHub issues for the run for a service session that lasts minutes, and the call runs on Slurm as a service principal. This stage adds the one workflow Nest trusts for this repository, proves the sign-in, and runs one eval through it with the bank's settings, so its numbers can be compared with a run made the usual way.

**Out of scope:** an eval on every merge, a check on pull requests (Nest refuses every pull request's run), a dashboard, an eval started by the trainer, and any change to how a run is scored.

---

## 2. Design decisions

### 061.D1. One workflow, run by hand, with a `step` input

Nest's trust policy names one workflow file on one ref, `.github/workflows/nest.yml` on `main`, so both the sign-in check and the eval live in that file and a `workflow_dispatch` input chooses between them. The file has no `push`, `schedule` or `release` trigger although the policy accepts them: nothing here should spend a GPU on a merge until that is decided on its own. The job declares no deployment environment, since a policy approved in the Nest Console lists none and a job that names one is refused.

### 061.D2. The calls live in a script with its own dependency header

`nest_ci.py` declares Nest, pinned to a commit, in an inline script header and is run with `uv run --script`. Nest is then installed on GitHub's machine only, in a throwaway environment: flock's lockfile, wheel and import check never see it. The script sits under `.github/`, outside the packages the wheel ships.

### 061.D3. The worker runs this checkout, built from this lockfile

The eval call passes the checkout as Nest's `project`, so the worker's environment is built from `uv.lock`, and Nest sends the checkout's source with the call, so the code that scores is the commit the workflow ran at. That commit is recorded through `FLOCK_COMMIT`, as the worker has no git checkout to ask. Nest's archive is capped at 3 MiB compressed, and the whole workspace is just over it, so `[tool.nest.source]` in `pyproject.toml` leaves out `app`, `docs` and `tests`: a worker needs the `flock` package only.

### 061.D4. Tasks from the hub's eval copies, weights from Hugging Face

A Nest worker on Main runs as a shared account and sees none of our folders on the cluster, so the call stages each pin the suite reads with `hub.pull` into a temporary folder and runs with `FLOCK_EVAL_HUB` set and Hugging Face datasets offline: a task that would read anything but the hub's copy fails (034.D5). The temporary folder holds private eval copies, the weights and the sign-in the pull keeps on disk, and is removed when the call ends. A Slurm cancel or time limit sends SIGTERM, which the call turns into an exit so the removal still runs; a kill that cannot be caught leaves the folder behind.

### 061.D5. One stored secret, a Flock token, passed to the call

Reading the eval copies and writing the results need a Flock sign-in, and Flock has no credential a CI job can get from its OIDC token. The eval step therefore reads one repository secret, `FLOCK_EVAL_TOKEN`, and passes it to the call as an argument. The hello step reads no secret. The token travels through Nest's Controller and sits in the call's payload on the cluster under Nest's shared account for as long as Nest keeps it. No precedent; a narrower credential is listed under known gaps.

### 061.D6. Results go to a private hub folder, and the public log stays small

The repository is public, so its run logs and artifacts are too. The log prints the execution id, the GPU's model, the service principal's id (already in the workflow file) and where the results went: no hostname, cluster user or Slurm job id, and never the worker's own log. A refused sign-in or submission prints Nest's reason, which names no machine. Once a call is submitted, a failure prints only the kind of its error, since Nest's messages and a worker's traceback name hosts and jobs; a member of the Nest Project reads those from Nest by the execution id. A lost poll is asked again five times, and the job then asks Nest to cancel the call it stops waiting for, so that it does not hold a GPU or write results under a failed run. The cancel is one attempt: a job killed at its own time limit, or one whose session Nest refuses, leaves the call running to its Slurm limit. `results.json` is written as `eval-ci/nest/<run id>.json` in `flock-datasets`, beside the folder's README; the hub's visibility is set per exact path, so every run writes into the one folder that was made private before the first run. The README is written before the run, so a token that cannot write fails in seconds. Nothing is kept as a workflow artifact: an artifact is public, and the suite and the model are free inputs.

---

## 3. Plan

1. The workflow and the hello call.
2. The eval call: stage the pins, run, write the results.
3. Run both from `main` and compare the eval with the same run made through a cluster job.

---

## 4. How it was actually built

**Settings.** The Console's generated file left the gRPC address out. The job sets `NEST_CONTROLLER_ADDRESS` and `NEST_CONTROLLER_TLS` itself, since the SDK refuses a remote address without an explicit TLS setting.

**Detached calls.** Both steps use `.submit()` and poll for the result. A blocking call stops waiting after ten minutes, and the eval takes about half an hour. The SDK renews the service session as it polls, about once per nine minutes, well inside the principal's sixty exchanges an hour.

**The CLI on the worker.** The worker's environment installs flock's dependencies but not flock, so there is no `flock` command: the call starts `flock eval run` through `flock.cli.main:main` with the worker's Python, from the folder Nest extracted the source to.

**Before the merge.** Nest trusts the file on `main` only, so neither step could run from GitHub before this merged. What was checked first, from a person's sign-in on Main: a worker built this lockfile's environment and imported `flock.eval` from the sent source in ten minutes with a cold cache, with CUDA, and listed the 24 pins `base_easy` reads without pulling them.

## 5. Known gaps

- Anyone who can push a branch can run a changed copy of the workflow from it and read the secret. Nest refuses that run's sign-in, but the Flock token is not Nest's to guard. A deployment environment with a branch rule would close this, and a Console-approved trust policy accepts no environment.
- The Flock token is a person's whole sign-in. A key that only reads the eval copies, issued on GitHub's machine and passed in place of the token, would need `hub.pull` to accept keys it did not issue itself.
- `eval` has no pull request trigger and cannot have one on Nest. A check on a pull request's code needs a reviewed copy of it on a trusted ref.
- The worker's partition is the Platform's default; the caller cannot choose it.
