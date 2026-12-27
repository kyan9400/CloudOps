# GitOps on the local CloudOps Kind cluster

This is [Argo CD Core](https://argo-cd.readthedocs.io/en/stable/operator-manual/core/)
v3.6.7. It runs the application controller, repo server and Redis. Use
kubectl for this exercise. There is no permanent Argo web server. The
ApplicationSet controller is scaled to zero.

## Bootstrap

Use the [single-node Kind lab](../../infra/kind/README.md) on Ubuntu.
The installer needs curl, sha256sum, kubectl-1.37 and /usr/bin/python3
with PyYAML. Use a cluster without an existing Argo CD installation.
The three Argo CRDs register new resource types across this local cluster.
The installer verifies the release manifest checksum, pins both image
digests and removes the upstream ClusterRole and ClusterRoleBinding.
The local cluster registration uses in-cluster credentials without a
stored token in this repository.

Run from the repository root. Start with a preview.

```bash
export KUBECONFIG="$HOME/.kube/cloudops-kind.yaml"
k() { "$HOME/.local/bin/kubectl-1.37" --context kind-cloudops "$@"; }
bash deploy/argocd/install-core.sh
bash deploy/argocd/install-core.sh --install
k -n argocd rollout status deployment/argocd-redis --timeout=5m
k -n argocd rollout status deployment/argocd-repo-server --timeout=5m
k -n argocd rollout status statefulset/argocd-application-controller --timeout=5m
k apply -f deploy/argocd/application.yaml
k -n argocd get application cloudops-gitops -w
```

Wait for Synced and Healthy, then press Ctrl+C. Synced means the resources
match the desired configuration. Healthy means the workload is ready.

```bash
k -n cloudops-gitops get deploy,pod,svc,pvc
k -n argocd get application cloudops-gitops -o jsonpath='{.status.sync.revision}'
k -n argocd get events --field-selector involvedObject.name=cloudops-gitops --sort-by=.lastTimestamp
```

## What is managed

The Application tracks the public repository's main branch at
deploy/helm/cloudops-api. Argo renders Helm templates and manages the API
Deployment, Service and independent SQLite claim in cloudops-gitops.
It skips Helm test hooks. The project restricts the source, destination and
resource types. The controller can reconcile these objects without write
access to the cloudops or cloudops-helm deployments. Automatic pruning is
off. Do not remove the namespace if you need the database.

## Promote a verified main image

Argo CD reads `deploy/helm/cloudops-api/values-gitops.yaml` from main.
The Docker lab watcher and the default Helm release are independent.

One-time migration for existing installations: wait until the values file
is on main, then run `k apply -f deploy/argocd/application.yaml` from the
repository root using the local Kind helper above. Check that the inline
image override is gone and the Application is Synced and Healthy. Applying
early would make Argo request a missing file.

For a new release, use a clean feature branch and an authenticated GitHub
CLI with access to workflow logs. Run `make gitops-promote` from Ubuntu.
The command checks the latest main push workflow and its successful GHCR
job, compares the pushed and pulled digests and edits only the local values
file. It exits without editing if the same digest is already selected.
GitHub must still retain the job logs.

Review the run and digest with
`git diff -- deploy/helm/cloudops-api/values-gitops.yaml`. Run `make check`
and `helm lint deploy/helm/cloudops-api -f deploy/helm/cloudops-api/values-gitops.yaml`.
Commit the values change separately and review it through a pull request.
After merge, watch the Application and verify the actual workload.

```bash
k -n argocd get application cloudops-gitops -w
# After the new revision syncs, press Ctrl+C
k -n cloudops-gitops rollout status deployment/cloudops-gitops-api --timeout=180s
k -n cloudops-gitops get deployment cloudops-gitops-api -o jsonpath='{.spec.template.spec.containers[0].image}'
```

Compare the digest to the approved values file. To roll back, revert the
promotion commit through another pull request and repeat the checks.
A direct edit to the Deployment can be undone by self-healing.

## Test drift correction

From the repository root in Ubuntu, run `make gitops-drift-drill`.
Use the local Kind lab with the CloudOps Docker socket and curl in the
control-plane container. Wait for a healthy sync and avoid deployments
during the drill.

The drill checks /health through the Service, writes a unique temporary
name label and waits up to five minutes for Argo CD to restore it.
Success requires a new automatic Service sync at the original Git revision,
unchanged Service UID and spec, a healthy Application and a second successful
health check. The reported duration includes polling time. The two health
checks do not measure uninterrupted availability.

On failure or Ctrl+C the drill attempts cleanup only if the original
Service still has this run's marker. Cleanup counts as failure. If the
cluster is unreachable, check the label and events when it recovers.
Never overwrite a different operator's change.

### Manual alternative

Only after a healthy sync, change a chart-managed Service metadata label.
The traffic selector uses the instance label and stays unchanged.

```bash
k -n cloudops-gitops label svc cloudops-gitops-api app.kubernetes.io/name=drift-demo --overwrite
k -n cloudops-gitops get svc cloudops-gitops-api -L app.kubernetes.io/name -w
```

Look for cloudops-api to return. Press Ctrl+C and inspect the events above.
If it stays changed, inspect the Application conditions and controller logs.
