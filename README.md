# CloudOps

**A warehouse scanner can return `201 Created` and still lose the parcel.** CloudOps checks that the parcel can be read back. It also tests a new API release on a small share of traffic before allowing it to serve everyone.

[Run the demo](#run-the-demo) · [Architecture](#architecture) · [Three-minute walkthrough](docs/demo.md) · [Operations guide](docs/operations.md) · [CI runs](https://github.com/kyan9400/CloudOps/actions/workflows/ci.yml)

## Run the demo

Use Python 3.12, [uv](https://docs.astral.sh/uv/), and GNU Make in Linux or Ubuntu on WSL2. Run these commands from the repository root.

```bash
make install
make demo
```

`make install` syncs the dependencies pinned in `uv.lock`. `make demo` runs five checks against the FastAPI applications in one process. It uses a temporary SQLite database and zero wait between checks. After installation, the demo needs no network, Docker engine, or credentials.

| Check | Health | Save scan | Read parcel | Monitor decision |
|---|---|---|---|---|
| 1 | 200 | 201 | 200 | Receipt matches |
| 2–3 | 200 | 201 | 404 | Warn twice |
| 4 | 200 | 201 | 404 | Open one incident |
| 5 | 200 | 201 | 200 | Close that incident |

The key observation is the **404 after a 201**. The warehouse acknowledged a scan it never stored. A fresh barcode prevents an old record from passing the check. The monitor compares the entire receipt, including the scan ID.

Run `make check` for lint, formatting verification, and the test suite. The [demo test](tests/test_demo.py) checks the output and protects an existing database from accidental writes.

## Architecture

![CloudOps data flow from the warehouse monitor to incident history, from GitHub Actions to Nginx canaries, and from metrics to Grafana and alerts](docs/architecture.svg)

**Warehouse monitoring.** The [monitor](app/continuous.py) calls the [synthetic transaction](app/synthetic.py) every cycle. The default Compose configuration waits 30 seconds between checks. Three consecutive failures open an incident. The next verified scan closes it. SQLite keeps the incident history across monitor restarts. The demo warehouse stores parcels in memory.

**Release delivery.** [GitHub Actions](.github/workflows/ci.yml) checks Python code, Terraform configuration, and the Docker image. Successful main builds publish to GitHub Container Registry (GHCR). A [local agent](scripts/deploy_agent.py) polls GitHub every five minutes and verifies the revision, image ID, and digest before deploying. No inbound connection to the laptop is required.

**Traffic control.** [Nginx and the rollout controller](scripts/blue-green.sh) shift traffic between two API containers. Each stage targets **10% → 25% → 50% → 100%** of requests. The gate compares candidate p95 latency and overall successful requests per second against the original baseline. A valid regression holds the stage for a retry. A second failure rejects the release. Two consecutive passes after a failure allow it to advance.

**Recovery.** The controller restores the original route before checking performance. [Recovery verification](scripts/recovery.py) requires two consecutive passing windows in at most three attempts. CPU and memory pressure help interpret slow results. A restored route alone does not establish recovery.

The warehouse and rollout exercises are separate. The rollout measures `GET /health` on the CloudOps API. It does not use warehouse scan results to promote releases.

## Evidence from the local lab

| Exercise | Observed result | Evidence |
|---|---|---|
| Automatic release | All four stages passed in 193 seconds. All 2,250 scheduled requests succeeded across the baseline and four stages. | [Build and publication](https://github.com/kyan9400/CloudOps/actions/runs/53161898780) · [Local measurements](docs/demo.md#release-evidence) |
| Isolated slow release | A 550 ms delay caused two failed checks at the 10% stage. After rollback, p95 returned to 16.8 ms and then 13.4 ms. | [Drill results](docs/demo.md#rollback-evidence) |
| Slow baseline | A 120 ms fault passed against a busy host's 363 ms baseline. The drill failed its early-rollback requirement. A new warning compares both versions in the same window. | [What the first drill missed](docs/demo.md#what-the-first-drill-missed) |

These are local observations of one endpoint. They do not establish production capacity or an uptime guarantee.

## Explore the labs

| Goal | Start here |
|---|---|
| Run the warehouse stack and inspect incidents | [Docker Compose](docs/operations.md#local-warehouse-monitoring-demo) |
| Configure dashboards and notifications | [Deployment observability](docs/operations.md#deployment-observability) · [Warehouse alerts](docs/operations.md#alertmanager) |
| Test a release and practice rollback | [Canary drills](docs/operations.md#test-promotion-and-rollback) |
| Detect drift in a separate Docker staging environment | [Terraform](infra/terraform/README.md) |
| Run local Kubernetes and test scaling | [Kind](infra/kind/README.md) · [Kubernetes](deploy/kubernetes/README.md) |
| Practice upgrades and reviewed image promotion | [Helm](deploy/helm/README.md) · [Argo CD](deploy/argocd/README.md) |

The extended labs are optional. The local agent manages Docker traffic. Argo CD reconciles a separate Kubernetes deployment from Git. Use synthetic data and keep credentials out of the repository.
