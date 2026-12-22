-- What the S3 service must hear about (047, D308): keys and orgs that changed, written by
-- triggers in the transaction of the change, whichever release makes it, cascades included.
-- Flock's API reads what each row names as it is now, sends that, and deletes the row once it's
-- confirmed. The triggers on `s3_invalidate` stay, for the proxies of the release before.

-- No foreign keys: a row outlives what it names. Rows are only ever added, one per change,
-- since a change must not join a row whose state was already read. `xid` is the transaction
-- that added a row, which adds an org only once. A row is taken for delivery by moving `due_at`
-- on, which also spaces out tries that are refused (`attempts`).
CREATE TABLE s3_outbox (
    pk bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    org_pk bigint NOT NULL,
    access_key_id text,  -- null: the org itself
    xid xid8 NOT NULL DEFAULT pg_current_xact_id(),
    created_at timestamptz NOT NULL DEFAULT now(),
    due_at timestamptz NOT NULL DEFAULT now(),
    attempts integer NOT NULL DEFAULT 0
);
CREATE INDEX s3_outbox_org ON s3_outbox (org_pk, xid) WHERE access_key_id IS NULL;
CREATE INDEX s3_outbox_key ON s3_outbox (access_key_id) WHERE access_key_id IS NOT NULL;

-- Orders the states of an org sent to the S3 service: taken after reading the outbox and before
-- reading the state, so a higher version holds every change a lower one was sent for.
CREATE SEQUENCE s3_tenant_version;

CREATE FUNCTION s3_outbox_orgs(orgs bigint[]) RETURNS void LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO s3_outbox (org_pk)
    SELECT DISTINCT changed.pk FROM unnest(orgs) AS changed (pk)
    WHERE changed.pk IS NOT NULL AND NOT EXISTS (
        SELECT FROM s3_outbox o
        WHERE o.org_pk = changed.pk AND o.access_key_id IS NULL AND o.xid = pg_current_xact_id()
    );
    IF FOUND THEN
        PERFORM pg_notify('s3_outbox', '');
    END IF;
END
$$;

-- For statements, with the rows they changed in `changed`. An org's principals include super
-- admins only while they have a key in it, so theirs change the org too. A key that went with
-- its user no longer says which kind they were.
CREATE FUNCTION s3_outbox_keys() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO s3_outbox (org_pk, access_key_id) SELECT org_pk, access_key_id FROM changed;
    IF FOUND THEN
        PERFORM pg_notify('s3_outbox', '');
        PERFORM s3_outbox_orgs(ARRAY(
            SELECT DISTINCT c.org_pk FROM changed c LEFT JOIN users u ON u.pk = c.user_pk
            WHERE u.is_superadmin IS NOT FALSE AND NOT EXISTS (
                SELECT FROM memberships m WHERE m.user_pk = c.user_pk AND m.org_pk = c.org_pk
            )
        ));
    END IF;
    RETURN NULL;
END
$$;
CREATE FUNCTION s3_outbox_changed() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    PERFORM s3_outbox_orgs(ARRAY(SELECT DISTINCT org_pk FROM changed));
    RETURN NULL;
END
$$;
-- Uploads deleted with their model find no org here: the trigger on `models` names it.
CREATE FUNCTION s3_outbox_uploads() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    PERFORM s3_outbox_orgs(ARRAY(
        SELECT DISTINCT m.org_pk FROM changed c JOIN models m ON m.pk = c.model_pk
        WHERE c.state = 'open'
    ));
    RETURN NULL;
END
$$;

-- For rows, so that a WHEN clause can compare them.
CREATE FUNCTION s3_outbox_org() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    PERFORM s3_outbox_orgs(ARRAY[coalesce(NEW.pk, OLD.pk)]);
    RETURN NULL;
END
$$;
CREATE FUNCTION s3_outbox_row() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    PERFORM s3_outbox_orgs(ARRAY[OLD.org_pk, NEW.org_pk]);
    RETURN NULL;
END
$$;
CREATE FUNCTION s3_outbox_upload() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    PERFORM s3_outbox_orgs(ARRAY(
        SELECT DISTINCT org_pk FROM models WHERE pk IN (OLD.model_pk, NEW.model_pk)
    ));
    RETURN NULL;
END
$$;
CREATE FUNCTION s3_outbox_user() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    PERFORM s3_outbox_orgs(ARRAY(SELECT DISTINCT org_pk FROM s3_keys WHERE user_pk = NEW.pk));
    RETURN NULL;
END
$$;

-- Not updates: only `last_used_at` of a key changes.
CREATE TRIGGER s3_keys_outbox_insert AFTER INSERT ON s3_keys
    REFERENCING NEW TABLE AS changed FOR EACH STATEMENT EXECUTE FUNCTION s3_outbox_keys();
CREATE TRIGGER s3_keys_outbox_delete AFTER DELETE ON s3_keys
    REFERENCING OLD TABLE AS changed FOR EACH STATEMENT EXECUTE FUNCTION s3_outbox_keys();

