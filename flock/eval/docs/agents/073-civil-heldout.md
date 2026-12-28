# 073: real civil-service papers, held out

| | |
| --- | --- |
| Status | built |
| Date | 2026-12-24 |
| Builds on | [072](072-gsat-heldout.md) (`heldout:gsat`), [059](059-cap-heldout.md) (`heldout:cap`), [057](057-heldout.md) (`heldout`), [009](009-tw-mock-exams.md) (`exam_task`), [005](005-tmmluplus.md) (TMMLU+'s format) |
| Keeps | every other task, request and task hash; every suite's members and score except `heldout`, which gains a member |
| Result | ten tasks `civil_<domain>` on the private dataset `cerulean-works/civil-exams`, in the scored suite `heldout:civil`, a member of `heldout` |

The decision numbers are provisional: `073.D1` to `073.D6` take the next free global numbers after every stage merged before it.

## 1. Goal

`heldout:cap` and `heldout:gsat` give exam scores at the end of junior and senior high school. TMMLU+ covers several of the civil-service exams' fields, but with older questions that may sit in training text. This stage adds the single-answer questions of the last three years' 高考三級 and 普考 papers, the senior and junior civil-service exams, as a held-out check at the adult, professional level, in TMMLU+'s prompt where a TMMLU+ subject matches.

**Out of scope:** essay questions (申論), the professional and technical exams (專技), items that need a figure, and removing these items from training text.

---

## 2. Design decisions

### 073.D1. Items are the Ministry of Examination's own published papers

The Ministry of Examination publishes each sitting's papers and keys as PDFs. The papers of ROC years 113 to 115 were taken for every subject with single-answer questions in 高考三級 and 普考, one exam category per subject code, with their keys (including the Ministry's corrections), each file recorded with its URL and SHA-256: 133 papers, 3,785 items. The text is read from the PDFs' text layer by position, since the papers set options in columns; blanks the papers draw as rules are kept as `____`.

### 073.D2. Ten domains, grouped by subject name

38 subject names are too many to report one by one, and many have a single paper a year. They are grouped by subject name into ten domains, each paper of a subject in one domain: 國文, 法學知識與英文, 行政法, civil and criminal law (民法, 刑法, 國籍與戶政), 稅務法規, accounting and auditing, economics (經濟學, 財政學, 貨幣銀行), public administration (行政學, 政治學, 地方自治, social work and policy, health administration, maritime affairs, library science), 計算機概要 and 動物解剖生理學概要. The grouping has no precedent; it follows the papers' own subject names so that a reader can tell where every item sits.

### 073.D3. Single-answer text items, each paper once

Only items with four options, a key that is exactly one of them, and text that alone answers them are kept: an item with a picture, one that refers to a figure or table, or a cloze group is left out (101). Where several exam categories set the same paper in one year, its items are kept once, under the lowest subject code (345 copies). That leaves 3,339 candidates.

### 073.D4. Every item read, defects dropped

Every candidate was read against the same rubric as `tc_edu`, `heldout:cap` and `heldout:gsat`, judging the key by the law of the exam year. Of 3,339 candidates, 3,301 passed. An item whose key the reader could not confirm but found complete is kept, as in `heldout:cap`; 412 are such items, 225 of them accounting calculations. There is no sample: every passing item is scored.

### 073.D5. Six domains take TMMLU+'s prompt and shots

國文, 行政法, 稅務, 會計學, 經濟學 and 資訊工程 are TMMLU+ subjects (`chinese_language_and_literature`, `administrative_law`, `taxation`, `accounting`, `economics`, `computer_science`). Their tasks are `exam_task` with the TMMLU+ subject's Chinese name, so the header, format, PMI context and metric (`acc_per_char`) are TMMLU+'s, and their 5 examples are that subject's dev rows in file order, which the dataset's `dev` holds as copies. A test checks that the two tasks render the same rows into the same requests. It reads no data, so the dataset's copies were checked separately: loaded from the frozen revision, each of the 30 shots renders exactly as its TMMLU+ dev row, in file order. Each task then differs from its TMMLU+ task only in its test items. The other four domains show the 5 shortest self-contained 113 items, by `tw_mock_exams`' rule (009.D4), removed from `test`, as 072.D5 does for mathematics.

### 073.D6. `heldout:civil` is a scored member of `heldout`

The suite is the unweighted mean of the ten domains, as TMMLU+'s subjects. It sits in `heldout`, so a trainer refuses its tasks for validation, the app shows it only when asked, and it never counts in a mean rank. There is no `bpb` twin. Overlap with other sets is counted, not removed, as 059.D5.

---

## 3. Plan

1. Fetch the papers and keys, cut them into items, read every item; write the private dataset with a card.
2. The tasks, the suite and its place in `heldout`; tests and the snapshot.
3. Score the reference models once.

---

## 4. How it was actually built

- The test split holds 3,281 items: 會計 491, 行政法 221, 動物解剖生理學 142, 國文 59, 民法與刑法 366, 資訊工程 223, 經濟學 560, 法學知識與英文 260, 公共行政 738, 稅務 221.
- The first cut lost the blanks the papers draw as rules, glued a footer of category codes onto some options, and read one paper's hyphen as a control character. The cutter was fixed for all three, table borders were kept from reading as blanks, and the 77 items whose text changed were read again. Removing the footers also let 6 more shared copies be found.
- By exact text or half of the 13-grams, no item is in `tw_mock_exams`, `tc-edu-exams` or `cap-exams`, and 5 share half their 13-grams with a TMMLU+ item, none exactly. Granary's contamination screen finds 83 of the 3,339 candidates in some indexed set, the largest groups English web text and `tw_mock_exams`' English items, mostly in 法學知識與英文.

## 5. Known gaps

- Some economics items set exponents and subscripts as raised text, which the text layer flattens; those the read found garbled were dropped, so economics loses some of its quantitative items.
- 國文 keeps 59 items, since most of its paper is the essay.
- The set is not a whole paper: essay, figure and cloze items are absent, so a domain's score is not comparable with a candidate's score on the exam.
