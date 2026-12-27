#!/usr/bin/env bash
# Build demo releases only in a temporary copy of the committed app.
set -euo pipefail

dc() { docker compose -p cloudops-bg -f compose.blue-green.yaml "$@"; }
install_green() (
    exec 9<.blue-green
    flock -n 9 || exit 2
    grep -Fxq 'set $slot blue;' .blue-green/active.conf
    curl -fsSi --max-time 3 http://127.0.0.1:18082/health | tr -d '\r' | grep -Fx 'X-CloudOps-Slot: blue'
    work=$(mktemp -d)
    trap 'rm -rf -- "$work"' EXIT
    git archive HEAD Dockerfile .dockerignore pyproject.toml uv.lock app warehouse | tar -x -C "$work"
    cat >> "$work/app/main.py" <<PY

app.version = "$1"


@app.get("/version")
def release_version():
    return {"version": "$2"}
PY
    docker build -q -t cloudops-lab-green:local --label "cloudops.demo=$1" "$work" </dev/null
    dc up -d --no-deps --wait --wait-timeout 60 green </dev/null
    dc exec -T proxy wget -qO- http://green:8000/openapi.json </dev/null |
        python3 -c 'import json,sys; print("Green build", json.load(sys.stdin)["info"]["version"])'
)

case ${1:-} in
    prepare) install_green 0.2.0 0.2.0 ;;
    test)
        original=$(dc ps -q blue)
        [[ -n $original ]]
        install_green 0.2.1 0.2.0
        result=0
        output=$(bash scripts/blue-green.sh green 2>&1) || result=$?
        printf '%s\n' "$output"
        [[ $result == 1 ]]
        for line in 'Verified active slot green' \
            'Public /version returned 0.2.0 from green, expected 0.2.1' \
            'Release verification failed' 'Restoring blue' 'Verified active slot blue'; do
            grep -Fxq "$line" <<< "$output"
        done
        [[ $(dc ps -q blue) == "$original" ]]
        curl -fsS --max-time 3 http://127.0.0.1:18082/openapi.json |
            python3 -c 'import json,sys; sys.exit(json.load(sys.stdin)["info"]["version"] != "0.1.0")'
        echo "PASS. Traffic returned to the original blue v0.1.0 container."
        install_green 0.2.0 0.2.0 ;;
    *) exit 2 ;;
esac
