#!/usr/bin/env bash
# Install Argo CD Core only on the CloudOps Kind node.
set -euo pipefail
cd "$(dirname "$0")"
export KUBECONFIG="$HOME/.kube/cloudops-kind.yaml"
k() { "$HOME/.local/bin/kubectl-1.37" --context kind-cloudops "$@"; }
test "$(k get nodes -o name)" = node/cloudops-control-plane
work=$(mktemp -d)
trap 'rm -f "$work"/{upstream,crds,core}; rmdir "$work"' EXIT
curl -fsSL --retry 2 --max-time 90 https://raw.githubusercontent.com/argoproj/argo-cd/v3.6.7/manifests/core-install.yaml -o "$work/upstream"
echo "4ef58c3726ada9932de025ac6891cf473e2aefacfbf4d70b63a44f287947094f  $work/upstream" | sha256sum -c -
/usr/bin/python3 - "$work" <<'PY'
import re
import sys
from pathlib import Path

import yaml

directory = Path(sys.argv[1])
images = {
    "quay.io/argoproj/argocd:v3.6.7": "quay.io/argoproj/argocd@sha256:a7a33ec4006a976e962585ba7333777e5c065ba92e7860b4d5f8a91f6e826910",
    "public.ecr.aws/docker/library/redis:8.10.1-alpine": "public.ecr.aws/docker/library/redis@sha256:ef216d85ec44f4fdf7c0e6df2d1757a4734ed32fbb278cabd3181b5a27353b79",
}
crds, core = [], []
for raw in re.split(r"^---\s*$", (directory / "upstream").read_text(), flags=re.M):
    item = yaml.load(raw, Loader=yaml.CSafeLoader)
    if not item:
        continue
    kind = item["kind"]
    if kind == "CustomResourceDefinition":
        crds.append(raw)
        continue
    if kind in ("ClusterRole", "ClusterRoleBinding"):
        continue
    if kind in ("Deployment", "StatefulSet"):
        pod = item["spec"]["template"]["spec"]
        for container in pod.get("initContainers", []) + pod["containers"]:
            container["image"] = images[container["image"]]
        if item["metadata"]["name"] == "argocd-applicationset-controller":
            item["spec"]["replicas"] = 0
    if kind == "ConfigMap" and item["metadata"]["name"] == "argocd-cm":
        item["data"]["resource.respectRBAC"] = "strict"
    core.append(item)
(directory / "crds").write_text("\n---\n".join(crds))
(directory / "core").write_text(yaml.safe_dump_all(core))
PY
if [[ ${1:-} == --install ]]; then
  k apply -f namespaces.yaml
  k apply --server-side -f "$work/crds"
  for resource in applications applicationsets appprojects; do
    k wait --for=condition=Established --timeout=90s "crd/$resource.argoproj.io"
  done
  k -n argocd apply --server-side -f "$work/core"
  k apply -f access.yaml
else
  k apply --dry-run=server -f namespaces.yaml
  k apply --server-side --dry-run=server -f "$work/crds"
  k -n default apply --dry-run=client -f "$work/core"
fi
