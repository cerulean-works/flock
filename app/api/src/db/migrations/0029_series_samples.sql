-- Finished runs' curves and x-axis mappings as snapshots send them, sampled (034, D246): a
-- page whose PostgreSQL pages are cold reads these few KB per series instead of the whole
-- series. `lines` is the run's line count in `stream` when sampled; a row with another count
-- is stale and rewritten. `kind`: c (curve) or m (mapping); `cap`: its point cap.
CREATE TABLE series_samples (
    run_pk bigint NOT NULL REFERENCES runs ON DELETE CASCADE,
    stream text NOT NULL,
    kind char(1) NOT NULL,
    key text NOT NULL,
    cap integer NOT NULL,
    lines integer NOT NULL,
    data bytea NOT NULL,
    PRIMARY KEY (run_pk, stream, cap, kind, key)
);
