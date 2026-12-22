-- Send cache invalidations for rows that change, not for statements that change none (046,
-- D303). Background work deletes expired sessions and emptied projects and orgs every 5 s, and
-- a statement trigger fires even when there are none, so every API replica and S3 proxy kept
-- dropping its whole cache. PostgreSQL sends equal notifications of one transaction once, so a
-- change to many rows is still one message. CREATE OR REPLACE TRIGGER doesn't block reads.

CREATE OR REPLACE TRIGGER s3_keys_invalidate AFTER DELETE ON s3_keys
    FOR EACH ROW EXECUTE FUNCTION s3_invalidate();
CREATE OR REPLACE TRIGGER s3_buckets_invalidate AFTER INSERT OR UPDATE OR DELETE ON s3_buckets
    FOR EACH ROW EXECUTE FUNCTION s3_invalidate();
CREATE OR REPLACE TRIGGER memberships_s3_invalidate
    AFTER INSERT OR UPDATE OR DELETE ON memberships
    FOR EACH ROW EXECUTE FUNCTION s3_invalidate();
CREATE OR REPLACE TRIGGER orgs_s3_invalidate
    AFTER UPDATE OF s3_ephemeral_ttl, s3_key_max_ttl, deleted_at OR DELETE ON orgs
    FOR EACH ROW EXECUTE FUNCTION s3_invalidate();
CREATE OR REPLACE TRIGGER users_s3_invalidate AFTER UPDATE OF is_superadmin OR DELETE ON users
    FOR EACH ROW EXECUTE FUNCTION s3_invalidate();
CREATE OR REPLACE TRIGGER projects_s3_invalidate
    AFTER INSERT OR UPDATE OF deleted_at OR DELETE ON projects
    FOR EACH ROW EXECUTE FUNCTION s3_invalidate();

CREATE OR REPLACE TRIGGER users_auth_invalidate AFTER INSERT OR UPDATE OR DELETE ON users
    FOR EACH ROW EXECUTE FUNCTION flock_auth_invalidate();
CREATE OR REPLACE TRIGGER memberships_auth_invalidate
    AFTER INSERT OR UPDATE OR DELETE ON memberships
    FOR EACH ROW EXECUTE FUNCTION flock_auth_invalidate();
CREATE OR REPLACE TRIGGER api_keys_auth_invalidate AFTER INSERT OR UPDATE OR DELETE ON api_keys
    FOR EACH ROW EXECUTE FUNCTION flock_auth_invalidate();
CREATE OR REPLACE TRIGGER sessions_auth_invalidate AFTER INSERT OR UPDATE OR DELETE ON sessions
    FOR EACH ROW EXECUTE FUNCTION flock_auth_invalidate();
CREATE OR REPLACE TRIGGER orgs_auth_invalidate AFTER UPDATE OF deleted_at OR DELETE ON orgs
    FOR EACH ROW EXECUTE FUNCTION flock_auth_invalidate();
