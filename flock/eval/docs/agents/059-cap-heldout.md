# 059: real 會考 papers, held out

| | |
| --- | --- |
| Status | built |
| Date | 2026-12-06 |
| Builds on | [051](051-tc-edu-cap.md) (`tc_edu:cap`), [039](039-tc-edu.md) (the tc-edu tasks and their read), [057](057-heldout.md) (`heldout`) |
| Keeps | every other task, request and task hash; every suite's members and score except `heldout`, which gains a member |
| Result | five tasks `cap_<subject>` on the private dataset `cerulean-works/cap-exams`, in the scored suite `heldout:cap`, a member of `heldout` |

The decision numbers are provisional: `059.D1` to `059.D5` take the next free global numbers after every stage merged before it.

## 1. Goal

`tc_edu:cap` is scored on the 會考's five subjects, but its items are publishers' teaching material: of its 5,000 test items, 34 come from real 會考 papers. Its score says how a model does on junior-high questions, not how it would do on the 會考. This stage adds a score on the real exam's own questions, which can be stated as a 會考 result, and keeps it out of every decision so it stays a check.

**Out of scope:** the testing centre's own published papers (a later cross-check), 學測 and civil-service exams, any change to `tc_edu` or its dataset, and removing these items from training text.

---

## 2. Design decisions

### 059.D1. Items are the 會考 papers already inside tc-edu's raw rows

tc-edu's question banks carry each publisher's transcription of past 會考 papers, named by year in the exam field. A junior-high item is taken when that field names one paper by year: the regular papers of ROC years 103 to 112 and the 補考 make-up papers of 109 to 111, which the same centre writes. Chapter collections with no year and a teacher's copy are left out. No new source was fetched.

### 059.D2. tc_edu's filter, then a read of every item

The items pass tc-edu's text filter (single answer, options with text, no picture, table or audio marker, no damaged characters, no field code, no follow-up stem) and whole groups only, as `tc_edu` (039). Copies are merged: exact normalized text, then near-duplicates whose stem and options share half of their 13-grams with a kept item of the subject (Brown et al. 2020, appendix C, over characters; the passage is left out, as a group's questions share it). All but one near-duplicate matched the same paper in another publisher's file. Every remaining item was then read against tc_edu's rubric, and each defective item dropped; unlike `tc_edu` there is no sample, so every passing item is scored. Mathematics keeps the fewest (46), since its formulas and exponents were often flattened in transcription.

### 059.D3. The prompt is `tc_edu:cap`'s

Each task is `exam_task` with tc_edu's subject: the same header, format, PMI context, metric (`acc_per_char`) and the same 5 examples, which the dataset's `dev` holds as copies under their tc_edu ids. An item equal to one of those examples was removed. The two suites then differ only in their test items, so a gap between them is a gap between publishers' items and the real exam.

### 059.D4. `heldout:cap` is a scored member of `heldout`

The suite is the unweighted mean of the five subjects, as `tc_edu:cap`. It sits in `heldout`, so a trainer refuses its tasks for validation and the app shows it only when asked and never counts it in a mean rank, as OLMo 3's four. There is no `bpb` twin: the suite exists to be reported as an exam score.

### 059.D5. Overlap is reported, not removed

Most items are also in tc-edu's dataset (it deduplicated the same banks), almost all in its unscored `reserve`; a few equal rows of its unscored `dev` pool (none of them a shot), and some are among `tc_edu`'s scored test items and in TMMLU+'s junior subjects. They are kept: an item is held out because it is the real exam, and dropping every item seen elsewhere would leave a set chosen by other datasets.

---

## 3. Plan

1. Select, deduplicate and read the items; write the private dataset with a card.
2. The tasks, the suite and its place in `heldout`; tests and the snapshot.
3. Score the reference models once.

---

## 4. How it was actually built

- 1,348 items were read; 1,033 passed (Chinese 199, English 313, mathematics 46, science 183, social studies 292). Most drops need a figure or map the text filter did not catch.
- The near-duplicate step first compared whole items against the union of kept items' 13-grams, which dropped every later question of a passage group; it compares stem and options one kept item at a time instead.

## 5. Known gaps

- Mathematics holds 46 items, so its score is noisy on its own.
- Not every subject has every paper: Chinese and social studies have no item from 112, and mathematics none from 112 or the 110 make-up paper.
- The set is not a whole paper: listening items and items needing a figure are absent, so a subject's score is not comparable with a student's score on that paper.
