-- Drops what 037's TimescaleDB curve storage left once packed chunks are the only curve store
-- (design 044, D294). Every object is dropped only if it exists: a database that never
-- installed TimescaleDB curves has just 0031's queue and 0033's zoom axes.
DO $$
BEGIN
    -- Writers of earlier releases mirror points while `active`, and this release doesn't:
    -- the switch has to end it first, with the release before this one.
    IF (SELECT value FROM meta WHERE key = 'curve_storage') = 'active' THEN
        RAISE EXCEPTION 'TimescaleDB curve storage is still active: run '
            '`python -m app.api.src.db.curve_migration switch` with the release before 0036';
    END IF;
END $$;

DROP TRIGGER IF EXISTS journal_curve_chunk ON series_chunks;
DROP TRIGGER IF EXISTS remove_points ON run_metrics;
DROP TRIGGER IF EXISTS truncate_points ON run_metrics;
DROP TRIGGER IF EXISTS retire_blocks ON run_metrics;
DROP TRIGGER IF EXISTS clear_blocks ON run_metrics;
DROP TRIGGER IF EXISTS forget_rewound_zoom_axis ON runs;

-- The overview aggregate reads the block aggregate, which reads the points.
DROP MATERIALIZED VIEW IF EXISTS metric_overviews;
DROP MATERIALIZED VIEW IF EXISTS metric_blocks;
DROP TABLE IF EXISTS metric_points;
DROP TABLE IF EXISTS metric_rollup_progress;
DROP TABLE IF EXISTS metric_rollup_retired;
DROP TABLE IF EXISTS metric_zoom_axes;
DROP TABLE IF EXISTS curve_migration_pending;

DROP FUNCTION IF EXISTS journal_curve_chunk();
DROP FUNCTION IF EXISTS delete_metric_points();
DROP FUNCTION IF EXISTS truncate_metric_points();
DROP FUNCTION IF EXISTS retire_metric_blocks();
DROP FUNCTION IF EXISTS forget_rewound_zoom_axis();
DROP FUNCTION IF EXISTS install_metric_overviews();
DROP FUNCTION IF EXISTS pack_metric_block(float8[]);
DROP FUNCTION IF EXISTS metric_line_now();

ALTER TABLE run_metrics DROP COLUMN IF EXISTS series_id;
ALTER TABLE flock_instances DROP COLUMN IF EXISTS mirrors_curves;
DELETE FROM meta WHERE key = 'curve_storage';

-- The timescaledb extension stays (D295). Dropping it breaks every open session that loaded
-- the library, until it reconnects: an operator drops it with the API stopped, before the
-- PostgreSQL image goes back to a stock one.
