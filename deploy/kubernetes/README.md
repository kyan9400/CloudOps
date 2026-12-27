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
