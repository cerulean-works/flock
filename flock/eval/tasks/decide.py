"""The suite a proxy run is chosen by: every item a BPB, so each has signal at 60M to 400M."""

from flock.eval.tasks.base_easy import CODE_BPB, MATH_BPB, QA_BPB
from flock.eval.tasks.belebele import BELEBELE_ZHO_HANT
from flock.eval.tasks.fineweb import FINEWEB_EN, FINEWEB_ZH_HANT
from flock.eval.tasks.gsm8k import GSM8K_BPB
from flock.eval.tasks.suite import Suite
from flock.eval.tasks.tc_edu import TC_EDU_CAP_BPB
from flock.eval.tasks.tw_text import TW_TEXT
from flock.eval.tasks.zh_tw import ZH_TW_BPB

# A decision names each item against each rival, never a mean of them, so the suite is unscored
# and every item is a suite of its own. A task decide reads alone gets a one-task suite that sets
# its metric: FineWeb's tasks rank by perplexity, which depends on the tokenizer, and Belebele by
# accuracy, so both are read here by their bits per byte (058.D1).
DECIDE = Suite(
    "decide",
    (
        QA_BPB,
        Suite("decide:fineweb_en", (FINEWEB_EN,), metric="bits_per_byte"),
        Suite("decide:fineweb_zh_hant", (FINEWEB_ZH_HANT,), metric="bits_per_byte"),
        TW_TEXT,
        Suite("decide:gsm8k_bpb", (GSM8K_BPB,), metric="bpb"),
        ZH_TW_BPB,
        TC_EDU_CAP_BPB,
        Suite("decide:belebele_zho_hant", (BELEBELE_ZHO_HANT,), metric="bpb"),
        MATH_BPB,
        CODE_BPB,
    ),
    scored=False,
)
