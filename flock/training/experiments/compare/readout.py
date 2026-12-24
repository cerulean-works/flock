import fcntl
import hashlib
import json
import math
import statistics
from pathlib import Path

import numpy as np

from flock.eval.model import LOCAL, folder_digest
from flock.training.experiments.compare.config import CompareConfig
from flock.training.experiments.compare.plan import Plan

# The evaluator settings a results file records that change its scores.
INSTRUMENT = (
    "flock_commit",
    "dtype",
    "batch_tokens",
    "max_length",
    "add_bos",
    "attention",
    "sdpa_backend",
    "transformers",
    "tokenizer_hash",
)


def score_of(result: dict, metric: str) -> float:
    """A metric of a `results.json`: a bits-per-byte suite's score, or a task's bits per byte.

    Raises:
        `ValueError`: If the suite reports something other than bits per byte, as an accuracy suite does: verdicts and ranks take lower as better.
    """
    for suite in result["suites"]:
        if suite["suite"] == metric:
            if suite["metric"] not in ("bpb", "bits_per_byte"):
                raise ValueError(f"{metric} reports {suite['metric']}, not bits per byte")
            return suite["score"]
    for task in result["tasks"]:
        if task["task"] == metric:
            return task["metrics"]["bits_per_byte"]
    raise KeyError(f"no suite or task {metric} in the results")


def verdict(difference: float, floor: float | None) -> str:
    """The beat rule on a difference in bits per byte, positive when the arm is better."""
    if floor is None:
        return "no floor measured"
    return "better" if difference > floor else "worse" if difference < -floor else "tie"


