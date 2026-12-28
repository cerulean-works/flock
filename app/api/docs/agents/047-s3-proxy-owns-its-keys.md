# 047: the S3 proxy owns its keys, and Flock issues them through a contract

| | |
| --- | --- |
| Status | implemented, pending review |
| Date | 2026-12-22 |
| Builds on | [009](009-s3-proxy.md) (D53 to D61: org buckets, keys, lifetimes, the proxy), [039](039-rust-s3-proxy.md) (D270: the Rust proxy), [046](046-runs-cells-and-invalidations.md) (D303: row triggers) |
| Replaces | the proxy reading Flock's tables (D61), its `flock_instances` row (D147), and the Python proxy |

## 1. Goal

The S3 proxy reads Flock's database for every key it doesn't have cached. So:
- every edge node holds Flock's database password
- the proxy knows Flock's tables, and is rebuilt and redeployed with every migration
- Flock can't use another S3 service, such as Cloudflare R2, because its keys only mean something to this proxy

After this change, **Flock decides who may access what, and the S3 side issues keys and enforces them.** The proxy keeps keys, buckets and permissions in a database of its own. Flock talks to it through a small contract that other systems can implement too.

**Clients don't change.** A key is still an access key ID and a secret, signed with AWS Signature V4. Existing keys keep working.

S3 also stops being optional: Flock refuses to start without it (D311).

Not in scope: the R2 and AWS adapters (section 6 checks that they fit), run files in S3, and porting Flock's API to Rust.

---

## 2. What was found

Prod on 2026-12-22:

| | |
| --- | --- |
| Keys | 3,844: 3,840 temporary (8 h) and 4 long-lived (30 and 365 days) |
| New keys | about 78 a minute at peak |
| Keys in use | 318 in an hour, 30 in 2 minutes |
| Buckets | 14 in the largest org, 16 in all |

So a row per key is cheap, temporary keys included.

What the proxy asks Flock's database today, and what a generic proxy needs instead:

| Today | Instead |
| --- | --- |
| `s3_keys`, `users`, `memberships`: whose key, and are they still in the org (any role may write) | `keys`, and the tenant's `principals` |
| `orgs.s3_key_max_ttl` | `tenants.key_max_ttl` |
| `s3_buckets` | `buckets` |
| `model_uploads`: `flock-models` takes writes only into an open upload's folder, by its user | a guard on the bucket, and a grant per open upload |
| `projects`: `-projects/{pk}/` of `flock-datasets` takes writes only for a live project | a guard on `-projects/`, and a grant per live project |

---

## 3. Design decisions

### D304. The proxy has its own database

A database `flock_s3` with its own role, on the PostgreSQL server Flock already runs. The role can't connect to Flock's database, and Flock doesn't connect to this one. The proxy applies its own migrations at startup, under an advisory lock, and only ones that the release before works with. So a proxy accepts a database that a later release migrated.

```
tenants     id, version, key_max_ttl, deleted
principals  tenant, id
buckets     tenant, name, upstream_name, alias, created_at, guards (json)
grants      tenant, id, principal (null: everyone in the tenant), bucket, prefix, last_used_at
keys        access_key_id, tenant, principal, name, read_only, created_at, expires_at, revoked_at, last_used_at
settings    key_secret, ready_at
```

- A **tenant** is an org, and a **principal** is a user in an org. The proxy treats their ids as opaque text (`org:1`, `org:1/user:7`).
- **`alias`** keeps `flock-datasets` reachable by its upstream name, which forks and blends rely on (D172).
- **Secrets aren't stored.** As today (D55), a secret is an HMAC of the key's ID. Flock hands its HMAC secret over once, so existing keys stay valid.
- **A revoked key keeps its row** with `revoked_at` until it would have expired (at least a day), so a late import can't bring it back.

Flock's API creates the role and the database at startup if they're missing (`FLOCK_S3_DB_PASSWORD`), since it already connects as the owner of the server.

Not tables inside Flock's database: the edge nodes would keep its password, and the two would keep migrating together.

### D305. Guards and grants replace the rules about uploads and projects

A **guard** marks a folder of a bucket (or all of it) as closed to writes. A **grant** opens one folder below a guard. A write under a guard needs a grant for its folder.

| Bucket | Guard | Grants |
| --- | --- | --- |
| `flock-models` | everything; no deletes or copies, even with a grant | `{model}/u/{ulid}/` for the upload's user, from its start to its commit |
| `flock-datasets` | `-projects/`; deletes allowed, so leftovers can be removed | `-projects/{pk}/` for the whole org, while the project lives |

