# 048: PostgreSQL 19 on a stock image, without TimescaleDB

| | |
| --- | --- |
| Status | implemented, pending review |
| Date | 2026-12-23 |
| Builds on | [044](044-packed-curves-only.md) (packed chunks are the only curve store) |
| Replaces | D295 (the extension stays installed) |

## 1. What was found

Contracts 0036 and 0037 have run on prod. On 2026-12-22 its database had no hypertable and no continuous aggregate, and no object outside the extension depended on it. Only the `flock` database had the extension. Flock still built its own PostgreSQL image for it, preloaded it, and ran a CI job on it.

## 2. Design decisions

### D312. PostgreSQL runs a stock image

It is `postgres:19.0-trixie` (D323). `flock-postgres` was built on the same Debian release, so the locale library and the user are the same and no index has to be rebuilt. `app/postgres`, its publish step and the TimescaleDB CI job are gone. `max_worker_processes` goes from 32 to 16, since 16 of them were TimescaleDB's.

The Swarm file pins the image by digest. `docker stack deploy` resolves a tag again on every deploy, and Docker Hub rebuilds this one for Debian updates, so a tag alone would restart prod's PostgreSQL with an unrelated merge. PostgreSQL also gets 2 minutes to stop instead of Docker's 10 seconds, and 5 to recover before a failed health check counts. A kill during its last checkpoint could otherwise lead to a recovery that the health check cuts short, over and over.

Migrations 0031 to 0037 stay: databases have recorded them, and they run on stock PostgreSQL. The contracts' tests keep running with `metric_points` as an ordinary table. The cases that needed a hypertable are gone, so upgrading straight from a release before 044 on TimescaleDB is no longer tested.

### D313. An operator drops the extension, with Flock running

D295 had every service stopped, because each connection open during the drop fails its next statement. With no API running, clients get errors for as long as it is down. Instead, the operator drops the extension and ends the other connections right after it, so they all reconnect at once. The drop gives up after waiting 5 seconds for a lock, before it changes anything.

Rehearsed on prod's image and settings, with six writers, three readers and a real wandb run, then moved to the stock PostgreSQL 18 image on the same volume:

| Step | Failed requests | For |
| --- | --- | --- |
| Drop the extension and end the connections | 9 | 0.03 s |
| Restart PostgreSQL on the stock PostgreSQL 18 image | 338 | under 3 s |

Clients retried them. Every curve was complete, and the wandb run ended normally.

It isn't a migration: the extension may serve something else in the cluster, which only an operator knows.

### D323. PostgreSQL 19, upgraded in place by an operator

Of the incompatible changes in the PostgreSQL 19 release notes, none touches Flock. It uses no full text search, `pg_trgm`, `json_array()`, RADIUS, MD5 passwords or removed setting. JIT compilation is now off by default. asyncpg 0.32 supports PostgreSQL 19, and Flock's Python tests pass on it.

`pg_upgrade` needs the programs of both versions, so `app/postgres-upgrade` builds an image that has them. An operator runs it with PostgreSQL stopped. It isn't part of the deploy, since it takes as long as copying the database and may need a decision when it fails.

- **It copies the data.** Linking the files takes seconds whatever their size, but PostgreSQL 18 can't be started again after that, and going back means restoring a dump.
- **It moves PostgreSQL 18's data aside.** The stock images refuse to start when they find only another version's data. With `18` still in place, though, a redeploy of the older stack file would serve that data without a word.

Rehearsed on a seeded database of about 300 MB. All rows, sequences, indexes, triggers, constraints and roles were the same after it, and PostgreSQL 18 still started on its own data. The reads of the runs table and of curves, and appends to the history, took about the same time on both versions.

## 3. Rolling out

1. Drop the extension on prod and take a new dump (operations guide). Done on 2026-12-22.
2. Stop PostgreSQL, upgrade its data and start PostgreSQL 19 (operations guide).
3. Merge.

To go back, see the operations guide. Whatever was written since the upgrade is lost then.

## 4. Known gaps

- **The rehearsals' databases were small and on a local disk.** Prod's 36 GB take longer to copy.
- **PostgreSQL 19.0 is the first release of its series,** a month old on the day of this change.
- **Dumps taken before the drop restore only on an image with TimescaleDB.** The published `flock-postgres:18.7-ts2.32.1` has to stay in the registry for as long as such dumps are kept.
