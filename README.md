# CloudOps

## Overview

CloudOps is a personal DevOps engineering project focused on automating
application deployment, infrastructure management, monitoring and
failure recovery.

The project will run in a local Linux environment and progressively
introduce practices used in production infrastructure.

## Problem

Manual deployments can introduce configuration errors, inconsistent
environments and unnecessary downtime. Without proper monitoring,
identifying and resolving application failures becomes difficult.

CloudOps aims to address these challenges through automation,
reproducible infrastructure and observability.

## Goals

- Automate application testing and deployment.
- Build reproducible containerized environments.
- Manage infrastructure using code.
- Monitor application health and resource consumption.
- Implement automated failure recovery and deployment rollbacks.
- Practice troubleshooting through simulated incidents.
- Document engineering decisions and operational procedures.

## Planned Technology Stack

| Technology | Purpose |
|------------|---------|
| Linux | Operating environment |
| Python | Application development and automation |
| FastAPI | Backend service |
| Docker | Containerization |
| GitHub Actions | Continuous integration and delivery |
| Kubernetes | Container orchestration |
| Terraform | Infrastructure as Code |
| Prometheus | Metrics collection |
| Grafana | Monitoring dashboards |

## Project Status

Early development. The initial focus is on establishing a reproducible
development environment and building a small application that can
serve as a foundation for deployment automation.

## Local warehouse monitoring demo

Run `docker compose up -d --build --wait` from the repository root.
The monitor submits a synthetic scan, checks the saved receipt and waits
30 seconds before repeating. Prometheus scrapes the monitor every 5 seconds.

