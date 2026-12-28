"""Traditional Chinese and English web text by topic, one task per topic of WebOrganizer's taxonomy, scored as Paloma scores a source's domains."""

from flock.eval.tasks.base import Dataset
from flock.eval.tasks.suite import Suite, source_suite

# WebOrganizer's 24 topics (Wettig et al., 2025, sec. 2.1) without Adult, in its order, as the
# `subdomain` each row carries. One list for both languages, so a topic means the same in each.
TOPICS = (
    "art_and_design",
    "crime_and_law",
    "education_and_jobs",
    "entertainment",
    "fashion_and_beauty",
    "finance_and_business",
    "food_and_dining",
    "games",
    "hardware",
    "health",
    "history",
    "home_and_hobbies",
    "industrial",
    "literature",
    "politics",
    "religion",
    "science_and_technology",
    "social_life",
    "software",
    "software_development",
    "sports_and_fitness",
    "transportation",
    "travel",
)

# The topics with at least 1,000,000 bytes of text dated 2026-12-01 to 2026-12-23, in `TOPICS`'
# order. The others hold too little text, or one site above half of it, to fill the target with
# at least three sites. 1,000,000 bytes has no precedent: Paloma's floor of 1M tokens per source
# (Magnusson et al., 2023, App. on subsampling) is about 3.3 MB of text, which 4 topics reach
# in December 2026's first 23 days.
TW_TOPICS_2026_12A = (
    "crime_and_law",
    "education_and_jobs",
    "entertainment",
    "finance_and_business",
    "food_and_dining",
    "health",
    "home_and_hobbies",
    "industrial",
    "politics",
    "science_and_technology",
    "social_life",
    "software",
    "sports_and_fitness",
    "transportation",
    "travel",
)

# Each set is its own source under its own name, so a number never mixes two sets' documents.
TW_TOPICS = source_suite(
    "tw_topics",
    Dataset(
        repo="cerulean-works/tw-topics",
        revision="a5c897ffb756f262d552a46fbd42016eb429a686",
        subset="2026-12a",
        split="test",
        private=True,
    ),
    TW_TOPICS_2026_12A,
    about=(
        "Traditional Chinese web text by topic: Taiwanese sites' pages dated 2026-12-01 to "
        "2026-12-23, read by bits per byte."
    ),
)
EN_TOPICS = source_suite(
    "en_topics",
    Dataset(
        repo="cerulean-works/en-topics",
        revision="554c0c5c87085e8c64a1ad10f83838e3fb55cd67",
        subset="v1",
        split="test",
        private=True,
    ),
    TOPICS,
    about=(
        "English web text by topic: FineWeb's CC-MAIN-2025-26 pages that FineWeb-Edu drops, "
        "read by bits per byte."
    ),
)

# The topics whose bits per byte separate two 200M or 400M runs beyond seed noise as well as
# decide's median read does, by the signal-to-noise ratio of Heineman et al. (2025) over the
# banked proxy runs, at 200M and at 400M. English's Industrial falls short at 400M; every
# Traditional Chinese topic of `2026-12a` passes.
EN_TOPICS_PASSING = tuple(topic for topic in TOPICS if topic != "industrial")
TW_TOPICS_PASSING = TW_TOPICS_2026_12A

# The extension of decide by topic: each passing topic read alone, as decide reads its items.
TOPICS_BY_TOPIC = Suite(
    "topics",
    tuple(
        Suite(f"topics:{task.name}", (task,), metric="bits_per_byte", about=task.about)
        for suite, topics, passing in (
            (EN_TOPICS, TOPICS, EN_TOPICS_PASSING),
            (TW_TOPICS, TW_TOPICS_2026_12A, TW_TOPICS_PASSING),
        )
        for task, topic in zip(suite.tasks, topics, strict=True)
        if topic in passing
    ),
    scored=False,
    about=(
        "Decide by topic: English and Traditional Chinese web text read one topic at a time, "
        "each named against each rival to choose a proxy run, never averaged."
    ),
)
