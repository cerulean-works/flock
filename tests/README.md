# Running tests

From the repository root:

```sh
uv sync --all-packages --locked
uv run --no-sync python -m pytest -q tests
```

Docker must be running. Tests start isolated PostgreSQL containers and local Moto
servers as needed; external services are not required.

The S3 tests also run the S3 proxy. The first of them builds it, with `cargo` or else Docker, which
takes about a minute, and keeps it in `~/.cache/flock-tests` until its sources change. Set
`FLOCK_TEST_S3_PROXY` to use a binary you have.

Pytest uses up to four workers by default. Use `-n 0` for serial debugging or
`-n N` to choose a worker count. GPU and latency tests are excluded by default.
Each test process caps its own threads (`OMP_NUM_THREADS` and `RAYON_NUM_THREADS` at
4, `TOKENIZERS_PARALLELISM=false`), and a value set in your shell wins.

## CPU-only environment

CI uses the locked CPU-only Linux PyTorch dependencies and five workers:

```sh
uv sync --all-packages --no-group gpu --group cpu-tests --locked
uv run --no-sync python -m pytest -q tests -n 5
```

Keep `--no-sync` when running commands afterward so uv does not restore the default
GPU dependency group. Restore the development environment with
`uv sync --all-packages --locked`.

## What CI runs

A pull request runs the test files that import something it changes, directly or through other
modules (`tests/affected.py`). Nothing runs on `main` afterwards. To list them for your branch:

```sh
uv run --no-sync python -m tests.affected main
```

For a file that isn't Python, that's every test that uses the package it's in. If that's wrong,
give the file a rule in `OTHER_FILES`. The [design doc](../app/api/docs/agents/049-affected-tests.md)
says what this can miss. A test that runs Flock's code in another process should also import it.

A full run with five workers needs about 11 GB of memory. Each worker's PostgreSQL keeps its data
in memory, and a test's databases are dropped when it ends, so drop any that you create without
`make_flock`.

## Optional runs

Run latency benchmarks serially:

```sh
uv run --no-sync python -m pytest -q tests -m latency -n 0
```

The [curve storage benchmark](../app/api/docs/agents/037-curve-storage.md) measures long training histories on local Docker volumes, with packed chunks. 037's point table and TimescaleDB arms were removed with those layouts ([044](../app/api/docs/agents/044-packed-curves-only.md)).

The compaction benchmark counts the points and rows compaction writes per point logged, for runs that log many metrics in small requests, then times full reads and measures the table after a `VACUUM` ([044](../app/api/docs/agents/044-packed-curves-only.md), D292). Set `FLOCK_BENCH_DATA` to a directory to keep the database's files there instead of in a Docker volume:

```sh
uv run --no-sync python -m tests.app.benchmark_compaction --output compaction.jsonl
```

Run GPU tests on a CUDA machine:

```sh
uv run --no-sync python -m pytest -q tests/training -m gpu -n 0
```

CI runs them on a Modal H100 (`tests/modal_gpu.py`) with eight pytest workers sharing the
GPU. Run the same thing from your machine once `modal` is logged in, passing other pytest
arguments or a worker count if you like:

```sh
uv run --no-sync modal run tests/modal_gpu.py
uv run --no-sync modal run tests/modal_gpu.py --pytest-args "-q tests/training -m 'gpu and fa4'" --workers 4
```

End-to-end tests compare models against pretrained checkpoints they download, so they
need a GPU and a Hugging Face token with access to those checkpoints (Llama 3.2 is gated).
They are excluded from both the default and `-m gpu` runs. Run them on a Modal H200 with
your local token:

```sh
HF_TOKEN=... uv run --no-sync modal run tests/modal_gpu.py --pytest-args "-q tests/training -m e2e" --workers 1 --gpu H200
```

Compiled Inductor, Triton and FlashAttention-4 kernels persist between runs in the
`flock-gpu-compile-cache` Modal Volume. Delete it with `modal volume delete
flock-gpu-compile-cache` to compile everything from scratch.
