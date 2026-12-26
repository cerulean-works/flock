# Deployment and operation reference

Use [Deploy with Compose](deploy#deploy-with-compose), [Deploy on Dokploy with Docker Swarm](deploy-dokploy), [Upgrade Flock](operate#upgrade-flock) and [Back up and restore Flock](operate#back-up-and-restore) for step-by-step procedures. This page describes deployment constraints and runtime behavior.

## What you deploy

A deployment has four parts:
- **Flock replicas.** Each serves the wandb protocol and the HTTP API on one port. They keep no state of their own, so one is enough for a team, and you can run more behind a load balancer.
- **A PostgreSQL database.** It holds everything except uploaded run files.
- **Run files.** The files runs upload, such as `config.yaml` and `requirements.txt`, go to an S3 bucket of their organization. See [Run files](#run-files).
- **S3 storage.** An S3 server that you run or rent, the S3 proxy (`flock-s3`) that clients connect to, and its private admin API (`flock-s3-admin`), through which Flock hands out keys. See [S3 storage](s3-behavior).

Replicas need no sticky sessions: a dashboard's event stream reconnects to any replica and replays what it missed, and upload URLs are signed with a key every replica reads from the database. See [How it works](architecture).


## Environment variables

Keep deployment values in `app/.env` (start with `app/.env.example`), or configure them in your deployment service. The three URL settings describe different network routes:

| Variable | Compose default | Meaning and consumer |
|---|---|---|
| `FLOCK_WEB_URL` | `http://localhost:3000` | Public dashboard origin, such as `https://flock.example.com`, with no path. Compose supplies it to the web image build for redirects and form origin checks, and to the API at runtime for setup, invitation, password reset and Google sign-in links. Rebuild the web image when it changes. |
| `FLOCK_API_PUBLIC_URL` | `http://localhost:8080` | Public API address that training machines reach. The API uses it for signed file upload URLs; the dashboard shows it in `wandb login --host` instructions. Set the same value for both services. Restart them when it changes. |
| `FLOCK_API_URL` | `http://flock-api:8080` | Internal API address used only by the web server. Keep the default on the Compose network. Outside Compose it defaults to `http://127.0.0.1:8080`. Browsers and training machines never use this address. |

The API has the `flock-api` alias on the stack's default network. The dashboard uses this alias because a generic `api` hostname can resolve to another application's container when a deployment service attaches stacks to a shared ingress network. Keep the dashboard and API on their common default network. Dokploy's domain configuration still targets the Compose service `api` on port 8080.

For an existing deployment, remove any `FLOCK_API_URL=http://api:8080` override or change it to `http://flock-api:8080`. After updating the Compose file and environment, recreate both services so the API gains the alias and the dashboard uses it:

```bash
docker compose up -d --build --force-recreate api ui
```

The SDK needs the API's wandb routes, including `/graphql`, `/files/...` and `/storage/...`. The dashboard does not proxy those routes. You can use one public origin only if your reverse proxy sends those routes to the API and dashboard routes to the web service. With two domains, route each domain to its service as shown above.

| Variable | Default | Meaning |
|---|---|---|
| `POSTGRES_PASSWORD` | `flock` | Password of the Compose database user. Compose uses it for PostgreSQL and constructs the API's `FLOCK_DATABASE_URL` from it. Change it before first deployment. On an existing volume, changing this variable alone does not rotate the stored database password. |
| `FLOCK_S3_DB_PASSWORD` | `flock-local-only`, required on Swarm | Password of the S3 proxy's own database. See [S3 settings](configuration#s3-settings). |
| `FLOCK_S3_ADMIN_TOKEN` | `flock-local-only`, required on Swarm | Secret between the API and the S3 proxy's admin API. |
| `FLOCK_VERSION` | `latest` | Shared image tag for `flock-api`, `flock-ui` and `flock-s3`; all three images come from the same release. |
| `FLOCK_S3_WORKERS` | `4` | Threads of the `flock-s3` proxy. Each one uses at most one CPU core, so raise it for heavy upload or download traffic. The threads share one pool of database connections, so this doesn't change how many the proxy opens (see [Database connections](#database-connections)). |
| `POSTGRES_SHARED_BUFFERS` | `1GB`, `8GB` on Swarm | PostgreSQL's shared buffer allocation. See [PostgreSQL settings](#postgresql-settings). |
| `POSTGRES_EFFECTIVE_CACHE_SIZE` | `3GB`, `24GB` on Swarm | PostgreSQL's estimate of memory available for caching; it does not allocate that amount. |
| `POSTGRES_WORK_MEM` | `32MB` | Memory each sort or hash step of a query may use before it spills to temporary files. |
| `POSTGRES_MAX_CONNECTIONS` | `256` | Most connections PostgreSQL accepts. Changing it restarts PostgreSQL. See [Database connections](#database-connections). |

All other API settings in [Settings](configuration#flock-settings) pass through both Compose files, except the database URL, which is fixed to the Compose database. This includes Google credentials, token lifetimes, Gravatar, cache limits, crash detection, CORS and logging. Optional entries are empty in Compose so their defaults are defined once in the API's `Settings`. With plain Docker or Python, set `FLOCK_DATABASE_URL` yourself.

`FLOCK_GOOGLE_CLIENT_ID` and `FLOCK_GOOGLE_CLIENT_SECRET` enable Google sign-in together. The callback defaults to `<FLOCK_WEB_URL>/api/v1/auth/google/callback`; use `FLOCK_GOOGLE_REDIRECT_URL` only when the registered callback differs. `FLOCK_JWT_SECRET` can remain unset: the API generates and persists a signing key in PostgreSQL.

### Migrating existing environment files

Rename these variables before rebuilding and restarting. Old names are no longer read:

| Previous name | Current name |
|---|---|
| `APP_URL`, `FLOCK_APP_URL`, web build argument `ORIGIN` | `FLOCK_WEB_URL` (one dashboard origin) |
| `FLOCK_PUBLIC_URL` | `FLOCK_API_PUBLIC_URL` |
| `FLOCK_URL` | `FLOCK_API_URL` |
| `UI_VERSION` | `FLOCK_VERSION` (shared by both images) |

Remove `FLOCK_DEFAULT_PROJECT`: unnamed projects always use `uncategorized`. Remove dashboard `FLOCK_API_KEY` and `FLOCK_WEB_API_KEY`: the dashboard now requires a signed-in account. Remove `FLOCK_DEFAULT_ENTITY`: setup now asks the super admin to name the first organization. Remove `APP_PORT` and `FLOCK_PORT` from the production Compose environment: it publishes no ports, so these variables have no effect. Use reverse proxy routing, or explicit `ports` entries in a Compose override for host access.


## Behind a reverse proxy

- **Set `FLOCK_API_PUBLIC_URL`** to the address clients use, such as `https://flock.example.com`. The SDK uploads run files to URLs Flock builds from it. Without it, Flock uses the address the request reached, which behind a proxy is often an internal one.
- **Don't buffer the event stream.** Dashboards read `GET /api/v1/projects/{entity}/{project}/stream` as Server-Sent Events. Flock sends `X-Accel-Buffering: no`, which nginx honors. Turn buffering off for that path on other proxies.
- **Keep idle connections open.** The stream sends a keep-alive comment every 15 seconds when nothing else happens (`ping_seconds`). Proxy read timeouts must be longer than that.
- **Allow large uploads.** The SDK uploads run files with `PUT /storage/...`. Proxies with a request size limit, such as nginx's `client_max_body_size`, reject larger files.


## Securing it

- **Sign up first.** The first account to sign up becomes the super admin. Create it before Flock is reachable by anyone else.
- **Set `POSTGRES_PASSWORD`, `FLOCK_S3_DB_PASSWORD` and `FLOCK_S3_ADMIN_TOKEN`.** Compose has defaults for them that anyone can read here. With the included S3 server, choose `FLOCK_S3_UPSTREAM_ACCESS_KEY_ID` and `FLOCK_S3_UPSTREAM_SECRET_ACCESS_KEY` too.
- **Keep the admin API private.** `flock-s3-admin` can issue a key for any bucket. Never give it a domain or a published port.
- **Keep the signing key safe.** Access tokens are signed with `FLOCK_JWT_SECRET`. If you don't set it, Flock uses a random key it stored in the database when it was first migrated. Changing it makes existing access tokens invalid, and clients refresh them.
- **Rate-limit sign-ins at the proxy.** Flock doesn't limit sign-in attempts. Password hashing (argon2id) is its only brake.
- **Upload URLs are signed.** The SDK uploads files to URLs that carry an HMAC signature instead of credentials. The signing key is stored in the database.


## Migrations and upgrades

The database schema is defined by SQL migrations that ship with Flock. When Flock starts, it applies the ones that are pending, each in its own transaction, and records them in the table `schema_migrations`:

```text
INFO src.db.migrate: applying migration 0004_orgs_and_users.sql
```

Some migrations leave work to Python that SQL can't do, such as reading wandb's JSON with its `NaN` values. Flock does it right after migrating, in batches it can resume, and logs its progress:

```text
2026-12-24T03:15:00.123+00:00 INFO app.api.src.db.backfill: backfilling the run table and series total=10000
```

Concurrent replicas starting at once are safe: they take turns on a migration lock, and the second finds nothing left to do. Each migration waits at most 5 seconds for a table lock (`lock_timeout`). If the lock isn't free by then, for example behind a long query, Flock waits a few seconds and tries again, up to 10 times, and then fails to start. Without the timeout, a migration waiting for its lock would hold up every query behind it. To upgrade, back up the database and the buckets, update your checkout, and rebuild:

```bash
git pull
docker compose up -d --build
```

To apply migrations yourself instead, set `FLOCK_MIGRATE_ON_STARTUP=false` and run them once per deploy, before the new replicas start:

```bash
uv run --package flock-app-api python -m app.api.src.db.migrate
```

This is what a Kubernetes migration Job runs (see [On Kubernetes](#on-kubernetes)). With the setting off, Flock applies nothing, and refuses to start while migrations or their backfill are pending:

```text
database has unapplied migrations (0004_orgs_and_users) and FLOCK_MIGRATE_ON_STARTUP is off
```

A migration file whose first line is `-- flock: no-transaction` runs outside a transaction, for statements that can't run in one, such as `CREATE INDEX CONCURRENTLY`. Such a file holds one statement, written so it can run again (`IF NOT EXISTS`), because a failure partway can't be rolled back.

**Upgrading a database from before accounts existed** (before migration `0004_orgs_and_users`): every entity becomes an organization, and existing runs have no owner, so only admins can change them. The first account to sign up becomes an admin of every organization.

### Expand and contract migrations

On a [Swarm stack](deploy-dokploy), the new API applies its migrations while the old release still serves, for a minute or more. So a migration must not remove anything the old release reads. Migrations come in two kinds, in one numbered sequence:

| Kind | File | What it does | When Flock applies it |
|---|---|---|---|
| Expand | `NNNN_name.sql` | Only adds: tables, nullable columns or columns with a default, indexes, functions, data copied into new columns. The previous release keeps working on the schema it leaves. | On startup, as above. |
| Contract | `NNNN_name.contract.sql` | Removes what an earlier expand replaced: drops a column, table or sync trigger, or adds `NOT NULL` once every row is filled. | Once no running replica predates it, and that has been true for `FLOCK_CONTRACT_DELAY`. |

Every API process records which release it runs, and refreshes the record every 15 seconds. A record not refreshed for 60 seconds counts as gone. A contract numbered `NNNN` is due once every live process knows `NNNN`, and has been for `FLOCK_CONTRACT_DELAY` seconds (`1800`, 30 minutes, by default). The delay leaves time to roll a bad release back to the previous one while that release still works on the schema. Every API process checks every minute and applies due contracts under the migration lock, so only one applies each. The S3 proxy has a database and migrations of its own.

A change that breaks old code, such as renaming a column, takes two releases. The first ships an expand that adds the new column, copies the data and keeps both columns in step with a trigger. A later one ships the contract that drops the trigger and the old column. Keep the columns in step in the database, not in a release's code: a deployment that only runs the latest release may skip the one in between.

With `FLOCK_MIGRATE_ON_STARTUP=false`, nothing applies contracts by itself. Apply the due ones from your migration job, after the new replicas are up:

```bash
uv run --package flock-app-api python -m app.api.src.db.migrate --contract
```

With `--contract --force`, it applies every pending contract now, without waiting for old replicas or the delay. Use it only on a database nothing else is using.

A release refuses to start on a database where a contract newer than the release has been applied, rather than serve errors on what the contract dropped:

```text
database has contract migrations this release doesn't know (0022_drop_project_name): deploy a release from 0022 or later
```

Expand migrations a release doesn't know don't stop it, since they only add. This is what makes a rollback past the contract delay fail, and Swarm then keeps the newer release running.

CI checks every expand file new on a branch for statements that break the previous release: `DROP TABLE`, `DROP COLUMN`, `RENAME`, `ALTER COLUMN ... TYPE`, `SET NOT NULL`, and `ADD COLUMN ... NOT NULL` without a default. Those belong in a contract file. A statement that must run at expand time, such as dropping a column no release ever read, passes with a comment on the line above it:

```sql
-- flock: allow-breaking the column was never read
ALTER TABLE projects DROP COLUMN legacy_note;
```

Say in the pull request that the deploy has a short window in which the old release can see errors.

### Ending TimescaleDB curve storage[[migrating-metric-curves]]

Flock keeps each run's curves in packed chunks (see [Curve storage and reads](architecture#curves-chunks-appended-with-each-request)). Releases from December 2026 also copied them into a TimescaleDB hypertable, `metric_points`, read curves from it, and wrote every new point to both. Releases since then read curves from the chunks alone, and this one no longer writes any points. A database records where its curves stand in the `curve_storage` row of `meta`:

```sql
SELECT value FROM meta WHERE key = 'curve_storage';
```

| Value | What to do |
|---|---|
| no row | Nothing: TimescaleDB curves were never installed. |
| `dropped` | Nothing: contracts `0036` and `0037` dropped them. |
| `copying`, `paused` or `packed` | Nothing. Nothing reads `metric_points`, and contracts `0036` and `0037` drop it. |
| `active` | Earlier releases still write every point to `metric_points`. This release refuses to start: end `active` storage first, as below. |

`FLOCK_TIMESCALE`, `FLOCK_TIMESCALE_ROLLUPS` and `FLOCK_TIMESCALE_MERGE_REFRESH` are removed. A value that is still set is ignored.

To end `active` storage, use a release that has the `curve_migration` command: the one built from commit `2d7a18833fb9f841d7149d3055bcb23bf6b58db3`, which merged [#291](https://github.com/cerulean-works/flock/pull/291) (image `flock-api:2d7a18833fb9f841d7149d3055bcb23bf6b58db3`), or any later one before contract `0036`:

1. Deploy that release on every replica, and wait until no replica of an earlier release is left. The switch refuses while `flock_instances` holds any API row of an earlier release, however long ago it was last seen, because such a replica may only have missed its heartbeats:

   ```sql
   SELECT id, knows, started_at, seen_at FROM flock_instances WHERE service = 'api' AND knows::int < 35;
   ```

   A replica that stops cleanly deletes its row. A row left by a process that crashed stays: once you've made sure that process is gone, name it with `--ignore-instance <id>` (once per row) when you run the switch.
2. Compare the two stores. The check reads every point. On a copy of prod (350 runs, 18.65M points), on an idle 32-vCPU VM, it took about 1 to 1.5 hours. Prod is slower, because its disk is shared with the running services, so run it when the disk is quiet:

   ```bash
   uv run --package flock-app-api python -m app.api.src.db.curve_migration check
   ```

   It compares each series' point count and a SHA-256 of its line numbers and exact 64-bit values. It reads 50 runs per read-only transaction and writes nothing, so you can stop it at any time. Every 10 seconds it logs the runs, series and points checked so far, the mismatches found, and the `--after` value to resume with. To resume, pass `--after` with that run. To slow it down, pass `--pause` with the seconds to wait between transactions. It exits with `1` and logs each series that differs, with the run, stream, metric and first differing line. Only the first 100 differences are described, since finding a first differing line reads the series again; the rest are counted. Change that with `--max-mismatches`:

   ```text
   ERROR app.api.src.db.curve_migration: curve parity: run 4812 acme/llm/run-7 history 'loss': different points at line 977 (1204 packed points, 1204 in metric_points)
   ```

3. Switch:

   ```bash
   uv run --package flock-app-api python -m app.api.src.db.curve_migration switch
   ```

   It checks every series again, and refuses if any differs, if the check missed a run, or if `flock_instances` still holds a row of an earlier release. Then it records `packed` in `meta`, in a transaction that locks no table. Within 5 seconds, every replica stops writing points. The TimescaleDB triggers stay until the contract migration drops the tables: on `packed` they do nothing that matters.

   If the last step can't get its lock within 5 seconds, it tries 5 times, 3 seconds apart. If it still fails, or the database connection fails, it exits with `3` and records nothing. Run it again.

With Compose, run the commands in the API container, for example `docker compose exec api python -m app.api.src.db.curve_migration check`.

Then deploy this release. Its contracts drop the TimescaleDB curve storage once every replica runs it, after `FLOCK_CONTRACT_DELAY` (see [Expand and contract migrations](#expand-and-contract-migrations)). With `FLOCK_MIGRATE_ON_STARTUP=false`, your migration job applies them with `python -m app.api.src.db.migrate --contract`. They run one after the other:

- **`0036`** is short. It takes one `LOCK TABLE` on `runs`, `run_metrics`, `series_chunks` and `flock_instances`, so requests that read or write runs or curves wait while it runs. It drops the TimescaleDB triggers on those tables, the zoom, rollup progress and copy queue tables, `run_metrics.series_id` and `flock_instances.mirrors_curves`. If it waits more than 1 second for its locks, or deadlocks with a request, it is rolled back and tried again, up to 10 times, so each attempt holds up those requests for about a second at most.
- **`0037`** drops `metric_points`, the `metric_blocks` and `metric_overviews` continuous aggregates, the rest of their tables and their functions. It takes no lock that a request uses. It records `dropped` in the `curve_storage` row.

Both refuse to run while storage is `active`, and wait for a `switch` in progress to finish. `0037` also refuses until `0036` has run. To apply them by hand, use `python -m app.api.src.db.migrate --contract`, or `psql -1 -v ON_ERROR_STOP=1 -f <file>` for one file: without `-1` and `ON_ERROR_STOP`, psql goes on after a refusal and commits each later statement on its own. A rollback to the release before stays possible until they run, and is refused after.

### Dropping the TimescaleDB extension[[drop-timescaledb]]

Flock's stack now runs a stock PostgreSQL 19 image. Earlier releases ran `flock-postgres`, which is PostgreSQL 18 with TimescaleDB added, and the contracts above leave the `timescaledb` extension installed. **Drop it before you [upgrade to PostgreSQL 19](#postgresql-19)**, which refuses a database that has it. Flock keeps running meanwhile:

1. Check that nothing uses TimescaleDB. Both contracts have to be listed, and the other two queries must return no rows:

   ```sql
   SELECT version FROM schema_migrations WHERE version LIKE '003%.contract';
   SELECT hypertable_schema, hypertable_name FROM timescaledb_information.hypertables;
   SELECT view_schema, view_name FROM timescaledb_information.continuous_aggregates;
   ```

2. Drop the extension, and end the other connections to Flock's database. On Swarm, use your stack's name in place of the `flock` in `flock_postgres`:

   ```bash
   docker exec -i "$(docker ps -q -f label=com.docker.swarm.service.name=flock_postgres)" \
     psql -X -v ON_ERROR_STOP=1 -U flock -d flock <<'SQL'
   SET lock_timeout = '5s';
   DROP EXTENSION timescaledb;
   SELECT count(*) FILTER (WHERE pg_terminate_backend(pid)) AS ended FROM pg_stat_activity
   WHERE datname = current_database() AND backend_type = 'client backend'
     AND pid <> pg_backend_pid();
   SQL
   ```

   With Compose, start the command with `docker compose exec -T postgres psql` instead.

   A connection that was open during the drop fails its next statement. Ending them all at once makes Flock reconnect, so a few requests fail in the same moment and clients retry them. If the drop fails or can't get its locks within 5 seconds, nothing has changed and no connection is ended: run it again.

3. List the extensions of every other database in the cluster, `postgres` and `template1` included. For each that has `timescaledb`, repeat steps 1 and 2 there, without the query on `schema_migrations`:

   ```sql
   SELECT extname FROM pg_extension;
   ```

4. Take a new dump of the database with `pg_dump --format=custom`, which needs no service stopped. Dumps taken before the drop still create the extension, so they restore only on an image that has it.

### Upgrading PostgreSQL 18 to 19[[postgresql-19]]

PostgreSQL 19 can't read PostgreSQL 18's data directory. **Upgrade the data before you deploy the release with PostgreSQL 19.** If you deploy first, PostgreSQL refuses to start and changes nothing, but Flock is down until you have done the steps below.

Flock is down from step 3 to step 5, mostly for the time it takes to copy the database. Training clients retry, so runs keep going. The volume needs room for a second copy of the database.

The commands are for Swarm. Use your stack's name in place of the `flock` in `flock_postgres`, and the name of your PostgreSQL volume in place of `flock_postgres-data`.

1. [Drop the TimescaleDB extension](#drop-timescaledb) if you haven't, and take a dump of every database.
2. On the server, in a checkout of this release, build the image that has both versions:

   ```bash
   docker build -t flock-postgres-upgrade app/postgres-upgrade
   ```

3. Run `CHECKPOINT;` in `psql`, so PostgreSQL has little left to write, and stop it. With Compose, use `docker compose stop postgres`.

   ```bash
   docker service scale flock_postgres=0
   ```

4. Once its container is gone, upgrade the data:

   ```bash
   docker run --rm -v flock_postgres-data:/var/lib/postgresql flock-postgres-upgrade
   ```

   If this fails, PostgreSQL 18's data is as it was. Start it again with `docker service scale flock_postgres=1`.
5. Deploy this release, which starts PostgreSQL 19.
6. Update the extension that records query times, and collect the statistics the upgrade doesn't carry over:

   ```bash
   db=$(docker ps -q -f label=com.docker.swarm.service.name=flock_postgres)
   docker exec "$db" psql -U flock -d flock -c 'ALTER EXTENSION pg_stat_statements UPDATE'
   docker exec "$db" vacuumdb -U flock --all --analyze-in-stages --missing-stats-only
   docker exec "$db" vacuumdb -U flock --all --analyze-only
   ```

   Skip the first `docker exec` if the extension isn't installed.

PostgreSQL 18's data stays on the volume as `before-19`. A release with PostgreSQL 18 refuses to start next to the upgraded data, so it can't serve the old data by accident. To go back, stop PostgreSQL, move `19` out of the volume, remove `18` if an older release left an empty one, rename `before-19` to `18`, and deploy the release before. **Everything written since the upgrade is lost then.** Once you're sure you won't go back, delete `before-19`.

### The S3 proxy's own database[[s3-database-upgrade]]

The S3 proxy used to read Flock's database. It now has one of its own, `flock_s3`, which the API fills through the new service `flock-s3-admin`. Clients notice nothing: existing keys, buckets and addresses stay as they are.

**Before you upgrade** a Swarm stack, add two settings to its environment. A deploy without them fails before it changes anything:

```dotenv
# Each from: openssl rand -hex 32
FLOCK_S3_DB_PASSWORD=replace-with-64-hex-digits
FLOCK_S3_ADMIN_TOKEN=replace-with-64-different-hex-digits
```

The stack needs its new `compose.swarm.yaml` along with the new images. The API's PostgreSQL user must be able to create roles and databases, which the bundled PostgreSQL's user can. If you use another server and it can't, create the role `flock_s3`, with the password in `FLOCK_S3_DB_PASSWORD`, and a database `flock_s3` that it owns yourself.

The role is also kept out of Flock's database. For that, the API takes `CONNECT` on it from `PUBLIC` and gives it to every role that can log in now. A role you create later, such as one for monitoring, needs `GRANT CONNECT ON DATABASE flock TO …`. If the API's user doesn't own Flock's database, it logs a warning, and you do the same as the owner.

**What the deploy does:**

1. The new API applies Flock's migrations, and creates the role and the database.
2. `flock-s3-admin` waits for the database, then migrates it. If Dokploy deploys the new stack file before the new images exist, this service restarts with the old image until they do.
3. The API sends it every organization and every key. It logs `the S3 service has all orgs` when it's done.
4. The new proxies answer 503 on `/healthz` until then. Swarm starts them next to the old ones, and stops an old one only once a new one is healthy, so S3 keeps working throughout. They have 30 minutes. If the data isn't complete by then, Swarm rolls them back.

Afterwards, check that the proxies' update completed rather than rolled back. Use your stack's name in place of `flock`:

```bash
docker service inspect flock_flock-s3 --format '{{.UpdateStatus.State}}: {{.UpdateStatus.Message}}'
docker service inspect flock_flock-s3-edge --format '{{.UpdateStatus.State}}: {{.UpdateStatus.Message}}'
```

After a rollback the old proxies go on serving from Flock's database, which stays complete. Read the logs of `api` and `flock-s3-admin`, fix the cause, and deploy again.

**To go back to the release before,** deploy its `compose.swarm.yaml` together with its images, for example by reverting the change on `main`. Setting `FLOCK_VERSION` alone isn't enough: the older proxy needs `FLOCK_DATABASE_URL`, which the new stack file doesn't give it. Keys made in the meantime keep working. Only the times that keys were last used are behind. You can leave the two new settings and the database in place, and `flock-s3-admin` too if your deploy doesn't remove it.

**Before you upgrade again,** once the older release runs, mark the proxies' database as out of date. The proxies then wait for the API to fill it, as on the first deploy, and Swarm rolls them back if that doesn't happen:

```bash
docker exec "$(docker ps -q -f label=com.docker.swarm.service.name=flock_postgres)" \
  psql -U flock -d flock_s3 -c 'UPDATE settings SET ready_at = NULL'
```

Without this, new proxies wait for the API for 5 minutes at most, and not at all within 15 minutes of the last time it confirmed the data. Then they serve what they have: keys revoked since the rollback work again and newer keys don't, until the API has caught up. If the new API fails to start, that lasts until you fix it.

**On Compose,** stop everything before you go back, since the older release doesn't know the new services: run `docker compose down` (which keeps the volumes), check out the older release, and start it with `docker compose --profile s3 up -d --build`. Leave out `--profile s3` if you used no S3 before. Before you upgrade again, run `docker compose exec -T postgres psql -U flock -d flock_s3 -c 'UPDATE settings SET ready_at = NULL'`.

### Updating an existing installation

Server and dashboard settings now use the `FLOCK_` prefix. Before restarting, set
`FLOCK_DATABASE_URL` to your existing database; the naming change does not move data. The
default database user, password and database name are now `flock`. Keep explicit settings if
your installation uses other names.

Access tokens now use the JWT issuer `flock`. Existing sessions can refresh their access
tokens; sign in again if your client does not refresh automatically.


## Run files

The files runs upload go to the bucket `flock-runs`, which Flock creates in every organization and manages. A run's files are in the folder named after its internal id. PostgreSQL keeps the list of them, with their sizes. Flock needs no disk of its own for them, so you can run any number of replicas.

The SDK uploads through Flock's signed URLs. Members can read the bucket with an S3 client or in the Storage tab, but only Flock writes to it. See [Run files in S3](s3-behavior#run-files).

### Moving from a files directory[[move-run-files]]

Older releases kept run files in a directory (`FLOCK_FILES_DIR`, the volume `files` in Compose), or in one bucket for all organizations (`FLOCK_FILES_BACKEND=s3`, under `runs/`). This release ignores both, and those settings do nothing. Until you copy the files, their downloads answer 404.

1. Upgrade. Flock creates each organization's bucket on startup.
2. Find the organization of each run, and its bucket:

   ```sql
   SELECT r.pk AS run, b.upstream_name AS bucket
   FROM runs r JOIN projects p ON p.pk = r.project_pk
   JOIN s3_buckets b ON b.org_pk = p.org_pk AND b.managed = 'runs' AND b.deleted_at IS NULL;
   ```

3. Copy each run's folder to `<bucket>/<run>/`, with the S3 server's own credentials. With a single organization, that's one command for the whole directory, here with [rclone](https://rclone.org/s3/):

   ```bash
   rclone copy --ignore-existing --exclude '*.tmp' /path/to/files flock-upstream:00001-flock-runs
   ```

   Keep `--ignore-existing`: what the bucket already has was written since the upgrade and is newer. For the same reason, don't use `aws s3 sync`, which replaces any object whose size differs.

4. Check a few downloads, then delete the directory or volume.


## Storage and backups

- **PostgreSQL** holds organizations, users, projects and runs, with every history, system and console line, every run's values by column, and its curves in compact chunks. Nothing is deleted except by a delete you make: there is no retention policy. The run table takes about 250 bytes per run and column with its indexes: 3.8 GB for 10,000 runs with 1,500 columns.
- **Run files** live in their organization's bucket `flock-runs`, in one folder per run named after the run's internal id. Deleting a run removes them. If the S3 server can't be reached then, the background purge removes them later.

Back up both together. A database backup without the buckets loses them, and the other way round loses everything else.


## Memory and database load

- **Replicas hold little memory**: their open event streams and a cache of credentials. Startup takes a second or less, whatever the data, because nothing is loaded.
- **PostgreSQL's buffer cache does the caching.** Give it memory for the hot run tables and curves. See [PostgreSQL settings](#postgresql-settings).
- **Database connections:** see [Database connections](#database-connections).
- **After a bulk load**, such as thousands of new runs, Flock vacuums and analyzes the run table itself rather than wait for autovacuum, so filters keep fast plans.

[Performance](architecture#performance) lists the latencies to expect.

### PostgreSQL settings

The Compose files start PostgreSQL with the settings below. Changing any of them restarts PostgreSQL, so the dashboard and the wandb protocol pause for a few seconds. Training clients retry, so runs keep going.

| Setting | Swarm | Compose | Why |
|---|---|---|---|
| `shared_buffers` | `8GB` | `1GB` | PostgreSQL's own cache. The Swarm value assumes a host with about 64 GB of RAM shared with other stacks. On a host of its own, use a quarter of its RAM. |
| `effective_cache_size` | `24GB` | `3GB` | Tells the planner how much the operating system caches too, so it prefers index reads. About three times `shared_buffers`. |
| `work_mem` | `32MB` | `32MB` | Below this, sorts and hashes spill to temporary files. At the old 4 MB default, `services` wrote 45 TB of them. |
| `maintenance_work_mem` | `1GB` | `256MB` | Memory for vacuum and index builds. |
| `max_worker_processes` | `16` | `16` | Parallel queries take up to 8 workers. The default of 8 would leave none for PostgreSQL's own background workers. |
| `random_page_cost` | `1.1` | `1.1` | The default of 4 assumes spinning disks. With it, the runs table's cell query scans all of `run_values` instead of reading its primary key, which takes twice as long on `services`. |
| `max_wal_size`, `checkpoint_timeout` | `16GB`, `15min` | `4GB`, default | Fewer checkpoints, so PostgreSQL writes fewer full-page images into the WAL. |
| `wal_compression` | `zstd` | `zstd` | Compresses those full-page images. |
| `log_min_duration_statement` | `1s` | `1s` | Logs each statement that takes a second or more. |
| `log_lock_waits`, `log_temp_files` | `on`, `64MB` | `on`, `64MB` | Logs lock waits longer than a second, and each temporary file of 64 MB or more. |
| `track_io_timing` | `on` | `on` | Records how long each query waits on disk, in `pg_stat_statements` and `EXPLAIN (ANALYZE, BUFFERS)`. Costs little on Linux. |
| `idle_in_transaction_session_timeout` | `5min` | `5min` | Ends a session that leaves a transaction open with no statement for 5 minutes. Such a transaction holds its locks and keeps vacuum from removing dead rows. Flock waits on the S3 server outside its transactions, except where noted below. |
| `wal_buffers` | `64MB` | `64MB` | Memory for WAL not yet written to disk. At the default of 16 MB, prod's WAL buffers filled 25 million times since October, and each time a committing session had to write WAL itself. Costs 48 MB more shared memory. |
| `shared_preload_libraries` | `pg_stat_statements` | same | `pg_stat_statements` records the time each query takes. |

Flock waits on the S3 server outside its transactions, so the 5-minute idle limit doesn't cut short purging a deleted bucket, uploading a run file or creating a bucket. Renaming a dataset, moving a dataset or a model to or from the trash, removing one from the trash, and checking a model upload's commit are the exception: each holds a lock while the S3 server copies or deletes its objects, and lifts the limit for its own transaction. A session ended by the limit logs `terminating connection due to idle-in-transaction timeout`.

PostgreSQL itself sets no `statement_timeout`. The API limits each request's statements to 60 seconds (`FLOCK_STATEMENT_TIMEOUT`), and migrations, backfills and background work run without a limit, so a server-wide one would cut those short.

Parallel queries share memory through `/dev/shm`, so both files give PostgreSQL 1 GB there instead of Docker's 64 MB.

The `pg_stat_statements` view needs its extension created once per database. It's safe to run again. With Compose:

```bash
docker compose exec -T postgres psql -U flock -d flock -c 'CREATE EXTENSION IF NOT EXISTS pg_stat_statements'
```

On Swarm, run it on the manager node, with your stack's name in place of `flock`:

```bash
docker exec "$(docker ps -q -f label=com.docker.swarm.service.name=flock_postgres)" \
  psql -U flock -d flock -c 'CREATE EXTENSION IF NOT EXISTS pg_stat_statements'
```

Then list the queries that take the most time in total:

```sql
SELECT round(total_exec_time) AS ms, calls, round(mean_exec_time::numeric, 1) AS mean_ms,
       left(query, 120) AS query
FROM pg_stat_statements ORDER BY total_exec_time DESC LIMIT 15;
```

### Database connections

Each process keeps a pool of connections. It opens them as requests need them, up to the pool's size, and keeps a few open when idle. Each process also keeps one more connection open, to listen for notifications.

| Process | Pool size | Most connections |
|---|---|---|
| Each API replica | `FLOCK_POOL_SIZE` (16) | 16 + 1 = 17 |
| The S3 admin API | 8 | 8 |
| Each S3 proxy | `FLOCK_S3_POOL_SIZE` (16) | 16 + 1 = 17 |

The default stack, one API replica, one S3 proxy and the admin API, uses at most 17 + 17 + 8 = 42 connections. During a [Swarm redeploy](deploy-dokploy) the old and new release run side by side, which doubles it to 84. The Compose files set PostgreSQL's `max_connections` to 256 (`POSTGRES_MAX_CONNECTIONS`), which leaves room for more proxies, a backup and a `psql` session. If you raise replicas or pool sizes, count the overlap too, and raise `POSTGRES_MAX_CONNECTIONS` if needed. The proxy's thread count (`FLOCK_S3_WORKERS`) doesn't change its connections.

Each [S3 edge node](deploy-dokploy#s3-edge-nodes) adds one more proxy. Like `flock-s3`, an edge node starts its new task before stopping the old one, so its connections double during a redeploy. Two edge nodes add 2 × 17 = 34 connections, and 68 during a redeploy, for 152 in all. The proxy caches what it reads, so a smaller `FLOCK_S3_POOL_SIZE`, such as 4, also works when connections are short.

With a pooler such as PgBouncer in transaction mode, which drops `LISTEN`, point `FLOCK_LISTEN_DATABASE_URL` and `FLOCK_S3_LISTEN_DATABASE_URL` at PostgreSQL directly.


## Crash detection

Each request in which a run's client streams its data (`file_stream`) counts as a heartbeat. When a run hasn't sent one for `FLOCK_CRASH_TIMEOUT` seconds (600 by default), Flock marks it `crashed` and logs it:

```text
2026-12-24T03:15:00.123+00:00 INFO app.api.src.core.store: run crashed org=flock project=llm-pretrain run=9fc2v9ee
```

Every replica checks every `FLOCK_CRASH_TIMEOUT / 4` seconds, and at least every 30 seconds, so a crash is noticed within about 1.25 timeouts. Each stale run is marked by one replica only. A lower timeout notices crashes sooner. But a client that can't reach Flock for longer, for example during a network outage, gets marked crashed, and returns to `running` when it sends again. The same timeout also decides how long Flock drops data from the client of a [force-deleted run](run-management#deleting-runs).


## On Kubernetes

Flock has no Helm chart. A deployment needs:
- **A Deployment of replicas** with `FLOCK_MIGRATE_ON_STARTUP=false`, and a Service in front of them. Any number of replicas works.
- **A migration Job** (or init container) per release that runs `python -m app.api.src.db.migrate` with the same settings, before the new replicas start.
- **A contract Job** that runs `python -m app.api.src.db.migrate --contract` after the old replicas are gone, such as a CronJob every few minutes. It applies only the [contracts](#expand-and-contract-migrations) that are due.
- **The S3 proxy**, from the image `flock-s3`, twice: a Deployment of proxies behind your S3 domain, and one replica with the argument `admin` behind an internal Service on port 8091. Set `FLOCK_S3_DATABASE_URL` for both, and the same `FLOCK_S3_ADMIN_TOKEN` for the admin one and the API. The API also needs `FLOCK_S3_ADMIN_URL`, the address of that Service, and `FLOCK_S3_DB_PASSWORD`, the password in `FLOCK_S3_DATABASE_URL`. `GET /healthz` answers 503 on the proxy until the API has filled its database, and on the admin one until the API has created it. So use it for readiness, not liveness. The API's pods create that database, not the migration Job. On the first upgrade, raise `progressDeadlineSeconds` above its default of 10 minutes if your migrations may take longer. To go back and upgrade again, see [the S3 proxy's own database](#s3-database-upgrade).
- **Probes:** a liveness probe on `GET /healthz` and a readiness probe on `GET /readyz`.
- **No volume for the replicas.** They keep nothing on disk but temporary files.
- **`terminationGracePeriodSeconds`** of 30, so in-flight writes finish when a replica stops.


## Shutting down

On `SIGTERM` or `SIGINT`, a replica starts failing `/readyz`, so the load balancer stops sending it requests, and ends every open event stream, because otherwise the server would wait for them forever. Dashboards reconnect to another replica, or to this one when it's back, and replay what they missed. Requests in flight finish. How long a process gets before it's killed:

| Deployment | API | S3 proxy |
|---|---|---|
| Compose | 15 seconds | 10 seconds (Docker's default) |
| Swarm stack | 30 seconds | 120 seconds |

On a stack, the API's 30 seconds cover a large `file_stream` batch or upload. The S3 proxy stops taking connections and lets open downloads run for 2 minutes. A download still running after that is cut, and the client sees a dropped connection. Clients that read in ranged chunks, such as s3fs, retry the chunk. boto3 doesn't retry a broken body by itself.


## Health checks and logs

`GET /healthz` answers `{"ok":true}` without credentials and without touching the database: it says the process is alive. The image's Docker health check calls it.

`GET /readyz` answers `{"ok":true}` when the replica should get traffic: its database pool answers and its connection listening for notifications is up. Otherwise, or while it shuts down, it answers 503 with `{"ok":false}`. A replica that can't listen would miss other replicas' writes, so it leaves the load balancer until it reconnects.

### Logs[[logs]]

The API, the dashboard's server and the S3 proxy each write one line of JSON per event to standard output:

```json
{"org":"lab","project":"llm","run":"x1y2z3","user":7,"credential":"wandb","state":"finished","exit_code":0,"trace_id":"0af7651916cd43dd8448eb211c80319c","span_id":"b7ad6b7169203331","time":"2026-12-24T03:15:00.123+00:00","level":"info","logger":"app.api.src.core.store","message":"run finished"}
```

- **`message`** is always the same text for the same event, and everything that varies is a field. Search by `message` to find every such event, or by `org`, `project`, `run` or `user` to find what happened to one.
- **`level`** is `error` for something to look at, `warning` for a problem Flock handles, such as another service being down, `info` for changes and refused requests, and `debug` for the rest. Set the lowest one with `FLOCK_LOG_LEVEL`. At `debug`, every successful request has a line too.
- **`user`** is the account's id. Emails, keys, tokens and what runs log are never written.
- **`trace_id`** is the same on every line of a request, in the dashboard's server and the API. The API also returns it in the `x-trace-id` header, so a failed request leads to its lines.

On a terminal the lines are text. `FLOCK_LOG_FORMAT` picks `json` or `text` yourself.

Lines worth watching for:

| `message` | Meaning |
|---|---|
| `no accounts yet: open the setup page …` | Flock has no accounts. See [The first account](authentication#the-first-account). |
| `applying migration` | A migration is being applied at startup. |
| `backfilling the run table and series` | A migration's backfill is running. It resumes if interrupted. |
| `run crashed` | Crash detection marked a run. |
| `Google's code exchange failed` | Google refused a sign-in. See [Setting up Sign in with Google](authentication#failure-reasons). |
| `sign-in refused` | A sign-in failed, with the `reason`. Many in a row can be someone guessing passwords. |
| `no database connection came free` | The pool is exhausted, and requests are answered 503. |
| `crash detection failed` | The crash check raised an error. The traceback is in the line. |
| `background work failed` | Compaction, the purge or another background task raised an error. It's retried a few seconds later, and logged again only when the error changes. |
| `listening for notifications failed, retrying` | The connection listening for notifications dropped. The replica fails `/readyz` and ends its event streams until `listening for notifications again`. |

### Traces[[traces]]

A trace shows where a request's time went: the dashboard's server, the API, each database statement and each call to S3. Flock sends traces to an OpenTelemetry collector over OTLP (HTTP with protobuf) when the API, the dashboard's server or the S3 proxy has this variable:

```bash
OTEL_EXPORTER_OTLP_ENDPOINT=http://otel-collector:4318
```

The other standard variables work too: `OTEL_EXPORTER_OTLP_HEADERS` for a collector that needs a token, `OTEL_TRACES_SAMPLER` and `OTEL_TRACES_SAMPLER_ARG` to keep only a share of the traces, and `OTEL_RESOURCE_ATTRIBUTES`. The services are named `flock-api`, `flock-ui`, `flock-s3` and `flock-s3-admin`, unless `OTEL_SERVICE_NAME` is set. The Compose files don't pass these variables on, so add them to each service there.

If the collector is down, traces are dropped and requests aren't delayed. Statements are recorded with placeholders in place of their values, and paths, query strings and object keys aren't recorded.

### Metrics[[metrics]]

The API and the S3 proxy send metrics to the same collector, every minute or every `OTEL_METRIC_EXPORT_INTERVAL` milliseconds. Prometheus can also take them itself, with `--web.enable-otlp-receiver`:

```bash
OTEL_EXPORTER_OTLP_METRICS_ENDPOINT=http://prometheus:9090/api/v1/otlp/v1/metrics
```

Set `OTEL_METRICS_EXPORTER=none` if `OTEL_EXPORTER_OTLP_ENDPOINT` only takes traces, or `OTEL_TRACES_EXPORTER=none` if it only takes metrics.

These are the names Prometheus gives them. `job` is the service and `instance` the container's hostname. Durations are histograms, with `_bucket`, `_count` and `_sum`.

| From the API | What it tells you |
|---|---|
| `http_server_request_duration_seconds` | Requests, errors and response times, by `http_route` and `http_response_status_code`. Event streams and health checks are left out. The S3 admin API has it too. |
| `flock_ingest_lines_total`, `flock_ingest_bytes_total` | What runs log. Lines are by `stream`: `history`, `system` or `console`. Lines sent again count once. |
| `flock_ingest_wait_seconds` | How long run logging waits for one of its `FLOCK_WRITE_CONNECTIONS`. |
| `flock_runs_active`, `flock_runs_ended_total` | Runs being logged to, and runs that ended, by `state`: `finished`, `failed`, `crashed`, `killed` or `other`. Many `crashed` at once can mean Flock was unreachable. |
| `db_client_connection_count`, `db_client_connection_max` | Pool connections, by `db_client_connection_state`, and the most there can be. The S3 proxy has them too. |
| `db_client_connection_wait_time_seconds`, `db_client_connection_timeouts_total` | How long queries wait for a connection, and how many gave up. |
| `http_client_request_duration_seconds` | Calls to other services, by `peer_service`, status and `error_type`. The S3 proxy has it for the S3 server. |
| `flock_event_loop_delay_seconds` | How late the event loop is. High values mean something blocks every request. |
| `flock_dashboards_open`, `flock_dashboards_dropped_total`, `flock_live_queue` | Open dashboards, those that fell behind, and live events not sent yet. |
| `flock_job_duration_seconds` | Imports, compaction and other background jobs, by `job_name`. Failed ones have an `error_type`, also when a user's input was the cause. |
| `flock_loop_overdue_seconds` | How long a repeated task, by `loop`, is past the time it should have succeeded. Normally 0. |
| `flock_backlog_size`, `flock_backlog_age_seconds` | Work waiting in the database, by `queue`, and the age of the oldest S3 change. |

| From the S3 proxy | What it tells you |
|---|---|
| `flock_s3_answer_duration_seconds` | Requests, errors and the time until an answer starts, by method and status. |
| `flock_s3_sent_bytes_total`, `flock_s3_answers_cut_total` | Bytes sent, and answers cut short `by` the `client` or the `storage`. |
| `flock_s3_connections`, `flock_s3_requests_active`, `flock_s3_upstream_waiting` | Open connections, requests in progress, and requests waiting for the S3 server. |
| `process_open_file_descriptor_count`, `flock_s3_file_descriptors_max`, `flock_s3_accept_errors_total` | Open files against their limit. At the limit, connections are refused. |
| `flock_s3_lookups_total` | Reads of keys and access, by `outcome`. `stale` ones were answered from memory because the database was away, and `refused` ones got 503. |
| `flock_s3_listening` | 1 while the proxy hears of changes to keys. |

`flock_runs_active` and `flock_backlog_…` come from the database, so every replica reports the same number: use `max`, not `sum`. They're missing while the database can't be read.

Alerts to start with. Adjust the limits to what is normal for your installation:

| Alert | Query |
|---|---|
| Requests fail | `sum by (job) (rate(http_server_request_duration_seconds_count{http_response_status_code=~"5.."}[5m])) / sum by (job) (rate(http_server_request_duration_seconds_count[5m])) > 0.05` |
| Run logging waits | `histogram_quantile(0.95, sum by (le) (rate(flock_ingest_wait_seconds_bucket[5m]))) > 1` |
| The database pool is too small | `histogram_quantile(0.95, sum by (le) (rate(db_client_connection_wait_time_seconds_bucket{job="flock-api"}[5m]))) > 0.5` |
| Background work stopped | `max by (job, loop) (flock_loop_overdue_seconds) > 3600` |
| Changes to S3 access don't arrive | `max(flock_backlog_age_seconds{queue="S3 changes"}) > 300` |
| S3 storage fails | `sum(rate(http_client_request_duration_seconds_count{job="flock-s3",http_response_status_code!~"[1-4].."}[5m])) > 1` |
| Flock sends no metrics | `absent(flock_loop_overdue_seconds)` |

## The S3 proxy's state[[s3-state]]

The S3 proxy's `GET /healthz` answers 200 once the API has filled its database, and 503 before that or while it shuts down. The admin API's answers 200 as soon as it reaches the database. [When a part is down](s3-behavior#when-a-part-is-down) lists what each outage means for users.

Changes that the proxies must hear about wait in the table `s3_outbox` of Flock's database until the admin API confirms them. It's normally empty:

```sql
SELECT count(*) AS waiting, now() - min(created_at) AS oldest, max(attempts) AS refused FROM s3_outbox;
```

- **Rows a few seconds old** are on their way.
- **Rows that get older** mean the admin API can't be reached. New keys can't be made, and revoked keys still work. Check `flock-s3-admin`. The rows are sent once it's back.
- **`refused` above 0** means the admin API answered, but refused a change. The API logs why, and tries again after up to 10 minutes.

To see what the proxies' database holds, ask the admin API from the API's container:

```bash
docker compose exec -T api python - <<'EOF'
import os, urllib.request
request = urllib.request.Request(
    os.environ["FLOCK_S3_ADMIN_URL"] + "/v1/status",
    headers={"Authorization": "Bearer " + os.environ["FLOCK_S3_ADMIN_TOKEN"]},
)
print(urllib.request.urlopen(request, timeout=5).read().decode())
EOF
```

```json
{"has_key_secret":true,"keys":3844,"ready":true,"tenants":3}
```

`tenants` are organizations. `ready` is `false` until the first fill is complete, and the proxies answer 503 until then. On Swarm, run it with `docker exec -i "$(docker ps -q -f label=com.docker.swarm.service.name=flock_api)"` in place of `docker compose exec -T api`, on the manager node and with your stack's name in place of `flock`.

These lines in the API's log are about S3:

| Log line | Meaning |
|---|---|
| `the S3 service has all orgs` | The proxies' database is filled. Logged after each start. |
| `changes to S3 access wait` | The admin API can't be reached. |
| `the S3 service answers again` | It can be reached again, and the waiting changes are being sent. |
| `the S3 service had drifted` | The comparison every 10 minutes found a difference, and repaired it. One now and then after an outage is harmless. |
| `couldn't set up the S3 service's role and database` | The API couldn't prepare the proxies' database. `error` says why. |