This keeps today's behaviour, including that an upload's folder closes when it's committed, but the proxy no longer knows what an upload or a project is. Committing waits for the proxy to confirm that the grant is gone before it answers.

`grants.last_used_at` replaces the proxy's writes to `model_uploads.last_activity_at`. Flock reads it before it expires an idle upload.

### D306. A private admin API, in a service of its own

`flock-s3-proxy admin` serves it on port 8091, and nothing else. It runs as the service `flock-s3-admin`, on the `internal` network with no Traefik route. Every call but `/healthz` needs `Authorization: Bearer $FLOCK_S3_ADMIN_TOKEN`. Edge nodes don't get the token.

It is separate from the proxies because they aren't healthy until Flock has filled the database (section 5), and Swarm sends no traffic to a task that isn't healthy.

Both listen at once and answer `503` for as long as their database isn't there or isn't migrated, and a proxy also until it is filled. If they exited instead, Swarm would roll the update back before the API had made the database. Both exit at once when a setting is missing or wrong.

Bodies are JSON, and times are epoch seconds. Errors are `{"error": code, "message": text}`.

| Call | |
| --- | --- |
| `GET /healthz` | 200 once migrated and connected |
| `GET /v1/status` | `{ready, has_key_secret, tenants, keys}` |
| `PUT /v1/key-secret` `{secret}` | sets the HMAC secret; repeating it is fine, a different one is `409 secret_differs` |
| `PUT /v1/tenant` | replaces a tenant (below); answers `{applied, changed}` |
| `POST /v1/ready` | the data is complete as of now: after the first fill, and after every full comparison |
| `POST /v1/keys` `{tenant, principal, name, read_only, expires_at}` | issues a key: `201 {access_key_id, secret_access_key, created_at, expires_at}`. Adds the principal if it's missing. `404 unknown_tenant`, `422 expiry_too_long` |
| `POST /v1/keys/import` `{keys: [{access_key_id, tenant, principal, name, read_only, created_at, expires_at}]}` | adds keys that exist already; known and revoked ones are left alone. `{added}` |
| `POST /v1/keys/revoke` `{access_key_ids}` | `{revoked}`; unknown ones are recorded as revoked too |
| `POST /v1/keys/usage` `{access_key_ids}` | `{usage: {id: last_used_at or null}}` |
| `POST /v1/grants/usage` `{tenant, ids}` | the same for grants |

`PUT /v1/tenant`:

```json
{
  "tenant": "org:1", "version": 4711, "deleted": false, "key_max_ttl": 31536000,
  "principals": ["org:1/user:7"],
  "buckets": [{"name": "flock-models", "upstream_name": "00001-flock-models", "alias": null, "created_at": 1.0,
               "guards": [{"prefix": "", "allow_delete": false, "message": "…"}]}],
  "grants": [{"id": "upload:01J…", "principal": "org:1/user:7", "bucket": "flock-models", "prefix": "m/u/01J…/"}],
  "keys": ["FLK…"]
}
```

- A version at or below the stored one is ignored (`applied: false`). So retries and reordering are harmless.
- `changed` counts what differed, by kind, for the log.
- `keys` is optional: all the keys that should work. Others of the tenant are revoked, except those made in the last 10 minutes, whose row in Flock may not have been committed when Flock read its list.
- A grant that stays keeps its `last_used_at`.

### D307. How the proxy answers a request

1. Look up the key, and its principal and tenant, normally from memory.
2. Check the signature, then the expiry and the tenant's maximum lifetime (lowering the maximum still applies to existing keys, D56).
3. Check that the principal is active, and that the key's tenant has the bucket.
4. For a write: the key isn't read-only, and any guard has a matching grant.

**Caching:**
- **Changes arrive by `NOTIFY flock_s3`**, with `key:<id>` or `tenant:<id>`, so only that entry is dropped. Revocation is close to immediate on every proxy.
- **While the listening connection is up**, entries last 5 minutes. When it's down, they are checked again after 10 seconds, the lifetime they have today.
- **While PostgreSQL can't be reached**, a key the proxy has already checked keeps working for up to 15 minutes since it was last confirmed. A key revoked during the outage can work that long too. Unknown keys get `503`, which S3 clients retry.
- **A refusal is never cached.** Before refusing for a missing bucket or grant, the proxy reads the tenant again, at most once a second per tenant. So a new bucket, project or upload works at once.
- **Many requests for one uncached key cause one lookup**, and lookups in flight are capped, so a burst can't take every connection.

`last_used_at` is written in one statement a minute per process, instead of one per key.

