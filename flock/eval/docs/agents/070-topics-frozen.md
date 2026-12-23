# 070: frozen topic sets on the hub, and `topics`

| | |
| --- | --- |
| Status | in review |
| Date | 2026-12-23 |
| Builds on | [067](067-topics.md) (`tw_topics` and `en_topics`), [069](069-plain-descriptions.md) (`about`), and the `decide` tier's one-task suites |
| Keeps | every other task, suite, definition and task hash |
| Result | suites `tw_topics:2026-12a` (15 topics) and `en_topics:v1` (23 topics) pinned to private Hugging Face commits; the staged `tw_topics:dry-2026-12` and `en_topics:v0` removed; the unscored suite `topics`, one suite per passing topic |

## 1. Goal

067's sets were staged copies only: their revisions are SHA-1s of rows, so no one without the staged files can load them, and `hub_mirror.py` cannot copy them. This stage writes both sets privately to the Hugging Face Hub as new configurations, pins the suites to those commits, and makes the topics that separate proxy runs beyond seed noise readable as one tier extension.

**Out of scope:** any change to the topic list, the classifier, the byte targets or the caps; any headline or scored mean over topics.

---

## 2. Design decisions

### 070.D1. Frozen configurations, staged ones removed

Corrects 067.D4. Traditional Chinese is `2026-12a`: registry text dated 2026-12-01 to 2026-12-23, sampled as 067.D3 says. English is `v1`: the same rows as `v0` (the row SHA-1 of the hub copy equals `v0`'s pin), under a configuration of its own so `v0`'s pin never moves (067.D2). The staged suites `tw_topics:dry-2026-12` and `en_topics:v0` leave the registry, since no one can load them from a pin. Numbers scored on them keep their meaning through their results files, which name their pins.

### 070.D2. `topics` reads each passing topic alone

`topics` is unscored like `decide`: each member is a one-task suite `topics:<task>`, read run against run, never averaged. A topic joins when its bits per byte separates the banked 200M and 400M proxy runs at least as well as decide's median item, by signal-to-noise ratio over seed noise (Heineman et al., 2025), and above its own null, at both scales. English's Industrial does not, so `topics` holds 22 English topics. A topic that fails stays scored in its source suite and out of `topics`.

---

## 3. Plan

1. Write both sets privately to the Hub, one commit each, with a README; mirror them to the Flock hub.
2. Pin the suites, remove the staged ones, add `topics`; tests and snapshot.
3. Rescore the banked proxy runs on both suites, and keep in `topics` only the topics that pass.

---

## 4. How it was actually built

- **Revisions.** `cerulean-works/tw-topics` `2026-12a` at `a5c897ffb756f262d552a46fbd42016eb429a686` (5,521 rows, 15 topics, 14,948,117 bytes), `cerulean-works/en-topics` `v1` at `554c0c5c87085e8c64a1ad10f83838e3fb55cd67` (23,747 rows). Both repos are private.
- **Topics reached.** Fifteen Traditional Chinese topics fill 1,000,000 bytes: 067's twelve and Home & Hobbies, Social Life and Sports & Fitness. Six hold too little text (Art & Design, Games, Hardware, Literature, Religion, Software Development), and two are held back by one site above half of the topic (Fashion & Beauty, History).
