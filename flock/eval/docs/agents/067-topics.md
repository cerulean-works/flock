# 067: BPB by topic, `tw_topics` and `en_topics`

| | |
| --- | --- |
| Status | in review |
| Date | 2026-12-22 |
| Builds on | [026](026-tw-text.md) (`source_suite`, Paloma-style sources) and [034](034-hub-copies.md) (staged hub copies under `$FLOCK_EVAL_HUB`) |
| Keeps | every existing task, suite, definition and task hash |
| Result | suites `tw_topics:dry-2026-12` (12 topics) and `en_topics:v0` (23 topics), private, in no named suite |

## 1. Goal

A data arm's mean BPB on web text says whether it helps, not where. Scoring the same text split by topic shows which topics an arm gains or loses on, so a mixture change can be read topic by topic in both languages. This stage scores web text by topic as Paloma scores a source's domains, one task per topic, so the per-topic signal over seed noise can be measured before any topic set joins a headline.

**Out of scope:** any named suite or headline, a frozen month of Traditional Chinese text, code text by language, and any change to `source_suite`, `PerplexityTask` or a metric.

---

## 2. Design decisions

### 067.D1. One topic list for both languages

The topics are WebOrganizer's 24 (Wettig et al., 2025, sec. 2.1) without Adult, in its order, written as the `subdomain` slug every row carries. Both languages take their labels from one classifier and one list, so `health` means the same in each and a topic's two rows line up in a table.

### 067.D2. A set is a source, and a topic is a domain

Each set is one configuration of its own repository, scored by `source_suite`: a topic is the task `<benchmark>_<set>__<topic>` and the set is the unweighted mean of its topics' `bits_per_byte` (026.D3). A later month of the same text is a new configuration and so a new suite, so a number always names the documents it came from (038.D1).

### 067.D3. Byte targets, and only full topics

Every topic holds about the same bytes, so topics weigh alike in the mean and their noise is comparable. English holds 3,300,000 UTF-8 bytes per topic (within 5%), Paloma's floor of 1M tokens per source (Magnusson et al., 2023, appendix on subsampling) in bytes. Traditional Chinese holds 1,000,000 bytes per topic, which has no precedent: only 4 of 23 topics reach 3.3 MB of one month of Traditional Chinese web text, and 12 reach 1 MB. The smaller target is judged by its own per-document noise, measured before any decision rests on it. A topic is sampled from at least 3 sites, no site above half of it and no document above 5% of the target. A topic that cannot fill its target under those caps is left out of its suite and not scored on a partial sample, so `tw_topics:dry-2026-12` lists 12 topics and `en_topics:v0` all 23.

### 067.D4. Private and staged

Both datasets are crawled web text and are marked `private` (outside the task hash). The `dry-2026-12` revision is a staged copy under `$FLOCK_EVAL_HUB` only, at the SHA-1 of its rows; it exists to measure signal before a frozen month is written to the hub. Without a staged copy its tasks cannot load, and `hub_mirror.py` and `flock eval hub pull` cannot read either pin, since neither revision is a commit on the Hugging Face Hub. These tasks therefore merge only once both sets are written privately to a hub. That copy takes a configuration of its own, and so a suite name of its own, so a pin never moves and numbers scored on the staged copy keep their meaning.

---

## 3. Plan

1. Topic list, the two suites and their registration, tests and snapshot in one change.
2. Stage both sets under one root; record the revisions.
3. Score the suites on banked data arms and measure per-topic signal over seed noise before either joins anything.

---

## 4. How it was actually built

- **Revisions.** `cerulean-works/tw-topics` `dry-2026-12` at `89377214766b6f064fa95dd17fa183e3e14a46c3` (12 topics), `cerulean-works/en-topics` `v0` at `423e26c5756ca886589158b6a1c219c5c6a592d1` (23 topics), each the SHA-1 of its staged rows.
- **Short Traditional Chinese topics.** Nine hold too little text (Art & Design, Fashion & Beauty, Games, Hardware, History, Home & Hobbies, Literature, Religion, Software Development), and two are held back by one site above half of the topic (Social Life, Sports & Fitness).
- **Topic labels.** The listed slugs equal the distinct `subdomain` values of each staged split: 12 in `dry-2026-12` (4,449 rows) and 23 in `v0` (23,747 rows), so no row is dropped and no topic is empty.
- **Locks.** The snapshot adds 35 tasks and 2 suites and changes no existing entry.
- **Tests.** Both suites are registered, one private `test`-split task per topic in the list's order, no task is in another suite, and each topic counts once in its suite's mean. No test reads either dataset.
