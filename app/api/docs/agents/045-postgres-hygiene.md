# 045: no transaction waits on the S3 server, and PostgreSQL ends idle ones

| | |
| --- | --- |
| Status | implemented, pending review |
| Date | 2026-12-20 |
| Builds on | [012](012-postgres-only.md) (D81: background work every replica runs, D82: run files), [009](009-s3-proxy.md) (D53, D54: org buckets), [020](020-zero-downtime-deploys.md) (D146, D149: expand migrations and their lock timeout) |
| Amends | D81's bucket purge: a lease instead of a row lock held through the purge |

## 1. Goal

A health check of prod's PostgreSQL (#295 turned on `track_io_timing` for it) left three server settings to change:

1. **End sessions left idle in a transaction** with `idle_in_transaction_session_timeout=5min`. A transaction left open holds its locks and keeps vacuum from removing dead rows anywhere in the database.
2. **Vacuum `run_values` more often.** It had about 132M updates on 3.7M rows, and 15% of its rows were dead.
3. **`wal_buffers=64MB`.** The WAL buffers filled 25M times since October.

The first needs app changes. A review found three paths that keep a transaction open with no statement while they wait on the S3 server. A 5-minute limit would end them partway:
- purging a deleted bucket (`S3.purge`)
- writing a run file (`Store.save_file`, and the files of `Store.import_run`)
- creating a bucket (`S3._create`)

---

## 2. What was found

An AST sweep of every `conn.transaction()` in `app/api/src` listed the awaits in each block that aren't statements on its connection, then followed the methods they call. The Rust proxy has one transaction, `Instance::register`, and it runs only SQL.

Besides the three paths above:
- **Dataset moves** hold advisory locks in a transaction (`Datasets._locked`, D93, D95) while the S3 server copies and deletes up to 10,000 objects or 100 GiB: deleting, renaming and restoring. Restoring, removing from the trash and the trash sweep hold the trash row the same way.
- **Model moves** hold a version's or a model's row lock while the S3 server copies or deletes their objects. This covers moving to the trash, restoring, removing from the trash and the 14-day purge. A model upload's commit holds the upload's row while it lists the objects and reads their headers and hashes.
- **Curve compaction** runs `to_thread` on at most 64 MiB in its transaction. That takes well under a second and stays.

The migration runner, the backfill, the instance heartbeat and the bus hold no transaction while they wait on anything but PostgreSQL.

---

## 3. Design decisions

### D296. A bucket purge holds a lease, not a row lock

`S3.purge` used to claim a bucket with `SELECT ... FOR UPDATE SKIP LOCKED` and keep that transaction open while the S3 server emptied the bucket. Now it does this:

1. **Claim.** In a short transaction, it picks a bucket as before (`SKIP LOCKED`), skipping any with a live lease. It then writes a lease row with a new claim id: `s3_bucket_purges (bucket_pk, claim, until)`, migration 0038. The upsert takes over only a lease whose `until` has passed. A lease another replica committed after the select's snapshot shows up there, and the bucket is skipped.
2. **Purge.** It empties and removes the bucket with no transaction open. Every `PURGE_RENEW` (60 s) it moves `until` to `PURGE_LEASE` (5 min) ahead, but only while the claim is still its own. A renewal that finds the claim gone cancels the purge (`LeaseLost`).
3. **Record.** In one transaction, it deletes its own lease row, sets `purged_at` if it is still empty and, if so, writes the `purged` event. A replica that lost its lease records nothing, and the replica that took over records the purge.
4. **Fail.** Any failure, not only `UpstreamError` and `httpx.HTTPError`, releases the lease and leaves the bucket for the next round, as before.

A replica stopped mid-purge (a shutdown) deletes its lease as the purge is cancelled, so another replica takes the bucket at its next round. A replica that dies leaves its lease to run out, and any replica takes the bucket over 5 minutes later. Purging is idempotent: a bucket already gone counts as done.

