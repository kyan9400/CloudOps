# CloudOps API with Helm

This exercise installs one independent API release in the single-node
[Kind lab](../../infra/kind/README.md). It uses the verified GHCR image
from [run 52144986730](https://github.com/kyan9400/CloudOps/actions/runs/52144986730).
The blue-green watcher updates Docker only. This Helm release stays on
its pinned digest until explicitly upgraded.

Run in Ubuntu from the repository root with Helm v4.3.3 and kubectl 1.37
in ~/.local/bin. Confirm that the context points at the local Kind lab.

```bash
export PATH="$HOME/.local/bin:$PATH"
export KUBECONFIG="$HOME/.kube/cloudops-kind.yaml"
k() { kubectl-1.37 --context kind-cloudops "$@"; }
h() { helm --kube-context kind-cloudops "$@"; }
k get nodes
chart=deploy/helm/cloudops-api
h lint --strict "$chart"
k apply -f deploy/helm/namespace.yaml
h template lab "$chart" -n cloudops-helm | k -n cloudops-helm apply --dry-run=server --validate=strict -f -
```

For a new release only, install the chart once.

```bash
h install lab "$chart" -n cloudops-helm --wait --timeout 5m
```

For an existing release start here. The test pod calls the internal Service
and verifies the health and incident list responses. It is removed on success.

```bash
h history lab -n cloudops-helm
h test lab -n cloudops-helm --timeout 3m
k -n cloudops-helm get deploy,pods,svc,pvc
```

Preview an override without changing the release.

```bash
h upgrade lab "$chart" -n cloudops-helm --set replicaCount=2 --dry-run=server --hide-secret
```

Chart.yaml identifies the package. values.yaml supplies the defaults.
The schema requires a digest-pinned CloudOps image. Each release has its
own Service, Deployment and SQLite claim. The init container prepares the
database and the API mounts it read-only. No warehouse writer, HPA or
observer is installed here. The existing cloudops namespace stays separate.

The chart owns its claim. Uninstalling the release or deleting its
namespace can remove the database. Keep any important data backed up.

## Automatic rollback drill

Use only the isolated lab release above. Run from the repository root in
Ubuntu with Python 3.12, Helm 4, kubectl-1.37 and the CloudOps Docker socket
at /run/cloudops-docker.sock. The command uses ~/.kube/cloudops-kind.yaml
and the kind-cloudops context. Keep the release and its database idle
during the drill. Allow several minutes for the upgrade and recovery.

```bash
make helm-rollback-drill
```

The command checks the running release and previews an upgrade using the
saved Helm values. It changes only the readiness URL in a temporary chart.
A mismatch with the installed manifest stops the drill before the upgrade.
The candidate should return HTTP 404 on that URL and remain out of service.
Helm waits with a 90-second timeout and automatically rolls back on failure.
The command does not issue a manual rollback.

Each completed drill adds two history entries. Starting from revision N,
expect a failed N+1 and a deployed N+2 pointing back to N. The command
checks for a new readiness 404 event, compares the Helm manifest, replica
count, volume identity and SQLite checksum, and runs the Helm smoke test.
The checksum verifies that the file stayed unchanged. Helm does not undo
database writes.

The command also samples /health through the Service from the Kind node.
It pauses one second between requests and gives curl three seconds per
request. The command exits unsuccessfully if any sample fails, even when
Helm restored the release. Passing samples cannot prove uninterrupted
availability between requests.

If a check fails or the command is interrupted, inspect the release before
trying again. The Helm upgrade can continue after the terminal stops.

```bash
h history lab -n cloudops-helm --max 3
k -n cloudops-helm get deploy,pod,pvc
k -n cloudops-helm get events --field-selector type=Warning --sort-by=.lastTimestamp
```
