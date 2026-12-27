#!/usr/bin/env bash
# Single-node CloudOps Kind lab only. Re-run after recreating the cluster.
set -euo pipefail
export KUBECONFIG="$HOME/.kube/cloudops-kind.yaml"
k() { "$HOME/.local/bin/kubectl-1.37" --context kind-cloudops "$@"; }
node=cloudops-control-plane
test "$(k get nodes -o name)" = "node/$node"
ip=$(k get node "$node" -o jsonpath='{.status.addresses[?(@.type=="InternalIP")].address}')
test -n "$ip"
work=$(mktemp -d)
trap 'rm -f "$work"/{components.yaml,chain.pem,leaf.pem,ca.pem,install.yaml}; rmdir "$work"' EXIT
cd "$work"
curl -fsSL --max-time 60 https://github.com/kubernetes-sigs/metrics-server/releases/download/v0.9.2/components.yaml -o components.yaml
echo '2c8b89d78dadd8e0b73c8d00a684d5e5e067f622616ef0f6af9b0278638cf504  components.yaml' | sha256sum -c -
docker exec "$node" cat /var/lib/kubelet/pki/kubelet.crt > chain.pem
sed -n '1,/END CERTIFICATE/p' chain.pem > leaf.pem
sed '1,/END CERTIFICATE/d' chain.pem > ca.pem
openssl verify -verify_hostname "$node" -CAfile ca.pem leaf.pem
k -n kube-system create configmap kind-kubelet-ca --from-file=ca.pem --dry-run=client -o yaml > install.yaml
echo '---' >> install.yaml
/usr/bin/python3 - "$node" "$ip" >> install.yaml <<'PY'
import sys
import yaml

docs = list(yaml.safe_load_all(open("components.yaml")))
pod = next(d for d in docs if d["kind"] == "Deployment")["spec"]["template"]["spec"]
pod["hostAliases"] = [{"ip": sys.argv[2], "hostnames": [sys.argv[1]]}]
pod["volumes"].append({"name": "ca", "configMap": {"name": "kind-kubelet-ca"}})
server = pod["containers"][0]
server["image"] = "registry.k8s.io/metrics-server/metrics-server@sha256:4d9d1c00911c693b5c17f5306c76955822a9c4b822ae6e8d37ff6829b5eadbd1"
server["volumeMounts"].append({"name": "ca", "mountPath": "/kind-ca", "readOnly": True})
server["args"] = [arg for arg in server["args"] if not arg.startswith("--kubelet-preferred-address-types=")]
server["args"] += ["--kubelet-preferred-address-types=Hostname", "--kubelet-certificate-authority=/kind-ca/ca.pem"]
yaml.safe_dump_all(docs, sys.stdout)
PY
k apply --dry-run=server --validate=strict -f install.yaml
if [[ ${1:-} == --install ]]; then
  k apply -f install.yaml
  k -n kube-system rollout status deployment/metrics-server --timeout=240s
  k wait --for=condition=Available apiservice/v1beta1.metrics.k8s.io --timeout=90s
  for attempt in {1..12}; do
    if k top pods -n cloudops -l app=cloudops-api; then exit 0; fi
    sleep 5
  done
  exit 1
fi