The leases have a table of their own rather than columns on `s3_buckets`. `ADD COLUMN` takes `ACCESS EXCLUSIVE`, so 0038 would wait behind a purge the release before is running, for as long as a large bucket takes, and then fail the deploy after the runner's 10 attempts. Creating a table with a foreign key takes `SHARE ROW EXCLUSIVE` on `s3_buckets`, which a `FOR UPDATE` row lock doesn't block. A test applies 0038 while a transaction holds `ROW SHARE` on `s3_buckets`.

### D297. A bucket is created upstream with the name's lock held by the session

`_create` held a transaction-level advisory lock on the upstream name, inserted the row, then asked the S3 server whether the bucket existed and created it, all in one transaction. Now:
1. A session-level `pg_advisory_lock` on the same key replaces the transaction's. Two creates of one name still wait for each other, and so do a create of this release and one of the release before, since both kinds of advisory lock share one key space.
2. With no transaction open, it checks the name, asks the S3 server and creates the bucket. A refusal becomes `502 Bad Gateway`, an unreachable server too, and a bucket made outside Flock `409`.
3. A short transaction inserts the row and its event.
4. If that transaction fails, the new bucket is removed again (best effort). Otherwise the name would read as taken outside Flock. No key reaches a bucket without a row, so it is still empty. The bucket is removed only once a fresh query finds no row for it. A commit can go through even though the client saw it fail, when the connection drops during it. Removing the bucket then would leave the row pointing at nothing, and for a managed bucket that breaks the org's Datasets or Models tab. If the query itself fails, the bucket stays.
5. A `finally` releases the lock. If the connection broke, the lock went with it, and the pool's reset releases any left.

A crash between creating the bucket and inserting its row leaves an empty bucket upstream that Flock refuses to adopt. That failure mode was there before: the old transaction rolled back the row and left the bucket.

### D298. Run files are written before the transaction that records them

`save_file` now does three steps:
1. It checks that the run is live, so a deleted run's file isn't written.
2. It writes the file with no transaction open.
3. It locks the run (`LOCK_RUN`) and upserts the `run_files` row, re-reading the metadata's GPUs as before.

If the run was deleted meanwhile, the answer is still `404`. A run already purged has had its files removed (a purge deletes the row, then the files), so `save_file` removes the run's files itself. A run deleted but not yet purged keeps the file until its purge removes all of them. A crash in between is left to the hourly sweep of run files without a run (`_sweep_files`).

`import_run` used to write the run's files inside the transaction that inserted the run, under the pk that insert returned. Now it does four steps:
1. It returns `None` straight away if the project already has a run of that name, so an import that resumes writes nothing.
2. It takes a pk from the run sequence (`nextval`) and records it in `run_pk_reservations` (migration 0040), in one statement.
3. It writes the files under that pk with no transaction open.
4. It inserts the run with that pk (`OVERRIDING SYSTEM VALUE`), and deletes the reservation in the same transaction.

If the insert finds the name taken, or the transaction fails, the reserved pk's files and its reservation are removed. On a failure, it checks first that no run with that pk exists, in case the run committed just before a cancellation.

`_sweep_files` removes the files of pks with no run. It leaves a reserved pk's files alone, so it can run while an import writes them. Before, a sweep at that moment would have removed them. A reservation older than a day (`RESERVATION_TTL`) means the import died: the sweep deletes the reservation and then the files. Writing the files under the pk an uncommitted insert returned, as before, would have been just as exposed to the sweep.

Two writes of one file name to one run can now land in either order, and the row records the size of the later transaction rather than the later write. The wandb SDK uploads each file from one process, so it doesn't race itself.

### D299. PostgreSQL ends a session idle in a transaction for 5 minutes, and dataset and model moves lift that for themselves

The three Compose files start PostgreSQL with `idle_in_transaction_session_timeout=5min`, and so does the test PostgreSQL. A session that holds a transaction open with no statement for that long is ended, which rolls it back and frees its locks.

The dataset and model moves of section 2 can't take a lease as simply as a bucket purge. Their row and advisory locks are how a move, a restore and the sweep stay out of each other's way (D93, D95, D109), and their crash recovery relies on them. Rewriting each with leases is a larger change than this one. Each of those transactions runs `SET LOCAL idle_in_transaction_session_timeout = 0` first (`db.timeouts.lift_idle_timeout`), which lasts until it ends. They behave exactly as before, bounded only by the S3 client's timeouts (60 s, 300 s to read). Every other transaction gets the limit.

