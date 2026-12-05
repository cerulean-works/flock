"""OLMES's `olmo3:heldout`, OLMo 3's 4 held-out benchmarks (2512.13961), which it reports and makes no development decision on. Each is scored as there, on its own scale, so the group has no score of its own. Training never validates on them."""

from flock.eval.tasks.bbh import BBH
from flock.eval.tasks.deepmind_math import DEEPMIND_MATH
from flock.eval.tasks.lbpp import LBPP_SUITE
from flock.eval.tasks.mmlu_pro import MMLU_PRO
from flock.eval.tasks.suite import Suite

HELDOUT = Suite("heldout", (BBH, MMLU_PRO, DEEPMIND_MATH, LBPP_SUITE), scored=False)
