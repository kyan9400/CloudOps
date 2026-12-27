#!/usr/bin/env bash
# Single-host API lab. Do not mount the live database or alert credentials.
set -euo pipefail

port=${DEPLOY_PORT:-18080}
[[ $port =~ ^[1-9][0-9]{3,4}$ && $port -le 65535 ]] || exit 2
url="http://127.0.0.1:$port/health"
label="cloudops.local.port=$port"
exec 9<"$(git rev-parse --git-dir)"
flock -n 9 || { echo "Another deployment is running" >&2; exit 2; }

if [[ -n ${IMAGE_ID:-} ]]; then
    [[ $IMAGE_ID =~ ^sha256:[0-9a-f]{64}$ ]] || exit 2
    image=$(docker image inspect -f '{{.Id}}' "$IMAGE_ID")
else
    revision=$(git rev-parse HEAD)
    image=$(git archive "$revision" Dockerfile .dockerignore pyproject.toml uv.lock app warehouse |
        docker build -q --label "org.opencontainers.image.revision=$revision" -)
fi

verify() {
    local id=$1 expected=$2 state
    for attempt in {1..30}; do
        state=$(docker inspect -f '{{.State.Status}} {{.State.Health.Status}} {{.Image}}' "$id") || return 1
        case "$state" in
            "running healthy $expected")
                curl -fsS --max-time 3 "$url" |
                    python3 -c 'import json,sys; sys.exit(json.load(sys.stdin) != {"status":"ok"})' ||
                    { echo "Unexpected health response" >&2; return 1; }
                echo "Verified $expected at $url"
                return 0 ;;
            "running starting $expected") sleep 1 ;;
            *) echo "Unexpected container state $state" >&2; return 1 ;;
        esac
    done
    echo "Health check timed out" >&2
    return 1
}

previous=$(docker ps -aq --no-trunc --filter "label=$label")
if [[ -n $previous ]]; then
    [[ $previous =~ ^[0-9a-f]{64}$ ]] || { echo "Multiple local releases found" >&2; exit 2; }
    old_image=$(docker inspect -f '{{.Image}}' "$previous")
    verify "$previous" "$old_image"
    if [[ $image == "$old_image" ]]; then
        echo "Already deployed"
        exit 0
    fi
fi

rollback() {
    trap - EXIT INT TERM
    echo "Deployment failed. Removing candidate." >&2
    docker rm -f "$candidate" >/dev/null || echo "Candidate cleanup failed" >&2
    if [[ -n $previous ]]; then
        if docker start "$previous" >/dev/null && verify "$previous" "$old_image"; then
            echo "Rollback verified"
        else
            echo "Rollback failed. Inspect $previous" >&2
            exit 2
        fi
    fi
    exit 1
}

candidate=$(docker create --label "$label" --read-only --cap-drop ALL \
    --security-opt no-new-privileges --memory 256m --cpus 1 \
    --publish "127.0.0.1:$port:8000" "$image")
trap rollback EXIT
trap 'exit 1' INT TERM
if [[ -n $previous ]]; then
    docker stop "$previous" >/dev/null
fi
docker start "$candidate" >/dev/null
verify "$candidate" "$image"
trap - EXIT INT TERM
if [[ -n $previous ]]; then
    docker rm "$previous" >/dev/null
fi
echo "Deployed $candidate"
