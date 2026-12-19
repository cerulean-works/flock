-- Drops what is left of 037's TimescaleDB curve storage after 0036 (design 044, D294): the
-- points, their continuous aggregates and functions. No write touches any of them any more,
-- so this file takes no lock on a table that writes use.

-- The overview aggregate reads the block aggregate, which reads the points.
DROP MATERIALIZED VIEW IF EXISTS metric_overviews;
DROP MATERIALIZED VIEW IF EXISTS metric_blocks;
DROP TABLE IF EXISTS metric_points;
DROP TABLE IF EXISTS metric_rollup_retired;

DROP FUNCTION IF EXISTS journal_curve_chunk();
DROP FUNCTION IF EXISTS delete_metric_points();
DROP FUNCTION IF EXISTS truncate_metric_points();
DROP FUNCTION IF EXISTS retire_metric_blocks();
DROP FUNCTION IF EXISTS forget_rewound_zoom_axis();
DROP FUNCTION IF EXISTS install_metric_overviews();
DROP FUNCTION IF EXISTS pack_metric_block(float8[]);
DROP FUNCTION IF EXISTS metric_line_now();

-- A tombstone rather than no row: it tells a database whose curves were dropped from one that
-- never had TimescaleDB curves.
UPDATE meta SET value = 'dropped' WHERE key = 'curve_storage';

-- The timescaledb extension stays (D295). Dropping it breaks every open session that has run
-- a statement since it was installed, until it reconnects: an operator drops it with every
-- Flock service stopped, before the PostgreSQL image goes back to a stock one.
