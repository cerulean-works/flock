"""Rewrites the snapshot files, and the docs page of every `about`, from the code: `uv run python -m tests.eval.snapshot`."""

import json

from flock.eval.tasks import SUITES, TASKS

from .. import toy
from . import ABOUT_PAGE, TASKS_FILE, TOY_REQUESTS_FILE, about_page, definitions, toy_requests

if __name__ == "__main__":
    for path, snapshot in (
        (TASKS_FILE, definitions(TASKS, SUITES)),
        (TOY_REQUESTS_FILE, toy_requests(toy.PROMPT_PATHS)),
    ):
        # Sorted keys and a two-space indent, so a change reads as a diff in review.
        path.write_text(
            json.dumps(snapshot, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        print(f"wrote {path}")
    ABOUT_PAGE.write_text(about_page(TASKS, SUITES), encoding="utf-8")
    print(f"wrote {ABOUT_PAGE}")
