# 074: a logged run carries its outcomes, so a first comparison reads no predictions

| | |
| --- | --- |
| Status | built |
| Date | 2026-12-28 |
| Builds on | [071](071-behaviour-tests.md) and the stages before it (the results schema), the tracker run's files and their `private/` folder, `flock eval diff` and `flock eval items` |
| Keeps | every task, prompt, hash and score; `results.json`, the predictions files and their schema version; the answers of both comparisons, byte for byte |
| Result | `outcomes.json` and `private/outcomes.json` on every newly logged run; the dashboard's diff and suite squares read them when both runs have them |

The decision numbers are provisional: `074.D1` to `074.D5` take the next free global numbers after every stage merged before it.

## 1. Goal

Comparing two runs in the dashboard read and parsed every accuracy task's predictions of both, hundreds of megabytes for a full suite, to use a few bytes of each row: the doc's id, whether it was right, and the margin between the gold choice and the best wrong one. A logged run now has those in one small file.

**Out of scope:** the list of docs and the opened doc, which show text and read one task's predictions; any change to scores, prompts or the predictions files.

---

## 2. Design decisions

### 074.D1. The file is made when a run is logged, and exists only on the run

`log_to_tracker` is the one place a live run, `flock eval log` and the `nest` workflow all pass through, so it writes the file, from the predictions it is about to upload. The run's folder doesn't get one: a reader there has the predictions on its own disk, and a second copy of the outcomes could disagree with them.

### 074.D2. Private tasks have a file of their own

A doc's id and outcome can say what a private dataset holds, so tasks on private datasets go in `private/outcomes.json`, which the tracker shows to the organization's members only, as it does their predictions. A reader takes a task's entry only from the file its dataset's privacy puts it in, so a private task's entry uploaded in the public file reaches nobody.

### 074.D3. The file has a schema version of its own

No field of `results.json` or of a prediction row changes, so the results schema stays as it is. The outcomes file opens with its own `schema_version`, 1, as an `ItemDiff` does. It moves when the file's layout or the margin's definition changes, and a reader takes any other version for no file.

### 074.D4. Any doubt means the predictions

An entry is used only if it fits the run: the task's hash, metric, number of docs and accuracy, one well-formed entry per doc with no id repeated, and the size of the predictions file it was made from. Both runs' entries must also list the same docs, and for the squares the same text, which each entry states as a hash of the text. Otherwise that task is read from the predictions, which also say what is wrong. So the file can't cause a refusal, and every existing refusal reads as before. A task whose predictions `items` refuses gets no entry.

The size catches predictions uploaded over a run's own, but not a replacement of exactly the same size. Hashing them would mean reading them, which is what the file avoids. For the same reason a made-up entry with the right totals is believed. Only someone who can write to the run can upload one, and they can upload made-up predictions too.

The app reads the files outside a comparison's budget of bytes and lookups, so having them never refuses a pair. Making them never fails a log either: it warns, and the run has none.

### 074.D5. Only a reader that lists the run's files uses it

The size needs the run's file listing. `WrittenResults` takes an optional `sizes` for it, which the app gives and the CLI doesn't, so `flock eval diff` reads predictions as before.

---

## 3. How it was built

`flock/eval/outcomes.py` holds the format and its reader, free of torch, since the app imports it. `flock/eval/tracking.py` holds the writer, `outcome_files`, which takes any `WrittenResults` with `sizes`, a tracker run's too. The margin moved from the app into `flock/eval/items.py`, so the writer and the list of docs share one definition.

Tests compare the diff and the cells' margins with the predictions' own, damage an entry in each way it is checked for, and compare both routes' answers byte for byte for a member and an outsider.
