# Self-hosted CI runners

Flock's pytest suite (the `Tests` job of `.github/workflows/pull-request.yaml`) runs on two GitHub Actions runners on a VM of our own, labelled `flock-ci`. This folder is the Compose service that runs them. Every other job stays on hosted runners.

## How it works

Each replica of `compose.yaml` loops through:

1. Wipe its home directory, `/tmp` and `/dev/shm`, and copy a fresh runner from the image.
2. Sign in as the `cerulean-flock-ci-runners` GitHub App and register a [just-in-time runner](https://docs.github.com/en/rest/actions/self-hosted-runners#create-configuration-for-a-just-in-time-runner-for-a-repository) on `cerulean-works/flock`.
3. Run exactly one job, after which the runner deregisters itself and the container exits. Docker restarts it at step 1.

So two jobs run at once, and no job sees what an earlier one left behind.

## Safety

The repository is public and the runners run pull request code, so the service:

- **Runs jobs as an unprivileged user.** Jobs run as `runner` (uid 1001). The image removes sudo and every setuid binary, Compose drops all capabilities but the two the entrypoint needs to switch to `runner`, and `no-new-privileges` stops anything regaining them.
- **Keeps the App key from jobs.** Only the entrypoint's root process holds the key, and `runner` can't read a root process's environment. Jobs start with a clean environment. The App can only manage runners, only on this repository, and each installation token is revoked as soon as the runner is registered.
- **Has no Docker daemon.** The image has the `docker` CLI and Compose plugin, because the tests validate Compose files with `docker compose config`, which needs no daemon. The app tests' PostgreSQL normally runs in a container, so the image ships PostgreSQL 18 instead. The pytest job starts a private server as `runner` in its temp folder and points the tests at it with `FLOCK_TEST_DATABASE_URL`. The server dies with the job.
- **Lets jobs write almost nowhere.** The root filesystem is read-only, including the installed runner. Jobs can write only to their own home volume and a 2 GB `/tmp`, which are both wiped before the next job.
- **Gives jobs no way out.** There's no Docker socket and no host mount, and the runners sit on their own network.
- **Caps what a job can take.** Each runner gets at most 8 CPUs, 24 GB of memory (no swap) and 4096 processes. The kernel kills a job first when the machine runs out of memory, and every job times out after 30 minutes.

On GitHub, the repository requires approval before workflows run for every pull request from an outside contributor, not only their first.

Jobs can still reach anything the VM can reach over the network, so don't run production or keep credentials on it.

## Memory

With PostgreSQL and `-n 10` on 8 CPUs, the pytest suite takes about 4 minutes and peaks at 22 to 24 GB. About 14 GB of that can't be reclaimed; the rest is page cache, which the kernel drops when it needs room. Without enough memory, the kernel kills an xdist worker, and pytest then fails or hangs until the step times out.

Measured in December 2026 on a VM with 32 CPUs and 62 GB:

| Limit | Code | Runs | Runs in which the kernel killed a process |
|---|---|---|---|
| 12 GB | Late November | 6 | 6, one of which hung |
| 14 GB (the limit until then) | Late November | 7 | 0, at the limit throughout |
| 14 GB | December | 3 | 1 |
| 24 GB | Late November | 6 | 0 |
| 24 GB, two runners at once | December | 12 | 0 |

Change `-n` in the workflow and `RUNNER_CPUS` and `RUNNER_MEMORY` together. Before adding runners with `RUNNER_REPLICAS`, check that their memory limits together still fit the machine.

## Deploy

The VM needs Docker with the Compose plugin, 16 CPUs and 64 GB of memory for two runners, and outbound HTTPS. GitHub never connects to it, so it needs no open port.

Keep Docker's data (`data-root` in `/etc/docker/daemon.json`, `/var/lib/docker` by default) on a disk of its own, not the system disk. Each job's PostgreSQL writes there, and on a test VM whose system disk also held it, two runners at once each spent about 22 seconds with every process waiting on the disk, against about 1 second with Docker's data on a second disk. A run took 207 to 220 seconds instead of 193.

Put the settings in `.github/runner/.env` in a checkout on the VM, readable only by the user who deploys:

```dotenv
# The ID on the cerulean-flock-ci-runners App's settings page
GITHUB_APP_ID=...
# The App's private key, base64-encoded on one line: base64 -w0 key.pem
GITHUB_APP_PRIVATE_KEY_B64=...
# Optional, with these defaults:
RUNNER_REPOSITORY=cerulean-works/flock
RUNNER_LABELS=flock-ci
RUNNER_REPLICAS=2
RUNNER_CPUS=8
RUNNER_MEMORY=24g
```

Then start the runners, which also come back after a reboot:

```bash
docker compose -f .github/runner/compose.yaml up -d --build
```

Deploys are manual: changes merged here take effect when you pull them on the VM and run the command again. A deploy restarts the runners, which cancels the jobs they're running.

## Update the runner

GitHub stops sending jobs to runners that fall too far behind. To update, change the tag and digest in `Dockerfile` to the latest [`ghcr.io/actions/actions-runner`](https://github.com/actions/runner/pkgs/container/actions-runner) release, merge, and deploy. Until then, a runner updates itself before each job, which costs a download every time.

## Rotate the App key

In the organisation's **Settings**, under **Developer settings** then **GitHub Apps**, open `cerulean-flock-ci-runners` and generate a new private key. Put it in `GITHUB_APP_PRIVATE_KEY_B64`, deploy, then delete the old key on GitHub.
