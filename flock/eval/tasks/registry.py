"""Every task and suite `flock eval` can run, by name."""

from flock.eval.tasks.arc import ARC_EASY
from flock.eval.tasks.base_easy import BASE_EASY
from flock.eval.tasks.belebele import BELEBELE_ZHO_HANT
from flock.eval.tasks.drcd import DRCD_BPB
from flock.eval.tasks.fineweb import FINEWEB
from flock.eval.tasks.fineweb_edu import FINEWEB_EDU
from flock.eval.tasks.options_shown import (
    MMLU_MC,
    MMLU_MC_TEXT,
    SHOWN_TASKS,
    TMMLUPLUS_MC,
    TMMLUPLUS_MC_TEXT,
)
from flock.eval.tasks.paloma import PALOMA
from flock.eval.tasks.suite import Suite, Task, by_name
from flock.eval.tasks.tc_edu import TC_EDU_ALL, TC_EDU_MANYSHOT_TASKS
from flock.eval.tasks.tmmluplus import TMMLUPLUS_ALL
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
        *MMLU_MC.suites,
        *MMLU_MC_TEXT.suites,
        *TMMLUPLUS_MC.suites,
        *TMMLUPLUS_MC_TEXT.suites,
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
        *CEVAL_ALL.tasks,
        *CMMLU_ALL.tasks,
        *PALOMA.tasks,
        FINEWEB_EDU,
        *FINEWEB.tasks,
        *TW_TEXT.tasks,
        *TW_TEXT_V1.tasks,
        BELEBELE_ZHO_HANT,
        *MMLU_MC.tasks,
        *MMLU_MC_TEXT.tasks,
        *TMMLUPLUS_MC.tasks,
        *TMMLUPLUS_MC_TEXT.tasks,
        *SHOWN_TASKS,
    )
)