A test checks that `SET LOCAL` keeps a transaction alive past the limit, and that the pool's connections get the limit back afterwards.

### D300. `run_values` is vacuumed and analyzed after 5% of its rows change

Migration 0039 sets `autovacuum_vacuum_scale_factor` and `autovacuum_analyze_scale_factor` to 0.05 on `run_values`. At the default of 0.2, autovacuum waited for about 740,000 dead rows on prod's 3.7M before it started. At 0.05 that's about 185,000. On prod, each row has been updated about 36 times, so dead rows build up fast.

The analyze threshold follows. The runs table's filters and sorts plan from `run_values`' statistics (the cell query reads its primary key, see `random_page_cost`), and new keys and values change them quickly. An analyze reads a 30,000-row sample whatever the table's size, so running it four times as often costs little.

`ALTER TABLE ... SET` of autovacuum options takes `SHARE UPDATE EXCLUSIVE`. Reads and writes don't conflict with it, so the runner's 5 s lock timeout (D149) waits only for a vacuum or analyze of `run_values`. An autovacuum gives way to it within a second (`deadlock_timeout`). A manual `VACUUM`, such as the one after a bulk load, doesn't give way, and the runner tries again for up to 10 attempts. A test applies 0039 while a transaction holds `ROW EXCLUSIVE` on `run_values`.

### D301. `wal_buffers` is 64 MB

At the default of `-1`, `wal_buffers` is 1/32 of `shared_buffers`, capped at one WAL segment: 16 MB on Swarm and Compose alike. Prod's WAL buffers filled 25M times since October (`pg_stat_wal.wal_buffers_full`), and each time a committing session wrote WAL itself rather than leave it to the WAL writer. 64 MB costs 48 MB more shared memory.

---

## 4. Rolling out

Deploying changes the PostgreSQL command, so PostgreSQL restarts and the dashboard and the wandb protocol pause for a few seconds. Training clients retry.

**The release before gets the 5-minute limit too.** PostgreSQL restarts with the new setting while replicas of the release before may still serve, and those have none of the changes above. Each of its transactions that waits on the S3 server for more than 5 minutes is ended and rolled back. That covers:
- a dataset or model move, restore or removal from the trash
- a model upload's commit checks
- a bucket purge, a run file write or a bucket creation

Each recovers as it does after a crash of the replica:
- The dataset trash sweep settles a move left unfinished, and a model version's move to the trash runs again.
- The bucket purge runs again on the next round.
- The client sees an error for a request and can try again.

The window lasts until the last replica of the release before is gone.

**The release before still purges buckets with a row lock and knows nothing of leases.** This release claims a bucket in a short transaction that commits at once. So a replica of the release before can find the bucket's row unlocked and purge it while this release does. The other way round can't happen: this release skips a row the release before holds locked. Both purges finish, since purging is idempotent.

The bucket still gets one `purged` event:
- If the release before records first, it set `purged_at` while holding the row's lock. This release's update waits for that lock, then finds `purged_at` set and writes no event.
- If this release records first, the release before can't pick the bucket any more, since it selects only rows with no `purged_at`.

**The release before ignores reservations.** Until its replicas are gone, their hourly run-file sweep doesn't read `run_pk_reservations`, so it can still remove the files of an import that this release is writing. That is the same exposure as before (D298).

Rolling back is a redeploy. `s3_bucket_purges` and `run_pk_reservations` stay, unused.

## 5. Known gaps

- **Dataset and model moves still hold a transaction while the S3 server works** (D299). They hold back vacuum's horizon for as long as a large move takes, as before. Leases for them are the follow-up.
- **Two writes of one file name to one run can leave the wrong size in `run_files`.** The file listing shows it. The file itself is whichever write landed last (D298).
- **A file whose row failed to commit stays readable.** `read_file` reads storage, not `run_files`, as before.
