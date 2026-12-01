-- Created on every supported PostgreSQL installation. The Timescale-enabled
-- deployment installs the hypertable and starts filling this queue atomically.
CREATE TABLE curve_migration_pending (
    run_pk bigint NOT NULL REFERENCES runs ON DELETE CASCADE,
    stream text NOT NULL,
    key text NOT NULL,
    next_line bigint NOT NULL DEFAULT 0,
    PRIMARY KEY (run_pk, stream, key)
);

ALTER TABLE flock_instances ADD COLUMN mirrors_curves boolean NOT NULL DEFAULT false;
