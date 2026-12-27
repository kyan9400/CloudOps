#!/usr/bin/env bash
set -euo pipefail

mkdir -p .blue-green
exec 9<.blue-green
flock -n 9 || exit 2
dc() { docker compose -p cloudops-bg -f compose.blue-green.yaml "$@"; }
proxy() { dc exec -T proxy "$@" </dev/null; }
route() {
    printf 'set $slot %s;\n' "$1" > .blue-green/next.conf
    mv .blue-green/next.conf .blue-green/active.conf
}
check() {
    python3 - "$1" <<'PY'
import json, sys, time, urllib.request
for _ in range(25):
    try:
        with urllib.request.urlopen("http://127.0.0.1:18082/health", timeout=1) as r:
            if (r.status == 200 and r.headers.get("X-CloudOps-Slot") == sys.argv[1]
                    and json.load(r) == {"status": "ok"}):
                print("Verified active slot", sys.argv[1])
                sys.exit(0)
    except (OSError, ValueError):
        pass
    time.sleep(0.1)
sys.exit("Route verification failed")
PY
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
    blue|green)
        target=$1
        container=$(dc ps -q "$target")
        [[ -n $container ]] || { echo "Target is down. Routing unchanged." >&2; exit 1; }
        expected=$(docker inspect -f '{{with index .Config.Labels "cloudops.demo"}}{{.}}{{end}}' "$container")
        old=$(awk '{print $3}' .blue-green/active.conf | tr -d ';')
        [[ $old == blue || $old == green ]] || exit 2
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
        rollback() {
            trap - EXIT INT TERM
            echo "Restoring $old" >&2
            route "$old"
            proxy nginx -t
            proxy nginx -s reload
            check "$old"
            exit 1
        }
        trap rollback EXIT
        trap 'exit 1' INT TERM
        route "$target"
        proxy nginx -t
        proxy nginx -s reload
        check "$target"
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
        trap - EXIT INT TERM ;;
    stop) dc down </dev/null ;;
    *) echo "Use start, blue, green or stop" >&2; exit 2 ;;
esac
