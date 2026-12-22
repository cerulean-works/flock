"""Traditional Chinese and English web text by topic, one task per topic of WebOrganizer's taxonomy, scored as Paloma scores a source's domains."""

from flock.eval.tasks.base import Dataset
from flock.eval.tasks.suite import source_suite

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

# The topics that reach 1,000,000 bytes of December 2026 dry-run text, in `TOPICS`' order. The
# other 11 hold too little text, or one site above half of it, to fill the target with at least
# three sites. 1,000,000 bytes has no precedent: Paloma's floor of 1M tokens per source
# (Magnusson et al., 2023, App. on subsampling) is about 3.3 MB of text, which 4 topics reach.
TW_TOPICS_DRY_TOPICS = (
    "crime_and_law",
    "education_and_jobs",
    "entertainment",
    "finance_and_business",
    "food_and_dining",
    "health",
    "industrial",
    "politics",
    "science_and_technology",
    "software",
    "transportation",
    "travel",
)

# Each set is its own source under its own name, so a number never mixes two sets' documents.
TW_TOPICS_DRY = source_suite(
    "tw_topics",
    Dataset(
        repo="cerulean-works/tw-topics",
        revision="89377214766b6f064fa95dd17fa183e3e14a46c3",
        subset="dry-2026-12",
        split="test",
        private=True,
    ),
    TW_TOPICS_DRY_TOPICS,
)
EN_TOPICS = source_suite(
    "en_topics",
    Dataset(
        repo="cerulean-works/en-topics",
        revision="423e26c5756ca886589158b6a1c219c5c6a592d1",
        subset="v0",
        split="test",
        private=True,
    ),
    TOPICS,
)
