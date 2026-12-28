# 050: look at one trace of model calls on its dataset's page

| | |
| --- | --- |
| Status | implemented, pending review |
| Date | 2026-12-23 |
| Builds on | [013](013-datasets-tab.md) (D88 to D94: the dataset page, its rows and its relay) |
| Changes | 013's out-of-scope line on filtering rows: a row can now be looked up by an indexed column, and by nothing else |

## 1. Goal

Model calls are kept as datasets: `calls` has one row per call with its full text, and `scores`, beside it, one row per verdict. Both are indexed by `trace_id`. The largest has 487M rows, and the row viewer pages by position, so nobody can reach one trace in it.

This stage adds a lookup by an indexed column to the API, and a **Trace** tab that shows one trace: what was asked, what was answered, and what each check decided.

**Out of scope:** search over text, rates over many traces, a filter in the row viewer, writing anything.

---

## 2. What was found

One trace on the live `calls` table (178.9M rows, 18.2M of them newer than its index), from a compute node on 2026-12-23:

| Query | Seconds |
| --- | --- |
| all columns, by a plain filter | 490 |
| the id column, then the rows found, over every row | 6.6 to 10.7 |
| the same, over the rows the index covers | 0.1 to 1.9 |

The plain filter is slow because Lance reads every column of the rows its index doesn't cover, full text included.

A trace is small: 1 to 3 calls and up to 5 verdicts in the 8 sampled.

---

## 3. Design decisions

### D318. `GET …/datasets/find` looks rows up by an indexed column, and refuses any other

It takes a column and a value, and answers with up to 200 rows, their cells in full. It reads them one at a time and stops once they hold 16 MiB, and `more` says rows were left out. The column must hold text or whole numbers and have a B-tree or bitmap index on it alone; any other is a 422. Without the index one request would read a whole dataset.

It reads the column first and then the rows it found, by row id. It stands beside `rows` behind the same access check: a private dataset is a 404 to anyone outside the org.

### D319. The page asks twice: the index alone, then every row

`indexed_only` leaves out rows newer than the index. The tab shows that answer in a second or two, says it is reading the newest rows, and replaces it with the whole one. Showing only the first would call a new trace missing; waiting for the second would make every trace take ten seconds. At most four lookups past the index run at once in one API process, and one that waits 20 seconds for its turn is refused. If only the second read fails, the first stays on the page with a line saying so.

### D320. The tab shows on any dataset with a trace's columns and an index on `trace_id`

Nothing is registered and no name is special, but the verdicts are read from the dataset called `scores` in the same folder. A dataset of calls without one still shows its calls.

The search takes a trace id, or a run and a seed: Lyrebird's ids are a hash of the two, which nobody can type, so the page computes it. An id may hold a slash, so a run and a seed are told by the spaces around theirs. The URL and the search keep what was typed, so a mistake can be seen and corrected. That rule is Lyrebird's, and `traceIdOf` is the one place that knows it. In the row viewer each `trace_id` links to its trace.

### D321. Text shows at once only when every row says it is open and the exam check was read

A trace is kept back when a row names another licence, when a row names none, or when a check found an exam item in it. It is also kept back until every document in it has a verdict that says which exam items it matched, and every row was read: rows that are missing, refused, left out or unreadable count as not checked, and so does a check older than the text it is on. A call that names no document, such as the one that labels the seed, needs no check of its own: every trace has one, so nothing would ever show. The page then shows ids, counts, verdicts and numbers, with a notice in place of each text, until the reader asks. If a later read brings another reason, it asks again. This keeps a reader from meeting such text by accident. It is not an access rule: a member of the org may read these rows, in the row viewer too.

### D322. Only admission is red

A judge can find an output unfaithful and admission can still take it, since admission has rules of its own. So a check that wasn't passed is amber, and red means refused.

---

## 4. Known gaps

- The pages of a public dataset can be looked up by anyone, as its rows can be read by anyone.
- A lookup whose reader has left still takes its turn and runs to its end. The API can't see that a reader left: behind an `@app.middleware("http")`, `request.is_disconnected()` is always false. So a reader who opens many traces in a few seconds can make the rest wait, or be refused, until those end. There is no limit per org.
- A verdict of a trace is found by the trace's id in `scores` at its latest version, while `calls` is read at the version shown.
