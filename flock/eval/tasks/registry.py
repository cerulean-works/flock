"""Every task and suite `flock eval` can run, by name."""

from flock.eval.tasks.arc import ARC_EASY
from flock.eval.tasks.base_easy import BASE_EASY
from flock.eval.tasks.behaviour import BEHAVIOUR
from flock.eval.tasks.belebele import BELEBELE_ZHO_HANT
from flock.eval.tasks.decide import DECIDE
from flock.eval.tasks.drcd import DRCD_BPB
from flock.eval.tasks.fineweb import FINEWEB
from flock.eval.tasks.fineweb_edu import FINEWEB_EDU
from flock.eval.tasks.genqa import GENQA
from flock.eval.tasks.gsm8k import GSM8K, GSM8K_BPB
from flock.eval.tasks.heldout import HELDOUT
from flock.eval.tasks.minerva_math import MINERVA_MATH_GENERATION
from flock.eval.tasks.paloma import PALOMA
from flock.eval.tasks.report import REPORT, REPORT_NO_GENERATION
from flock.eval.tasks.suite import Suite, Task, by_name
from flock.eval.tasks.tc_edu import TC_EDU_ALL, TC_EDU_MANYSHOT_TASKS
from flock.eval.tasks.tmmluplus import TMMLUPLUS_ALL
from flock.eval.tasks.topics import EN_TOPICS, TOPICS_BY_TOPIC, TW_TOPICS
from flock.eval.tasks.tw_mock_exams import TW_MOCK_EXAMS_ALL
from flock.eval.tasks.tw_text import TW_TEXT, TW_TEXT_V1
from flock.eval.tasks.zh_cn import CEVAL_ALL, CMMLU_ALL, ZH_CN, ZH_CN_BPB
from flock.eval.tasks.zh_tw import ZH_TW, ZH_TW_BPB

SUITES: dict[str, Suite] = by_name(
    (
        *BASE_EASY.suites,
        *TMMLUPLUS_ALL.suites,
        *TW_MOCK_EXAMS_ALL.suites,
        *TC_EDU_ALL.suites,
        *ZH_TW.suites,
        *ZH_TW_BPB.suites,
        *CEVAL_ALL.suites,
        *CMMLU_ALL.suites,
        *ZH_CN.suites,
        *ZH_CN_BPB.suites,
        *PALOMA.suites,
        *FINEWEB.suites,
        *TW_TEXT.suites,
        *TW_TEXT_V1.suites,
        TW_TOPICS,
        EN_TOPICS,
        *TOPICS_BY_TOPIC.suites,
        GENQA,
        MINERVA_MATH_GENERATION,
        *HELDOUT.suites,
        *DECIDE.suites,
        *REPORT.suites,
        REPORT_NO_GENERATION,
        *BEHAVIOUR.suites,
    )
)

# Every task in a suite is registered, so `--task` runs what `--suite` does.
TASKS: dict[str, Task] = by_name(
    (
        ARC_EASY,
        *BASE_EASY.tasks,
        *TMMLUPLUS_ALL.tasks,
        *TW_MOCK_EXAMS_ALL.tasks,
        *TC_EDU_ALL.tasks,
        *TC_EDU_MANYSHOT_TASKS,
        DRCD_BPB,
        GSM8K_BPB,
        GSM8K,
        *GENQA.tasks,
        *MINERVA_MATH_GENERATION.tasks,
        *HELDOUT.tasks,
        BELEBELE_ZHO_HANT,
        *CEVAL_ALL.tasks,
        *CMMLU_ALL.tasks,
        *PALOMA.tasks,
        FINEWEB_EDU,
        *FINEWEB.tasks,
        *TW_TEXT.tasks,
        *TW_TEXT_V1.tasks,
        *BEHAVIOUR.tasks,
        *TW_TOPICS.tasks,
        *EN_TOPICS.tasks,
    )
)
