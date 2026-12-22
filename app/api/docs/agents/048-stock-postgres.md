# 048: PostgreSQL runs a stock image, without TimescaleDB

| | |
| --- | --- |
| Status | implemented, pending review |
| Date | 2026-12-22 |
| Builds on | [044](044-packed-curves-only.md) (packed chunks are the only curve store) |
| Replaces | D295 (the extension stays installed) |

## 1. What was found

Contracts 0036 and 0037 have run on prod. On 2026-12-22 its database had no hypertable and no continuous aggregate, and no object outside the extension depended on it. Only the `flock` database had the extension. Flock still built its own PostgreSQL image for it, preloaded it, and ran a CI job on it.

## 2. Design decisions

### D312. PostgreSQL runs `postgres:18.7-trixie`

It is the base that `flock-postgres` was built on, so the version, locale, user and data directory are the same and nothing is dumped or restored. `app/postgres`, its publish step and the TimescaleDB CI job are gone. `max_worker_processes` goes from 32 to 16, since 16 of them were TimescaleDB's.

The Swarm file pins the image by digest. `docker stack deploy` resolves a tag again on every deploy, and Docker Hub rebuilds this one for Debian updates, so a tag alone would restart prod's PostgreSQL with an unrelated merge. PostgreSQL also gets 2 minutes to stop instead of Docker's 10 seconds, and 5 to recover before a failed health check counts. A kill during its last checkpoint could otherwise lead to a recovery that the health check cuts short, over and over.

Migrations 0031 to 0037 stay: databases have recorded them, and they run on stock PostgreSQL. The contracts' tests keep running with `metric_points` as an ordinary table. The cases that needed a hypertable are gone, so upgrading straight from a release before 044 on TimescaleDB is no longer tested.

### D313. An operator drops the extension, with Flock running

D295 had every service stopped, because each connection open during the drop fails its next statement. With no API running, clients get errors for as long as it is down. Instead, the operator drops the extension and ends the other connections right after it, so they all reconnect at once. The drop gives up after waiting 5 seconds for a lock, before it changes anything.

Rehearsed on prod's image and settings, with six writers, three readers and a real wandb run, then moved to the stock image on the same volume:

| Step | Failed requests | For |
| --- | --- | --- |
| Drop the extension and end the connections | 9 | 0.03 s |
| Restart PostgreSQL on the stock image | 338 | under 3 s |

Clients retried them. Every curve was complete, and the wandb run ended normally.

It isn't a migration: the extension may serve something else in the cluster, which only an operator knows.

## 3. Rolling out

1. Drop the extension on prod, take a new dump and run a checkpoint (operations guide). The PostgreSQL that is running still has the 10 seconds to stop.
2. Merge. The deploy restarts PostgreSQL once.

Deploying first is recoverable. On the stock image with the extension left behind, reads and writes worked and `CREATE TABLE` failed, and `DROP EXTENSION` still worked and fixed it.

To go back, deploy the release before. Its image reads the same data directory, and Flock doesn't need the extension there.

## 4. Known gaps

- **The rehearsal's database was small and on a local disk.** Prod's restart takes longer.
- **Dumps taken before the drop restore only on an image with TimescaleDB.** The published `flock-postgres:18.7-ts2.32.1` has to stay in the registry for as long as such dumps are kept.
