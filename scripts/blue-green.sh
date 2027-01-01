#!/usr/bin/env bash
set -euo pipefail

repo=$(pwd)
project=cloudops-bg
port=18082
if [[ ${1:-} == perf-drill || ${1:-} == canary-drill ]]; then
    cd "${2:?Missing isolated drill directory}"
    [[ $PWD == "$repo"/.cloudops-history/perf-drill-* ]] || exit 2
    project=cloudops-perf
    address=$(docker compose -p cloudops-perf -f compose.blue-green.yaml port proxy 8080)
    [[ $address =~ ^127\.0\.0\.1:([0-9]+)$ ]] || exit 2
    port=${BASH_REMATCH[1]}
fi
mkdir -p .blue-green
exec 9<.blue-green
flock -n 9 || exit 2
dc() { docker compose -p "$project" -f compose.blue-green.yaml "$@"; }
proxy() { dc exec -T proxy "$@" </dev/null; }
report_result() {
    if [[ -n ${CLOUDOPS_DEPLOY_RESULT:-} ]]; then
        printf '%s\n' "$1" > "$CLOUDOPS_DEPLOY_RESULT"
    fi
}
route() {
    if [[ -n ${2:-} ]]; then
        printf 'set $slot $to_%s_%s;\nadd_header X-CloudOps-Stage %s always;\n' "$1" "$2" "$2" > .blue-green/next.conf
    else
        printf 'set $slot %s;\n' "$1" > .blue-green/next.conf
    fi
    # Nginx runs as UID 101. Only the slot directive needs to be public.
    chmod 0644 .blue-green/next.conf
    mv .blue-green/next.conf .blue-green/active.conf
}
check() {
    python3 - "$1" "$port" <<'PY'
import json, sys, time, urllib.request
# During a reload old workers can still serve a previous route.
consecutive = 0
for _ in range(25):
    matched = False
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{sys.argv[2]}/health", timeout=1) as r:
            header = "X-CloudOps-Stage" if sys.argv[1].isdigit() else "X-CloudOps-Slot"
            if (r.status == 200 and r.headers.get(header) == sys.argv[1]
                    and json.load(r) == {"status": "ok"}):
                matched = True
    except (OSError, ValueError):
        pass
    consecutive = consecutive + 1 if matched else 0
    if consecutive == 5:
        print("Verified active slot", sys.argv[1], "on five consecutive requests")
        sys.exit(0)
    time.sleep(0.1)
sys.exit("Route verification failed")
PY
}
verify_release() {
    [[ $(dc ps -q "$target") == "$container" ]]
    [[ $(docker inspect -f '{{.Image}} {{.State.Health.Status}}' "$container") == "$IMAGE_ID healthy" ]]
    python3 - "$target" "$API_VERSION" <<'PYTHON'
import json, sys, urllib.request
with urllib.request.urlopen("http://127.0.0.1:18082/openapi.json", timeout=3) as response:
    slot = response.headers.get("X-CloudOps-Slot")
    info = json.load(response)["info"]
    print(f"Serving {info['title']} {info['version']} from {slot}")
    if (slot, info["title"]) != (sys.argv[1], "CloudOps"):
        sys.exit("Unexpected API release")
    if info["version"] != sys.argv[2]:
        sys.exit("API version mismatch")
PYTHON
}
build() {
    local revision
    revision=$(git rev-parse --verify "$2^{commit}")
    git archive "$revision" Dockerfile .dockerignore pyproject.toml uv.lock app warehouse |
        docker build -q -t "cloudops-lab-$1:local" --label "org.opencontainers.image.revision=$revision" -
}

case ${1:-} in
    start)
        running=$(dc ps -aq)
        [[ -z $running ]] || { echo "Lab already exists. Switch slots or stop it first." >&2; exit 2; }
        build blue "${BLUE_REV:-HEAD^}"
        build green "${GREEN_REV:-HEAD}"
        route blue
        dc up -d --wait --wait-timeout 60 blue green </dev/null
        dc up -d --wait --wait-timeout 60 proxy </dev/null
        check blue ;;
    blue|green|deploy|drill|perf-drill|canary-drill)
        old=$(awk '{print $3}' .blue-green/active.conf | tr -d ';')
        [[ $old == blue || $old == green ]] || exit 2
        target=$1
        if [[ $1 == perf-drill || $1 == canary-drill ]]; then
            [[ $old == green ]] || exit 2
            check "$old"
            target=blue
        fi
        if [[ $1 == drill ]]; then
            check "$old"
            target=green
            if [[ $old == green ]]; then target=blue; fi
            [[ $(dc ps -q "$old") == "${DRILL_ORIGINAL:?}" ]]
            [[ $(dc ps -q "$target") == "${DRILL_CANDIDATE:?}" ]]
            [[ $(docker inspect -f '{{.State.Health.Status}}' "$DRILL_ORIGINAL") == healthy ]]
            [[ $(docker inspect -f '{{.State.Health.Status}}' "$DRILL_CANDIDATE") == healthy ]]
            IMAGE_ID=$(docker inspect -f '{{.Image}}' "$DRILL_CANDIDATE")
            API_VERSION=rollback-drill-invalid
        fi
        if [[ $1 == deploy ]]; then
            [[ ${IMAGE_REF:-} =~ ^ghcr\.io/kyan9400/cloudops@sha256:[0-9a-f]{64}$ ]] ||
                { echo "Provide a pinned CloudOps IMAGE_REF" >&2; exit 2; }
            [[ ${IMAGE_ID:-} =~ ^sha256:[0-9a-f]{64}$ && -n ${API_VERSION:-} ]] ||
                { echo "Provide the CI IMAGE_ID and API_VERSION" >&2; exit 2; }
            check "$old"
            docker pull "$IMAGE_REF" </dev/null
            [[ $(docker image inspect -f '{{.Id}}' "$IMAGE_REF") == "$IMAGE_ID" ]] ||
                { echo "CI image ID mismatch" >&2; exit 1; }
            target=green
            if [[ $old == green ]]; then target=blue; fi
            active=$(dc ps -q "$old")
            if [[ $(docker inspect -f '{{.Image}}' "$active") == "$IMAGE_ID" ]]; then
                target=$old
            else
                # Override only the standby image for this Compose invocation.
                dc -f - up -d --no-deps --wait --wait-timeout 60 "$target" <<YAML
