# 051: the 會考 subjects of tc-edu as one suite

| | |
| --- | --- |
| Status | built |
| Date | 2026-11-29 |
| Builds on | [039](039-tc-edu.md) (the tc-edu tasks and suites, 039.D7), [012](012-task-snapshot.md) (the task snapshot) |
| Keeps | every task, request and task hash; every existing suite's members, metric and score except `tc_edu:all`, which gains the two new suites |
| Result | the suites `tc_edu:cap` and `tc_edu:cap:bpb`, the unweighted mean of five existing junior-high tc-edu tasks |

The decision numbers are provisional: `051.D1` to `051.D3` take the next free global numbers after every stage merged before it.

## 1. Goal

The Traditional Chinese report should measure the 會考 (CAP), Taiwan's junior-high exit exam, rather than the senior-high 學測. The mock exams hold no 會考 item: every one of their scored documents is a 學測, 指考 or 分科 mock. The closest items already scored are tc-edu's junior-high tests, and five of their subjects are the 會考's own: Chinese, English, mathematics, science and social studies. At 1B these five score 7 to 15 points above chance (pilot 0.371, Llama 3.2 1B 0.339, OLMo 2 1B 0.324, against 0.25). This stage names their mean so a run reports it in one number.

**Out of scope:** new exam data or real 會考 papers, any change to a task or its hash, and any change to `zh_tw` or `tw_mock_exams`.

---

## 2. Design decisions

### 051.D1. The suite is the five subjects the 會考 tests besides writing

The 會考 tests 國文, 英文, 數學, 自然 and 社會, plus a writing test that a likelihood scorer cannot score. `tc_edu:cap` holds `tc_edu_jh_chinese`, `_english`, `_math`, `_science` and `_social`, in tc-edu's subject order, and leaves out arts, health and PE, and integrative activities, which the 會考 does not test. There is no outside precedent for this choice: it follows the exam's own subjects.

### 051.D2. A plain mean under a new name, with a `bpb` twin

The score is the unweighted mean of the five, as `tc_edu` and `tc_edu:jh` are (039.D7), and as C-Eval and CMMLU report their subject means. A different set of members is a different suite, so it takes a new name instead of changing `tc_edu:jh`. `tc_edu:cap:bpb` reads `bpb` from the same tasks, as every tc-edu suite has a `bpb` twin.

The items are mostly publishers' teaching material on the 會考's subjects, not 會考 papers, and the docs say so: a score is not a 會考 result.

### 051.D3. `tc_edu:all` runs the new suites too

Only the suites a run asks for, and those they hold, are scored. `tc_edu:all` is the one name that runs every tc-edu suite, so it gains `tc_edu:cap` and `tc_edu:cap:bpb`. Its tasks are unchanged, so a run costs the same; its suite hash changes, since its members changed.

---

## 3. Plan

1. Declare the two suites in `tasks/tc_edu.py` and add them to `tc_edu:all`.
2. Regenerate the task snapshot: two added suites and two new member names in `tc_edu:all`.
3. Check, on results already written for the pilot and four baselines, that the suite's score equals the plain mean of its five tasks.

---

## 4. How it was actually built

- The five tasks are picked from `TC_EDU_TASKS` by subset, so they are the same task objects `tc_edu:jh` scores and a run scores each once.
- The snapshot diff is the two suites and the two names in `tc_edu:all`, nothing else.
- `Suite.score` over five results files written before this stage (the pilot's final save, Llama 3.2 1B, OLMo 2 1B, Qwen3.5 0.8B Base and TAIDE-LX-7B) equals the plain five-task mean exactly, for both suites, and the same code reproduces each file's written `tc_edu:jh` score. No model was scored again.

## 5. Known gaps

- `tc_edu_jh_math` sits at chance for the pilot, Llama 3.2 1B and OLMo 2 1B (0.256, 0.255, 0.221; Qwen3.5 0.8B 0.306), so at that size the suite's mean carries about four subjects of signal, and English (0.56 to 0.64) moves it most.
- 1,000 items per subject is one fixed sample of each publisher pool; the pilot's binomial SE on the suite is about 0.007.