def readout(config: CompareConfig) -> list[dict]:
    """Append one row per scored arm and size to the results table, with its verdicts against the base.

    An arm counts once all its seeds are scored. Each results file must score the run's own export: the results name the export at its contract, and the export's weights hash to it. Scores are bits per byte (lower is better); a difference is the base's mean minus the arm's, so positive is better. The beat rule (`2 x SD x sqrt(1/kA + 1/kB)`) uses the size's pooled SDs; where the two groups' own SDs differ more than sixfold the verdict with the larger one is stated beside. Each verdict is also stated under the comparison's own seed SD (`own_sd`): pooled over the base and every arm judged against it that is scored at this size when the row is written, with the pooled arms and the degrees of freedom named. Rows already in the table (same comparison, arm, size and config) are not written twice.

    Raises:
        `ValueError`: If a results file does not score its run's export, or the runs were scored with different evaluators, settings or documents (any of `INSTRUMENT`, a suite's hash, a task's hash or limit).
    """
    plan = Plan.load(config)
    workdir = Path(config.workdir)
    table = Path(config.results)
    written = set()
    if table.exists():
        for line in table.read_text().splitlines():
            row = json.loads(line)
            written.add((row["comparison"], row["arm"], row["size"], row["config_sha256"]))

    groups, provenance, instruments = {}, {}, {}
    for arm in plan.arms:
        size = config.sizes[arm.size]
        runs = [config.run_name(arm.arm, arm.size, seed) for seed in size.seeds]
        paths = [workdir / "runs" / "eval" / run / "results.json" for run in runs]
        if not all(path.exists() for path in paths):
            continue
        per_seed, train_commits = {}, set()
        for run, path in zip(runs, paths, strict=True):
            raw = path.read_bytes()
            result = json.loads(raw)
            export = workdir / "runs" / run / f"export-{size.updates:06d}"
            card = json.loads((export / "experiment.json").read_text())
            with open(export / "model.safetensors", "rb") as handle:
                weights = hashlib.file_digest(handle, "sha256").hexdigest()
            # A score by path names the export at its contract; flock eval at its folder digest.
            model = result["provenance"]["model"]
            scored = (
                f"{LOCAL}{folder_digest(export)}"
                if model.startswith(LOCAL)
                else f"{export}@{card['contract'][:40]}"
            )
            if weights != card["contract"] or model != scored:
                raise ValueError(f"{path} does not score {run}'s export")
            train_commits.add(card["source"]["flock"].get("flock_commit"))
            metrics = [*config.metrics]
            metrics += [s["suite"] for s in result["suites"] if s["suite"].startswith("tw_text:")]
            per_seed[run] = {metric: score_of(result, metric) for metric in metrics}
            # What decides a score besides the model: the evaluator and its settings, and each
            # metric's documents (a suite's hash, a task's hash and limit).
            # A setting an evaluator does not record reads as null, never as a match by default.
            instrument = {key: result["provenance"].get(key) for key in INSTRUMENT}
            for suite in result["suites"]:
                if suite["suite"] in metrics:
                    instrument[suite["suite"]] = suite["suite_hash"]
            for task in result["tasks"]:
                if task["task"] in metrics:
                    instrument[task["task"]] = [task["task_hash"], task["limit"]]
            instruments[run] = json.dumps(instrument, sort_keys=True)
            trained = json.loads(
                (workdir / "runs" / run / "loss.jsonl").read_text().splitlines()[-1]
            )["train/total_tokens"]
            provenance[run] = {
                "results": str(path),
                "results_sha256": hashlib.sha256(raw).hexdigest(),
                "trained_tokens": int(trained),
            }
        groups[arm.arm, arm.size] = (per_seed, sorted(map(str, train_commits)))
    if len(set(instruments.values())) > 1:
        raise ValueError("runs were scored with different evaluators, settings or documents")

    instrument = json.loads(next(iter(instruments.values()), "{}"))
    rows = []
    for (arm_name, size_name), (per_seed, train_commits) in groups.items():
        if (config.name, arm_name, size_name, config.digest) in written:
            continue
        # An arm waits for its base, so a row is written once, with its verdicts.
        base = config.base_of(arm_name)
        if base is not None and (base, size_name) not in groups:
            continue
        size, arm = config.sizes[size_name], plan.arm(arm_name, size_name)
        metrics = next(iter(per_seed.values())).keys()
        mean = {m: statistics.fmean(s[m] for s in per_seed.values()) for m in metrics}
        sd = {
            m: statistics.stdev(s[m] for s in per_seed.values()) if len(per_seed) > 1 else None
            for m in metrics
        }
        scores = {
            m: {"mean": mean[m], "sd": sd[m], "per_seed": {r: s[m] for r, s in per_seed.items()}}
            for m in metrics
        }
        against = None
        if base is not None:
            base_seeds = groups[base, size_name][0]
            pooled = plan.floors.get(size_name, {})
            k = math.sqrt(1 / len(per_seed) + 1 / len(base_seeds))
            # The comparison's own seed noise is pooled over the base and every arm judged
            # against it that is scored now: an arm scored later is not in this row's pool.
            family = [
                name
                for name, at in groups
                if at == size_name and (name == base or config.base_of(name) == base)
            ]
            freedom = sum(len(groups[name, size_name][0]) - 1 for name in family)
            against = {}
            for m in metrics:
                base_values = [s[m] for s in base_seeds.values()]
                difference = statistics.fmean(base_values) - mean[m]
                floor = 2 * pooled[m] * k if m in pooled else None
                entry = {
                    "difference": difference,
                    "floors": difference / floor if floor else None,
                    "verdict": verdict(difference, floor),
                }
                # Both groups' own SDs, when each has two or more seeds.
                base_sd = statistics.stdev(base_values) if len(base_values) > 1 else None
                own = [v for v in (sd[m], base_sd) if v is not None]
                if floor is not None and len(own) == 2 and max(own) > 6 * min(own):
                    larger = 2 * max(own) * k
                    entry["with_larger_sd"] = {
                        "floor": larger,
                        "verdict": verdict(difference, larger),
                    }
                entry["own_sd"] = None
                if freedom > 0:
                    # Pooled variance: each group's variance weighted by its degrees of freedom.
                    # A size's groups share its seeds, so each holds two or more here.
                    squares = 0.0
                    for name in family:
                        values = [s[m] for s in groups[name, size_name][0].values()]
                        squares += statistics.variance(values) * (len(values) - 1)
                    own_sd = math.sqrt(squares / freedom)
                    own_floor = 2 * own_sd * k
                    entry["own_sd"] = {
                        "sd": own_sd,
                        "degrees_of_freedom": freedom,
                        "arms": family,
                        "floors": difference / own_floor if own_floor else None,
                        "verdict": verdict(difference, own_floor),
                    }
                against[m] = entry
        row = {
            "comparison": config.name,
            "arm": arm_name,
            "size": size_name,
            "seeds": list(size.seeds),
            "config_sha256": config.digest,
            "pipeline": "streamed",
            "recipe": {
                s: {"rows": c.rows, "passes": c.passes, "picked_sha256": c.picked_sha256}
                for s, c in arm.cells.items()
            },
            "shares": arm.shares,
            "drawn_targets": arm.targets,
            "read": arm.read,
            "size_targets": size.targets,
            "train_flock": train_commits,
            "score_flock": [instrument["flock_commit"]],
            "instrument": instrument,
            "scores": scores,
            "base": base,
            "against_base": against,
            "floors_source": size.floors,
            "h200h_planned": len(size.seeds) * size.h200_hours_per_run,
            "provenance": {run: provenance[run] for run in per_seed},
        }
        # A continued arm's data is its start's and its own: the row names the saves it began at.
        if config.start is not None:
            row["start"] = [s.model_dump() for s in plan.saves if s.size == size_name]
        # Arms that differ only in precision differ here, so a row names its format.
        arm_config = config.all_arms[arm_name]
        if arm_config.precision is not None:
            row["precision"] = arm_config.precision.model_dump()
        # And arms that differ only in their rate or warm-up name them.
        for field in ("lr_scale", "warmup"):
            if (value := getattr(arm_config, field)) is not None:
                row[field] = value
        rows.append(row)
    table.parent.mkdir(parents=True, exist_ok=True)
    with open(table, "a+") as handle:
        # Another readout may have appended since the table was read: recheck under the lock.
        fcntl.flock(handle, fcntl.LOCK_EX)
        handle.seek(0)
        for line in handle.read().splitlines():
            row = json.loads(line)
            written.add((row["comparison"], row["arm"], row["size"], row["config_sha256"]))
        key = ("comparison", "arm", "size", "config_sha256")
        rows = [row for row in rows if tuple(row[k] for k in key) not in written]
        for row in rows:
            handle.write(json.dumps(row) + "\n")
    return rows


