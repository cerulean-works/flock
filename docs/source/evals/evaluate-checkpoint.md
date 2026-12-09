# Evaluate a training checkpoint in memory

Score a model that your training code already holds, without saving and reloading its weights.

> [!TIP]
> For a row on a leaderboard, you need none of this: tag the run and each checkpoint it saves is scored in full ([Get your run on the leaderboard](leaderboard)). Use this page to plot a few tasks on the training run itself while it trains.

## Before you start

Your training process must hold a causal language model and tokenizer compatible with `ScoringModel`. The names `model`, `tokenizer`, `run` and `step` below refer to your existing training objects and step counter. Set aside enough memory for evaluation batches.

## Score and log a checkpoint

1. At an evaluation point in your loop, wrap the model:

   ```python
   from flock.eval.model import ScoringModel
   from flock.eval.run import score_task
   from flock.eval.tasks import TASKS

   scorer = ScoringModel(model, tokenizer, name=f"llm-pretrain@step-{step}")
   ```

   A Flock model, such as `Olmo2`, takes a batch rather than the arguments of a transformers model. Wrap it in `FlockCausalLM` first, with the tokenizer its config names:

   ```python
   from flock.eval.model import FlockCausalLM

   scorer = ScoringModel(
       FlockCausalLM(model), model.get_hf_tokenizer(), name=f"llm-pretrain@step-{step}"
   )
   ```

2. Score a registered task:

   ```python
   result = score_task(scorer, TASKS["arc_easy"])
   print(result.metrics["bpb"])
   ```

3. If the training run logs through wandb, attach metrics to that run's step:

   ```python
   run.log({f"arc_easy/{name}": value for name, value in result.metrics.items()}, step=step)
   ```

4. Check the printed metric and the training run's dashboard. Continue training after scoring returns.

Scoring disables gradients, then restores the modules' previous training modes and PyTorch's SDPA kernel choice, which it pins while it scores on CUDA. It uses the model's existing device and dtype. Keep evaluation settings consistent between checkpoints. See [Scoring](scoring) and the [Python API](python-api) for batching and model-state behavior.

`score_task` loads the task's docs and tokenizes them at every call. To score the same task at many steps, call [`~eval.run.prepare_task`] once at startup and [`~eval.run.score_prepared`] at each step instead. The result is the same, and only the forward passes repeat. Keep the tokenizer object you prepared with: a `ScoringModel` built around another one is refused. [Scoring the FineWeb-Edu dev set](fineweb-edu#log-evalloss-while-training) shows the pattern.

To score suites from the same results, pass the suites, each after the suites it holds (a `Suite`'s `suites`), and the task results to [`~eval.run.score_suites`]. It gives the scores and hashes `flock eval` would. The [Trainer](../training/trainer#validate-during-training) does this for you.

`score_task` returns metrics in memory: a mean over docs for a multiple-choice metric, and a ratio of sums over all docs for a perplexity task's metrics (see [Metrics](metrics#perplexity)). With `out`, it writes predictions only, not `results.json`; give each checkpoint its own output path. See [Results](results).
