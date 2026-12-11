"""The suites that say how good a 1B-and-up model is: one accuracy macro per language over domains of skill, with text and code BPB beside it."""

from flock.eval.tasks.arc import ARC_CHALLENGE, ARC_EASY
from flock.eval.tasks.base_easy import CODE_BPB
from flock.eval.tasks.belebele import BELEBELE_ZHO_HANT
from flock.eval.tasks.csqa import CSQA
from flock.eval.tasks.drcd import DRCD_BPB
from flock.eval.tasks.gen2mc import COQA, DROP, JEOPARDY, NATURALQS, SQUAD
from flock.eval.tasks.genqa import GENQA
from flock.eval.tasks.gsm8k import GSM8K
from flock.eval.tasks.hellaswag import HELLASWAG
from flock.eval.tasks.lab_bench import LAB_BENCH_DBQA, LAB_BENCH_PROTOCOLQA
from flock.eval.tasks.lambada import LAMBADA
from flock.eval.tasks.medical import MEDMCQA, MEDQA_EN
from flock.eval.tasks.mmlu import MMLU
from flock.eval.tasks.paloma import PALOMA
from flock.eval.tasks.piqa import PIQA
from flock.eval.tasks.sciq import SCIQ
from flock.eval.tasks.socialiqa import SOCIALIQA
from flock.eval.tasks.suite import Suite
from flock.eval.tasks.tc_edu import TC_EDU_TASKS
from flock.eval.tasks.tmmluplus import TMMLUPLUS
from flock.eval.tasks.tw_mock_exams import TW_MOCK_EXAMS_TASKS
from flock.eval.tasks.tw_text import TW_TEXT
from flock.eval.tasks.winogrande import WINOGRANDE
from flock.eval.tasks.yesno import QASPER_YESNO, SCIRIFF_YESNO
from flock.eval.tasks.zh_cn import CEVAL

# A domain is the unweighted mean of its benchmarks, and a language's report the unweighted mean
# of its domains, OLMES's `macro` twice, so no domain counts more for holding more benchmarks
# (058.D2). Each task is in the domain OLMo 3 gives its capability (2512.13961, Table 45), read
# as commonsense, reading or knowledge; ARC and SciQ are knowledge. Basic Skills and Minerva MATH's
# generative form are left out (058.D3).
COMMONSENSE_EN = Suite(
    "report:en:commonsense",
    (CSQA, HELLASWAG, WINOGRANDE, SOCIALIQA, PIQA),
    about=(
        "English commonsense accuracy in the report tier: the unweighted mean of benchmarks OLMo 3 "
        "labels Commonsense, Social, Physical QA or Language Modeling."
    ),
)
# QASPER gives the paper and LAMBADA the passage, so both are read from the text in front of them.
READING_EN = Suite(
    "report:en:reading",
    (COQA, DROP, SQUAD, QASPER_YESNO, LAMBADA),
    about=(
        "English reading accuracy in the report tier: the unweighted mean of benchmarks answered "
        "from a passage or paper in front of the model."
    ),
)
# MMLU is one member through its own suite, as in `base_easy:qa_rc`, and is also shown alone.
KNOWLEDGE_EN = Suite(
    "report:en:knowledge",
    (
        ARC_EASY,
        ARC_CHALLENGE,
        SCIQ,
        SCIRIFF_YESNO,
        LAB_BENCH_DBQA,
        LAB_BENCH_PROTOCOLQA,
        MEDMCQA,
        MEDQA_EN,
        JEOPARDY,
        NATURALQS,
        MMLU,
    ),
    about=(
        "English knowledge accuracy in the report tier: the unweighted mean of science, medical, "
        "trivia and general QA benchmarks."
    ),
)
# GSM8K with its 8 worked answers. Its `pass_at_1` is not on the accuracy scale (`scale`), so until
# it is, mathematics is shown beside `report:en`, not inside it (058.D4).
MATHEMATICS_EN = Suite(
    "report:en:mathematics",
    (GSM8K,),
    about=(
        "English mathematics in the report tier: GSM8K's sampled solutions graded, shown beside "
        "report:en until its pass rate joins the accuracy scale."
    ),
)
REPORT_EN = Suite(
    "report:en",
    (COMMONSENSE_EN, READING_EN, KNOWLEDGE_EN),
    about=(
        "English accuracy in the report tier: the unweighted mean of the commonsense, reading and "
        "knowledge domains, to say how good a large model is."
    ),
)

