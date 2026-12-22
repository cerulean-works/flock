-- Packed chunks are the only curve store again (design 044, D289). This release reads curves from
-- series_chunks alone and writes metric_points only while curve_storage is 'active', for older
-- replicas. Its number is what `curve_migration switch` waits for: no API replica that doesn't
-- know 0035 may still be running when it records 'packed'.
--
-- The switch drops the journal trigger on series_chunks. Until it does, the journal must let
-- through the chunk writes of a 'packed' database (one a person set by hand, say) without queuing
-- them for a copy that will never run.
DO $do$
BEGIN
    IF to_regprocedure('journal_curve_chunk()') IS NULL THEN
        RETURN;
    END IF;
    CREATE OR REPLACE FUNCTION journal_curve_chunk() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE s record; state text;
    BEGIN
        IF current_setting('flock.compacting_curves', true) = 'on' THEN
            RETURN NULL; -- compaction only repacks the same (line,value) pairs
        END IF;
        IF TG_OP='DELETE' THEN s := OLD; ELSE s := NEW; END IF;
        IF TG_OP='DELETE' AND NOT EXISTS (SELECT FROM runs WHERE pk=s.run_pk) THEN
            RETURN NULL; -- run purge also cascades to the native catalog and queue
        END IF;
        SELECT value INTO state FROM meta WHERE key='curve_storage';
        IF state = 'packed' THEN
            RETURN NULL;
        ELSIF state = 'active' THEN
            IF current_setting('flock.mirrored_curves', true) IS DISTINCT FROM 'on' THEN
                RAISE EXCEPTION 'TimescaleDB is active: use a migration-aware Flock writer';
            END IF;
        ELSE
            INSERT INTO curve_migration_pending VALUES (s.run_pk,s.stream,s.key,s.first_line)
            ON CONFLICT (run_pk,stream,key) DO UPDATE SET next_line=excluded.next_line
                WHERE curve_migration_pending.next_line > excluded.next_line;
            IF TG_OP='UPDATE' THEN
                INSERT INTO curve_migration_pending VALUES (OLD.run_pk,OLD.stream,OLD.key,OLD.first_line)
                ON CONFLICT (run_pk,stream,key) DO UPDATE SET next_line=excluded.next_line
                    WHERE curve_migration_pending.next_line > excluded.next_line;
            END IF;
        END IF;
        RETURN NULL;
    END $$;
END
$do$;
