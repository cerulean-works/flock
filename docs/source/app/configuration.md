# Settings

Flock reads its settings from environment variables when it starts. Each setting is an environment variable named `FLOCK_<SETTING>`, such as `FLOCK_DATABASE_URL`. To change a setting, restart Flock.

## Flock settings

| Variable | Default | Meaning |
|---|---|---|
| `FLOCK_DATABASE_URL` | `postgresql://flock:flock@127.0.0.1:5432/flock` | PostgreSQL connection URL. |
| `FLOCK_LISTEN_DATABASE_URL` | `FLOCK_DATABASE_URL` | PostgreSQL URL of the one connection each replica listens for notifications on. Set it when `FLOCK_DATABASE_URL` goes through a pooler in transaction mode, such as PgBouncer, which drops `LISTEN`. See [Memory and database load](operations#memory-and-database-load). |
| `FLOCK_FILES_BACKEND` | `local` | Where run files go: `local` (`FLOCK_FILES_DIR`) or `s3` (`FLOCK_FILES_BUCKET`). See [Run files](operations#run-files). |
| `FLOCK_FILES_DIR` | `flock-files` | Directory for uploaded run files with the `local` backend, relative to the working directory. With `s3`, files not moved to the bucket yet are still read from it. The Docker image sets `/data/files`. |
| `FLOCK_FILES_BUCKET` | none | Bucket for run files with the `s3` backend, on the S3 server of the [S3 settings](#s3-settings). Required with `s3`. |
| `FLOCK_MIGRATE_ON_STARTUP` | `true` | Apply pending migrations on startup. With `false`, Flock refuses to start while migrations are pending. See [Migrations and upgrades](operations#migrations-and-upgrades). |
| `FLOCK_CONTRACT_DELAY` | `1800` (30 minutes) | Seconds every running replica must have known a contract migration before Flock applies it. It leaves time to roll back to the previous release. See [Expand and contract migrations](operations#expand-and-contract-migrations). |
| `FLOCK_API_PUBLIC_URL` | the address of each request | Public API base URL reached by training machines, such as `https://api.flock.example.com`. Used in signed file upload URLs. The dashboard uses the same variable in SDK instructions. |
| `FLOCK_WEB_URL` | `FLOCK_API_PUBLIC_URL`, else the address of each request | Public dashboard origin. Setup, invitation, reset, Google and GitHub sign-in links point there. The S3 proxy answers CORS for this origin only, for the Storage tab. Also the web image build argument for redirects and form origin checks. |
| `FLOCK_JWT_SECRET` | a random key stored in the database | Key that signs access tokens and the Google and GitHub sign-in cookies. Changing it makes existing access tokens invalid. |
| `FLOCK_ACCESS_TOKEN_TTL` | `900` (15 minutes) | Seconds an access token is valid. |
| `FLOCK_REFRESH_TOKEN_TTL` | `2592000` (30 days) | Seconds a sign-in lasts without being refreshed. |
| `FLOCK_INVITE_TTL` | `604800` (7 days) | Seconds an invitation link is valid. |
| `FLOCK_RESET_TTL` | `86400` (24 hours) | Seconds a password reset link is valid. |
| `FLOCK_DEVICE_CODE_TTL` | `900` (15 minutes) | Seconds a `flock login` code waits to be approved in the browser. See [Signing in from the command line](authentication#signing-in-from-the-command-line). |
| `FLOCK_CLI_SESSION_TTL` | `7776000` (90 days) | Seconds a command-line sign-in lasts without being used. Each use extends it. |
| `FLOCK_GOOGLE_CLIENT_ID` | none | OAuth client ID. With the secret, it turns on Sign in with Google. See [Setting up Sign in with Google](authentication#google-sign-in). |
| `FLOCK_GOOGLE_CLIENT_SECRET` | none | That OAuth client's secret. |
| `FLOCK_GOOGLE_REDIRECT_URL` | `<FLOCK_WEB_URL>/api/v1/auth/google/callback` | Callback URL registered with Google. Without `FLOCK_WEB_URL`, the default uses `FLOCK_API_PUBLIC_URL`, else the address of the request. |
| `FLOCK_GITHUB_CLIENT_ID` | none | OAuth app client ID. With the secret, it turns on Sign in with GitHub, which also lets people outside your organizations create an account. See [GitHub sign-in](authentication#github-sign-in). |
| `FLOCK_GITHUB_CLIENT_SECRET` | none | That OAuth app's secret. |
| `FLOCK_GITHUB_REDIRECT_URL` | `<FLOCK_WEB_URL>/api/v1/auth/github/callback` | Callback URL registered with GitHub. The default falls back like Google's. |
| `FLOCK_GROUP_SUGGESTIONS` | `false` | Suggest run groups from W&B groups and from clusters of runs with similar configs. Off for now: clustering a large project's runs can block the API long enough to fail its health check. |
| `FLOCK_GRAVATAR` | `true` | Fetch each new account's avatar from Gravatar. The request sends Gravatar the SHA-256 hash of the account's email. See [Avatars](authentication#avatars). |
| `FLOCK_GRAVATAR_URL` | `https://gravatar.com/avatar/` | Where avatars are fetched from: the URL that the email's hash is appended to. A Libravatar-compatible server works too. |
| `FLOCK_WANDB_BASE_URL` | `https://api.wandb.ai` | The W&B server that [imports](import-behavior) read from, when an import doesn't name one. Set it for W&B Dedicated Cloud or a self-managed W&B server. |
| `FLOCK_HF_ENDPOINT` | `https://huggingface.co` | The Hugging Face Hub that [imports from the dashboard](import-hf) read from. |
| `FLOCK_HF_DATASETS_SERVER` | `https://datasets-server.huggingface.co` | The Hub's dataset viewer API, which lists a dataset's configs, splits and sizes in the import dialog. |
| `FLOCK_HF_IMPORT_MAX_BYTES` | `53687091200` (50 GiB) | The largest dataset or model, in bytes, that the server imports from the dashboard. Bigger ones are refused with the `flock` command to run instead. |
| `FLOCK_HF_IMPORT_WORKERS` | `4` | Per import, the processes converting a dataset's files, and the files downloaded or uploaded at once. |
| `FLOCK_OPENAI_API_KEY` | none | OpenAI API key for the run groups assistant, which calls OpenAI's Decisions API from the server. Without it the assistant is off. With it, an org admin still turns the assistant on for the org. |
| `FLOCK_OPENAI_PROPOSAL_MODEL` | `gpt-6.2-sol` | Default OpenAI model that proposes groups on the **Auto** tab of **New group**, through the Responses API. An organization admin can pick another model, and a faster service tier, for their organization. It needs `FLOCK_OPENAI_API_KEY` and the org's assistant setting, like the assistant. |
| `FLOCK_CRASH_TIMEOUT` | `600` | Seconds without a heartbeat before an active run is marked `crashed`. See [Crash detection](operations#crash-detection). |
| `FLOCK_POOL_SIZE` | `16` | Maximum number of database connections of each API replica. See [Database connections](operations#database-connections). |
| `FLOCK_POOL_ACQUIRE_TIMEOUT` | `10` | Seconds a request waits for one of the replica's database connections. Past it, the request is answered `503`, rather than queuing for as long as the database is busy. `0` waits without limit. |
| `FLOCK_STATEMENT_TIMEOUT` | `60` | Seconds a request's database statement may run before PostgreSQL cancels it, and the request is answered `503`. Migrations, backfills and background work such as compaction and purging aren't limited. `0` turns it off. |
| `FLOCK_WRITE_CONNECTIONS` | `6` | Most database connections that runs logging to the replica hold at once. More writers wait for one, so a burst of logging, such as every run sending its backlog after an outage, leaves the other connections to the dashboard. Always kept below `FLOCK_POOL_SIZE`. |
| `FLOCK_SAMPLED_CACHE_MB` | `256` | Memory, in MB, each API replica keeps finished runs' sampled curves in, so a Runs page shown again doesn't read their series from the database. `0` turns it off. |
| `FLOCK_CORS_ORIGINS` | none | Origins allowed to call the API from browsers, comma-separated, such as `https://flock.example.com`. |
| `FLOCK_LOG_LEVEL` | `info` | Log level: `debug`, `info`, `warning` or `error`. |

## S3 settings

Flock needs an S3 server for [S3 storage](s3-behavior). The API refuses to start while a required setting is missing, and names it. The `s3` files backend uses the same server.

`app/compose.yaml` and `app/api/compose.dev.yaml` include a small S3 server and defaults for all of these, so they run without any. To use your own server, set the endpoint, both keys and the public URL. The Swarm stack includes no S3 server.

| Variable | Default | Meaning |
|---|---|---|
| `FLOCK_S3_UPSTREAM_ENDPOINT` | required | The S3 server the proxy fronts, such as Ceph RGW. `https://` is assumed when no scheme is given. |
| `FLOCK_S3_UPSTREAM_REGION` | `us-east-1` | That server's region, used to sign requests to it. |
| `FLOCK_S3_UPSTREAM_ACCESS_KEY_ID` | required | The S3 server's global access key id. |
| `FLOCK_S3_UPSTREAM_SECRET_ACCESS_KEY` | required | That key's secret. |
| `FLOCK_S3_BUCKET_PREFIX` | empty | Put in front of every bucket name on the S3 server. It shortens the names organizations can use, from 57 characters, by its length. Tests set it so they never touch other buckets. |
| `FLOCK_S3_PUBLIC_URL` | required | The proxy's address as clients reach it, such as `https://s3.flock.example.com`. Flock hands it out with keys. |
| `FLOCK_S3_ADMIN_URL` | required | The proxy's private [admin API](s3-behavior#how-it-fits-together), as the API reaches it. The Compose files set it to `http://flock-s3-admin:8091`. |
| `FLOCK_S3_ADMIN_TOKEN` | required | The secret the API presents to the admin API. Set the same value for both. Use a long random one, such as from `openssl rand -hex 32`. |
| `FLOCK_S3_DB_PASSWORD` | none | Password of the PostgreSQL role `flock_s3`. When it's set, the API creates that role and the proxy's database of the same name at startup, and gives the role this password. The Compose files also put it in `FLOCK_S3_DATABASE_URL`, so use only letters and digits, such as from `openssl rand -hex 32`: characters like `@`, `/`, `#` or `%` break the URL. |
| `FLOCK_S3_DATABASE_URL` | required | The proxy's own database, for the proxy and the admin API: `postgresql://flock_s3:<password>@postgres:5432/flock_s3`. The Compose files build it from `FLOCK_S3_DB_PASSWORD`. |
| `FLOCK_S3_LISTEN_DATABASE_URL` | `FLOCK_S3_DATABASE_URL` | URL of the one connection each proxy listens for changes on. Set it when `FLOCK_S3_DATABASE_URL` goes through a pooler in transaction mode. |
| `FLOCK_S3_POOL_SIZE` | `16` | Maximum number of connections of each S3 proxy to its database, shared by its threads. See [Database connections](operations#database-connections). |
| `FLOCK_S3_ACCESS_LOG` | off | Log every request the S3 proxy answers. Failed and slow requests are logged either way. |
| `FLOCK_S3_STATS_SECONDS` | `30` | Seconds between the S3 proxy's stats lines: requests by status, errors, throughput, connections, open files and database pool. `0` turns them off. |
| `FLOCK_S3_SLOW_SECONDS` | `10` | The S3 proxy logs a request as slow when its answer takes this long to start. |
| `FLOCK_S3_TRASH_BUCKET` | `FLOCK_S3_BUCKET_PREFIX` then `flock-trash` | The bucket on the S3 server where datasets deleted from the Datasets tab wait for 14 days. Flock creates it at startup if it's missing. No S3 key can reach it. |

`FLOCK_S3_STORE_REPLICAS=0` leaves the included S3 server out of the Compose files, once you use your own. The S3 proxy no longer reads `FLOCK_DATABASE_URL`, `FLOCK_LISTEN_DATABASE_URL` and `FLOCK_POOL_SIZE`.

Values are read like this:
- **Empty means unset.** A variable set to an empty string takes its default, as Compose does for optional variables.
- **Booleans** accept `true`, `false`, `1`, `0`, `yes`, `no`, `on` and `off`, in any case. Any other value stops Flock at startup.
- **Durations** are seconds, and may have decimals, such as `0.5`.
- **Lists** are comma-separated. Spaces around items are ignored.

## Docker Compose variables

See [Environment variables](operations#environment-variables) for the deployment variables, their consumers, defaults and migration from previous names. Every Compose file forwards the optional API settings above; empty entries use the API defaults. `FLOCK_DATABASE_URL` is constructed from `POSTGRES_PASSWORD`, and the image fixes `FLOCK_FILES_DIR` to the mounted `/data/files` directory.