- [Grafana warehouse dashboard](http://127.0.0.1:3000/d/cloudops/cloudops-warehouse) allows local anonymous viewing.
- [Prometheus targets](http://127.0.0.1:9090/targets) shows scrape status.
- [Incident history](http://127.0.0.1:18000/incidents) reads the monitor's SQLite volume.
- [Warehouse API](http://127.0.0.1:18001/docs) stores demo scans in memory.

For a local fault drill, run
`WAREHOUSE_SIMULATE_DATA_LOSS=1 docker compose up -d warehouse`.
After three consecutive failures, check the active incident at
`http://127.0.0.1:18000/incidents/active`. Restore normal operation with
`WAREHOUSE_SIMULATE_DATA_LOSS=0 docker compose up -d warehouse`.
The next verified scan closes the incident. Recreating the warehouse clears
its in-memory parcels. Use synthetic data only.

Run `docker compose down` to stop the stack and retain the named volumes.

## Alertmanager

[Local alerts](http://127.0.0.1:9093) are enabled by default without outbound
notifications. The monitor opens a warehouse incident after three failures.
A second rule detects failed monitor scrapes lasting 30 seconds. When a rule
clears, check the monitor is reachable before treating it as recovery.

Telegram delivery is optional. In Ubuntu, create a private directory with
`mkdir -p -m 700 .cloudops-secrets .cloudops-secrets/state`.
Use a local editor to save the bot token and numeric destination chat ID
as separate single-line files named `telegram_token` and `telegram_chat`
inside that directory. Set both files to owner-only permissions (0600).
Never commit credentials. Start the bot in the intended chat first.

To enable delivery, including notifications for current incidents, run:

```bash
export CLOUDOPS_UID=$(id -u) CLOUDOPS_GID=$(id -g)
docker compose -f compose.yaml -f compose.telegram.yaml up -d --force-recreate --no-deps --wait alertmanager
```

Telegram mode uses separate notification state in the private directory.
Use both Compose files with the exported IDs for subsequent updates.
To return to local-only mode, run
`docker compose up -d --force-recreate --no-deps --wait alertmanager`.

## Local API deployment and rollback

Run these commands from the repository root in Ubuntu with Docker, Git, Make,
Bash, flock, curl, tar, sed and Python 3 available.

- `make deploy-preview` starts a disposable API on an available localhost port.
  Use the printed stop command when finished.
- `make deploy-local` builds from committed HEAD and serves the API at
  [local health](http://127.0.0.1:18080/health). Set `IMAGE_ID` to a trusted
  full local Docker image ID to deploy that exact build instead.
- `make test-rollback` uses port 18081 and a temporary copy of the committed
  source. The candidate returns HTTP 200 with a broken status. The drill
  requires deployment to fail and the original container and image to return
  with healthy JSON. The drill removes its temporary container on success.

These API containers run separately from the monitoring stack without its
incident database or Telegram credentials. The local deployment stops the
previous container briefly to reuse its port. It retains that container until
the candidate passes Docker health, image identity and JSON checks. A failed
upgrade restarts and verifies the previous container. The deployment still
returns a failure so callers can detect the rejected release.

Rollback covers startup checks only. A first deployment has no fallback.
There is no background rollback after a successful deployment. To retire the
local release, use `docker rm -f` with the exact container ID printed by the
successful deployment.

## Blue-green API lab

Run `make bg-start` from the repository root to build blue from HEAD^ and
green from HEAD. Override BLUE_REV and GREEN_REV with trusted Git revisions
that include the same Docker build layout. The lab uses a separate Compose
project and has no access to the live incident database or Telegram files.

1. Run `curl -i http://127.0.0.1:18082/health` and look for X-CloudOps-Slot.
2. Run `make bg-green` to check green internally, validate and reload Nginx,
   then verify the slot header and JSON through the proxy.
3. Run `make bg-blue` to route back. Both API containers stay running.
4. Use `make bg-stop` to remove the lab before starting a new pair of builds.

A rejected preflight leaves traffic unchanged. If verification fails during
the switch, the script attempts to restore the prior route. There is no
continuous failover. Both slots and the single proxy share one Docker host.

### Test a failure after switching traffic

Start the lab with blue v0.1.0 active. The following commands replace the
lab's green slot only. They build temporary variants of the committed app.

1. Run `make bg-versions` to prepare green v0.2.0 with a new /version endpoint.
2. Run `make bg-green`, then `curl -i http://127.0.0.1:18082/version`.
   Expect the green header and version 0.2.0. Run `make bg-blue` to return.
3. Run `make bg-test-rollback`. A faulty v0.2.1 passes /health but reports
   0.2.0 through /version. The switch compares the public response with
   the cloudops.demo image label. A mismatch fails the deployment and
   triggers a reload back to blue. The drill checks the original container
   and API version, then prepares healthy v0.2.0 again on standby.

The version check runs during a switch to a labeled demo image only.
Clients may briefly reach the faulty version. To recover manually if the
drill is interrupted, verify blue is healthy, run `make bg-blue`, then
`make bg-versions` to replace the standby.

## Continuous delivery to GitHub Container Registry

Pull requests run the quality and Docker jobs. On a push to main, the Docker
job also saves the smoke-tested, Trivy-scanned API image as a one-day Actions
artifact. A separate publish job loads it, verifies the Docker image ID, and
uses the workflow token to push `ghcr.io/kyan9400/cloudops:sha-<full-commit>`.
Only the publish job requests package write permission.

The job pulls the image by registry digest and compares its image ID with
the tested build. Use the full digest reference from the Actions job summary
to identify the exact release, since reruns can update a tag. Registry delivery
does not update the local Compose stack or switch Nginx traffic.

## Deploy a verified GHCR release to the blue-green lab

Start the lab once with `make bg-start`. In Ubuntu, run the following from
the repository root for the first verified release (Actions run 52102642222).

```bash
make bg-deploy \
  IMAGE_REF=ghcr.io/kyan9400/cloudops@sha256:bb4d09718534430337c862a5c40328dd281444d43fe7d2aba32cda50e29d5752 \
  IMAGE_ID=sha256:dbccc73e0e20b70ee4da7292fcea8b673e13093df57863763376f9dad17aa3ad \
  API_VERSION=0.1.0
```

For another release, take the digest reference from the successful main
publish job summary and the Docker image ID from its image load log. Check
the expected API version in the release source. The registry digest identifies
the manifest. The image ID identifies the Docker image configuration.

The command checks the current route, pulls by digest, verifies the image ID
and updates the standby slot only. After Nginx reloads, it checks the route,
health, running image and OpenAPI version. A failed switch restores the old
route and returns an error. Repeating the active release verifies it in place.
Inspect the serving slot with `curl -i http://127.0.0.1:18082/health`.

This is a manually triggered rollout to the isolated API lab on port 18082.
No background watcher runs. The image override applies to this deployment
only. Stopping and starting the lab rebuilds local images. The separate
monitoring stack on port 18000 continues using its own Compose configuration.

## Local pull-based deployment agent

Run from a trusted checkout in Ubuntu with the blue-green lab running,
Python 3.12, Docker, and an authenticated GitHub CLI with Actions read access.
The agent uses gh from PATH or the default Windows gh.exe location in WSL.

- `make agent-check` inspects the latest main release without deploying.
- `make agent-once` checks once and applies a new release to the local lab.
- `make agent-watch` checks immediately and every five minutes in the
  foreground. Stop it with Ctrl+C between checks. No system service is installed.

The agent requires a successful ci.yml push run at the current main commit,
a successful GHCR job, a commit-specific push digest matching the pull log,
and the tested Docker image ID. It passes those values to the local blue-green
script. It never checks out remote scripts. Missing logs, expired evidence or
changed Docker log formats can prevent delivery. The expected API version is
0.1.0. For a planned version change, use the matching value with
`python3 scripts/deploy_agent.py --apply --watch --api-version 0.2.0`.

Each apply attempt records the commit, run ID and attempt number before
deployment in `.blue-green/agent-attempt`. After a failure or manual rollback,
the same attempt stays skipped. Inspect the active slot and fix the cause
before retrying manually with `make bg-deploy` or publishing a fresh release.
The agent polls for releases only. The monitoring stack runs separately.

### Manage the watcher with systemd in Ubuntu

The optional user service runs the trusted local checkout at
`~/projects/cloudops` as your Ubuntu user. It polls every five minutes and
restarts after ten seconds on unexpected process failure. A failed poll is
logged and retried on the next interval. No Windows startup task is installed.

Stop any existing foreground or nohup watcher while idle first. From the
project root, install or update the service with these commands.

```bash
systemd-analyze --user verify "$PWD/deploy/systemd/cloudops-agent.service"
install -Dm644 deploy/systemd/cloudops-agent.service ~/.config/systemd/user/cloudops-agent.service
systemctl --user daemon-reload
systemctl --user enable --now cloudops-agent.service
```

- Check status with `systemctl --user status cloudops-agent --no-pager`.
- Follow logs with `journalctl --user -u cloudops-agent -f`.
- Restart after code or unit changes with `systemctl --user restart cloudops-agent`.
- Stop and disable with `systemctl --user disable --now cloudops-agent`.

The service holds the agent lock. Stop it before running a manual agent
command. It starts with the Ubuntu user manager and needs an active WSL
environment, a working GitHub CLI login and access to the correct Docker
engine. It does not start WSL, Docker or the lab itself.

If Docker cannot see a healthy cloudops-bg proxy mapped to 127.0.0.1:18082,
the watcher holds traffic and preserves the last attempt. Check `docker context
show`, `docker version` and `docker inspect cloudops-bg-proxy-1` from the
service environment. The API can still respond while a different Docker
engine owns the default socket. Resolve the engine mismatch before deploying.

## Deployment observability

The local agent records automatic deployments in
`.cloudops-history/deployments.sqlite3`. Run `make deployment-history` as
your regular Ubuntu user before starting the deployment exporter. This
initializes the private directory and displays the latest 20 records.
The read-only exporter needs to run with the same numeric user and group.

```bash
export CLOUDOPS_UID=$(id -u) CLOUDOPS_GID=$(id -g)
make deployment-history
docker compose up -d --build --no-deps --wait deployments
docker compose up -d --no-deps --force-recreate --wait prometheus grafana
```

Use the same Docker engine as the monitoring stack. These targeted commands
leave Alertmanager and its selected receiver alone. Restart the user service
when updating the agent. View [Grafana deployments](http://127.0.0.1:3000/d/cloudops-deployments/cloudops-deployments),
[recent JSON history](http://127.0.0.1:19102/deployments) and
[Prometheus metrics](http://127.0.0.1:19102/metrics).

- Each automatic attempt is keyed by GitHub run ID and attempt number.
  Dry runs, duplicate polls and manual switches do not create deployments.
- Success rate is successes divided by successes, failures and verified
  rollbacks. A failed restoration remains a failure. Unchanged images,
  running and interrupted attempts are excluded. An empty history has no rate.
- Duration uses a monotonic clock around the local script, including the
  image pull, checks and any rollback. It excludes CI, polling and Telegram.
  Rows labeled `journal estimate` use the interval from run verification
  to the final logged result. Prometheus starts charting on its first scrape.
- The deployment dashboard aggregates all completed attempts in SQLite.
  The time selector controls the duration chart. History remains local,
  including when containers are recreated. No retention limit is applied.

### Optional Telegram deployment messages

The agent sends a single message after each success, failure or verified
rollback using the private Telegram files described under Alertmanager.
Notifications are independent of warehouse alerts. Delivery is best effort
and a delivery failure does not change the deployment outcome.

To opt in, use `systemctl --user edit cloudops-agent` to add the following
settings and restart the service when idle. Keep the token out of the unit.

```ini
[Service]
Environment=CLOUDOPS_DEPLOY_TELEGRAM=1
```

Set the flag to 0 and restart to disable. Never share the credential files.

### Local stability test

Start the blue-green lab and deployment observability stack above first.
Use Ubuntu with Python 3.12, cgroup v2 and the same local Docker engine.
Keep the WSL terminal open for the entire test. After updating the exporter
or dashboard, follow the deployment observability setup to reload both.

```bash
make soak-test SOAK_SECONDS=60 SOAK_RPS=15
make soak-test
```

The first command runs a one-minute trial. The default runs for 15 minutes
at 15 requests per second. Choose 30–3600 seconds and 1–40 requests per
second. Only one run can hold the local lock. The target is always the
local Nginx health endpoint on port 18082. No warehouse data is written.

Watch [Grafana](http://127.0.0.1:3000/d/cloudops-soak/cloudops-soak)
during the test. Each five-second sample includes CPU (100% is one core),
memory including cache in MiB, latency and throughput. Docker inspections
run separately every 15 seconds and at the end. A skipped request means
the generator missed a deadline or all eight workers were busy.

A wrong slot, bad response, changed container, unhealthy inspection,
window p95 above one second, throughput below 90% of target or missing
final Grafana sample fails the run. After setup, each run writes a
`report.md` with a time-specific Grafana link and `latencies-ms.json`
under `.cloudops-history/soaks/<UTC timestamp>/`. Runs with samples
also include `samples.csv`. Reports stay outside Git. The exporter
ignores samples older than 45 seconds.

### Detect a performance regression locally

Use the same machine and a similar background workload for both runs.
On a known-good release, run the first command once. After deploying the
candidate, run the second command with identical settings.

```bash
make perf-baseline SOAK_SECONDS=60 SOAK_RPS=15
make perf-check SOAK_SECONDS=60 SOAK_RPS=15
```

Both commands run the live soak test. Omitting the settings uses 900 seconds
and 15 requests per second. The baseline lives in
`.cloudops-history/baselines/` under a filename keyed by workload, rate
and duration. Archive the file before intentionally collecting a new baseline.
Only successful runs can become a baseline.

A check exits nonzero when p95 latency rises by at least **both** 25% and
5 ms, or successful wall-clock throughput falls by more than 10%. These
local thresholds are starting points. Investigate background load and
clock changes before attributing a failure to a release. See `comparison.md`
next to the candidate's soak report. A failed soak stops before comparison.
The standalone comparison does not change traffic or GitHub branch protection.

### Canary deployments through Nginx

The local deployment agent uses a canary rollout when the verified image
changes. Keep the watcher checkout on the version with the canary scripts,
and use the deployment observability stack above. The proxy needs the current
`deploy/nginx/nginx.conf`. Check its configuration with
`docker exec cloudops-bg-proxy-1 nginx -t` after an update. A running container
with an older bind mount may need recreation before use.

1. Measure the original route at 15 requests per second for 30 seconds.
   A failed baseline leaves the original route in place.
2. Give the candidate 10%, 25%, 50% and finally 100% of traffic. At every
   step Nginx checks its configuration and reloads. The controller requires
   five consecutive responses confirming the stage, then repeats the 30-second
   test. Allow about three minutes without retries. Each repeated stage
   can add two 30-second samples, 15 seconds of waiting and monitoring overhead.
3. If the stage fails its confirmation checks, restore the original route. The rollback
   marker requires five correct responses and the same healthy original
   container. The final step also checks the release identity.

Nginx hashes the request ID with `split_clients`. This applies to all routed
requests and does not pin a user session to a version. Observed percentages
are estimates from generated GET /health requests. They will vary. The
[Grafana dashboard](http://127.0.0.1:3000/d/cloudops-soak/cloudops-soak) shows
target and observed share plus cumulative candidate p95 per stage. The regular
soak latency panels represent both slots together. CPU and RAM track the
candidate and proxy.

A stage needs at least 20 candidate responses and a count within four
binomial standard deviations of the target. At 100% every response must
come from the candidate. Compare candidate-only p95 and combined throughput
to the original baseline with the thresholds above. An HTTP error, missing
final Grafana measurement, changed container or failing comparison stops
promotion. Keep manual soak tests separate. The agent records an attempt
before deployment and does not retry it automatically. See the journal,
deployment history and `.cloudops-history/releases/<run>-<attempt>/` for the
baseline, stage JSON files and the final candidate. Each run ID points to
its own soak report, split counts and comparison. Manual slot changes and
unchanged images skip this rollout.

### Retrying a slow canary stage

Only a completed latency or throughput regression triggers another sample.
The controller holds the current traffic share and keeps the original
baseline. Each attempt uses fresh requests and counters.

| Measurements at the same share | Decision |
|---|---|
| Pass | Advance immediately |
| Fail, fail | Roll back after the second failure |
| Fail, pass, fail | Roll back after the second failure |
| Fail, pass, pass | Advance after two consecutive passes |

Wait five seconds after the first regression and ten seconds after the
first recovery. The extra time keeps some traffic on the candidate, even
at the 100% stage. A request failure, a container change, invalid traffic
distribution or missing monitoring data aborts the rollout without another
sample. Baseline collection and standalone `make perf-check` are single runs.
This does not repeat a failed deployment or change the agent's polling interval.

The release directory contains `attempts/stage-<percent>-<number>.json`
for each completed comparison. Each run ID links to the raw soak data and
`comparison.md`. The top-level stage file retains the latest measurement.

### Verify performance after a canary rollback

The controller restores the original route first. A performance-gated
rollback then runs up to three 30-second windows at 15 requests/s through
Nginx while the deployment lock remains held. It checks the original image,
slot, container stability, p95 and successful throughput against the same
baseline. Traffic stays on the original version throughout.

Read `recovery-report.json` under
`.cloudops-history/releases/<run>-<attempt>/` or in the isolated drill folder.

- `verified` requires two consecutive passing windows.
- `degraded` means three valid windows did not establish stable recovery.
- `unverified` means the check could not complete. Inspect the agent logs
  and soak reports. Treat a missing report as unconfirmed.

The history outcome `rolled_back` records the route change. The deployment
still fails and the controller never reintroduces the rejected release.
The version-mismatch drill has no performance baseline and checks routing only.

Compare `attempts/stage-*.json` with the recovery samples. Linux PSI
`some` totals give the percent of elapsed time when at least one task was
waiting for a resource during the run, including setup and verification.
Initial lab warning levels are 50% CPU wait or 5% memory wait. These are
host-wide signals, distinct from container CPU utilization.

- `candidate_suspected` means the candidate is slow against both the
  baseline and the concurrent original, which remains within its latency
  limit. Both slots need at least 20 responses for this comparison.
- `mixed` means the candidate is slower than both references and the host
  also shows pressure. Investigate both.
- `host_pressure_suspected` means a failed comparison coincides with high
  pressure without clear evidence of excess candidate latency.
- `inconclusive` means insufficient evidence to attribute the slowdown.
  At 100% traffic and during recovery there is no concurrent control.
- `slower_than_control` flags a candidate that passed against the baseline
  but was slower than the concurrent original by at least 25% and 5 ms.
- `within_limits` means the performance comparison passed.

These hints never override rollout thresholds. Check other workloads and
repeat under comparable load before assigning a root cause. The health
endpoint alone cannot establish recovery of warehouse transactions.

### Recovery in Grafana and Telegram

Open [CloudOps Deployments](http://127.0.0.1:3000/d/cloudops-deployments/cloudops-deployments).
The two recovery sections show the latest automatic rollback and latest
isolated performance drill separately, even outside the selected time range.
An empty section means no matching record is available. Check the recorded
time before treating an older assessment as current.

The exporter matches the latest agent rollback in SQLite to its run and
attempt directory. It reads the newest isolated drill with a rolled-back
result separately. Version-mismatch drills and journal imports do not supply
performance samples. Retain the release folders with the database. A missing
recovery report shows Unverified. Older runs can lack diagnostic labels.
The last sample describes one window. The recovery verdict uses the series.

- `cloudops_rollback_info` carries status, canary and final recovery assessments.
- `cloudops_rollback_p95_ms` compares baseline, candidate and restored latency.
- `cloudops_rollback_stage_percent` shows the last completed stage target.
- `cloudops_rollback_timestamp_seconds` identifies when the rollback was recorded.

Each metric uses `scope="agent"` or `scope="drill"`. With the existing
`CLOUDOPS_DEPLOY_TELEGRAM=1` setting the agent includes the matching
summary in its single rollback message after recovery checks finish.
Isolated performance drills do not automatically send Telegram messages.
Reload the deployment exporter and idle agent after updating their Python
modules. Grafana reloads the provisioned dashboard file automatically.

### Test promotion and rollback

Run these separately with a healthy digest-pinned CloudOps GHCR image on
the regular lab. All drills use the existing local image, an isolated
Compose project and a dynamically assigned loopback port. Port 18082 stays
on its original route.

- `make canary-drill` tests two healthy copies and requires all four stages.
- `make canary-fix-drill` simulates removing a 120 ms delay from the original
  green version. Blue runs the unmodified application.
- `make canary-retry-drill` simulates 120 ms latency on green and adds
  250 ms to blue only for the first measurement. The test checks that the
  first 10% sample fails and the next two pass before promotion.
- `make perf-rollback-drill` adds 550 ms to the blue health endpoint.
  Expect two failed comparisons at 10%, automatic restoration of green and
  two consecutive passing recovery measurements. The overall drill then exits successfully.

Each drill removes its temporary stack. Results remain in
`.cloudops-history/perf-drill-*/` and `.cloudops-history/soaks/<run>/`.

### Repeatable local rollback drill

Run `make rollback-drill` in the local blue-green lab. Both slots must be
healthy and use distinct pinned CloudOps images from GHCR. The standby
image must have a successful deployment in local history. Use the same
Docker context as the agent.

This briefly routes live lab requests to standby. The script expects an
intentionally incorrect API version, then verifies that Nginx returns to
the original healthy container. A successful drill prints PASS. If it
fails, check the slot header with `curl -i http://127.0.0.1:18082/health`
and inspect both containers before attempting another switch.

Use `CLOUDOPS_DEPLOY_TELEGRAM=1 make rollback-drill` for one labeled
notification with the existing private credentials. Check the acceptance
message separately. The drill uses a negative local ID, leaves the agent's
release pointer alone and counts toward Grafana totals. Check the source
and outcome with `make deployment-history`.

### GHCR publication retries and alerts

The main workflow makes up to three publication attempts, waiting 5 and
10 seconds after temporary errors such as unknown blob, HTTP 503 or timeouts.
Each Docker command has a 60 second timeout. After a successful push, retries
reuse the digest. The pull digest and tested image ID must match. Invalid
or ambiguous evidence stops publication immediately.

With CLOUDOPS_DEPLOY_TELEGRAM=1, the Ubuntu agent alerts on a terminal
push or verification step failure for the current main workflow. It remembers
the last acknowledged run and attempt in .blue-green/publication-alert.
An unsuccessful send can retry on the next poll. The alert does not count
as a deployment. No Telegram credentials are needed in GitHub Actions.

The agent must be running. Detection can take five minutes. A failure
superseded before the next poll can be missed. Run make check to exercise
the retry and alert paths with simulated Docker and Telegram responses.