CREATE TRIGGER orgs_s3_outbox AFTER INSERT OR DELETE ON orgs
    FOR EACH ROW EXECUTE FUNCTION s3_outbox_org();
CREATE TRIGGER orgs_s3_outbox_update AFTER UPDATE OF s3_key_max_ttl, deleted_at ON orgs
    FOR EACH ROW WHEN (
        OLD.s3_key_max_ttl IS DISTINCT FROM NEW.s3_key_max_ttl
        OR (OLD.deleted_at IS NULL) <> (NEW.deleted_at IS NULL)
    ) EXECUTE FUNCTION s3_outbox_org();

-- Not updates: every role has the same access.
CREATE TRIGGER memberships_s3_outbox_insert AFTER INSERT ON memberships
    REFERENCING NEW TABLE AS changed FOR EACH STATEMENT EXECUTE FUNCTION s3_outbox_changed();
CREATE TRIGGER memberships_s3_outbox_delete AFTER DELETE ON memberships
    REFERENCING OLD TABLE AS changed FOR EACH STATEMENT EXECUTE FUNCTION s3_outbox_changed();
CREATE TRIGGER users_s3_outbox AFTER UPDATE OF is_superadmin ON users
    FOR EACH ROW WHEN (OLD.is_superadmin <> NEW.is_superadmin)
    EXECUTE FUNCTION s3_outbox_user();

CREATE TRIGGER s3_buckets_outbox_insert AFTER INSERT ON s3_buckets
    REFERENCING NEW TABLE AS changed FOR EACH STATEMENT EXECUTE FUNCTION s3_outbox_changed();
CREATE TRIGGER s3_buckets_outbox_delete AFTER DELETE ON s3_buckets
    REFERENCING OLD TABLE AS changed FOR EACH STATEMENT EXECUTE FUNCTION s3_outbox_changed();
CREATE TRIGGER s3_buckets_outbox_update
    AFTER UPDATE OF org_pk, name, upstream_name, managed, deleted_at ON s3_buckets
    FOR EACH ROW WHEN (
        (OLD.org_pk, OLD.name, OLD.upstream_name, OLD.managed)
            IS DISTINCT FROM (NEW.org_pk, NEW.name, NEW.upstream_name, NEW.managed)
        OR (OLD.deleted_at IS NULL) <> (NEW.deleted_at IS NULL)
    ) EXECUTE FUNCTION s3_outbox_row();

CREATE TRIGGER projects_s3_outbox_insert AFTER INSERT ON projects
    REFERENCING NEW TABLE AS changed FOR EACH STATEMENT EXECUTE FUNCTION s3_outbox_changed();
CREATE TRIGGER projects_s3_outbox_delete AFTER DELETE ON projects
    REFERENCING OLD TABLE AS changed FOR EACH STATEMENT EXECUTE FUNCTION s3_outbox_changed();
CREATE TRIGGER projects_s3_outbox_update AFTER UPDATE OF org_pk, deleted_at ON projects
    FOR EACH ROW WHEN (
        OLD.org_pk <> NEW.org_pk OR (OLD.deleted_at IS NULL) <> (NEW.deleted_at IS NULL)
    ) EXECUTE FUNCTION s3_outbox_row();

-- A new model has no upload yet.
CREATE TRIGGER models_s3_outbox_delete AFTER DELETE ON models
    REFERENCING OLD TABLE AS changed FOR EACH STATEMENT EXECUTE FUNCTION s3_outbox_changed();
CREATE TRIGGER models_s3_outbox_update AFTER UPDATE OF org_pk, prefix, deleted_at ON models
    FOR EACH ROW WHEN (
        (OLD.org_pk, OLD.prefix) IS DISTINCT FROM (NEW.org_pk, NEW.prefix)
        OR (OLD.deleted_at IS NULL) <> (NEW.deleted_at IS NULL)
    ) EXECUTE FUNCTION s3_outbox_row();
CREATE TRIGGER model_uploads_s3_outbox_insert AFTER INSERT ON model_uploads
    REFERENCING NEW TABLE AS changed FOR EACH STATEMENT EXECUTE FUNCTION s3_outbox_uploads();
CREATE TRIGGER model_uploads_s3_outbox_delete AFTER DELETE ON model_uploads
    REFERENCING OLD TABLE AS changed FOR EACH STATEMENT EXECUTE FUNCTION s3_outbox_uploads();
CREATE TRIGGER model_uploads_s3_outbox_update
    AFTER UPDATE OF state, user_pk, model_pk ON model_uploads
    FOR EACH ROW WHEN (
        (OLD.state = 'open' OR NEW.state = 'open')
        AND (OLD.state, OLD.user_pk, OLD.model_pk)
            IS DISTINCT FROM (NEW.state, NEW.user_pk, NEW.model_pk)
    ) EXECUTE FUNCTION s3_outbox_upload();