def ranked(results: Path, metric: str, size: str | None = None) -> list[tuple[float, dict]]:
    """Every row of the table holding `metric` (at `size`, if given), best (lowest bits per byte) first."""
    rows = [json.loads(line) for line in results.read_text().splitlines()]
    scored = [
        (row["scores"][metric]["mean"], row)
        for row in rows
        if metric in row["scores"] and (size is None or row["size"] == size)
    ]
    return sorted(scored, key=lambda pair: pair[0])


def fit(results: Path, size: str, targets: int, metric: str, minimum: int) -> dict:
    """Fit `y = c + exp(A . p)` (Olmix's log-linear mixing law) to every row at one size and length, and score it by leave-one-out.

    Points are the table's rows at `size` whose configured length is `targets` (`size_targets`), each its seeds' mean, leaving out rows of runs continued from a save (`start`), whose shares are only their last stage's, and rows of an arm that sets a precision, rate or warm-up, which differ by more than their shares; shares cover the union of their sources (absent is zero). `c` is chosen on a grid in [0, min y), each a least-squares fit of `log(y - c)`. Leave-one-out gives the Spearman correlation and RMSE of the held-out predictions.

    Raises:
        `ValueError`: With fewer than `minimum` points.
    """
    rows = [json.loads(line) for line in results.read_text().splitlines()]
    # A continued run's shares are its last stage's alone, not what it trained on.
    points = [
        r
        for r in rows
        if r["size"] == size
        and r.get("size_targets") == targets
        and metric in r["scores"]
        and "start" not in r
        and not {"precision", "lr_scale", "warmup"} & r.keys()
    ]
    if len(points) < minimum:
        raise ValueError(f"{len(points)} points for {metric} at {size}; the fit needs {minimum}")
    sources = sorted({s for r in points for s in r["shares"]})
    shares = np.array([[r["shares"].get(s, 0.0) for s in sources] for r in points])
    y = np.array([r["scores"][metric]["mean"] for r in points])

    def solve(p: np.ndarray, v: np.ndarray) -> tuple[float, np.ndarray]:
        best = (math.inf, 0.0, np.zeros(p.shape[1]))
        for c in np.min(v) * np.linspace(0, 0.999, 200):
            a, *_ = np.linalg.lstsq(p, np.log(v - c), rcond=None)
            error = float(np.sum((c + np.exp(p @ a) - v) ** 2))
            if error < best[0]:
                best = (error, float(c), a)
        return best[1], best[2]

    held = []
    for i in range(len(points)):
        keep = np.arange(len(points)) != i
        c, a = solve(shares[keep], y[keep])
        held.append(c + math.exp(shares[i] @ a))
    # Spearman: the Pearson correlation of the ranks, ties taking their average rank; it is
    # undefined when either side is constant.
    ranks = []
    for v in (np.array(held), y):
        ordinal = np.empty(len(v))
        ordinal[np.argsort(v)] = np.arange(len(v))
        _, tie = np.unique(v, return_inverse=True)
        ranks.append((np.bincount(tie, ordinal) / np.bincount(tie))[tie])
    constant = any(np.ptp(r) == 0 for r in ranks)
    c, a = solve(shares, y)
    return {
        "metric": metric,
        "size": size,
        "targets": targets,
        "points": len(points),
        "c": float(c),
        "A": dict(zip(sources, a.tolist(), strict=True)),
        "loo_spearman": None if constant else float(np.corrcoef(ranks[0], ranks[1])[0, 1]),
        "loo_rmse": float(np.sqrt(np.mean((np.array(held) - y) ** 2))),
    }