### D308. Flock sends changes through an outbox

A change in Flock and its effect on the proxy are in two databases, so one can't be in the other's transaction. Losing a revocation is the case that matters.

**Triggers write to `s3_outbox`** in the same transaction as the change. A row only says what to look at again: a key or an org.

| Row | Written when |
| --- | --- |
| key | a row of `s3_keys` is inserted or deleted, by a cascade too (signing out, or deleting an API key or a user) |
| org | its maximum key lifetime or deletion changes, or a membership, a super admin, a bucket, a project, a model or a model upload of it changes |

`s3_keys` stays as Flock's own record of the keys it asked for: whose, from which session, under what name. The foreign keys that delete them are what turns "signed out" into "revoked".

**Delivery.** Flock's API takes a version from a sequence, then reads the org's current state, sends it, and deletes the row once the proxy confirms. The version is taken before the read, so a higher version never holds older data, whichever replica sends it. Rows are sent as soon as they're committed (`NOTIFY`), and retried with backoff.

**Every 10 minutes** each org's full state is sent, with its list of keys. That repairs any difference, and a difference is logged as a warning.

**What waits for the proxy:** issuing a key, creating a bucket, opening an upload and committing one. They check first that the admin API answers, and fail with `502` before changing anything if it doesn't. Deleting a key in the UI removes the row, then waits up to 5 seconds for the revocation; after that the outbox carries on.

### D309. The contract

Flock's code uses this interface and nothing specific to the proxy:

```python
class KeyProvider(Protocol):
    limits: Limits  # longest key lifetime, buckets per key, can one key be revoked?

    async def issue(self, request: KeyRequest) -> list[Credential]: ...
    async def revoke(self, access_key_ids: Sequence[str]) -> None: ...
    async def put_tenant(self, state: TenantState) -> Applied: ...
    async def key_usage(self, access_key_ids: Sequence[str]) -> dict[str, float | None]: ...
    async def grant_usage(self, tenant: str, ids: Sequence[str]) -> dict[str, float | None]: ...

    async def check(self) -> None: ...  # raises unless it can take changes now
    async def prepare(self, secret: str) -> None: ...  # what existing keys' secrets derive from
    async def adopt(self, keys: Sequence[ExistingKey]) -> int: ...  # how many were new
    async def ready(self) -> None: ...  # everything has been sent
    async def close(self) -> None: ...
```

