-- Leases on the purges of deleted S3 buckets (045, D296): a replica claims a bucket with a row
-- here, commits, and empties the bucket upstream with no transaction open, renewing `until`
-- meanwhile. A bucket whose lease ran out (its replica died) is claimed again. A table of its
-- own rather than columns on `s3_buckets`: adding a column there would wait for the purge
-- the release before runs inside a transaction, for as long as a large bucket takes.
CREATE TABLE s3_bucket_purges (
    bucket_pk bigint PRIMARY KEY REFERENCES s3_buckets ON DELETE CASCADE,
    claim uuid NOT NULL,
    until timestamptz NOT NULL
);
