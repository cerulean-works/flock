-- Detaches 037's TimescaleDB curve storage from the tables every write touches, once packed
-- chunks are the only curve store (design 044, D294). Short: it drops triggers, two columns
-- and two small tables that reference runs. 0037 then drops the rest, which no write touches.
-- Every object is dropped only if it exists: a database that never installed TimescaleDB
-- curves has just 0031's queue and 0033's zoom axes.

-- Each lock below waits at most 1 s, so an attempt stalls the readers queued behind it for
-- about that long; the runner tries again after a timeout (D149).
SET LOCAL lock_timeout = '1s';

-- The release before this one switches curve storage holding this lock (curve_migration.LOCK,
-- D289): a switch in progress finishes first, and the state is read after it.
SELECT pg_advisory_xact_lock(32776859903812980);

DO $$
BEGIN
    -- Writers of earlier releases mirror points while `active`, and this release doesn't:
    -- the switch has to end it first, with the release before this one.
    IF (SELECT value FROM meta WHERE key = 'curve_storage' FOR UPDATE) = 'active' THEN
        RAISE EXCEPTION 'TimescaleDB curve storage is still active: run '
            '`python -m app.api.src.db.curve_migration switch` with the release before 0036';
    END IF;
END $$;

-- Every lock this file needs, at once and in the order writers take them (a run, then its
-- series and chunks), so it never holds one while waiting for the next. The runner tries
-- again on a timeout or a deadlock (D149).
LOCK TABLE runs, run_metrics, series_chunks, flock_instances IN ACCESS EXCLUSIVE MODE;

DROP TRIGGER IF EXISTS journal_curve_chunk ON series_chunks;
DROP TRIGGER IF EXISTS remove_points ON run_metrics;
DROP TRIGGER IF EXISTS truncate_points ON run_metrics;
DROP TRIGGER IF EXISTS retire_blocks ON run_metrics;
DROP TRIGGER IF EXISTS clear_blocks ON run_metrics;
DROP TRIGGER IF EXISTS forget_rewound_zoom_axis ON runs;

-- Their foreign keys to runs would need runs' lock again in 0037.
DROP TABLE IF EXISTS metric_rollup_progress;
DROP TABLE IF EXISTS metric_zoom_axes;
DROP TABLE IF EXISTS curve_migration_pending;

ALTER TABLE run_metrics DROP COLUMN IF EXISTS series_id;
ALTER TABLE flock_instances DROP COLUMN IF EXISTS mirrors_curves;