services:
  $target:
    image: "$IMAGE_REF"
YAML
            fi
        fi
        container=$(dc ps -q "$target")
        [[ -n $container ]] || { echo "Target is down. Routing unchanged." >&2; exit 1; }
        expected=$(docker inspect -f '{{with index .Config.Labels "cloudops.demo"}}{{.}}{{end}}' "$container")
        if [[ $1 == deploy ]]; then
            [[ $(docker inspect -f '{{.Image}}' "$container") == "$IMAGE_ID" ]]
            if [[ $target == "$old" ]]; then
                verify_release
                report_result unchanged
                echo "Already serving the verified image"
                exit 0
            fi
        fi
        if ! proxy wget -T 3 -qO- "http://$target:8000/health" |
            python3 -c 'import json,sys
try:
    sys.exit(json.load(sys.stdin) != {"status":"ok"})
except ValueError:
    sys.exit(1)'
        then
            echo "Standby check failed for $target. Routing unchanged." >&2
            exit 1
        fi
        mode=$1
        perf_dir=
        if [[ $mode == perf-drill || $mode == canary-drill ]]; then
            perf_dir=$PWD
        elif [[ $mode == deploy ]]; then
            perf_dir=${CLOUDOPS_PERF_DIR:-}
        fi
        performance_gate() {
            (cd "$repo" && env -u PYTHONPATH python3 -u -m scripts.release_gate \
                "$1" "$perf_dir" "$2" "$project" "$port")
        }
        if [[ -n $perf_dir ]]; then
            original=$(dc ps -q "$old")
            [[ -n $original ]]
            performance_gate baseline "$old"
        fi
        rollback() {
            trap - EXIT INT TERM
            echo "Restoring $old" >&2
            route "$old"
            proxy nginx -t
            proxy nginx -s reload
            check "$old"
            if [[ -n $perf_dir ]]; then
                [[ $(dc ps -q "$old") == "$original" ]]
                [[ $(docker inspect -f '{{.State.Health.Status}}' "$original") == healthy ]]
            fi
            if [[ $mode == drill ]]; then
                [[ $(dc ps -q "$old") == "$DRILL_ORIGINAL" ]]
                [[ $(docker inspect -f '{{.State.Health.Status}}' "$DRILL_ORIGINAL") == healthy ]]
            fi
            report_result rolled_back
            if [[ -n $perf_dir ]]; then
                performance_gate recovery "$old" || echo "Recovery not confirmed. Keeping original route." >&2
            fi
            exit 1
        }
        trap rollback EXIT
        trap 'exit 1' INT TERM
        if [[ -n $perf_dir ]]; then
            for share in 10 25 50; do
                echo "Canary: $share% to $target"
                route "$target" "$share"
                proxy nginx -t
                proxy nginx -s reload
                check "$share"
                performance_gate "stage-$share" "$target"
                [[ $(dc ps -q "$old") == "$original" ]]
                [[ $(dc ps -q "$target") == "$container" ]]
            done
            echo "Canary: 100% to $target"
        fi
        route "$target"
        proxy nginx -t
        proxy nginx -s reload
        check "$target"
        if [[ $1 == drill ]]; then
            verify_release
            echo "Drill failed to induce a mismatch" >&2
            exit 1
        fi
        if [[ $1 == deploy ]]; then verify_release; fi
        if [[ -n $expected ]]; then
            python3 - "$target" "$expected" <<'PYTHON'
import json, sys, urllib.request
with urllib.request.urlopen("http://127.0.0.1:18082/version", timeout=3) as response:
    slot = response.headers.get("X-CloudOps-Slot")
    version = json.load(response).get("version")
    print(f"Public /version returned {version} from {slot}, expected {sys.argv[2]}")
    if response.status != 200 or (slot, version) != tuple(sys.argv[1:]):
        sys.exit("Release verification failed")
PYTHON
        fi
        if [[ -n $perf_dir ]]; then
            performance_gate stage-100 "$target"
            if [[ $mode == perf-drill ]]; then
                echo "Unexpected performance pass, restoring original route" >&2
                exit 2
            fi
            if [[ $mode == deploy ]]; then verify_release; fi
        fi
        trap - EXIT INT TERM ;;
    stop) dc down </dev/null ;;
    *) echo "Use start, blue, green, deploy or stop" >&2; exit 2 ;;
esac
