# 046: the runs table reads its cells without a join, and only changes drop the auth caches

| | |
| --- | --- |
| Status | implemented, pending review |
| Date | 2026-12-22 |
| Builds on | [012](012-postgres-only.md) (D77: `run_values`, D81: background work, D84: the accounts cache), [009](009-s3-proxy.md) (D61: the proxy's cache), [045](045-postgres-hygiene.md) |
| Amends | the triggers of migrations 0011, 0013 and 0023, which now fire per row |

## 1. What was found

A look at prod on 2026-12-22 found two problems.

**The runs table's cell query took up to 30 s.** In 24 hours, 98 of its runs took more than 5 s. They asked for all of a project's columns: 733 runs × 1,797 keys, and 1,000 runs × 4,978 keys. The same query shape at 1,000 × 4,978 took 0.2 s when run by hand.

`query.cells` joined the runs' values to their columns' `int_only` flags. asyncpg keeps the statement prepared, and after five executions PostgreSQL may use a generic plan, made without knowing the parameters. It expected about 5 values and 11 columns, and chose a nested loop that compares every value with every column.

This was reproduced locally on PostgreSQL 18, with 700 runs × 1,800 keys (252,000 cells): 0.23 s until the generic plan was chosen, then 6.7 s on every call. The generic plan has the shape that prod's does.

**The caches of credentials were dropped every few seconds.** Background work runs every 5 s on every replica (D81). It deletes expired sessions, and deleted projects and orgs with nothing left in them. The triggers that announce changes were `FOR EACH STATEMENT`, and those fire even when a statement changes no row. So with nothing changed:
- each S3 proxy dropped its whole cache twice every 5 s (measured: 12 times every 30 s), and read the keys again: 3.0M key lookups in 2.9 days
- each API replica dropped its cache of users, sessions and roles as often, though entries are meant to last 30 s

---

## 2. Design decisions

### D302. `query.cells` reads values and `int_only` flags in two statements

The first reads the values by `run_values`' primary key. The second reads the flags of the keys that had numbers, the only ones the flags matter for. Python puts them together, as it already did per cell. With no join, a generic plan has nothing to get wrong: both statements are index scans, whatever the counts.

- **Not `plan_cache_mode = force_custom_plan`.** It works, but it must be set around each use of the statement, and it plans thousands of parameters on every call.
- **The two statements may see different snapshots.** The flags are read second, so they are at least as new as the values. `values.decode` only turns a number into an int if it is integral, so the worst case is `2` shown for `2.0`, until the next read.

### D303. Invalidation triggers fire per changed row

Migration 0041 replaces the eleven triggers on `s3_invalidate` and `flock_auth` with `FOR EACH ROW` ones of the same names, events and functions. A statement that changes nothing sends nothing.

A change to many rows is still one message, because PostgreSQL sends equal notifications of a transaction once, and the payload is the table's name. What listeners receive for a real change stays the same, so releases before this one and running S3 proxies need no change.

- **Not a check in each background delete.** Every statement added later would have to remember it, and a cascade's delete of no rows fires a statement trigger too.

---

## 3. Rolling out

- 0041 uses `CREATE OR REPLACE TRIGGER`, which takes `SHARE ROW EXCLUSIVE` on eight small tables. Reads go on. Writes to them wait for the few milliseconds the file takes. The runner gives up after 5 s and tries again if a transaction holds one of them, or on a deadlock (D149).
- It is an expand migration: the release before works on it unchanged.
- Rolling back the release leaves the row triggers in place, which is fine.

To check it on prod: the proxies' `stats` lines should show `invalidations` nearly still while no one signs in or changes anything, and `log_min_duration_statement` should stop logging the cell query.

## 4. Known gaps

- **Decoding a very large page still blocks the event loop.** 1,000 runs × 4,978 keys is 322,000 cells to decode and encode in Python, about a second.
- **Any change still drops a whole cache.** A sign-in or a refreshed session empties every replica's accounts cache, and a deleted S3 key every proxy's.
