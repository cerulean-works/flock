# 047: the S3 proxy owns its keys, and Flock issues them through a contract

| | |
| --- | --- |
| Status | proposed, not implemented |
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
| `s3_keys`, `users`, `memberships`: whose key, and are they still in the org (any role may write) | `keys` and `principals` |
| `orgs.s3_key_max_ttl` | `tenants.key_max_ttl` |
| `s3_buckets` | `buckets` |
| `model_uploads`: `flock-models` takes writes only into an open upload's folder, by its user | a guard on the bucket, and a grant per open upload |
| `projects`: `-projects/{pk}/` of `flock-datasets` takes writes only for a live project | a guard on `-projects/`, and a grant per live project |

---

## 3. Design decisions

### D304. The proxy has its own database

A database `flock_s3` with its own role, on the PostgreSQL server Flock already runs. The role can't connect to Flock's database, and Flock doesn't connect to this one. The proxy applies its own migrations at startup, under an advisory lock, and only ones that the release before works with.

```
tenants     id, key_max_ttl
principals  id, tenant, active
keys        access_key_id, principal, name, read_only, labels, created_at, expires_at, last_used_at
buckets     tenant, name, upstream_name, alias, guards, created_at
grants      id, tenant, principal (null: everyone in the tenant), bucket, prefix, last_used_at
settings    the secret that keys' secrets are derived from
```

- A **tenant** is an org, and a **principal** is a user in an org. The proxy treats their ids as opaque text (`org:1`, `org:1/user:7`).
- **`labels`** say what a key came from, such as `session:123`, so signing out can revoke by label.
- **`alias`** keeps `flock-datasets` reachable by its upstream name, which forks and blends rely on (D172).
- **Secrets aren't stored.** As today (D55), a secret is an HMAC of the key's ID. The proxy copies the HMAC secret from Flock's `meta` once, so existing keys stay valid.

Not tables inside Flock's database: the edge nodes would keep its password, and the two would keep migrating together.

### D305. Guards and grants replace the rules about uploads and projects

A **guard** marks a folder of a bucket (or all of it) as closed to writes. A **grant** opens one folder below a guard. A write under a guard needs a grant for its folder.

| Bucket | Guard | Grants |
| --- | --- | --- |
| `flock-models` | everything; no deletes or copies, even with a grant | `{model}/u/{ulid}/` for the upload's user, from its start to its commit |
| `flock-datasets` | `-projects/`; deletes allowed, so leftovers can be removed | `-projects/{pk}/` for the whole org, while the project lives |

This keeps today's behaviour, including that an upload's folder closes when it's committed, but the proxy no longer knows what an upload or a project is. Committing removes the grant first and waits for the proxy to confirm, then checks the files.

`grants.last_used_at` replaces the proxy's writes to `model_uploads.last_activity_at`. Flock reads it before it expires an idle upload.

### D306. A private admin API

The same binary serves it on a second port (8091), only when `FLOCK_S3_ADMIN_TOKEN` is set. That is the `flock-s3` service on the manager. The port has no Traefik route, and edge nodes don't get the token.

| Call | |
| --- | --- |
| `POST /v1/keys` | issue a key; the only answer that holds its secret |
| `GET /v1/keys?principal=` | list keys, with `last_used_at` |
| `DELETE /v1/keys/{id}`, `DELETE /v1/keys?label=` | revoke one key, or all with a label |
| `PUT` / `DELETE /v1/tenants/…`, `/principals/…`, `/buckets/…`, `/grants/…` | set or remove one of them; repeating a call changes nothing |
| `PUT /v1/tenants/{id}/state` | replace a tenant's principals, buckets and grants in one go |

`PUT` calls carry a version from Flock, and the proxy ignores one older than what it has. So retries and reordering are harmless.

### D307. How the proxy answers a request

1. Look up the key, and its principal and tenant, normally from memory.
2. Check the signature, then the expiry and the tenant's maximum lifetime (lowering the maximum still applies to existing keys, D56).
3. Check that the principal is active, and that the key's tenant has the bucket.
4. For a write: the key isn't read-only, and any guard has a matching grant.

**Caching:**
- **Changes arrive by `NOTIFY`**, naming the key or tenant that changed, so only that entry is dropped. Revocation is close to immediate on every proxy.
- **While the listening connection is up**, entries last 5 minutes. When it's down, they are checked again after 10 seconds, the lifetime they have today.
- **While PostgreSQL can't be reached**, a key the proxy has already checked keeps working for up to 15 minutes since it was last confirmed. A key revoked during the outage can work that long too. Unknown keys get `503`, which S3 clients retry.
- **A refusal is never cached.** Before refusing for a missing bucket or grant, the proxy reads the tenant again, at most once a second per tenant. So a new bucket, project or upload works at once.
- **Many requests for one uncached key cause one lookup**, and lookups in flight are capped, so a burst can't take every connection.

`last_used_at` is written in one statement a minute per process, instead of one per key.

