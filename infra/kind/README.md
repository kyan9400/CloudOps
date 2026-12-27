# Local CloudOps Kubernetes cluster

This is a single-node Kind lab on the Ubuntu Docker engine. It is separate
from Compose, Terraform staging and the blue-green deployment agent. The
cluster config pins the node image by digest. Docker chooses a free
loopback port for the API. Keep the kubeconfig private and outside Git.

## Reconnect in Ubuntu

The commands below assume Kind v0.33.0 and kubectl v1.37.0 installed as
~/.local/bin/kind and ~/.local/bin/kubectl-1.37. Run from the repository root.

```bash
source ~/.config/cloudops/docker.sh
export PATH="$HOME/.local/bin:$PATH"
export KIND_EXPERIMENTAL_PROVIDER=docker
export KUBECONFIG="$HOME/.kube/cloudops-kind.yaml"
kind get clusters
kubectl-1.37 config current-context
kubectl-1.37 get nodes
kubectl-1.37 get pods -A
kubectl-1.37 get --raw=/readyz
```

Look for context kind-cloudops, node cloudops-control-plane in Ready state
and an API response of ok. A healthy cluster alone does not run the CloudOps API.

## First creation only

After setting the shell variables above, use this only when cloudops
is absent and the kubeconfig path is unused.

```bash
mkdir -pm 700 ~/.kube
(umask 077 && kind create cluster --name cloudops --config infra/kind/cluster.yaml --kubeconfig "$KUBECONFIG" --wait 5m)
```
