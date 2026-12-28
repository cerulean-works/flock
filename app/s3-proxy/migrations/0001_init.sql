-- The proxy's own database (047, D304). Ids of tenants and principals are opaque text.

CREATE TABLE settings (
    single boolean PRIMARY KEY DEFAULT true CHECK (single),
    -- Secrets of keys are its HMAC of their id. Set once.
    key_secret text,
    -- When the first fill was complete: proxies serve from then on.
    ready_at timestamptz
);
INSERT INTO settings DEFAULT VALUES;

CREATE TABLE tenants (
    id text PRIMARY KEY,
    version bigint NOT NULL,
    key_max_ttl bigint, -- seconds; NULL: keys may live forever
    deleted boolean NOT NULL DEFAULT false
);

CREATE TABLE principals (
    tenant text NOT NULL REFERENCES tenants ON DELETE CASCADE,
    id text NOT NULL,
    PRIMARY KEY (tenant, id)
);

CREATE TABLE buckets (
    tenant text NOT NULL REFERENCES tenants ON DELETE CASCADE,
    name text NOT NULL,
    upstream_name text NOT NULL,
    alias text,
    created_at timestamptz NOT NULL,
    guards jsonb NOT NULL DEFAULT '[]',
    PRIMARY KEY (tenant, name)
);

CREATE TABLE grants (
    tenant text NOT NULL REFERENCES tenants ON DELETE CASCADE,
    id text NOT NULL,
    principal text, -- NULL: everyone in the tenant
    bucket text NOT NULL,
    prefix text NOT NULL,
    last_used_at timestamptz,
    PRIMARY KEY (tenant, id)
);

-- No reference to tenants: a key can be imported before its tenant, and a revocation recorded
-- for a key this database never had (its tenant, principal and created_at are then NULL).
CREATE TABLE keys (
    access_key_id text PRIMARY KEY,
    tenant text,
    principal text,
    name text NOT NULL DEFAULT '',
    read_only boolean NOT NULL DEFAULT false,
    created_at timestamptz,
    expires_at timestamptz,
    revoked_at timestamptz,
    last_used_at timestamptz,
    CHECK (revoked_at IS NOT NULL OR (tenant IS NOT NULL AND principal IS NOT NULL AND created_at IS NOT NULL))
);
CREATE INDEX keys_tenant ON keys (tenant) WHERE revoked_at IS NULL;
