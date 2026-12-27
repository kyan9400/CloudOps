#!/usr/bin/env bash
# Deploy only committed API code, without production data or alert credentials.
set -euo pipefail

revision=$(git rev-parse --verify HEAD)
image=$(git archive "$revision" Dockerfile .dockerignore pyproject.toml uv.lock app warehouse |
    docker build --quiet --label "org.opencontainers.image.revision=$revision" -)
echo "Revision $revision built as $image"

container=$(docker run --detach --rm --read-only --cap-drop ALL \
    --security-opt no-new-privileges --memory 256m --cpus 1 \
    --publish 127.0.0.1::8000 "$image")
trap 'docker stop "$container" >/dev/null || true' EXIT
address=$(docker port "$container" 8000/tcp)
url="http://$address/health"

for attempt in {1..30}; do
    state=$(docker inspect --format '{{.State.Health.Status}}' "$container")
    if [[ $state == healthy ]]; then
        [[ $(docker inspect --format '{{.Image}}' "$container") == "$image" ]]
        curl --fail --silent --show-error --max-time 3 "$url" |
            python3 -c 'import json, sys; sys.exit(json.load(sys.stdin) != {"status": "ok"})'
        echo "Healthy preview at $url"
        echo "Stop with: docker stop $container"
        trap - EXIT
        exit 0
    fi
    sleep 1
done
echo "Preview failed to become healthy" >&2
exit 1
