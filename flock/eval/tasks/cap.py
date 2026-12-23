"""Past papers of the 會考 (CAP), Taiwan's junior-high exit exam: its five subjects other than writing, one task each, in tc_edu's format, read from a private dataset. Held out: reported only."""

import dataclasses

from flock.eval.tasks.base import RowFields
from flock.eval.tasks.suite import Suite
from flock.eval.tasks.tc_edu import SUBJECTS
from flock.eval.tasks.tw_mock_exams import exam_task

# Private: only members of the Cerulean organization can run these tasks. Every `test` row was
# read and passed before the set was frozen, so no row is filtered here. Each subject is tc_edu's
# with its 5 shots, which the dataset's `dev` holds as copies: the prompt is `tc_edu:cap`'s, so
# the two differ by their test items only.
CAP_PAPER_TASKS = tuple(
    exam_task(
        dataclasses.replace(subject, name=subject.name.removeprefix("jh_")),
        prefix="cap",
        repo="cerulean-works/cap-exams",
        revision="97e194a1243cc0950e759e997f9fc66f2c16c0ce",
        private=True,
        # The question bank's own id (`uid`), its record and number, the paper's year (ROC
        # calendar) and kind (`regular` or the `makeup` sitting), then where the copy comes from
        # and its read.
        row_fields=RowFields(
            native_id="uid",
            meta=(
                "record_id",
                "number",
                "roc_year",
                "paper",
                "publisher",
                "source_dataset",
                "extraction_method",
                "check",
            ),
        ),
        about=(
            "Real 會考 papers, Taiwan's junior-high exit exam: {subject} questions, in {language}, "
            "as multiple choice, held out and reported only."
        ),
    )
    for subject in SUBJECTS
    if subject.name in ("jh_chinese", "jh_english", "jh_math", "jh_science", "jh_social")
)

# The subjects' unweighted mean, as `tc_edu:cap`'s.
CAP = Suite(
    "heldout:cap",
    CAP_PAPER_TASKS,
    about=(
        "Real 會考 papers, Taiwan's junior-high exit exam, in tc_edu:cap's prompt: held out, "
        "reported only and never used for a decision."
    ),
)
