"""Taiwan Traditional Chinese text published from 2026-04-01 on (theses are the exception), one source per register, scored as Paloma scores its sources, at the frozen v0 and at v1."""

from flock.eval.tasks.base import Dataset
from flock.eval.tasks.suite import Suite, source_suite

# Each source's domains, the distinct `subdomain` values of its `test` rows at the pinned
# revision, most documents first (stage file 026, 026.D6), as
# `flock/eval/scripts/source_census.py tw_text` prints them and checks them against the split. A
# domain under 100,000 OLMo 2 tokens in the sample is merged into `other`, and an `other` still
# under that size leaves the sample, as every one did at `v0` (029.D2). A source with one value
# lists it. `bbc_zh_trad` is converted from Simplified script, so it isn't here (026.D5).
SOURCES: dict[str, tuple[str, ...]] = {
    "judicial": ("地方", "高等"),
    "ly": ("院會紀錄", "委員會紀錄"),
    "gov_press": ("文化部", "行政院", "金管會", "農業部"),
    "cna": ("cna",),
    "pts": ("pts",),
    "ltn": ("ltn",),
    "cnyes": ("cnyes",),
    "twreporter": ("twreporter",),
    "ptt": (
        "Stock",
        "movie",
        "Tech_Job",
        "MobileComm",
        "WomenTalk",
        "Baseball",
        "Gossiping",
        "HatePolitics",
    ),
    "zhwiki": ("zhwiki",),
    "theses": ("NYCU", "NTNU"),
}

# The domains of `tw-text-v1` at its pinned revision: the distinct `subdomain` values of its
# `test` rows, most documents first, then by name, as `source_census.py tw_text_v1` lists them.
# v1 draws its domains from each source's own metadata (a news section, a court and case type, a
# field of study) and samples them equally, so an `other` that clears the floor is a domain of
# its own (stage file 038, 038.D2).
SOURCES_V1: dict[str, tuple[str, ...]] = {
    "judicial": (
        "地方民事",
        "最高民事",
        "最高家事",
        "行政",
        "最高刑事",
        "other",
        "地方刑事",
        "高等民事",
        "高等刑事",
    ),
    "ly": ("質詢", "院會紀錄", "委員會紀錄"),
    "gov_press": ("文化部", "行政院", "金管會", "農業部"),
    "cna": ("地方", "other", "國際", "政治", "產經", "生活", "社會", "運動", "兩岸"),
    "pts": ("生活", "全球", "社會", "地方", "政治", "文教科技", "other", "產經"),
    "ltn": ("other", "生活", "政治", "社會", "最新消息", "健康", "國際"),
    "cnyes": ("announcement", "other", "wd_stock", "tw_stock", "bc"),
    "twreporter": ("twreporter",),
    "ptt": (
        "WomenTalk",
        "MobileComm",
        "Gossiping",
        "Tech_Job",
        "Baseball",
        "movie",
        "Stock",
        "HatePolitics",
    ),
    "zhwiki": ("zhwiki",),
    "theses": ("理學", "醫護", "人文社會", "商管", "工程", "教育", "藝術設計", "other"),
}

# Each source's sentence, the same at both revisions: its register and what it is, as
# `docs/source/evals/tw-text.md` lists them.
ABOUT: dict[str, str] = {
    "judicial": (
        "Taiwan text, formal: court judgments, in Traditional Chinese, read by bits per byte of "
        "whole documents."
    ),
    "ly": (
        "Taiwan text, formal: Legislative Yuan records, in Traditional Chinese, read by bits per "
        "byte of whole documents."
    ),
    "gov_press": (
        "Taiwan text, formal: Executive Yuan and ministry press releases, in Traditional Chinese, "
        "read by bits per byte of whole documents."
    ),
    "cna": (
        "Taiwan text, news: Central News Agency articles, in Traditional Chinese, read by bits per "
        "byte of whole documents."
    ),
    "pts": (
        "Taiwan text, news: Public Television Service articles, in Traditional Chinese, read by "
        "bits per byte of whole documents."
    ),
    "ltn": (
        "Taiwan text, news: Liberty Times articles, in Traditional Chinese, read by bits per byte "
        "of whole documents."
    ),
    "cnyes": (
        "Taiwan text, news: finance articles from Anue (鉅亨網), in Traditional Chinese, read by "
        "bits per byte of whole documents."
    ),
    "twreporter": (
        "Taiwan text, news: long-form reporting from The Reporter, in Traditional Chinese, read by "
        "bits per byte of whole documents."
    ),
    "ptt": (
        "Taiwan text, forum: posts on PTT boards, in Traditional Chinese, read by bits per byte of "
        "whole documents."
    ),
    "zhwiki": (
        "Taiwan text, encyclopedic: zh-Wikipedia pages new in the set's window, in Traditional "
        "Chinese, read by bits per byte of whole documents."
    ),
    "theses": (
        "Taiwan text, academic: full texts of master's and doctoral theses, not held out in time, "
        "in Traditional Chinese, read by bits per byte."
    ),
}


def tw_text_suite(
    name: str,
    repo: str,
    revision: str,
    sources: dict[str, tuple[str, ...]],
    *,
    private: bool,
    about: str,
    sources_about: dict[str, str],
) -> Suite:
    """
    Returns a revision of the Taiwan text set as a suite of its sources, each a `source_suite` of its domains in the `test` split.

    Every task keeps `PerplexityTask`'s window of 2048 tokens, Paloma's, which every compared model has (026.D4). The suite's score is the unweighted mean of its sources (026.D3), where `paloma`'s is the mean of all its domains. Each revision is its own suite under its own name, so a number never mixes two revisions' documents (038.D1).

    Args:
        name (`str`):
            The suite's name, and the prefix of every name in it.
        repo (`str`):
            The dataset repository of the revision.
        revision (`str`):
            The pinned commit of `repo`.
        sources (`dict[str, tuple[str, ...]]`):
            Each source's domains at that revision.
        private (`bool`):
            Whether the dataset needs a member's token.
        about (`str`):
            The suite's plain sentence.
        sources_about (`dict[str, str]`):
            Each source's plain sentence, passed to its `source_suite`.
    """
    return Suite(
        name,
        tuple(
            source_suite(
                name,
                Dataset(repo=repo, revision=revision, subset=source, split="test", private=private),
                domains,
                about=sources_about[source],
            )
            for source, domains in sources.items()
        ),
        metric="bits_per_byte",
        about=about,
    )


TW_TEXT = tw_text_suite(
    "tw_text",
    "cerulean-works/tw-text-v0",
    "1786e787a4ab786d1ed021994007ef3c9590e497",
    SOURCES,
    private=True,
    about=(
        "Taiwan Traditional Chinese text newer than the compared models' data, frozen original "
        "revision, the mean bits per byte of its sources, for decide and report."
    ),
    sources_about=ABOUT,
)
TW_TEXT_V1 = tw_text_suite(
    "tw_text_v1",
    "cerulean-works/tw-text-v1",
    "b60d46e622d3c9ce7f022831004aab0bef91b32d",
    SOURCES_V1,
    private=True,
    about=(
        "The newer revision of the Taiwan text set, with domains from each source's metadata "
        "sampled equally, the mean bits per byte of its sources."
    ),
    sources_about=ABOUT,
)
