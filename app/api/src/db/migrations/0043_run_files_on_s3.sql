-- Run files on S3 (051): each org's managed bucket flock-runs, and the queue that empties it.

-- A third kind of bucket Flock creates and owns (D324).
ALTER TABLE s3_buckets DROP CONSTRAINT s3_buckets_managed_check;
ALTER TABLE s3_buckets ADD CONSTRAINT s3_buckets_managed_check
    CHECK (managed IN ('datasets', 'models', 'runs'));

-- Runs whose files are to be removed (D325). A purge adds its runs here as it deletes their rows,
-- in one transaction, and a row goes once the run's files have. No foreign keys: the run is gone,
-- and its org may be.
CREATE TABLE run_file_purges (
    run_pk bigint PRIMARY KEY,
    org_pk bigint NOT NULL,
    queued_at timestamptz NOT NULL DEFAULT now()
);

-- Whose bucket the files of a pk reserved for an import are in. Null for a reservation of the
-- release before, whose files are on its disk.
ALTER TABLE run_pk_reservations ADD COLUMN org_pk bigint;
