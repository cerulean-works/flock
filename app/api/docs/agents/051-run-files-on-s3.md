# 051: Run files live on S3, and the API needs no disk

| | |
| --- | --- |
| Status | implemented, pending review |
| Date | 2026-12-24 |
| Builds on | [012](012-postgres-only.md) (D82, replaced), [047](047-s3-proxy-owns-its-keys.md) (S3 is always there) |

## 1. What was found

Everything on the API's disk is run files, plus scratch space for a dataset import while it runs. In production that is 276,948 files and 132 GB, 12 GB of it from one day, all on the volume of one server. A second replica on another server couldn't read them.

An `s3` backend existed (D82), with one bucket for all organizations. Nobody used it.

PostgreSQL would be the wrong place: the bytes are read whole, by name, and never queried, and they would nearly double the database's size and slow its backups. The list of files, with sizes, stays in `run_files`.

An hourly sweep deleted the files of every run the database didn't know. With a bucket it would be dangerous: a copy of the database started against the same bucket would delete the files of every newer run.

## 2. Design decisions

### D324. A run's files are in its organization's managed bucket `flock-runs`, and nowhere else

The key is `<run id>/<file name>`. Flock creates and protects the bucket as it does `flock-datasets` and `flock-models`, so it is counted, listed and deleted with its organization. Members read it. Nobody writes to it but the API: the proxy refuses with a guard on the whole bucket, and the Storage tab offers no change.

The `local` backend, its settings and the files volume are gone (the Swarm stack still mounts the volume for one release, so that a deploy of the new stack file with the old image loses no upload), and so is reading a directory for files the bucket lacks. S3 is required since D311, and a second place would need its own tests and its own rules for several replicas.

An upload that S3 refuses answers 502 and records nothing, so the SDK tries again.

### D325. A queue in PostgreSQL says which files to remove, and nothing else is ever removed

The purge adds each run to `run_file_purges` in the transaction that deletes its rows. Its files are removed right after, and the queue row goes once they have. If S3 can't be reached, the run goes to the back of the queue for a later round, on any replica, across restarts, so one that keeps failing doesn't hold up the rest. An import that dies has its reserved id queued after a day (D298).

This replaces the sweep. A copy of the database can now only remove the files of runs that are deleted in that copy.

## 3. Known gaps

- An object in the bucket that no run owns and nothing queued stays until its organization is deleted. Only something written past Flock leaves one.
- During the deploy of this release, a replica of the release before can tell the proxy about `flock-runs` without its guard. The next comparison puts it back, within 10 minutes.
- Files that a replica of the release before writes to its disk during the deploy answer 404 until they're copied.
- A run that such a replica purges during the deploy isn't queued, so what the new release had stored for it stays.
