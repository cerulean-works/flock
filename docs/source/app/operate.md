# Operate a Flock installation

Upgrade, recover and diagnose a Flock deployment. These procedures are for the operator of that installation; Cerulean users normally need only the account and experiment guides.

PostgreSQL holds account and experiment records. Uploaded run files, datasets and models live in buckets on the S3 upstream. A complete recovery plan needs the database and the matching object data. A process being alive also differs from being ready to serve traffic: `/readyz` verifies the connections required for normal operation.

## Upgrade Flock

Rebuild an existing installation while keeping its database, uploaded files and deployment settings.

Have a [recoverable backup](#back-up-and-restore), the target checkout/release and a maintenance window. Keep explicit paths and database credentials for existing installations. Updating environment variable names does not move data.

### Upgrade and verify

1. Review the target version and update your checkout through your normal release process.
2. Compare `app/.env` with the [configuration reference](configuration). Migrate obsolete names using [Environment variables](operations#environment-variables). Keep `FLOCK_DATABASE_URL` pointing at the existing database for non-Compose deployments.
3. From `app`, rebuild and recreate the stack:

   ```bash
   docker compose up -d --build
   docker compose logs --tail 100 api
   ```

4. Watch for migration/backfill completion, then check `/readyz`, dashboard sign-in and a known run's curves and files.
5. Log a small new run and check that uploads and live updates still work. Check a storage read too.

Migrations normally run at API startup. With `FLOCK_MIGRATE_ON_STARTUP=false`, run the migration job before starting new replicas:

```bash
uv run --package flock-app-api python -m app.api.src.db.migrate
```

The job needs the same database and storage configuration as the deployment. See [Migration reference](operations#migrations-and-upgrades) for locking, backfills and startup refusal conditions.

### Dataset visibility upgrade

Migration `0021_dataset_grants` makes every dataset private, including datasets that were
public before the upgrade. It runs in one database transaction at startup, or through the
migration command above. Existing private flags remain intact. No inventory, contract job or
old-worker drain is needed for this visibility change.

After deploying, an organization admin chooses **Make public** for each exact dataset path
that should be shared again. The equivalent API call is
`PUT /api/v1/orgs/{org}/datasets/public?path=...`. New dataset paths and imports stay private
until granted. Re-grant paths after all replicas have upgraded: an old replica always refuses
outsider dataset reads, including paths granted by the new release.

The previous release can start against this schema during a rollback. Its background dataset
sweep logs an error when it tries to reopen the old public flag; the database constraint keeps
that flag false. Member dataset access continues, but public dataset reads and visibility
changes are unavailable on the old release. Rollback does not restore the previous public
links. Upgrade again to serve the explicit grants.

Before opening public projects, verify these read-only queries against the deployment database:

```sql
SELECT version FROM schema_migrations WHERE version = '0021_dataset_grants';
SELECT count(*) AS open_orgs FROM orgs WHERE open_datasets;
SELECT org_pk, path FROM public_datasets ORDER BY org_pk, path;
```

The first query must return its row and `open_orgs` must be zero. The grants table starts empty.
Verify an existing dataset returns 404 anonymously and remains readable by a member. After
re-granting an intended public path, verify it anonymously too. Check that API and web responses
retain `Cache-Control: private, no-store`, the edge redirects HTTP to HTTPS, and the upstream
bucket refuses unsigned reads. A successful local build does not establish the configuration
of an external proxy or storage account.

### S3 storage is required

Since the S3 proxy got a database of its own, Flock needs S3, and refuses to start without its settings. On Compose:

- **You already use S3.** Your `FLOCK_S3_UPSTREAM_*` settings and `FLOCK_S3_PUBLIC_URL` keep working, with your buckets and keys. Set `FLOCK_S3_DB_PASSWORD` and `FLOCK_S3_ADMIN_TOKEN` to values from `openssl rand -hex 32`, since their defaults are for local use only. Set `FLOCK_S3_STORE_REPLICAS=0` to leave out the included S3 server. The Compose profile `s3` is gone: a plain `docker compose up -d --build` starts everything.
- **Your release kept run files in a directory.** [Copy them to their buckets](operations#move-run-files): until then, their downloads answer 404.
- **You ran Flock without S3.** The included S3 server starts, and keeps its objects in the volume `s3-data`. For more than a trial, set `FLOCK_S3_PUBLIC_URL` and route it to `flock-s3:8090`, and choose your own `FLOCK_S3_UPSTREAM_ACCESS_KEY_ID`, `FLOCK_S3_UPSTREAM_SECRET_ACCESS_KEY`, `FLOCK_S3_DB_PASSWORD` and `FLOCK_S3_ADMIN_TOKEN`.

For a Swarm stack, and to go back to the release before, see [The S3 proxy's own database](operations#s3-database-upgrade).

### Update old Compose routing

- Replace a dashboard `FLOCK_API_URL=http://api:8080` override with `http://flock-api:8080`, then recreate `api` and `ui` so the network alias and consumer agree.
- If the S3 service was named `s3`, change the domain target to `flock-s3:8090`, keep the public S3 URL, and redeploy:

  ```bash
  docker compose up -d --build --remove-orphans
  ```

Review orphan removal before running it if your deployment uses extra Compose files. The proxy has no local data; upstream buckets remain in place.

Do not assume an older binary can use a newly migrated database. A rollback requiring an earlier schema needs the matching database and bucket backup.

## Back up and restore

Preserve the database and the buckets together so an installation can be recovered.

These commands target the bundled Compose services from `app`, with the included S3 server. Choose a protected backup directory outside the repository. A database dump contains account records and server signing secrets.

A database dump doesn't contain the objects in the buckets: run files, datasets and models. With an S3 server of your own, take a consistent backup or snapshot of the upstream buckets with its backup procedure, and skip the steps for the volume `s3-data`, where the included S3 server keeps them.

The S3 proxy's own database, `flock_s3`, needs no backup: the API fills it again when it starts.

### Take a consistent backup

1. Pause training clients and other writers. Stop the app services so files and database records do not change during the backup:

   ```bash
   docker compose stop api ui flock-s3 flock-s3-admin flock-s3-store
   ```

   Pause any clients writing directly to upstream organization buckets too.

2. Dump PostgreSQL to your chosen backup directory:

   ```bash
   docker compose exec -T postgres pg_dump -U flock -d flock -Fc > /path/to/backup/flock.dump
   ```

3. Archive the included S3 server's volume:

   ```bash
   docker run --rm -v flock-app_s3-data:/data:ro alpine tar -C /data -czf - . > /path/to/backup/s3-data.tar.gz
   ```

4. Preserve the matching release identifier and deployment configuration in the protected backup location. Include upstream bucket backups when applicable.
5. Check that the dump and archive are readable before resuming service:

   ```bash
   docker compose exec -T postgres pg_restore --list < /path/to/backup/flock.dump
   tar -tzf /path/to/backup/s3-data.tar.gz
   docker compose up -d
   ```

   Resume clients only after readiness succeeds.

### Restore into an empty installation

> [!CAUTION]
> Restore into a fresh recovery environment first. The database restore below replaces matching objects in the target database. Keep the app stopped until both the database and the buckets have been restored.

1. Use the same Flock release and deployment configuration, with empty volumes. If you restore into a PostgreSQL server that has a `flock_s3` database already, drop that database first, so the API fills a new one from the restored records. Start only PostgreSQL:

   ```bash
   docker compose up -d postgres
   ```

2. Wait for PostgreSQL to become healthy, then restore the dump:

   ```bash
   docker compose exec -T postgres pg_restore -U flock -d flock --exit-on-error < /path/to/backup/flock.dump
   ```

   A dump taken while the `timescaledb` extension was installed doesn't restore on this image. Restore it on `ghcr.io/cerulean-works/flock-postgres:18.7-ts2.32.1`, started with `shared_preload_libraries=timescaledb,pg_stat_statements`, in a single session of `pg_restore` (without `--jobs`):

   ```bash
   docker compose exec -T postgres psql -v ON_ERROR_STOP=1 -U flock -d flock -c 'CREATE EXTENSION IF NOT EXISTS timescaledb' -c 'SELECT timescaledb_pre_restore()'
   docker compose exec -T postgres pg_restore -U flock -d flock --exit-on-error < /path/to/backup/flock.dump
   docker compose exec -T postgres psql -v ON_ERROR_STOP=1 -U flock -d flock -c 'SELECT timescaledb_post_restore()'
   ```

   If the dump is from before contracts `0036` and `0037`, [end TimescaleDB curve storage](operations#migrating-metric-curves) next. Then [drop the extension](operations#drop-timescaledb) and [upgrade to PostgreSQL 19](operations#postgresql-19). See [TimescaleDB logical backup and restore](https://www.tigerdata.com/docs/deploy/self-hosted/backup-and-restore/logical-backup).

3. Restore the included S3 server's volume. Compose creates it first, so that it belongs to the project:

   ```bash
   docker compose create flock-s3-store
   docker run --rm -i -v flock-app_s3-data:/data alpine tar -C /data -xzf - < /path/to/backup/s3-data.tar.gz
   ```

4. Restore matching upstream storage when applicable, then start the app:

   ```bash
   docker compose up -d
   ```

5. Check `/readyz`, sign in, and verify a known run's metrics and a downloaded file. Check a known dataset when restoring organization storage.

A successful dump alone is not proof of recovery. Rehearse this restore with the actual backup set before relying on it. [Deployment reference](operations#storage-and-backups) describes which data lives where.

## Check health

Verify whether the app is ready for traffic and follow the component that is failing.

Know your public API and dashboard URLs. For Compose logs, work from `app` on the deployment host.

### Check readiness

1. Check the API process and database-backed readiness:

   ```bash
   curl --fail https://api.flock.example.com/healthz
   curl --fail https://api.flock.example.com/readyz
   ```

2. If either fails, inspect service state and recent logs:

   ```bash
   docker compose ps
   docker compose logs --tail 100 api postgres ui
   ```

3. Resolve the failing component, then repeat the readiness check. `/healthz` can succeed while `/readyz` returns 503: the process is alive but cannot serve normal traffic safely.

### Check a specific user problem

| Symptom | Check |
|---|---|
| Sign-in fails or API replies are unexpected | Public API route, internal `FLOCK_API_URL=http://flock-api:8080`, and matching web origin. |
| File uploads fail | `FLOCK_API_PUBLIC_URL`, public `/storage/...` route and reverse proxy upload size limits. |
| Charts stop updating | Readiness, proxy stream buffering and idle timeouts. |
| The API stops with `Flock needs S3 storage` | The [S3 settings](configuration#s3-settings) it names. |
| S3 clients get 503, or new keys can't be made | The `flock-s3` and `flock-s3-admin` services. See [The S3 proxy's state](operations#s3-state). |
| Browser storage transfers fail | Browser access to `FLOCK_S3_PUBLIC_URL` and proxy CORS origin `FLOCK_WEB_URL`. |
| Google or GitHub login fails | Exact registered callback URL and the [failure reasons](authentication#failure-reasons). |

After a fix, repeat the affected workflow, such as logging a run or uploading a small object. [Operation reference](operations#health-checks-and-logs) explains health endpoints and notable log lines; [Errors](errors) explains API status codes.
