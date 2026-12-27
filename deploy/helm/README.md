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