# tc-edu and the 學測 mocks are split by subject between reading (國文 and English), knowledge and
# mathematics, each subject named, so a subject added later lands in no domain by accident. Each
# part is one benchmark of its domain, the mean of its subjects (058.D3). No Traditional Chinese
# commonsense task exists, so `report:zh` has three domains, never an empty one as zero.
TC_EDU = {task.dataset.subset: task for task in TC_EDU_TASKS}
TW_MOCK_EXAMS = {task.dataset.subset: task for task in TW_MOCK_EXAMS_TASKS}
READING_ZH = Suite(
    "report:zh:reading",
    (
        BELEBELE_ZHO_HANT,
        Suite(
            "report:zh:reading:tc_edu",
            (TC_EDU["hs_chinese"], TC_EDU["jh_chinese"], TC_EDU["jh_english"]),
            about=(
                "tc-edu's 國文 and English question-bank items, one reading benchmark of the "
                "Traditional Chinese report, the mean of its subjects."
            ),
        ),
        Suite(
            "report:zh:reading:tw_mock_exams",
            (TW_MOCK_EXAMS["chinese"], TW_MOCK_EXAMS["english"]),
            about=(
                "The 學測 mocks' 國文 and English papers, one reading benchmark of the Traditional "
                "Chinese report, the mean of its subjects."
            ),
        ),
    ),
    about=(
        "Traditional Chinese reading accuracy in the report tier: Belebele and the 國文 and "
        "English parts of tc-edu and the 學測 mocks, unweighted."
    ),
)
KNOWLEDGE_ZH = Suite(
    "report:zh:knowledge",
    (
        TMMLUPLUS,
        Suite(
            "report:zh:knowledge:tc_edu",
            tuple(
                TC_EDU[subject]
                for subject in (
                    "jh_science",
                    "jh_social",
                    "jh_arts",
                    "jh_health_and_pe",
                    "jh_integrative_activities",
                )
            ),
            about=(
                "tc-edu's junior-high science, social studies, arts, health and PE, and "
                "integrative activities items, one knowledge benchmark of the Chinese report."
            ),
        ),
        Suite(
            "report:zh:knowledge:tw_mock_exams",
            tuple(
                TW_MOCK_EXAMS[subject]
                for subject in (
                    "social",
                    "science",
                    "history",
                    "civics",
                    "biology",
                    "geography",
                    "physics",
                    "chemistry",
                )
            ),
            about=(
                "The 學測 mocks' social studies and science papers, one knowledge benchmark of the "
                "Traditional Chinese report, the mean of its subjects."
            ),
        ),
    ),
    about=(
        "Traditional Chinese knowledge accuracy in the report tier: TMMLU+ and the school-subject "
        "parts of tc-edu and the 學測 mocks, unweighted."
    ),
)
MATHEMATICS_ZH = Suite(
    "report:zh:mathematics",
    (TC_EDU["jh_math"],),
    about=(
        "Traditional Chinese mathematics in the report tier: tc-edu's junior-high mathematics "
        "question-bank items, as multiple choice."
    ),
)
REPORT_ZH = Suite(
    "report:zh",
    (READING_ZH, KNOWLEDGE_ZH, MATHEMATICS_ZH),
    about=(
        "Traditional Chinese accuracy in the report tier: the unweighted mean of the reading, "
        "knowledge and mathematics domains, to say how good a large model is."
    ),
)

# One name runs both languages and what is shown beside their macros, never inside: English
# mathematics until it joins, code and text BPB, DRCD, GenQA (whose Gen2MC forms already count)
# and C-Eval, Simplified Chinese, shown for reference and never the basis of a claim (058.D5).
DRCD = Suite(
    "report:zh:drcd_bpb",
    (DRCD_BPB,),
    metric="bpb",
    about=(
        "DRCD's Traditional Chinese reading comprehension read by bits per byte of the gold "
        "answer, shown beside the Chinese report and never averaged in."
    ),
)
REPORT = Suite(
    "report",
    (REPORT_EN, MATHEMATICS_EN, REPORT_ZH, CODE_BPB, PALOMA, TW_TEXT, DRCD, GENQA, CEVAL.suite),
    scored=False,
    about=(
        "The tier for large models, baselines and release: English and Traditional Chinese "
        "accuracy macros, with text, code and generation scores shown beside them."
    ),
)

# `report` without the tasks a model must write text for: GSM8K, which is all of English
# mathematics, and GenQA. A Flock checkpoint keeps no key-value cache and can't be scored on them,
# so this is what it is scored on at 1B and up. Every part keeps its name and its docs, so a part
# compares with the same part of a `report` run; the whole has its own name, since a run under
# `report` holds those tasks (064.D1).
REPORT_NO_GENERATION = Suite(
    "report_no_generation",
    (REPORT_EN, REPORT_ZH, CODE_BPB, PALOMA, TW_TEXT, DRCD, CEVAL.suite),
    scored=False,
    about=(
        "The report tier without the tasks a model must write text for, for checkpoints that "
        "can't generate yet; each part compares with the same part of report."
    ),
)
