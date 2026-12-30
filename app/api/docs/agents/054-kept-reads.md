# 054: Kept reads

| | |
| --- | --- |
| Status | implemented, pending review |
| Date | 2026-12-28 |
| Builds on | [053](053-metrics.md), the sampled curves cache (D245), the compare page's items routes, the leaderboard (035) |

## 1. What was slow

Five answers were rebuilt from nothing on every visit, though little of what they read had changed.

| Answer | What each visit did |
| --- | --- |
| Pair diff (`runs/{run}/diff`) | read every predictions file of both runs, one after another |
| Suite squares (`runs/{run}/items/suites`) | the same on a first visit |
| Leaderboard | two or more queries per pinned run, and sent every score of every run to a page that draws a few |
| Groups list | read every member's config, and all of the project's columns twice |
| Workspace, Evals layout | read every suite and task score of the page's runs |

## 2. Design decisions

### D338. What was read of a run is kept under the version of its row

Every write to a run, those to its values and history included, replaces its row in `runs` in the same transaction. PostgreSQL's `xmin` names that version, so `Store.versions` is one indexed query, and whatever was read of a run holds while its version stays. There is no expiry and nothing to invalidate. **A new write to `run_values` or a run's history must also write its `runs` row**, or pages show old values.

The version is read before the values. A write in between is then kept under the old version, which nobody asks for again.

It all shares `SampledCache` and its one memory limit (`FLOCK_SAMPLED_CACHE_MB`). A run being written must not fill it with dead entries: a leaderboard row's scores, a group's best run and a run's table cells in one layout have one entry each, which the next version replaces. An active run's table cells aren't kept, since they change too often to be asked for twice.

### D339. A pair's answer is kept under its files' listing

A comparison is computed from files, so its version is the hash of both runs' listings: names, sizes and times. A pair has one entry, which the answer for the next listing replaces. An upload stores the file before it lists it, so a listed file can be read. Should the S3 server lack one all the same, the answer made without it isn't kept. An answer made in between, with a file stored but not yet listed, is found only until the file is listed. It is kept in the same cache as the rest, so one limit holds for all (the squares had a count of 8 pairs before).

### D342. A comparison waits only while someone waits for it

Visitors who ask for one answer at once share the computation. Once started it goes on after they leave, so diffs and squares have workers of their own (two and one) and never hold up the lists and docs of a pair. Until then it is dropped when the last of them leaves. The server doesn't cancel a request whose client is gone, so the routes watch for that themselves, and the dashboard's web server ends its own request when the browser's ends.

Anyone may compare the runs of a public project, so who asks decides whose turn it is:

- **Members go before outsiders**, and each member has a turn in order. A member's comparison waits for those running and one of each other member's, and as many again for each of their own ahead of it. It never waits for one that only outsiders asked for, unless that is running already.
- **A project's outsiders have at most 8 waiting** for diffs and 8 for squares. A ninth is refused with 429. A large pair's diff takes about 5 seconds and its squares about 10, so with no member asking the last of 8 starts within half a minute or a minute and a half. They share the 8 because an anonymous visitor has no name to count by. Projects take turns.

Outsiders wait for as long as members keep asking.

### D340. A pair's files are read ahead

A pair of a large suite is over a thousand small files, and waiting for each in turn took longer than everything else. Up to 16 reads or 64 MB are under way at a time, in the order the comparison asks for them.

Predictions that the runs' outcomes files replace aren't read ahead. The squares know which tasks those are. The diff reads the outcomes files itself, so when both runs have one, nothing is read ahead for it, and a task they don't cover is read when the diff comes to it.

### D341. The leaderboard can leave its scores out

`?values=false` drops each row's `values`, most of the answer. The top-level `metrics` lists what a column can be, which the page took from the values before. The default answer still has both.

## 3. Tests

They count what is read (files, runs, queries), not seconds. Each fails if the repeated work comes back. The turns of D342 are tested with workers finished by hand, over any order of asking, leaving and finishing.

## 4. Known gaps

- A first visit to a pair without outcomes files on both runs, such as runs logged before those existed, still reads and parses every predictions file, hundreds of megabytes for a large suite.
- What is kept is per replica, and gone at a restart.
- `GET .../storage` of a large project reads its whole listing for each visit. Only the delete dialog asks for it.
