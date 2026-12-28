# 049: Pull requests run the tests they affect, and unchanged services keep running

| | |
| --- | --- |
| Status | implemented, pending review |
| Date | 2026-12-23 |
| Builds on | [047](047-s3-proxy-owns-its-keys.md) (the tests need the S3 proxy's binary), [048](048-stock-postgres.md) |

## 1. What was found

Every pull request ran every CPU test, the S3 proxy's Rust checks and the GPU tests on Modal, whatever it changed. Every push to `main` restarted the S3 proxy, even if it was the same.

## 2. Design decisions

### D314. A pull request runs the tests that import what it changes

`tests/affected.py` reads which module imports which, with grimp, and picks the test files that reach a changed module directly or through others. It adds what imports don't show: the packages a module is in, their `conftest.py`, and modules named in a string, such as the CLI's commands. It needs nothing from earlier runs, so the same change always picks the same tests, on any machine.

Recording which code each test runs (testmon) picked fewer tests, but needed a record of a full run passed on to pull requests, and rules for everything that runs on import, in another process or in a shared fixture. That was several times the code, to save a few cents a run.

Whole files are picked, and code that much of the API imports still runs most of the tests. Of 34 past merges, 15 would have run 3% of the suite or less, and the average is 48%.

Nothing runs all tests after a merge. The picker misses very little (section 3), so a full run would mostly repeat the pull request's, and every deploy would wait for it.

### D315. A file that isn't Python counts as a change to its package, unless a rule says otherwise

A migration runs every test that uses the database's package. `OTHER_FILES` has the exceptions: the S3 proxy's code runs the tests that start the proxy, and docs run none. A file outside every package, such as `uv.lock`, runs everything, so forgetting a rule costs time and not a missed failure.

### D316. An image in which nothing changed keeps its digest

`main` still builds all three images on every push. If nothing in one changed, its layers come from the cache and it gets the same digest, so Swarm leaves its service running. This needs `provenance: false`, since a provenance record differs each time, and the proxy to report the hash of its sources instead of the commit. If the cache is lost, the service restarts once more than it needs to.

### D317. The Rust checks and the GPU tests run only if their code changed

The Rust checks run if the proxy changed, and the GPU tests if the GPU code did. GitHub counts a skipped check as passed, so both run if finding out what changed fails.

## 3. Known gaps

These reach production, since nothing runs after the merge:

- **Two pull requests that pass separately and break together.** GitHub doesn't require a branch to be up to date before it merges.
- **A test that depends on something the graph doesn't show**, such as a file it reads as text or code it runs in another process. Compared with a recording of the 2,856 links between files and the tests that use them, the picker missed 9, none a real dependency. A search for what a recording can't see found one test, which runs the `flock` command. It now imports the command too.
