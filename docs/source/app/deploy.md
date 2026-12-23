# Deploy another Flock installation

Cerulean's service is already configured for normal users. This guide is for operators creating another installation, with its own database, domains and storage. [CLI sign-in](../cli/sign-in) uses Cerulean by default; clients of your separate installation must select its API explicitly.

Use Compose for local development and for trying Flock out. For production, a Docker Swarm stack is recommended, because a redeploy then never interrupts running experiments. See [Deploy on Docker Swarm](#deploy-on-docker-swarm).

A deployment has an API, a dashboard, PostgreSQL and S3 storage, plus durable run-file storage. The dashboard's public origin, the API's public address and its internal service address are different network routes. Set them consistently before creating accounts.

## Deploy with Compose

Run the API, dashboard, S3 proxy and PostgreSQL behind your reverse proxy. Every redeploy has a short outage, so prefer a [Swarm stack](#deploy-on-docker-swarm) in production.

You need a Flock checkout, Docker with Compose v2, durable storage and three public routes: one each for the dashboard, the API and the S3 proxy. The production Compose file publishes no host ports. Your reverse proxy must reach the Compose services.

### Configure and start

1. In `app`, copy the example environment:

   ```bash
   cd app
   cp .env.example .env
   ```

2. Set these values in `.env`, using your own secrets and domains. Make the last two with `openssl rand -hex 32`, since the password becomes part of a URL:

   ```dotenv
   POSTGRES_PASSWORD=replace-with-a-long-random-password
   FLOCK_WEB_URL=https://flock.example.com
   FLOCK_API_PUBLIC_URL=https://api.flock.example.com
   FLOCK_S3_PUBLIC_URL=https://s3.flock.example.com
   FLOCK_S3_DB_PASSWORD=replace-with-64-hex-digits
   FLOCK_S3_ADMIN_TOKEN=replace-with-64-different-hex-digits
   ```

   Then choose where objects are stored, as in [S3 storage](#enable-s3).

3. Route the dashboard domain to Compose service `ui` on port `3000`, the public API domain to service `api` on port `8080`, and the S3 domain to service `flock-s3` on port `8090`. Never route to `flock-s3-admin`. Keep the internal web-to-API address at its Compose default, `http://flock-api:8080`.
4. Build and start the stack:

   ```bash
   docker compose up -d --build
   docker compose ps
   ```

5. Check the public API:

   ```bash
   curl --fail https://api.flock.example.com/healthz
   curl --fail https://api.flock.example.com/readyz
   ```

6. Open the dashboard and [create the first account](#create-the-first-account) before allowing other people to reach the new installation.
7. On a test client, explicitly select this installation rather than Cerulean's default:

   ```bash
   uv run flock login --host https://api.flock.example.com
   ```

   Accept its SDK setup, then [log a first run](log-runs#log-a-run) and check this installation's dashboard. This verifies public API and upload routing.

The dashboard origin is embedded at web-image build time. Rebuild that image when `FLOCK_WEB_URL` changes. Keep database and files volumes durable and [back them up together](operate#back-up-and-restore).

See [Deployment reference](operations) for reverse proxy timeouts, upload limits, replica storage, Kubernetes and migration behavior. [Settings](configuration) lists every environment variable.

## Create the first account

Initialize a new Flock instance with its first administrator and organization.

[Run Flock locally](run-locally) or [deploy it](#deploy-with-compose), and know the dashboard's public address.

> [!WARNING]
> The first account becomes the server's super admin. Complete setup before exposing a new instance to other people.

### Complete setup

1. Open the dashboard's `/setup` page.
2. Create your account with a name, email and password. If Google sign-in is configured, you can use it instead.
3. Enter the first organization's display name and ID. These docs use `Flock Research` and the ID `flock`.
4. Complete setup and check that the organization appears in the dashboard and your account page.
5. [Invite your team](accounts#invite-and-manage-members), then [log a first run](log-runs#log-a-run).

The organization ID is the `entity` used by training code and appears in URLs. Choose it carefully: the display name can change, but the ID cannot.

Without the dashboard, use `POST /auth/signup` followed by `POST /orgs` under `/api/v1`; see [Authentication API](api/auth#signup) and [Organization API](api/orgs#organizations). API sign-up alone creates no organization. [Account reference](authentication#the-first-account) describes bootstrap behavior.

## S3 storage[[enable-s3]]

Flock keeps datasets, models and organizations' buckets on an S3 server, with its own proxy in front, so each user has their own credentials. Both browsers and training clients must reach the proxy's public domain.

The Compose file includes a small S3 server, [RustFS](https://github.com/rustfs/rustfs), as `flock-s3-store`. It runs on one disk, with no copies of its data. That's enough for a trial or a small team that [backs up](operate#back-up-and-restore) its volume `s3-data`. For it, only choose its login in `app/.env`, before the first start:

```dotenv
FLOCK_S3_UPSTREAM_ACCESS_KEY_ID=replace-with-a-name
FLOCK_S3_UPSTREAM_SECRET_ACCESS_KEY=replace-with-a-long-random-secret
```

For anything bigger, use an S3 server of your own, such as Ceph.

### Use your own S3 server

You need its address and its administrative access key.

1. Add them to `app/.env`, and leave out the included server:

   ```dotenv
   FLOCK_S3_UPSTREAM_ENDPOINT=https://ceph.example.com
   FLOCK_S3_UPSTREAM_ACCESS_KEY_ID=replace-with-upstream-access-key
   FLOCK_S3_UPSTREAM_SECRET_ACCESS_KEY=replace-with-upstream-secret
   FLOCK_S3_STORE_REPLICAS=0
   ```

2. Start the stack, from `app`:

   ```bash
   docker compose up -d --build
   docker compose ps
   ```

   Objects aren't moved. If the included server already holds some, copy its buckets to yours first.

### Check it

1. Check that the proxy is ready:

   ```bash
   curl --fail https://s3.flock.example.com/healthz
   ```

2. Sign in to the dashboard, open **Storage** and confirm that its Connect panel shows the public proxy endpoint.
3. With a CLI sign-in to this installation, [generate S3 credentials](../cli/s3-access#temporary-keys-for-one-shell), then list buckets with the AWS CLI. Upload and download a small object through the dashboard to verify the browser route and CORS too.

Use `flock-s3`, rather than the generic service name `s3`, as the reverse proxy target. See [Upgrade Flock](operate#upgrade-flock) for existing deployments with the old name.

[Settings](configuration#s3-settings) covers regions, prefixes and trash storage. [S3 behavior](s3-behavior) explains key limits and supported operations. The upstream administrative key is for the server; users receive Flock-scoped keys.

## Deploy on Docker Swarm

For production, run Flock as a Docker Swarm stack rather than with Compose. A stack starts each new release before it stops the old one, so a redeploy doesn't interrupt runs that are logging or reading from S3. With Compose, Traefik answers 404 for the few seconds between the old API stopping and the new one becoming healthy, and runs logging at that moment crash.

`app/compose.swarm.yaml` is the stack. It runs the same services as `app/compose.yaml`, with images that CI publishes, since a stack can't build. [Deploy on Dokploy with Docker Swarm](deploy-dokploy) walks through every step, including moving an existing Compose deployment.

## Enable Google sign-in

Let invited users sign in with their Google accounts.

You need a working dashboard, a Google Cloud project where you can create an OAuth client, and the dashboard's public HTTPS origin. The bundled dashboard already proxies Flock's Google authentication paths.

### Configure and test

1. Choose the callback URL, using your dashboard origin:

   ```text
   https://flock.example.com/api/v1/auth/google/callback
   ```

2. Create a Google OAuth client of type **Web application**. Register that exact callback under **Authorized redirect URIs**, including its scheme, port if any, and path.
3. In `app/.env`, set the client credentials and dashboard origin:

   ```dotenv
   FLOCK_WEB_URL=https://flock.example.com
   FLOCK_GOOGLE_CLIENT_ID=replace-with-client-id.apps.googleusercontent.com
   FLOCK_GOOGLE_CLIENT_SECRET=replace-with-client-secret
   ```

4. Recreate the API to load the credentials. Rebuild the web image if its origin changed:

   ```bash
   docker compose up -d --build api ui
   ```

5. Check the API's configuration endpoint:

   ```bash
   curl --fail https://api.flock.example.com/api/v1/auth/config
   ```

   Its `google` value should be `true`.

6. Sign in through the dashboard with an existing or invited account and check that the expected organization is accessible.

The browser must reach the start and callback through the same host. If you use another dashboard, forward `/api/v1/auth/google/*` with cookies and redirects intact. See [Google authentication](authentication#google-sign-in) for flow details, account linking and failure reasons. Google sign-in does not open registration to people without an invitation.

## Enable GitHub sign-in

Let anyone with a GitHub account sign in, so people outside your organizations can comment on your public projects.

> [!IMPORTANT]
> Unlike Google sign-in, this lets people create accounts without an invitation. Such an account belongs to no organization, and sees only what a signed-out visitor sees.

1. On GitHub, create an **OAuth app** under your organization's developer settings. Set its **Authorization callback URL**, using your dashboard origin:

   ```text
   https://flock.example.com/api/v1/auth/github/callback
   ```

2. Generate a client secret, and set both values in `app/.env`:

   ```dotenv
   FLOCK_GITHUB_CLIENT_ID=replace-with-client-id
   FLOCK_GITHUB_CLIENT_SECRET=replace-with-client-secret
   ```

3. Recreate the API:

   ```bash
   docker compose up -d api
   ```

4. Check that `github` is `true` in the answer of `/api/v1/auth/config`, then sign in through the dashboard.

If you use another dashboard, forward `/api/v1/auth/github/*` too. See [GitHub sign-in](authentication#github-sign-in) for how accounts are found and linked.
