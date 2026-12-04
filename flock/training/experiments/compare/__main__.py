import argparse
import logging
from pathlib import Path

from flock.training.experiments.compare.build import build
from flock.training.experiments.compare.config import CompareConfig
from flock.training.experiments.compare.jobs import score, submit, watch
from flock.training.experiments.compare.plan import plan
from flock.training.experiments.compare.train import train


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m flock.training.experiments.compare")
    stages = parser.add_subparsers(dest="stage", required=True)
    for name in ("plan", "build", "watch"):
        stages.add_parser(name).add_argument("config", type=Path)
    for name in ("submit", "score"):
        stage = stages.add_parser(name)
        stage.add_argument("config", type=Path)
        stage.add_argument("--dry-run", action="store_true")
    stages.choices["submit"].add_argument("--retry", nargs="*", default=())
    stage = stages.add_parser("train")
    stage.add_argument("config", type=Path)
    stage.add_argument("arm")
    stage.add_argument("size")
    stage.add_argument("seed", type=int)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)

    config = CompareConfig.load(args.config)
    if args.stage == "plan":
        plan(config)
    elif args.stage == "build":
        build(config)
    elif args.stage == "submit":
        submit(config, args.config.resolve(), tuple(args.retry), args.dry_run)
    elif args.stage == "train":
        train(config, args.arm, args.size, args.seed)
    elif args.stage == "watch":
        watch(config)
    else:
        score(config, args.dry_run)


if __name__ == "__main__":
    main()
