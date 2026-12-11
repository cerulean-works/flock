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
        Suite(
            "decide:fineweb_en",
            (FINEWEB_EN,),
            metric="bits_per_byte",
            about=(
                "FineWeb-Edu's English web text read by bits per byte, so proxies with different "
                "tokenizers compare on it when a proxy run is chosen."
            ),
        ),
        Suite(
            "decide:fineweb_zh_hant",
            (FINEWEB_ZH_HANT,),
            metric="bits_per_byte",
            about=(
                "FineWeb-2's Traditional Chinese web text read by bits per byte, so proxies with "
                "different tokenizers compare on it when a proxy run is chosen."
            ),
        ),
        TW_TEXT,
        Suite(
            "decide:gsm8k_bpb",
            (GSM8K_BPB,),
            metric="bpb",
            about=(
                "GSM8K's human-written math solutions read by bits per byte, so proxies compare on "
                "math while their accuracy has no signal yet."
            ),
        ),
        ZH_TW_BPB,
        TC_EDU_CAP_BPB,
        Suite(
            "decide:belebele_zho_hant",
            (BELEBELE_ZHO_HANT,),
            metric="bpb",
            about=(
                "Belebele's Traditional Chinese reading questions read by bits per byte of the gold "
                "answer, so proxies compare where accuracy sits near chance."
            ),
        ),
        MATH_BPB,
        CODE_BPB,
    ),
    scored=False,
    about=(
        "The proxy tier: bits-per-byte reads that have signal at proxy scale, each named against "
        "each rival to choose a proxy run, never averaged."
    ),
)
