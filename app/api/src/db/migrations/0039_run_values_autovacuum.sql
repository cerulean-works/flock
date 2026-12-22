-- Vacuum and analyze `run_values` after 5% of its rows change rather than 20% (045, D300). Its
-- cells are updated on every summary and config change, about 36 times per row on prod, so at
-- the default scale factor dead rows pile up between vacuums. Takes SHARE UPDATE EXCLUSIVE,
-- which reads and writes don't wait for.
ALTER TABLE run_values SET (
    autovacuum_vacuum_scale_factor = 0.05,
    autovacuum_analyze_scale_factor = 0.05
);
