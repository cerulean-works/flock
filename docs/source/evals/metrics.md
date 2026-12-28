# Metrics

Every multiple-choice task reports the metrics of [OLMES](https://arxiv.org/abs/2406.08446) (sec. 3.3) and the bits per byte of [OLMo 3](https://arxiv.org/abs/2512.13961) (sec. 3.3.2). [`~eval.metrics.multiple_choice`] below lists each metric and how it scores a choice.

A gold-only task, such as math, code or LAMBADA, has one choice per doc, so it reports `bpb` and, when it asks for it, `acc_greedy`: whether greedy decoding would produce the gold text. A multiple-choice task refuses `acc_greedy`, since greedy match compares no choices.

`bpb` doesn't depend on the tokenizer, which makes it the fairest comparison between models with different vocabularies. Lower is better.

## Perplexity

A [`~eval.tasks.PerplexityTask`] reports three metrics, each a ratio of sums over all of the task's docs, not a mean over docs, so a long doc counts by its length. Lower is better for all three.

| Metric | Formula |
|---|---|
| `bits_per_byte` | the summed log-probability of all docs, negated and divided by their total UTF-8 bytes, in base 2 (Paloma, App. B) |
| `loss_per_token` | the summed log-probability of all docs, negated and divided by their total tokens, in nats: the token-averaged cross-entropy a trainer reports as its loss |
| `perplexity` | `exp(loss_per_token)`, or infinity if that overflows a float (above about 709.78 nats), which `results.json` writes as `null` |

Every token is predicted exactly once (see [Scoring behavior](scoring#scoring-a-whole-text)), so the token count is the docs' own token count, without the prefix token. `loss_per_token` and `perplexity` depend on the tokenizer, so they compare models only when the models share one. `bits_per_byte` doesn't. The task's `primary_metric` says which one to read first: `bits_per_byte` for Paloma, `perplexity` for `fineweb_edu` and the `fineweb` members. The `fineweb` suite still averages their `bits_per_byte`: see [Suites](tasks#suites). Multiple-choice `bpb` is a mean over docs, which is why it has a different name and never shares a suite with `bits_per_byte`.

## Generation

A [`~eval.tasks.GenerativeTask`] decodes each doc's prompt one or more times and grades each continuation against the doc's reference answers. It reports its primary metric, `pass_at_1` or `f1`, and that metric's standard error. Higher is better for both.

| Metric | Formula |
|---|---|
| `pass_at_1` | the mean over docs of each doc's share of right samples, the unbiased pass@1 estimate (Chen et al. 2021), as OLMES's `PassAtK` |
| `f1` | the mean over docs of each doc's mean sample score, the F1 its grader gives against the best of its references |
| `pass_at_1_stderr` and `f1_stderr` | the standard error of that mean over docs: the docs' sample standard deviation over the square root of their count. It holds both the sampling noise in each doc's share, which more samples per doc shrink, and the docs' real differences, which they don't |

The standard error describes one model's score. Two models scored on the same docs are better compared doc by doc: take each doc's difference in `pass_at_1` from the predictions files, and its mean's standard error. That is smaller than the root of the two standard errors' squares summed whenever the models find the same docs hard. Small models score near zero on GSM8K, so compare them on `gsm8k_bpb` instead.

Sampling is reproducible on one machine. Each sample's random draws come from a seed made of the task's name and sampling settings, the doc's id and prompt, and the sample's index, so they don't depend on the batch, its order, the batch size or the other docs scored: a run with `--limit` writes the full run's samples for its docs. Across GPUs or batch sizes, BF16 logits round differently, and a continuation can change at a near-tie.

## Behaviour

A [`~eval.tasks.BehaviourTask`] reads each doc's grid of choices with its own measure, which gives each doc a margin and a pass rate. It reports `margin`, `pass_rate` and the standard error over docs of each, `margin_stderr` and `pass_rate_stderr`, computed as a generative task's are. Higher is better for both. Each test's margin has its own unit, listed in [Reading behaviour tests](behaviour#the-four-tests), so two tests' margins never average.

## Functions

[[autodoc]] eval.metrics.multiple_choice

[[autodoc]] eval.metrics.accuracy

[[autodoc]] eval.metrics.bits_per_byte

[[autodoc]] eval.metrics.pass_at_k

[[autodoc]] eval.metrics.ChoiceScores
