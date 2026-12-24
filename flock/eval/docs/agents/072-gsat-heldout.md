# 070: real 學測 papers, held out

| | |
| --- | --- |
| Status | built |
| Date | 2026-12-24 |
| Builds on | [059](059-cap-heldout.md) (`heldout:cap`), [057](057-heldout.md) (`heldout`), [009](009-tw-mock-exams.md) (`tw_mock_exams` and its shots) |
| Keeps | every other task, request and task hash; every suite's members and score except `heldout`, which gains a member |
| Result | five tasks `gsat_<subject>` on the private dataset `cerulean-works/gsat-exams`, in the scored suite `heldout:gsat`, a member of `heldout` |

The decision numbers are provisional: `070.D1` to `070.D6` take the next free global numbers after every stage merged before it.

## 1. Goal

`heldout:cap` gives an exam score on the junior-high exit exam. The senior-high exam, the 學測, had only mock exams (`tw_mock_exams`), which are teachers' and publishers' questions in its format. This stage adds the real 學測 papers of the last five years as a held-out check, so that a model's senior-high score can be stated on the exam itself and compared with its mock exam score.

**Out of scope:** the 分科 papers, listening items, items that need a figure, and removing these items from training text.

---

## 2. Design decisions

### 070.D1. Items are the testing centre's own published papers

The College Entrance Examination Center publishes each year's papers and keys. The papers of ROC years 111 to 115 were taken for 國語文綜合能力測驗, 英文, 數學A, 數學B, 社會 and 自然, with their answer keys, each file recorded with its URL and SHA-256. 111 is the first year of the current curriculum's papers, so the five years share one format. Unlike `heldout:cap`, no publisher's transcription is involved.

### 070.D2. Text from the Word files, formulas by OCR

The text of every paper is read from its Word file. 數學 and 自然 hold their formulas as embedded objects with no text, so their items are read from the PDF by OCR (Surya), which writes formulas as LaTeX; the Word text is kept beside each such item for the read. A row's `text_source` says which. Only single-answer items whose text alone answers them are kept: an item that needs a figure, a table drawn as a picture, a formula in a subject that is otherwise plain text, a follow-up to another item, or a cloze blank is left out, and so is every 多選 and 混合 item.

### 070.D3. Every item read, defects dropped

Every candidate was read against the same rubric as `tc_edu` and `heldout:cap`: the stem complete, the options whole, the key one of them and answerable from the text. Of 457 candidates, 446 passed. An item whose key the reader could not confirm but found complete is kept, as in `heldout:cap`. There is no sample: every passing item is scored.

### 070.D4. Four subjects take `tw_mock_exams`' prompt and shots

國文, 英文, 社會 and 自然 are `exam_task` with `tw_mock_exams`' subject: the same header, format, PMI context, metric (`acc_per_char`) and 5 examples, which the dataset's `dev` holds as copies under their mock exam hashes. No test item equals one of them. Each task then differs from its mock exam task only in its test items, so a gap between the two is a gap between the mock exams and the real exam.

### 070.D5. Mathematics has its own 5 shots, from the 111 papers

The mock exams have no mathematics, so there are no shots to share. `gsat_math` takes 數學A and 數學B together (single-answer items only) and shows the 5 shortest self-contained 111 items, by `tw_mock_exams`' rule for choosing shots (009.D4), in the Chinese header and format; those 5 are removed from `test`. The two papers share no kept item: no two of the 52 items, shots included, are equal or share half of their 13-grams, so none is scored twice or shown as its own example. There is no precedent for drawing a held-out set's shots from its own oldest paper; it was chosen because any other source would be a different exam's style, and the cost, 5 of 52 items, is small.

### 070.D6. `heldout:gsat` is a scored member of `heldout`

The suite is the unweighted mean of the five subjects, as `heldout:cap`. It sits in `heldout`, so a trainer refuses its tasks for validation, the app shows it only when asked, and it never counts in a mean rank. There is no `bpb` twin. Overlap with other sets is counted, not removed, as 059.D5: an item is held out because it is the real exam.

---

## 3. Plan

1. Fetch the papers and keys, cut them into items, read every item; write the private dataset with a card.
2. The tasks, the suite and its place in `heldout`; tests and the snapshot.
3. Score the reference models once.

---

## 4. How it was actually built

- 446 of 457 candidates passed the read. The test split holds 441 items: 國文 88, 英文 105, 數學 47, 自然 52, 社會 149.
- The first cut kept each stem's item number, let a section heading run into the last option of 5 mathematics items, and let a page-turn notice into one option. All three were fixed in the cutter, and the 6 items whose text changed were read again.
- No two items of one subject are equal, and no test item equals one of its subject's 5 examples.
- Most of the 111 國文 items are also in tc-edu's dataset, almost all in its unscored `reserve`; by exact text or half of the 13-grams, none of the five years' items is in `tw_mock_exams`, `cap-exams` or TMMLU+.

## 5. Known gaps

- Mathematics and 自然 keep few items (47 and 52), since most of their items are 多選, need a figure or ask a follow-up, so each is noisy on its own.
- The set is not a whole paper: listening, 多選 and figure items are absent, so a subject's score is not comparable with a student's score on that paper.
- Formulas are OCR's LaTeX. Every item was read, but the LaTeX is not the papers' own typesetting.
