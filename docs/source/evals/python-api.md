# Python API

The entry points for running evaluations, and the model wrapper they score with. Task classes are in [Tasks](tasks), and result classes in [Results files](results).

## Running

[[autodoc]] eval.run.evaluate

[[autodoc]] eval.run.EvalConfig

[[autodoc]] eval.run.score_task

[[autodoc]] eval.run.prepare_task

[[autodoc]] eval.run.score_prepared

[[autodoc]] eval.run.score_suites

[[autodoc]] eval.run.shard_tasks

[[autodoc]] eval.run.merge_shards

[[autodoc]] eval.run.PreparedMultipleChoice

[[autodoc]] eval.run.PreparedPerplexity

[[autodoc]] eval.run.PreparedGenerative

## Scoring

[[autodoc]] eval.model.ScoringModel

[[autodoc]] eval.model.ModelRef

[[autodoc]] eval.model.folder_digest

[[autodoc]] eval.model.FlockCausalLM

[[autodoc]] eval.model.load_tokenizer

[[autodoc]] eval.tokenizer.SentencePieceTokenizer

[[autodoc]] eval.requests.Request

[[autodoc]] eval.requests.Scores

[[autodoc]] eval.requests.Generation

## Comparing

[[autodoc]] eval.compare.compare

[[autodoc]] eval.compare.Comparison

[[autodoc]] eval.compare.Breach

[[autodoc]] eval.diff.diff

[[autodoc]] eval.diff.ItemDiff

[[autodoc]] eval.diff.TaskDiff

[[autodoc]] eval.items.items

[[autodoc]] eval.items.Item

[[autodoc]] eval.items.Answer
