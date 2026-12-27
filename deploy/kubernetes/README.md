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
