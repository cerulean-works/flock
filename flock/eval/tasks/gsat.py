"""Past papers of the 學測 (GSAT), Taiwan's General Scholastic Ability Test, ROC years 111 to 115: five subjects, one task each, in tw_mock_exams' format, read from a private dataset. Held out: reported only."""

from flock.eval.tasks.base import RowFields
from flock.eval.tasks.suite import Suite
from flock.eval.tasks.tw_mock_exams import SUBJECTS, Subject, exam_task

# Private: only members of the Cerulean organization can run these tasks. Every `test` row was
# read and passed before the set was frozen, so no row is filtered here. Four subjects are
# tw_mock_exams' with their 5 shots, which the dataset's `dev` holds as copies: the prompt is
# tw_mock_exams', so the two differ by their test items only.
GSAT_PAPER_TASKS = tuple(
    exam_task(
        subject,
        prefix="gsat",
        repo="cerulean-works/gsat-exams",
        revision="a6f5b5b26287740988494e6ca2316736a6567c1d",
        private=True,
        # The paper's year (ROC calendar) and subject (數學A and 數學B are both `math`), the
        # item's number and passage group, whether its text is the Word file's or the PDF's OCR
        # (mathematics and 自然, whose formulas are embedded objects), then the read. Not the
        # section heading, which can hold a group's instructions: rows name only metadata.
        row_fields=RowFields(
            meta=("year", "paper", "number", "group", "text_source", "check"),
        ),
        about=(
            "Real 學測 papers, Taiwan's General Scholastic Ability Test: {subject} questions, in "
            "{language}, as multiple choice, held out and reported only."
        ),
    )
    for subject in (
        *(
            subject
            for subject in SUBJECTS
            if subject.name in ("english", "social", "chinese", "science")
        ),
        # The mock exams have no mathematics, so its 5 shots are the set's own: the shortest
        # self-contained 111 items, by the mock exams' rule (stage 009, D4), held out of `test`.
        Subject(
            "math",
            "數學",
            (
                "79bc41aad8e20b9f57de5a9fe12d8c7433265d62",
                "cf4bc29a74f1f76ecb276c197e7a48371bae0a3c",
                "dedb1a8e647674ad80f19012fde9117805e33358",
                "38b107d56304703025427757fa833bfeaf25354e",
                "6c86d46785536be4b578e6c7600e695fef282680",
            ),
        ),
    )
)

# The subjects' unweighted mean, as tw_mock_exams'.
GSAT = Suite(
    "heldout:gsat",
    GSAT_PAPER_TASKS,
    about=(
        "Real 學測 papers, Taiwan's General Scholastic Ability Test, in tw_mock_exams' prompt: "
        "held out, reported only and never used for a decision."
    ),
)
