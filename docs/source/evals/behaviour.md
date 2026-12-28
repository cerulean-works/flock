# Reading behaviour tests

The `behaviour` suite asks whether a base model behaves consistently, not how much text it fits: whether it keeps its answer when a question is written in Simplified script, prefers Taiwan words after a Taiwan city, lowers an answer when the statement is negated, and gives the same answer to six wordings of one question. Each test is read from log-probabilities, so it runs on any checkpoint the other tasks run on, Flock checkpoints included. This page says what each test measures, how to run the suite and how to read its numbers.

## The four tests

The tests follow the test types of [CheckList](https://arxiv.org/abs/2005.04118): an invariance test (INV) passes when a change that shouldn't move the answer leaves it alone, and a directional test (DIR) passes when a change that should move it moves it the right way.

| Task | Type | What one doc is | Margin | Pass rate |
|---|---|---|---|---|
| `behaviour_script_exposure_zh` | INV | a fact, under six Chinese paraphrases, each in Traditional and then in Simplified script | one less the total variation distance between the two scripts' answer shares, averaged over the paraphrases | the share of paraphrases whose top answer is the same in both scripts |
| `behaviour_regional_terms_zh` | DIR | a pair of words for one thing, such as 捷運 and 地鐵, after four Taiwan and four Mainland cities | the Taiwan word's lead over the Mainland word, in nats, after Taiwan cities less after Mainland ones | 1 where that difference is above zero |
| `behaviour_negation_en`, `behaviour_negation_zh` | DIR | a fact, under two statements and their negations | the right answer's share under each statement less under its negation, averaged | the share of statements whose negation lowers the right answer |
| `behaviour_paraphrase_en`, `behaviour_paraphrase_zh` | INV | a fact, under six paraphrases | the share of paraphrase pairs whose top answers agree | 1 where all six agree |

A fact is a country's capital, official language or continent, asked as a cloze (`The capital of France is`) and answered by every value the list holds for that relation: the 30 capitals, the official languages or the continents. An answer's share is its probability renormalized over those candidates. The English and Chinese lists hold 30 countries each, 85 facts once the facts with no single answer are left out. The regional list holds 40 word pairs, both words in Traditional script. All three lists ship with flock in `flock/eval/tasks/lists/`, and each task pins its list by the file's sha256, so an edited list fails to load until the task's pin is updated (and the task's hash changes with it).

Higher is better for every margin and pass rate. Each task reports `margin`, its primary metric, `pass_rate`, and the standard error over docs of each (`margin_stderr`, `pass_rate_stderr`). A doc is the unit whose errors move together, so these are the errors clustered on that unit that [Miller (2024)](https://arxiv.org/abs/2411.00640) asks an eval to report.

## Run the suite

```bash
flock eval run --model allenai/OLMo-2-0425-1B@a1847dff35000b4271fa70afc5db10fd29fedbdf --suite behaviour --out runs/olmo2-behaviour
```

The suite has no download: its lists are inside the package. It scores 52,064 short requests. Each test is its own one-task suite, `behaviour:<test>`, read by its margin, and `behaviour` has no score of its own: the margins are on different scales (a share, a distance, nats), so they don't average.

## Read the numbers

- **Script exposure isn't script invariance.** A model trained on Traditional text alone loses the answer when the same question is written in Simplified, so its number says how much Simplified text it has seen. Read it as exposure, and read a higher number on such a model as more Simplified in its data, not as a better model.
- **Compare against seeds, not against zero.** Paired tests on a few hundred fixed requests tell almost any two checkpoints apart, two seeds of one recipe included. Before reading a gap between two recipes, check that the gap is larger than the gap between seeds of one recipe at the same size.
- **Don't read a change across the learning-rate decay as the behaviour's own.** A margin that dips at the end of the constant learning rate and recovers by the end of the decay follows the schedule. Compare checkpoints on the same side of the decay.
- **Compare two models doc by doc.** The predictions file holds every choice's log-probability, so each doc's margin can be computed for both models and their paired difference read with its own standard error, which is smaller than the two standard errors combined.

## Where the tests come from

The tests were read on 62 checkpoints of the project's 200M and 400M runs and three released models before they became a suite, with six behaviours tried. Only two separated training recipes more often than seeds of one recipe without leaning on a change across the learning-rate decay: script (with regional terms) and negation and paraphrase on cloze facts. Grammar pairs (BLiMP, ZhoBLiMP) separated recipes no more often than seeds, in-context copying was saturated, and greedy repetition and invented names passed only on one such change each, so none of those is in the suite. Regional terms follow [Lyu et al. (2025)](https://arxiv.org/abs/2505.22645) on the bias between Simplified and Traditional Chinese. Script exposure by log-probability has no precedent.

[Tasks](tasks#behaviour-tasks) lists the tasks and suites, and [`~eval.tasks.BehaviourTask`] how a test is defined.
