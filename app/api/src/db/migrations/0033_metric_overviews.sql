-- Historical metric summaries built from the exact blocks (curve storage, design 037).
-- The installer creates the TimescaleDB view when native storage is enabled.
-- Zooms remember how much of each plotted axis they have verified as dense and ordered.
-- Rewinds can remove a suffix of that prefix. The trigger covers older API replicas too.
CREATE TABLE metric_zoom_axes (
    run_pk bigint REFERENCES runs ON DELETE CASCADE,
    stream text NOT NULL,
    stop integer NOT NULL,
    last_value float8 NOT NULL,
    PRIMARY KEY (run_pk, stream)
);

CREATE FUNCTION forget_rewound_zoom_axis() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    DELETE FROM metric_zoom_axes WHERE run_pk=NEW.pk AND stream='history';
    RETURN NULL;
END $$;
CREATE TRIGGER forget_rewound_zoom_axis AFTER UPDATE OF events_base, log_base ON runs
    FOR EACH ROW EXECUTE FUNCTION forget_rewound_zoom_axis();

CREATE FUNCTION install_metric_overviews() RETURNS void LANGUAGE plpgsql AS $$
BEGIN
    IF to_regclass('metric_blocks') IS NULL OR to_regclass('metric_overviews') IS NOT NULL THEN
        RETURN;
    END IF;
    CREATE MATERIALIZED VIEW metric_overviews WITH (
        timescaledb.continuous, timescaledb.materialized_only=true
    ) AS SELECT time_bucket(8192, bucket) AS bucket, series_id,
        sum(n)::bigint AS n, min(low) AS low, max(high) AS high
        FROM metric_blocks GROUP BY 1, 2 WITH NO DATA;
END $$;

-- curve_migration.LOCK (Migrations.LOCK + 2) serializes native layout installation.
SELECT pg_advisory_xact_lock(32776859903812980);
SELECT install_metric_overviews();