- **`KeyRequest`** holds the principal, read-only or not, the name and the lifetime.
- **`Credential`** holds the endpoint, region, access key ID, secret, expiry, the bucket names it covers (none: all the org's), and a **session token, which is empty for our proxy**. R2 and AWS temporary keys need one.
- **`check`** is what the calls that wait for the proxy ask first (D308).
- **`prepare`, `adopt` and `ready`** are the first fill (section 5), which the API repeats at every start. A provider with no keys to take over does nothing in them.
- **`limits`** drives the UI. The org's temporary and maximum key lifetimes stay settings on the org page, as they are today, and offer only what the provider supports.

Presigned links are made by Flock from an issued key, as today. The browser key is kept in memory for its session and issued again after a restart, since a secret can't be read back.

### D310. The Python proxy is removed

Prod runs the Rust proxy. `s3_proxy/{app,auth,drain,chunked}.py` served only tests and a benchmark, and would need all of the above built twice. Of the rest, what Flock's API uses stays: `upstream.py`, signing and presigning in `sigv4.py`, and reading answers in `s3xml.py`. Tests of what went are now the crate's own.

The S3 tests then always run against the Rust binary: `FLOCK_TEST_S3_PROXY` if set, else a local `cargo build`, else a Docker build. What they build is kept in `~/.cache/flock-tests`, by the hash of its sources. Each test flock has a proxy database, an admin API and a proxy of its own.

### D311. Flock needs S3

The API refuses to start without the S3 server's settings, the public URL and the admin API's, and says which are missing. The "S3 is off" paths go, from the API to the dashboard. The Compose files include a small S3 server and start the proxy by default, so `docker compose up` still works with no setup.

Run files don't move: `FLOCK_FILES_BACKEND=local` stays the default until they have a bucket of their own.

---

## 4. When something is down

| Down | Effect |
| --- | --- |
| Flock's API | S3 works. No new keys; revocations wait in the outbox |
| PostgreSQL | Keys seen before work for up to 15 minutes; others get `503` |
| `flock-s3-admin` | S3 works. No new keys; revocations wait in the outbox |
| One edge proxy | Its node's traffic moves to the others, as today |

An edge node still holds the master key of the S3 server and the database login of `flock_s3`. Someone who takes one over can still reach every object. They can no longer reach Flock's accounts and runs.

---

## 5. Rolling out

One release, one deploy.

**Before merging**, on prod: set `FLOCK_S3_DB_PASSWORD` and `FLOCK_S3_ADMIN_TOKEN` in Dokploy. The stack file requires both, so a deploy without them fails before it changes anything.

**What the deploy does:**
1. The new API migrates Flock's database (outbox and triggers) and creates the role and the database `flock_s3`.
2. `flock-s3-admin` waits for that database and migrates it. The proxies wait too.
3. The API sends the HMAC secret, every org and every key, then `ready`.
4. The new proxies answer `503` on `/healthz` until `ready`. Swarm starts them next to the old ones and stops those only once the new ones are healthy, so the old proxies serve until the data is complete. If it never completes, the update rolls back.

**While both run**, either kind of proxy accepts every key: `s3_keys` has a row for each, made by either release, and the triggers send each to the new database. Secrets are derived the same way. A key issued by the old API takes about 10 ms to reach the new proxies, longer under load. So for 15 minutes after it starts, a proxy looks an unknown key up twice more, over 200 ms, before it refuses it.

**Rolling back** is a redeploy of the release before. It reads Flock's tables, which stay complete. Only `last_used_at` is behind. So the triggers on `s3_invalidate` stay for now, and a later release drops them.

**Rolling out again** needs one step: setting `ready_at` to NULL in the proxy's database, which makes it like the first rollout, and rolls the proxies back if the API never fills it. If that's forgotten, this limits the harm. The proxy's database is then as old as the rollback, but the outbox has collected what changed since. Flock confirms the data (`ready_at`) after a fill, which delivers what waited first, and after each comparison. A proxy that starts with data unconfirmed for 15 minutes waits for that, for 5 minutes at most. After that it serves what there is, so that S3 can start without Flock's API. A rollout within 15 minutes of the last confirmation doesn't wait. Either way, if the new API then fails, old data stays in use beside the old API.

There is no period in which old and new decisions are compared on prod. Instead, a test (`tests/s3/test_old_proxy.py`) runs the release before and this one on one dataset and compares their answers to the same requests. Two differences are meant. A folder under `-projects/` has to be the project's exact number. `-projects/05/x` and a trailing line break used to pass for project 5, and are refused now. And object keys with a `.` or `..` between slashes get a `400`. They never worked: the proxy checked and signed one path, and its HTTP client resolved the dots and asked the storage for another, which refused the signature.

---

## 6. Does the contract fit other systems?

| | Our proxy | R2 temporary keys | AWS STS |
| --- | --- | --- | --- |
| Session token | no | yes | yes |
| Buckets per key | all | **one** | limited by a 2,048-character policy |
| Longest lifetime | any | 7 days | 12 hours |
| Revoke one key | yes | no, only the parent token | no, only everything issued before a time |
| Folder limits | guards and grants | prefixes in the key | policy |
| Clients connect to | the proxy | R2 | S3 |

- `issue` returns a list because R2 needs a key per bucket.
- A provider that can't guard folders gets keys limited to them instead: a separate key per model upload, for example. Such a key can still write after the commit, until it expires. An adapter has to deal with that, for example by copying the files on commit.
- Flock's client needs session token support before the first such adapter. It isn't needed now.

---

## 7. Tests

- The existing S3 suite, unchanged but for its setup. It covers keys, roles, uploads and projects.
- The old and the new proxy answer the same requests alike: every kind of key (valid, expired, too old, read-only, revoked, of a former member, of a super admin), bucket, upload and project folder, crossed with every operation.
- Revoking through each path (UI, sign-out, leaving an org, deleting a user or org) refuses the key on two proxies within a second.
- With the admin API down, a revocation arrives once it's back. With PostgreSQL down, a known key works, an unknown one gets `503`, and after 15 minutes both do.
- State delivered twice or out of order ends the same.
- 2,000 simultaneous requests with one uncached key cause one lookup, and 2,000 with different keys stay within the cap.
- A bucket, project or upload works on the first request after it's created.
- A proxy isn't healthy before `ready`.

## 8. Known gaps

- Buckets are recorded in both databases. The 10-minute sync repairs differences, but they can exist in between.
- PostgreSQL is still shared, so its restart affects both, softened by the 15 minutes.
- The admin API runs as one replica. A second needs no design change.
- `ready` is never withdrawn, so a proxy can't tell that its database is old (see rolling out again, section 5).
- The last-used time of keys is read from the proxy when they're listed, so it's missing while the admin API is down.