### D308. Flock sends changes through an outbox

A change in Flock and its effect on the proxy are in two databases, so one can't be in the other's transaction. Losing a revocation is the case that matters.

- **Triggers write to an `s3_outbox` table** in the same transaction as the change: a session, API key, user, membership or org removed, an org's maximum changed, a project created or deleted, an upload opened or closed. Row triggers catch cascades too, so no code path can forget one.
- **Flock's API delivers them at once** and retries until the proxy confirms. An admin API that is down delays a revocation, but can't lose it.
- **Every 10 minutes Flock sends each tenant's full state** (`PUT …/state`). That repairs any difference, and a difference is logged as a bug.

Issuing a key, revoking one in the UI, creating a bucket and opening an upload wait for the proxy's answer instead, so what the user sees is true. If the admin API is down, they fail with `502`.

### D309. The contract

Flock's code uses this interface and nothing specific to the proxy:

```python
class KeyProvider(Protocol):
    limits: Limits  # longest key lifetime, buckets per key, can one key be revoked?

    async def issue(self, request: KeyRequest) -> list[Credential]: ...
    async def keys(self, principal: str) -> list[KeyInfo]: ...
    async def revoke(self, *, key: str | None = None, label: str | None = None) -> None: ...
    async def sync(self, change: Change) -> None: ...
```

- **`KeyRequest`** holds the principal, the buckets and folders (default: all the tenant's), read-only or not, the lifetime and the labels.
- **`Credential`** holds the endpoint, region, access key ID, secret, expiry, the bucket names it covers, and a **session token, which is empty for our proxy**. R2 and AWS temporary keys need one.
- **`limits`** drives the UI. The org's temporary and maximum key lifetimes stay settings on the org page, as they are today, and offer only what the provider supports.

Presigned links are made by Flock from an issued key, as today. The browser key is kept in memory for its session and issued again after a restart, since a secret can't be read back.

### D310. The Python proxy is removed

Prod runs the Rust proxy. `s3_proxy/{app,auth,drain}.py` serve only tests and a benchmark, and would need all of the above built twice. `sigv4.py`, `chunked.py`, `s3xml.py` and `upstream.py` stay where Flock's API uses them.

The S3 tests then always run against the Rust binary: `FLOCK_TEST_S3_PROXY` if set, else a local `cargo build`, else a Docker build cached by the source's hash.

---

## 4. When something is down

| Down | Effect |
| --- | --- |
| Flock's API | S3 works. No new keys; revocations wait in the outbox |
| PostgreSQL | Keys seen before work for up to 15 minutes; others get `503` |
| The `flock-s3` service on the manager | The edge proxies serve on. No new keys; revocations wait |
| One edge proxy | Its node's traffic moves to the others, as today |

An edge node still holds the master key of the S3 server and the database login of `flock_s3`. Someone who takes one over can still reach every object. They can no longer reach Flock's accounts and runs.

---

## 5. Rolling out

Each step is one PR and one deploy, and can be undone by a setting until step 5.

1. **The proxy's database and admin API.** Nothing uses them yet. Needs, once, on prod: the `flock_s3` database and role, and two new secrets in Dokploy.
2. **Flock fills it.** The outbox and the full sync, including every existing key. `s3_keys` stays the source of truth, and a new key is written to both before the client gets it.
3. **Shadow mode.** `FLOCK_S3_AUTH=shadow`: the proxy still decides from Flock's database, also works out the answer from its own, and logs every difference. Runs for at least three days, and moves on only with no unexplained difference.
4. **Switch.** `FLOCK_S3_AUTH=own`, on `flock-s3` first and then on the edge nodes. Setting it back undoes it, since both stay filled.
5. **Clean up**, after a week without problems. The proxy issues the keys and Flock drops `s3_keys`. The proxy loses `FLOCK_DATABASE_URL`, its `flock_instances` row and the embedded migration number. The Python proxy goes (this can happen earlier). From here the image depends only on `app/s3-proxy`, so CI can build it only when that changes.

Dropping `s3_keys` is a contract migration (D146), so it waits for the old proxies to go.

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

- The existing S3 suite, unchanged, in each `FLOCK_S3_AUTH` mode. It already covers keys, roles, uploads and projects.
- Revoking through each path (UI, sign-out, leaving an org, deleting a user or org) refuses the key on two proxies within a second.
- With the admin API down, a revocation arrives once it's back. With PostgreSQL down, a known key works, an unknown one gets `503`, and after 15 minutes both do.
- Changes delivered twice or out of order end in the same state.
- 2,000 simultaneous requests with one uncached key cause one lookup, and 2,000 with different keys stay within the cap.
- A bucket, project or upload works on the first request after it's created.

## 8. Known gaps

- Buckets are recorded in both databases. The 10-minute sync repairs differences, but they can exist in between.
- PostgreSQL is still shared, so its restart affects both, softened by the 15 minutes.
- The admin API runs in one place. A second replica of `flock-s3` would fix that and needs no design change.
