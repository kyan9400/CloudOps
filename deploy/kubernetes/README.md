# CloudOps API on Kind

Use the [local Kind lab](../../infra/kind/README.md). Run from the repository
root in Ubuntu. The cluster needs access to the digest pinned in api.yaml
from [release 52129410484](https://github.com/kyan9400/CloudOps/actions/runs/52129410484).

```bash
export KUBECONFIG="$HOME/.kube/cloudops-kind.yaml"
k() { "$HOME/.local/bin/kubectl-1.37" --context kind-cloudops "$@"; }
k apply -f deploy/kubernetes/namespace.yaml
k apply --dry-run=server --validate=strict -f deploy/kubernetes/api.yaml
k apply -f deploy/kubernetes/api.yaml
k -n cloudops rollout status deployment/cloudops-api --timeout=180s
k -n cloudops get deploy,pods,svc,pvc,endpointslice
```

Look for two ready replicas and a bound claim. To try the internal
Service from your laptop, run the following and leave the terminal open.

```bash
k -n cloudops port-forward --address 127.0.0.1 service/cloudops-api 18083:80
```

In a second Ubuntu terminal run:

```bash
curl -i http://127.0.0.1:18083/health
curl -i http://127.0.0.1:18083/incidents
```

Press Ctrl+C in the first terminal to close the tunnel. The pods keep running.

The startup and liveness probes check API responsiveness. Readiness also
checks access to incident history. The init container initializes the SQLite
schema on a shared node-local volume. Both API containers mount it read-only.
The list starts empty. The Compose monitor still writes to its separate database.
This lab deploys only the API and does not follow new GHCR releases automatically.
Both pods share a node and storage. Deleting the cluster can lose that data.

## Optional CPU autoscaling in Kind

Start with the two ready API pods above. In the same Ubuntu shell, use
the Ubuntu Docker engine for this cluster. The installer uses curl, OpenSSL,
and /usr/bin/python3 with PyYAML. It checks the release checksum and pins
the Metrics Server image. It reads only the node's public kubelet certificate
chain and maps its DNS name to this single node. Re-run after cluster recreation.
The upstream APIService uses insecureSkipTLSVerify for the aggregation hop.
Keep this configuration in the local lab.

```bash
source ~/.config/cloudops/docker.sh
bash infra/kind/metrics-server.sh --install
k apply -f deploy/kubernetes/hpa.yaml
k -n cloudops get hpa -w
```

Wait for a numeric CPU value and press Ctrl+C. The target is 60% of the
100m CPU request per replica (60m on average). The HPA owns scaling from
two to three pods. Avoid reapplying api.yaml during a drill because its
initial replica count can reset the scale to two.

```bash
k create -f infra/kind/load-test.yaml
k -n cloudops get hpa,deploy,job
k -n cloudops describe hpa cloudops-api
k -n cloudops logs -f job/cloudops-load
```

Repeat the status checks during and after traffic. Four workers open fresh
connections to the internal Service for 90 seconds, up to 140 requests/s
combined. Each request must return HTTP 200 and the expected health body.
The Job fails on errors and has a 180-second deadline. Check both the HPA
events and ready replicas. Scaling depends on CPU demand. The 60-second
downscale stabilization window starts to matter once metrics fall, so allow
additional time for sampling and reconciliation.

The Job expires ten minutes after completion. To stop it early or repeat,
delete only the Job. To disable autoscaling, delete the HPA before restoring
the baseline. Metrics Server remains available to other users of this lab.

```bash
k -n cloudops delete job cloudops-load --ignore-not-found
# Optional teardown
k -n cloudops delete hpa cloudops-api
k -n cloudops scale deployment/cloudops-api --replicas=2
```

## Observe autoscaling with the existing Compose stack

Run from the repository root with the Kind context, Ubuntu Docker engine,
API and HPA from above. Start the regular CloudOps Compose stack first.
The optional overlay adds Prometheus to the Docker network named kind and
mounts a scrape file and dashboard. Use both Compose files for subsequent
updates to these two services. Their existing data volumes are reused.

```bash
k apply -k deploy/kubernetes/observability
k -n cloudops rollout status deployment/cloudops-observer --timeout=180s
docker compose -f compose.yaml -f compose.kind.yaml config -q
docker compose -f compose.yaml -f compose.kind.yaml up -d --no-deps --wait prometheus grafana
```

Open [Kubernetes autoscaling](http://127.0.0.1:3000/d/cloudops-kind/cloudops-c2b7-kubernetes-autoscaling)
and [Prometheus targets](http://127.0.0.1:9090/targets). Allow two scrapes.
Check that cloudops-kind is up and both Kubernetes reads and API health
show Yes. Run the bounded Job above. Compare desired and ready replicas
with the CPU target and the events in `k -n cloudops describe hpa cloudops-api`.
After the test, allow for the metrics sampling interval and stabilization.
The timestamp tracks the most recent scale decision. Inspect replica history
for earlier changes. Missing CPU samples or an absent first scale time
can produce gaps.

Every 10 seconds, Prometheus scrapes a Python observer running in Kind.
Its service account can get the named cloudops-api Deployment and HPA
and list pods in the cloudops namespace. The observer filters the list by
app=cloudops-api. The role itself allows listing all pods in this namespace.
The token stays in the pod.
The observer also times one internal GET /health including connection setup.
This graph measures synthetic probes, not all requests or warehouse scans.
NodePort 30103 serves unauthenticated metrics to clients that can reach
the Kind node. Use only in this private lab and do not publish that port.

To remove the integration while keeping the API, HPA and other dashboards,
restore the base Compose services before removing the observer.

```bash
docker compose -f compose.yaml up -d --no-deps --wait prometheus grafana
k delete -k deploy/kubernetes/observability
```

## Local Kubernetes alerts

Prometheus evaluates monitoring/alerts.yml every 10 seconds for Kind.
The base Alertmanager receiver is local. For the private Telegram receiver
keep the existing ignored telegram_token and telegram_chat files under
.cloudops-secrets and include the Telegram override together with Kind.
Use the following only after configuring both files.

```bash
docker compose -f compose.yaml -f compose.kind.yaml -f compose.telegram.yaml up -d --no-deps --wait alertmanager prometheus grafana
```

| Alert | Condition | First check |
| --- | --- | --- |
| CloudOpsKubernetesPodFailure | At least one API pod in a detected failure state for 30s | Inspect pod events, init containers and previous logs |
| CloudOpsKubernetesHighCPU | Average CPU above twice the HPA target for 2m | Check traffic, CPU and the replica cap |
| CloudOpsKubernetesReplicasUnavailable | Ready count below desired for 90s | Inspect scheduling and readiness failures |
| CloudOpsKubernetesObserverDown | Scrape or Kubernetes reads failing for 1m | Check the observer, network and role |

The current CPU threshold is above 120% of the 100m request, or more
than 120m per pod on average. This measures sustained pressure relative
to the HPA target. The CPU limit is one core. The pod rule counts failed
phases, nonzero exits and known waiting errors including CrashLoopBackOff
and image pull failures. It ignores terminating pods and ordinary startup.
Brief failures between scrapes may be missed. The observer rule needs a
configured scrape target. A cleared alert can also mean missing metrics,
so verify current state before closing an incident.

```bash
k -n cloudops get pods -l app=cloudops-api
k -n cloudops describe pods -l app=cloudops-api
k top pods -n cloudops
k -n cloudops describe hpa cloudops-api
k -n cloudops get deployment cloudops-observer
```

Use [Prometheus alerts](http://127.0.0.1:9090/alerts) to distinguish
pending from firing. Check the rules offline without contacting Telegram
from the repository root with the Ubuntu Docker engine.

```bash
image=$(docker inspect -f '{{.Image}}' cloudops-prometheus-1)
docker run --rm --network none --user "$(id -u):$(id -g)" --entrypoint promtool \
  -v "$PWD/monitoring:/rules:ro" -w /rules "$image" test rules alerts.test.yml
```

### Repeat the pod failure drill

This command sends real firing and recovery notifications to the configured
Telegram chat. Run it from the repository root in Ubuntu after enabling
the Kind and Telegram overlays above. It uses the local Kind kubeconfig,
kubectl-1.37, the Ubuntu Docker socket /run/cloudops-docker.sock and
Prometheus on 127.0.0.1:9090. Start with a healthy, quiet lab.

```bash
make k8s-failure-drill
```

The Job runs a deliberately failing process using the pinned API image.
Its API label lets the observer see it, while an unsatisfied readiness gate
keeps it out of service traffic. The drill checks the exit code and log,
waits for the pod failure alert and a successful Telegram request, then
removes its own Job and checks recovery. The real API replicas stay in
place. The API health checks are samples before, during and after the drill.

The command compares shared Alertmanager counters with alert state. Other
alerts or resets can invalidate the result. Check the chat separately to
confirm receipt on a device. Stop with Ctrl+C if necessary. Cleanup checks
the Job UID before deletion. If interrupted before cleanup, the Job expires
five minutes after completion. Inspect any leftover Job before retrying.

```bash
k -n cloudops get jobs,pods -l drill=telegram-pod-failure
```
