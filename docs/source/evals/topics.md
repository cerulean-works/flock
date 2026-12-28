# Scoring web text by topic

The `en_topics` and `tw_topics` suites score English and Traditional Chinese web text one topic at a time, so you can see which topics a data mix helps and which it hurts. Both are scored the way [Paloma](https://arxiv.org/abs/2312.10523) scores a source's domains: a task per topic, read by `bits_per_byte` in windows of 2048 tokens. This page says what each set holds, how to run it and how to read it.

## The two sets

| Suite | Dataset | Configuration | Revision | Topics | Bytes per topic |
|---|---|---|---|---|---|
| `en_topics:v1` | `cerulean-works/en-topics` | `v1` | `554c0c5c87085e8c64a1ad10f83838e3fb55cd67` | 23 | 3,300,000 |
| `tw_topics:2026-12a` | `cerulean-works/tw-topics` | `2026-12a` | `a5c897ffb756f262d552a46fbd42016eb429a686` | 15 | 1,000,000 |

Both sets are frozen, private and crawled web text, so you need a Hugging Face token of a Cerulean member in the environment. A later month is a new configuration and so a new suite name: a number always names the documents it came from.

The topics are WebOrganizer's 24 ([Wettig et al., 2025](https://arxiv.org/abs/2502.10341)) without Adult, the same list in both languages, so `health` means the same in each. One classifier labels every document. A topic's task is the suite's name with `_` for `:`, then `__` and the topic, for example `en_topics_v1__health` or `tw_topics_2026-12a__health`.

## What the sets hold

- **English** is FineWeb's dump CC-MAIN-2025-26, without every page that FineWeb-Edu keeps. Every topic holds 3,300,000 bytes, Paloma's floor of a million tokens in bytes.
- **Traditional Chinese** is pages from Taiwanese sites dated 2026-12-01 to 2026-12-23. Every topic holds 1,000,000 bytes. One month doesn't hold enough text for Paloma's floor on most topics.

In both sets a topic comes from at least 3 sites, and no site holds more than half of it. A document copied in a training pool is dropped. A topic that can't fill its bytes under those rules isn't in the set, so `tw_topics:2026-12a` has no task for Art & Design, Fashion & Beauty, Games, Hardware, History, Literature, Religion or Software Development.

## Run them

Score a proxy on every topic of both sets:

```bash
uv run flock eval run \
  --model flock:acme/proxy-400m@checkpoint-20000 \
  --suite en_topics:v1 \
  --suite tw_topics:2026-12a \
  --batch-tokens 16384 \
  --out results/proxy-400m-topics
```

To read only the topics that separate proxy runs beyond seed noise, run `topics` beside `decide` instead ([Read decide by topic](tiers#read-decide-by-topic-with-topics)).

## Read the numbers

Lower is better. Compare a topic with the same topic of another run, never with another topic: topics differ in how predictable their text is.

Each suite's own score is the unweighted mean of its topics. It moves with every topic at once, so read it only to check that a gain on some topics isn't a loss on all the others. `topics` has no mean at all.

<Tip>

A Traditional Chinese topic holds less text than an English one, so its number is noisier. `topics` holds a Traditional Chinese topic only if it still separates proxy runs beyond seed noise.

</Tip>
