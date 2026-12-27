#!/usr/bin/env bash
set -euo pipefail

export DEPLOY_PORT=18081
label="cloudops.local.port=$DEPLOY_PORT"
release() {
    docker ps -aq --no-trunc --filter "label=$label"
}
existing=$(release)
[[ -z $existing ]] || { echo "Drill port already managed" >&2; exit 2; }

work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
revision=$(git rev-parse HEAD)
git archive "$revision" Dockerfile .dockerignore pyproject.toml uv.lock app warehouse | tar -x -C "$work"
good=$(docker build -q --label "org.opencontainers.image.revision=$revision" "$work")
sed -i 's/return {"status": "ok"}/return {"status": "broken"}/' "$work/app/main.py"
grep -q '"status": "broken"' "$work/app/main.py"
bad=$(docker build -q --label "cloudops.drill=broken" "$work")
[[ $good != "$bad" ]]

IMAGE_ID=$good bash scripts/deploy-local.sh
original=$(release)
[[ $original =~ ^[0-9a-f]{64}$ ]]
trap 'docker rm -f "$original" >/dev/null; rm -rf -- "$work"' EXIT
[[ $(docker inspect -f '{{.Image}}' "$original") == "$good" ]]
result=0
IMAGE_ID=$bad bash scripts/deploy-local.sh >"$work/result" 2>&1 || result=$?
cat "$work/result"
[[ $result == 1 ]]
grep -Fxq 'Unexpected health response' "$work/result"
grep -Fxq 'Rollback verified' "$work/result"
[[ $(release) == "$original" ]]
[[ $(docker inspect -f '{{.Image}} {{.State.Health.Status}}' "$original") == "$good healthy" ]]
curl -fsS --max-time 3 "http://127.0.0.1:$DEPLOY_PORT/health" |
    python3 -c 'import json,sys; sys.exit(json.load(sys.stdin) != {"status":"ok"})'
echo "PASS. Original container and image restored on the same port."
