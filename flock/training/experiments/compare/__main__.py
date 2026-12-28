import argparse
import json
import logging
from pathlib import Path

from flock.training.experiments.compare.build import build
from flock.training.experiments.compare.config import CompareConfig
from flock.training.experiments.compare.jobs import score, submit, watch
from flock.training.experiments.compare.plan import plan
from flock.training.experiments.compare.readout import fit, ranked, readout
from flock.training.experiments.compare.train import train


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m flock.training.experiments.compare")
    stages = parser.add_subparsers(dest="stage", required=True)
    for name in ("plan", "build", "watch", "readout"):
        stages.add_parser(name).add_argument("config", type=Path)
    for name in ("submit", "score"):
        stage = stages.add_parser(name)
        stage.add_argument("config", type=Path)
        stage.add_argument("--dry-run", action="store_true")
    stages.choices["submit"].add_argument("--retry", nargs="*", default=())
    stages.choices["submit"].add_argument("--arms", nargs="*", default=())
    # SIZE=GPUS: that size's runs on fewer GPUs each, the rest of their ranks as micro-batches.
    stages.choices["submit"].add_argument("--gpus", nargs="*", default=(), metavar="SIZE=GPUS")
    stage = stages.add_parser("train")
    stage.add_argument("config", type=Path)
    stage.add_argument("arm")
    stage.add_argument("size")
    stage.add_argument("seed", type=int)
    stage = stages.add_parser("table")
    stage.add_argument("results", type=Path)
    stage.add_argument("metric")
    stage.add_argument("--size")
    stage = stages.add_parser("fit")
    stage.add_argument("results", type=Path)
    stage.add_argument("size")
    stage.add_argument("targets", type=int)
    stage.add_argument("metric")
    stage.add_argument("--minimum", type=int, required=True)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)

    if args.stage == "table":
        for rank, (mean, row) in enumerate(ranked(args.results, args.metric, args.size), 1):
            versus = (row.get("against_base") or {}).get(args.metric, {})
            line = (
                f"{rank:3d}  {mean:.4f}  {row['comparison']}.{row['arm']} ({row['size']}, "
                f"{row['pipeline']})  {versus.get('verdict', '')}"
            )
            # Rows written before the read-out stated it carry no own-SD verdict.
            if versus.get("own_sd"):
                own = versus["own_sd"]
                line += f"  own SD: {own['verdict']} ({own['degrees_of_freedom']} df)"
            print(line)
        return
    if args.stage == "fit":
        print(json.dumps(fit(args.results, args.size, args.targets, args.metric, args.minimum)))
        return

    config = CompareConfig.load(args.config)
    if args.stage == "plan":
        plan(config)
    elif args.stage == "build":
        build(config)
    elif args.stage == "submit":
        shapes = {size: int(gpus) for size, gpus in (shape.split("=") for shape in args.gpus)}
        submit(config, tuple(args.retry), args.dry_run, tuple(args.arms), shapes)
    elif args.stage == "train":
        train(config, args.arm, args.size, args.seed)
    elif args.stage == "watch":
        watch(config)
    elif args.stage == "score":
        score(config, args.dry_run)
    else:
        for row in readout(config):
            print(
                json.dumps({"arm": row["arm"], "size": row["size"], "against": row["against_base"]})
            )


if __name__ == "__main__":
    main()
