# Compare with the regression bank

Rerun the banked model and check whether an evaluation change moved its scores.

## Before you start

Use an installed checkout and a GPU machine with enough memory for OLMo 2 1B in FP32. This is a full benchmark run, not a short smoke test. There are three banks, all of OLMo 2 1B on one H200 with the pinned efficient SDPA kernel:

| Bank | Suite | Dtype |
|---|---|---|
| `tests/eval/regression/olmo-2-0425-1b-float32.json` | `base_easy` | FP32 |
| `tests/eval/regression/olmo-2-0425-1b-paloma-float32.json` | `paloma` | FP32 |
| `tests/eval/regression/olmo-2-0425-1b-bfloat16.json` | `base_easy` | BF16 |

The steps below use the FP32 `base_easy` bank. For Paloma, run `--suite paloma` and compare with the Paloma bank. For BF16, run `--dtype bfloat16` and compare with the BF16 bank. Its scores were repeatable byte for byte on two H200 nodes with the locked libraries. Another GPU type is not refused, and BF16 scores on one have not been measured against the bank. A run that records no kernel, on CPU or with attention other than `sdpa`, is refused against these banks with exit `2`.

## Run the check

1. Score the same pinned model and suite into a new or empty directory:

   ```bash
   uv run flock eval run \
     --model allenai/OLMo-2-0425-1B@a1847dff35000b4271fa70afc5db10fd29fedbdf \
     --suite base_easy \
     --dtype float32 \
     --out results/regression
   ```

2. Compare the output with the bank:

   ```bash
   uv run flock eval compare \
     tests/eval/regression/olmo-2-0425-1b-float32.json \
     results/regression/results.json
   ```

3. Check the exit status and printed breaches. Exit `0` means the compared values are within tolerance; `1` means a score breach; `2` means a task or suite changed, or the comparison was refused.

A changed task or suite is listed and not compared, and the rest is still compared, so read the breaches printed beside it. A refusal requires checking the run settings or file validity before interpreting scores. See [Comparison rules](comparison) for the exact checks and tolerances. A task present in only one file is reported separately, so check the coverage as well as the exit status.

## Refresh the bank after an intentional change

1. Run the comparison above and explain every expected difference: every changed task and suite it lists, and every breach.
2. Copy the new `results.json` unchanged over the banked file:

   ```bash
   cp results/regression/results.json tests/eval/regression/olmo-2-0425-1b-float32.json
   ```

   For Paloma or BF16, copy it over that bank instead.

3. Include the comparison output and reasons in the change review. Keep a library-driven bank refresh in the same change as its lockfile update.

A change to the results file's layout doesn't require a refresh in the same change. The banks only need to load under the current layout, which CI checks, and `compare` prints a `schema_version` difference beside any breach it causes. Refresh a bank when its scores are meant to change, as in the steps above.

The Paloma bank was written before `paloma` had a score. A rerun compares all 309 tasks and the nine sources with it, and lists `paloma` itself as changed under `metric`, so the exit code is 2 whether or not a score breached. Until the bank is refreshed, read the breaches from the printed output, not from the exit code.

Do not loosen tolerances to conceal a changed task or different evaluation settings. For deliberately changed tasks, record and review a new baseline.
