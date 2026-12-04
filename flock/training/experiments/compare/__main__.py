import argparse
import logging
from pathlib import Path

from flock.training.experiments.compare.build import build
from flock.training.experiments.compare.config import CompareConfig
from flock.training.experiments.compare.plan import plan


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m flock.training.experiments.compare")
    stages = parser.add_subparsers(dest="stage", required=True)
    for name in ("plan", "build"):
        stages.add_parser(name).add_argument("config", type=Path)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)

    config = CompareConfig.load(args.config)
    if args.stage == "plan":
        plan(config)
    else:
        build(config)


if __name__ == "__main__":
    main()
