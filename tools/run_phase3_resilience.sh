#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
project=phase3-resilience-v4
test -z "$(docker ps -aq --filter label=com.docker.compose.project="$project")" ||
    { echo 'Use a clean isolated phase3-resilience project.' >&2; exit 1; }
override=$(mktemp)
compose() { docker compose -p "$project" -f docker-compose.yml -f docker-compose.multi.yml -f "$override" "$@"; }
trap 'compose stop -t 1 >/dev/null 2>&1 || true; rm -f "$override"' EXIT
trap 'exit 130' INT TERM
cat > "$override" <<'YAML'
x-test-gateway: &test-gateway
  environment:
    POLICY_REJECT_STALE_RESTRICTIONS: "1"
    POLICY_MAX_AGE_S: "5"
  volumes:
    - ./app:/srv/app:ro
services:
  gateway:
    <<: *test-gateway
    image: adaptive-shield-gateway:latest
  gateway-b:
    <<: *test-gateway
    image: adaptive-shield-gateway-b:latest
  backend:
    image: adaptive-shield-backend:latest
  worker:
    image: adaptive-shield-worker:latest
YAML
export GATEWAY_PORT=18972 OPERATOR_PORT=18973 ALLOWED_API_KEYS= RATE_LIMIT_FAIL_MODE=closed
export REDIS_PASSWORD=phase3-isolated-test-redis ADMIN_TOKEN=phase3-isolated-test-operator
compose up --no-build --pull never --wait -d proxy backend
compose up --no-start --no-build --no-deps worker
"${BENCHMARK_PYTHON:-python3}" -B -m tools.verify_resilience "$1"
