# Deploy on Dokploy with Docker Swarm

Run Flock on a Dokploy server as a Docker Swarm stack. API and S3 services use rolling updates. Updating the database image briefly interrupts database connections. Every merge to `main` builds new images and redeploys them by itself.

With Compose, a redeploy stops the old API before the new one is healthy, and Traefik answers 404 in between. The wandb SDK doesn't retry a 404, so runs logging at that moment crash. A stack starts each new task first, waits until its health check passes and watches it for 30 seconds. Only then does it stop the old one. If the new task never becomes healthy, Swarm rolls the service back and the old one keeps serving.

## What you need

- A server running [Dokploy](https://docs.dokploy.com), with shell access as a user who can run `docker`. Dokploy runs Docker in Swarm mode and comes with Traefik.
- Three domains whose DNS points at the server: the dashboard (`flock.example.com`), the API (`api.flock.example.com`) and the S3 proxy (`s3.flock.example.com`). Training machines and browsers must reach all three.
- An S3 server for the proxy to front, such as Ceph RGW, and its administrative access key. Flock needs S3 storage, and the stack doesn't include an S3 server.
- Admin access to the Flock repository on GitHub, to set a variable and a secret.

The API, the dashboard and PostgreSQL run on the manager node, the server Dokploy runs on, because PostgreSQL's volume lives there. Other nodes only run the S3 proxy, if you [give it nodes of its own](#s3-edge-nodes).

## 1. Check Dokploy's Traefik

Dokploy routes the stack's domains with labels that Traefik's Swarm provider reads. Check that Dokploy's Traefik has it:

```bash
sudo grep -nE '^\s*(swarm|docker):|websecure|certificatesResolvers' -A2 /etc/dokploy/traefik/traefik.yml
```

- Under `providers`, there must be a `swarm:` entry. Without it, Traefik never sees the stack and every domain answers 404.
- A `letsencrypt` entry under `certificatesResolvers` gives HTTPS domains their certificates.

Check that Dokploy's network is an overlay network that services can join:

```bash
docker network inspect dokploy-network --format '{{.Driver}} attachable={{.Attachable}}'
```

It should print `overlay attachable=true`.

## 2. Publish the images

A stack can't build images, so GitHub Actions builds them. The `Publish images` workflow (`.github/workflows/publish-images.yaml`) runs on every push to `main`. It builds with [a workflow shared by all our apps](https://github.com/cerulean-works/.github/blob/main/.github/workflows/release.yml):

1. It builds `flock-api`, `flock-ui` and the S3 proxy's `flock-s3` from the latest commit. A new push cancels a run that's still building an older commit, so only the newest one is published.
2. It pushes them to GHCR as `ghcr.io/<owner>/flock-api`, `ghcr.io/<owner>/flock-ui` and `ghcr.io/<owner>/flock-s3`, tagged with the commit SHA.
3. Once all three are pushed, it moves their `main` tag to them, so the stack never runs an API, a dashboard and a proxy from different commits. If `main` has a newer commit by then, the tags stay where they are.
4. It publishes `ghcr.io/<owner>/flock-release`, which lists the three images' digests. Our Kubernetes cluster deploys from it, and the stack doesn't use it.
5. It calls Dokploy's deploy webhook, if it's set ([step 6](#6-turn-on-deploys-from-github)). If an earlier step fails, it doesn't, and the stack keeps running what it has.

The dashboard's public origin is built into its image. In the repository's **Settings**, under **Secrets and variables** then **Actions**, add a **variable**:

| Name | Value |
|---|---|
| `FLOCK_WEB_URL` | The dashboard's public origin, such as `https://flock.example.com`, with no path. |

Run the workflow once from the **Actions** tab (**Publish images**, then **Run workflow** on `main`), and check that the three images and `flock-release` appear under the owner's **Packages**. The workflow stops before building if `FLOCK_WEB_URL` isn't set.

If the packages are private, Dokploy needs to sign in to pull them. Create a GitHub token with the `read:packages` scope, and add it in Dokploy under **Registry** with the registry URL `ghcr.io` and your GitHub username.

## 3. Create the volume

The stack keeps PostgreSQL's data on a named volume that it doesn't create itself. This keeps the data from being tied to the stack's name, and lets an existing Compose deployment hand its volume over (see [Move from Compose](#move-from-compose)).

For a new installation, create it on the server:

```bash
docker volume create flock_postgres-data
```

## 4. Set the environment

In Dokploy, create a **Compose** service in your project, and set its type to **Stack**. Point it at the Flock repository on branch `main` with the Compose path `app/compose.swarm.yaml`, or paste that file's contents as a raw Compose file.

Under **Environment**, add the settings. Dokploy passes them to the stack file, which forwards them to each service:

```dotenv
# This stack's volume.
FLOCK_POSTGRES_VOLUME=flock_postgres-data

# Public addresses, as browsers and training machines reach them.
FLOCK_WEB_URL=https://flock.example.com
FLOCK_API_PUBLIC_URL=https://api.flock.example.com
FLOCK_S3_PUBLIC_URL=https://s3.flock.example.com

POSTGRES_PASSWORD=replace-with-a-long-random-password

# Between Flock and its S3 proxy. Each from: openssl rand -hex 32
FLOCK_S3_DB_PASSWORD=replace-with-64-hex-digits
FLOCK_S3_ADMIN_TOKEN=replace-with-64-different-hex-digits

# The S3 server the proxy fronts.
FLOCK_S3_UPSTREAM_ENDPOINT=https://ceph.example.com
FLOCK_S3_UPSTREAM_ACCESS_KEY_ID=replace-with-upstream-access-key
FLOCK_S3_UPSTREAM_SECRET_ACCESS_KEY=replace-with-upstream-secret
```

`FLOCK_WEB_URL` must match the repository variable from [step 2](#2-publish-the-images). These settings are specific to the stack:

| Variable | Default | Meaning |
|---|---|---|
| `FLOCK_POSTGRES_VOLUME` | required | Name of the PostgreSQL volume. |
| `FLOCK_S3_DB_PASSWORD` | required | Password of the S3 proxy's own database, which Flock creates. It becomes part of a URL, so use only letters and digits. |
| `FLOCK_S3_ADMIN_TOKEN` | required | Secret between the API and the S3 proxy's private admin API. Edge nodes don't get it. |
| `FLOCK_VERSION` | `main` | Image tag to run. Set a commit SHA to hold a release while `main` moves on. |
| `FLOCK_IMAGE_PREFIX` | `ghcr.io/cerulean-works` | Registry and owner the images are pulled from. Change it if you publish from a fork. |

Every other setting in [Settings](configuration), such as Google sign-in or `FLOCK_S3_WORKERS`, works as with Compose.

### Add the domains

Under the service's **Domains** tab, add one domain per service. Dokploy adds their Traefik routes to the stack file when it deploys:

| Service | Host | Port | HTTPS |
|---|---|---|---|
| `ui` | `flock.example.com` | `3000` | on, with the `letsencrypt` certificate |
| `api` | `api.flock.example.com` | `8080` | on, with the `letsencrypt` certificate |
| `flock-s3` | `s3.flock.example.com` | `8090` | on, with the `letsencrypt` certificate |

Don't add a domain for `flock-s3-admin`. It's private, and only the API calls it.

With HTTPS on, Dokploy also redirects plain HTTP on that domain to HTTPS. If a domain sits behind a proxy that ends TLS and reaches the server over plain HTTP, such as Cloudflare with its Flexible mode, turn HTTPS off for it instead, so the request isn't redirected back and forth.

The stack file keeps one routing label of its own, `traefik.swarm.lbswarm=true`, which Dokploy doesn't set. It makes Traefik send requests to Swarm's own load balancer, which switches to a new task only once it's healthy and drops an old one before stopping it. Without it, Traefik keeps sending requests to a stopping task for up to 15 seconds after a deploy.

## 5. Deploy and check it

Click **Deploy**. The first deploy pulls the images and starts PostgreSQL, the API, the S3 proxy, its admin API and the dashboard. The admin API (`flock-s3-admin`) stays unhealthy until the API has created its database, which is expected. The S3 proxy becomes healthy once the API has filled it.

Check each service on the server. Dokploy names the stack after the service's **App Name**, shown in its **General** tab, such as `flock-stack-abc123`:

```bash
docker stack services flock-stack-abc123
```

Every service should show `1/1` replicas. For the API, read the logs with `docker service logs flock-stack-abc123_api`. Then check the public routes:

```bash
curl --fail https://api.flock.example.com/readyz
curl --fail https://s3.flock.example.com/healthz
```

Open the dashboard, [create the first account](deploy#create-the-first-account), then [log a first run](log-runs#log-a-run) and list a bucket with the [S3 credentials](../cli/s3-access) of your account.

## 6. Turn on deploys from GitHub

1. In the service's **General** tab, turn on **Autodeploy**. Dokploy refuses webhook calls without it.
2. Copy the webhook URL from the service's **Deployments** tab. It looks like `https://dokploy.example.com/api/deploy/compose/<token>`.
3. In the repository's Actions settings, add it as a **secret** named `DOKPLOY_WEBHOOK_URL`.

From now on, every merge to `main` publishes new images and redeploys the stack. Each deploy resolves `main` to the image it points at, so Swarm sees a moved tag as a change and updates only the services whose image changed. A rollback returns to the image that ran before.

If the service takes its Compose file from GitHub, Dokploy also deploys on the push itself, before the images are built. The application tags still point to the previous release during that deploy. If that release can't run with the new stack file, its new tasks never become healthy, and the old ones keep serving. The workflow deploys again once the images are available.

## 7. Test a redeploy

Check that a run survives a redeploy before relying on it:

1. Start a run that logs every second or so, from a training machine.
2. Merge a change to `main`, or click **Deploy** in Dokploy.
3. Watch the API service update:

   ```bash
   docker service ps flock-stack-abc123_api
   ```

   The new task reaches `Running` before the old one shuts down.

4. Check the run in the dashboard. It keeps logging and doesn't show as crashed.

## Run the S3 proxy on separate nodes[[s3-edge-nodes]]

Every byte read or written through S3 passes through the proxy twice: once between the client and the proxy, and once between the proxy and the S3 server. On one server, that traffic competes with the API and the dashboard for its network. The stack's `flock-s3-edge` services move it to worker nodes of their own:
- Each node labelled `flock-s3=true` runs two tasks: a Traefik (`flock-s3-edge-traefik`) on the node's port 443, and the proxy (`flock-s3-edge`) behind it. Without such a node, neither runs anything, so they cost nothing on a one-node stack.
- Each Traefik only sends requests to the proxy on its own node, and gets its own certificate from Let's Encrypt. Traffic doesn't pass through Dokploy's Traefik or the manager node.
- A DNS load balancer in front of the nodes sends each client to a healthy one.
- Only the proxy's traffic to its own PostgreSQL database, which is small, crosses between the nodes. An edge node holds that database's password and the S3 server's key, but not Flock's database password or the admin API's token.

### What you need

- One server per edge node, on the same private network as the manager. Each needs a public IP that clients reach.
- A DNS load balancer that checks each node's health and answers only with healthy ones, such as Cloudflare Load Balancing. Keep it DNS-only. A proxying load balancer would carry all the traffic itself, and may limit upload sizes.
- The S3 domain's DNS on Cloudflare, and a Cloudflare API token with the **Zone / DNS / Edit** permission for its zone. Traefik proves to Let's Encrypt that it controls the domain with a DNS record, which works whichever node the load balancer names. A challenge over HTTP would fail, because it reaches any node.

### 1. Open the ports

Allow these between the manager and the edge nodes, on the private network, in each server's firewall and in any cloud security group:

| Port | Open on | Used for |
|---|---|---|
| TCP 2377 | the manager | joining the Swarm |
| TCP and UDP 7946 | every node | Swarm's node-to-node messages |
| UDP 4789 | every node | the overlay networks: to PostgreSQL, and between each Traefik and its proxy |

Then open TCP 443 to clients on the edge nodes.

### 2. Join the nodes

If the private network carries jumbo frames, first give Docker's bridge to the outside the same MTU on each edge node. Swarm creates that bridge, `docker_gwbridge`, at 1500 bytes when the node joins, unless a network of that name exists already. Every byte the node serves crosses it twice, and at 1500 bytes the node delivers about a quarter of what its network can (see [Use the network's MTU](#s3-edge-mtu)). Read the MTU of the network card, then create the bridge with it:

```bash
ip -o link show enp3s0 | grep -o 'mtu [0-9]*'
docker network create --driver bridge --subnet 172.18.0.0/16 \
  --opt com.docker.network.bridge.name=docker_gwbridge \
  --opt com.docker.network.bridge.enable_icc=false \
  --opt com.docker.network.bridge.enable_ip_masquerade=true \
  --opt com.docker.network.driver.mtu=8942 \
  docker_gwbridge
```

Replace `enp3s0` with the node's network card, and `8942` with its MTU. Skip this when the MTU is 1500.

With jumbo frames, also clamp the segment size of client connections to 1460 bytes. A client in the same cloud agrees on segments of nearly 9000 bytes with the node, but its path to the node's public IP can cross a 1500-byte hop that drops bigger packets without telling either end, and large uploads and downloads then stall. The clamp only touches port 443 from outside the private network, so the proxy's connections to the S3 server and the Swarm's traffic keep jumbo frames. Install it as a service, so it comes back after a reboot:

```bash
sudo tee /usr/local/sbin/s3-edge-mss-clamp >/dev/null <<'EOF'
#!/bin/sh
# Clamp the MSS of client connections to the S3 edge's Traefik (port 443) to 1460. Clients behind a
# 1500-byte hop that drops bigger packets without ICMP would otherwise stall. The proxy's own
# connections to NCHC (out to port 443) and the private network keep jumbo frames.
set -e
for dir in "-i enp3s0 -p tcp --dport 443 ! -s 10.1.254.0/24" "-o enp3s0 -p tcp --sport 443 ! -d 10.1.254.0/24"; do
  # shellcheck disable=SC2086
  iptables -t mangle -C FORWARD $dir --tcp-flags SYN,RST SYN -j TCPMSS --set-mss 1460 2>/dev/null ||
    iptables -t mangle -I FORWARD $dir --tcp-flags SYN,RST SYN -j TCPMSS --set-mss 1460
done
EOF
sudo chmod 0755 /usr/local/sbin/s3-edge-mss-clamp
sudo tee /etc/systemd/system/s3-edge-mss-clamp.service >/dev/null <<'EOF'
[Unit]
Description=Clamp the MSS of S3 client connections to 1460
After=network-online.target docker.service ufw.service
Wants=network-online.target

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/local/sbin/s3-edge-mss-clamp

[Install]
WantedBy=multi-user.target
EOF
sudo systemctl daemon-reload
sudo systemctl enable --now s3-edge-mss-clamp.service
```

Replace `enp3s0` with the node's network card, and `10.1.254.0/24` with the private network. The rules only apply to connections opened afterwards. Check that client connections reach them with `sudo iptables -t mangle -L FORWARD -v`, whose packet counts grow as clients connect. The segment size inside the Traefik container still reads about 8900, since the rules rewrite it after it leaves the container.

On the manager, print the command that joins a worker:

```bash
docker swarm join-token worker
```

Run it on each edge node, with `--advertise-addr` set to the node's private address so the Swarm's traffic stays on the private network. If you added the node to Dokploy as a remote server, don't run Dokploy's **Setup Server** on it: that makes it a Swarm of its own and starts a Traefik on port 443.

A new node runs nothing yet, because no service is placed on unlabelled nodes. If GHCR's packages are private and a task on the node later stays stuck pulling the image, sign in to `ghcr.io` on that node with the token from [step 2](#2-publish-the-images).

### 3. Set the certificate's settings

Under the stack's **Environment** in Dokploy, add:

```dotenv
# The domain the edge nodes serve, and get their certificate for.
FLOCK_S3_EDGE_DOMAIN=s3.flock.example.com
FLOCK_S3_EDGE_ACME_EMAIL=ops@example.com
FLOCK_S3_EDGE_CLOUDFLARE_TOKEN=replace-with-the-cloudflare-token
```

Then deploy the stack. Each node's Traefik asks for its certificate when it starts, and renews it by itself. It keeps it on the node, so a restarted Traefik doesn't ask again.

### 4. Label the nodes

On the manager, label each edge node:

```bash
docker node update --label-add flock-s3=true flock-s3-1
```

Swarm starts both tasks on the node within seconds. Check that they run, and that the node answers for the S3 domain with a trusted certificate. Getting the first certificate can take a minute:

```bash
docker service ps flock-stack-abc123_flock-s3-edge flock-stack-abc123_flock-s3-edge-traefik
curl --fail --resolve s3.flock.example.com:443:203.0.113.10 https://s3.flock.example.com/healthz
```

### 5. Point the domain at the nodes

1. In the load balancer, add the nodes' public IPs, with a health check of `GET /healthz` on port 443 that sends the S3 domain as its `Host` header. Make the S3 domain answer with the load balancer, with a short TTL such as 30 seconds.
2. Keep `FLOCK_S3_PUBLIC_URL` as it is. Clients keep the same address.
3. Keep the S3 domain on `flock-s3` under **Domains** if the manager stays one of the load balancer's addresses. Remove it once the manager no longer serves S3.

### Settings

| Variable | Default | Meaning |
|---|---|---|
| `FLOCK_S3_EDGE_WORKERS` | `6` | Threads of the proxy on each edge node. Each one uses at most one CPU core. The default leaves 2 cores of an 8-core node to its Traefik, which terminates TLS. |
| `FLOCK_S3_EDGE_DOMAIN` | none | The domain the edge nodes get their certificate for. See [Change the domain](#change-the-edge-domain). |
| `FLOCK_S3_EDGE_ACME_EMAIL` | none | The email Traefik registers with Let's Encrypt. Required for a certificate. |
| `FLOCK_S3_EDGE_CLOUDFLARE_TOKEN` | none | The Cloudflare API token Traefik creates the DNS records with. |

Each edge node's proxy opens database connections like `flock-s3`, so count them in [Database connections](operations#database-connections).

### Change the domain[[change-the-edge-domain]]

The edge nodes serve whatever domain a client asks for, so only their certificate depends on `FLOCK_S3_EDGE_DOMAIN`. To move them to another domain, for example from a test domain to the real one:

1. If the manager is one of the load balancer's addresses, add the new domain to `flock-s3` under **Domains**.
2. Set `FLOCK_S3_EDGE_DOMAIN` to the new domain, and deploy. Each node's Traefik restarts, one node at a time, and gets a certificate for the new domain. A node refuses connections for a few seconds while its Traefik restarts, which only affects the old domain's clients, since the new domain doesn't point at the nodes yet.
3. Check each node with the new domain, as in [step 4](#4-label-the-nodes).
4. Point the new domain at the load balancer, and remove the old one.

### Redeploys

A deploy that changes the proxy doesn't interrupt S3 on any node:
1. On one node at a time, Swarm starts a new proxy task next to the old one. The node's Traefik sends it requests once it's healthy.
2. After watching the new task for 30 seconds, Swarm stops the old one. It fails `/healthz` for 5 seconds while it keeps serving, so Traefik, which checks every second, stops sending it requests first.
3. The old task then stops taking connections, and gets 2 minutes for open downloads, like `flock-s3`.

Port 443 stays open throughout, so the load balancer sees no change. Traefik's own tag is fixed, so it only restarts when its settings in the stack file or `FLOCK_S3_EDGE_DOMAIN` change. It holds port 443, so it stops before its new task starts, and the node refuses connections for a few seconds.

### Use the network's MTU[[s3-edge-mtu]]

A container in the Swarm reaches the outside through `docker_gwbridge`, a bridge on its node. On an edge node, that is both the proxy's connection to the S3 server and Traefik's to clients. Docker creates the bridge with an MTU of 1500 bytes whatever the network card's, so on a network with jumbo frames every container sends packets several times smaller than the network allows. With an 8942-byte network, an edge node delivered about 250 MiB/s with most of its CPU idle, against over 1 GB/s with the bridge at 8942.

Check a node's bridge against its network card:

```bash
ip -o link show docker_gwbridge | grep -o 'mtu [0-9]*'
ip -o link show enp3s0 | grep -o 'mtu [0-9]*'
```

A node that joined with the default bridge has to leave the Swarm to change it, since Swarm only takes the bridge's settings when a node joins. Do one node at a time, so the other keeps serving:

1. Remove the node's address from the load balancer, and wait for the DNS TTL to pass.
2. On the manager, stop the node's tasks, which drain as in a redeploy:

   ```bash
   docker node update --availability drain flock-s3-1
   ```

3. On the node, once `docker ps` shows no task left, leave the Swarm and replace the bridge:

   ```bash
   docker swarm leave
   docker network rm docker_gwbridge
   ```

   Then create the bridge and join again, as in [step 2](#2-join-the-nodes).
4. On the manager, the node now has a new ID, and its old entry is `Down`. Remove the old entry, and label the new one as in [step 4](#4-label-the-nodes):

   ```bash
   docker node ls
   docker node rm <old-id>
   docker node update --label-add flock-s3=true flock-s3-1
   ```

5. Check that both tasks run and the node answers, as in [step 4](#4-label-the-nodes), then add it back to the load balancer.

The node keeps its certificate, which Traefik stores in a volume on the node. The manager can't leave the Swarm without ending it, so its bridge keeps 1500 bytes. That's one more reason to send S3 clients only to the edge nodes.

## Move from Compose[[move-from-compose]]

If Flock already runs as a Dokploy Compose service, the move has one short outage, because the Compose service and the stack can't both use the same domains and the same PostgreSQL volume. Pick a quiet time and tell your users.

1. Note the name of the Compose project's PostgreSQL volume:

   ```bash
   docker volume ls --filter name=flock
   ```

2. [Back up](operate#back-up-and-restore) the database and the buckets.
3. In Dokploy, note the Compose service's domains, then stop it and remove them.
4. Follow steps [1](#1-check-dokploys-traefik), [2](#2-publish-the-images), [4](#4-set-the-environment), [5](#5-deploy-and-check-it) and [6](#6-turn-on-deploys-from-github), skipping [step 3](#3-create-the-volume). Set `FLOCK_POSTGRES_VOLUME` to the name you noted, such as `flock-app_postgres-data`, so the stack keeps the existing data. Add the domains you noted to the stack, and keep the Compose service's other settings.
5. Once the stack works, delete the Compose service in Dokploy. Don't delete its volumes with it, since the stack uses them now.

## Migrations during a redeploy

The old and new release share the database for a minute or more while the new one starts. Migrations that remove something, such as a column, wait until no old replica is left, and a contract delay after that. See [Expand and contract migrations](operations#expand-and-contract-migrations).

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| Every domain answers 404 | Traefik doesn't read the stack. Check for the `swarm` provider ([step 1](#1-check-dokploys-traefik)), that each service has its domain under **Domains**, and that you redeployed after adding them. |
| The browser warns about the certificate | The domain has HTTPS on, but Traefik has no `letsencrypt` resolver, or Let's Encrypt couldn't reach the domain on port 80 to issue the certificate. |
| A service stays at `0/1` with `No such image` or `denied` | The server can't pull from GHCR. Add the registry in Dokploy ([step 2](#2-publish-the-images)), and check that the workflow published the images. |
| A deploy fails with `volume ... not found` | `FLOCK_POSTGRES_VOLUME` names a volume that doesn't exist. Create it ([step 3](#3-create-the-volume)) or fix the name. |
| A deploy fails with `required variable FLOCK_S3_DB_PASSWORD is missing a value`, or `FLOCK_S3_ADMIN_TOKEN` | Set both ([step 4](#4-set-the-environment)). Nothing was changed. |
| The S3 proxies stay on the previous release after a deploy | Their update rolled back, because the API didn't fill their database in time. See [The S3 proxy's own database](operations#s3-database-upgrade). |
| `flock-s3-admin` never becomes healthy | It can't reach its database, and its log says why. If the log says the password is wrong, check that `FLOCK_S3_DB_PASSWORD` has only letters and digits. |
| The API task keeps restarting during a deploy | The new release fails its health check, and Swarm rolls back to the old one, which keeps serving. Read the failed task's logs with `docker service logs`, as in [step 5](#5-deploy-and-check-it). |
| The workflow fails at **Deploy to Dokploy** with `Dokploy answered 301` | Dokploy's branch check failed. Check that the service's branch is `main`. |
| The workflow fails at **Deploy to Dokploy** with `Dokploy answered 400` | **Autodeploy** is off for the service. |
| The API refuses to start with `database has contract migrations this release doesn't know` | A release older than the database's schema was deployed. Deploy `main`, or a later commit. |
| An edge node answers with Traefik's default certificate, `TRAEFIK DEFAULT CERT` | Its Traefik couldn't get a certificate. Read why with `docker service logs flock-stack-abc123_flock-s3-edge-traefik`. Check the settings from [step 3](#3-set-the-certificates-settings), and that the Cloudflare token can edit the zone's DNS. |
| An edge node answers 404 | Its Traefik has no healthy proxy on the same node. Check the node's `flock-s3-edge` task with `docker service ps`. |
| An edge node serves a few hundred MiB/s at most, while its CPU is mostly idle | Its `docker_gwbridge` has a smaller MTU than the network. See [Use the network's MTU](#s3-edge-mtu). |
| Large uploads or downloads through one edge node stall, while small requests and the other nodes work | The node lacks the segment-size clamp, so its client connections use jumbo frames across a 1500-byte hop. Install `s3-edge-mss-clamp` as in [step 2](#2-join-the-nodes). Connections opened before it keep stalling: close them with `ss -K` in the Traefik container's network namespace, or wait for the clients to reconnect. |
| An edge node answers 503 to every request during a burst, then recovers | Its Traefik's health check of the proxy timed out, which leaves the node no healthy proxy. Check that the stack's `healthcheck.timeout` label for `flock-s3-edge` is `3s`, not `1s`. |
| A `flock-s3-edge-traefik` task stays pending with `host-mode port already in use` | Something else holds port 443 on the node, such as the Traefik that Dokploy's **Setup Server** starts. Stop it. |
| A `flock-s3-edge` task can't reach PostgreSQL | UDP 4789 or port 7946 is closed between the node and the manager. Check the firewalls and security groups from [step 1](#1-open-the-ports). |
