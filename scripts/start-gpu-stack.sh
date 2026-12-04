#!/usr/bin/env bash
# Local stack: DeepSeek for text, Qwen-Image 2.1 / MiniMax H3 for media, all through the fake gateway.
# This script never rents a GPU. Images and video need a pod: run /rent-gpu in Claude Code.
#
#   scripts/start-gpu-stack.sh            gateway + API + frontend
#   scripts/start-gpu-stack.sh gateway    only the gateway (:8790)
#   scripts/start-gpu-stack.sh api        only the API (:8780); the gateway must be configured already
#
# First run on a machine:  uv run --no-sync novelvideo secrets set DEEPSEEK_API_KEY
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
PROFILE=profiles/deepseek-qwen-h3.env
GATEWAY_PORT=8790
UV="uv run --no-sync"

start_gateway() { exec $UV python -m scripts.fake_media_gateway --port "$GATEWAY_PORT"; }

start_api() {
  # Point CE at the local gateway. Stops here if that would destroy a saved provider key.
  $UV --env-file "$PROFILE" novelvideo gateway use-local --url "http://127.0.0.1:$GATEWAY_PORT"
  # The relay's access key is derived from the gateway token and opens only the relay.
  S3_RELAY_AK="$($UV python -c 'from novelvideo.shared.local_secrets import get_secret
from scripts.fake_media_gateway.relay import access_key
print(access_key(get_secret("FAKE_GATEWAY_API_KEY")))')"
  export S3_RELAY_AK
  export ST_EDITION=ce ST_CONTROL_PLANE_DSN= ST_REDIS_URL= ST_CELERY_BROKER_URL= ST_CELERY_RESULT_BACKEND=
  export NOVELVIDEO_API_URL=http://127.0.0.1:8780 DRAMACLAW_API_URL=http://127.0.0.1:8780 SUPERTALE_API_URL=http://127.0.0.1:8780
  supervise_api
}

# Run the API with the profile chosen in Settings, and start it again when it
# exits to apply a new one. Any other exit ends the loop with the same status.
supervise_api() {
  local child="" stopping=0 status profile_env marker
  marker="$($UV python -m novelvideo.model_profiles marker)"
  trap 'stopping=1; [ -n "$child" ] && kill "$child" 2>/dev/null || true' INT TERM
  rm -f "$marker"
  while true; do
    profile_env="$($UV python -m novelvideo.model_profiles render)"
    # Values from the profile are process environment, so they take precedence over .env.
    DRAMACLAW_API_SUPERVISED=1 $UV --env-file "$profile_env" novelvideo api --host 127.0.0.1 --port 8780 &
    child=$!
    status=0
    wait "$child" || status=$?
    if [ "$stopping" = 1 ]; then
      wait "$child" 2>/dev/null || true
      exit 0
    fi
    [ -f "$marker" ] || exit "$status"
    rm -f "$marker"
    echo "Restarting the API to apply the new model profile ..."
  done
}

case "${1:-all}" in
  gateway) start_gateway ;;
  api) start_api ;;
  all)
    if ! $UV novelvideo secrets check; then
      echo "Store the missing key, then run this script again: $UV novelvideo secrets set DEEPSEEK_API_KEY" >&2
      exit 1
    fi
    trap 'kill $(jobs -p) 2>/dev/null || true' EXIT INT TERM
    (start_gateway) &
    # Tasks set to a Claude model in Settings > Model profiles go through this wrapper.
    if [ -d "${CLAUDE_WRAPPER_DIR:-$HOME/.cache/dramaclaw/claude-code-openai-wrapper}/src" ]; then
      (scripts/claude_wrapper/run.sh) &
    else
      echo "Claude wrapper not installed (optional): scripts/claude_wrapper/setup.sh" >&2
    fi
    for _ in $(seq 1 120); do
      # healthz answers 503 without a GPU; any answer means the gateway is up.
      [ "$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$GATEWAY_PORT/healthz")" != "000" ] && break
      sleep 0.5
    done
    (start_api) &
    api_pid=$!
    if [ -d frontend/node_modules ]; then
      (cd frontend && exec node_modules/.bin/vite --host 127.0.0.1 --port 5173 --strictPort) &
    else
      echo "frontend not installed: (cd frontend && pnpm install), then run this script again" >&2
    fi
    wait "$api_pid"
    ;;
  *) echo "usage: $0 [all|gateway|api]" >&2; exit 2 ;;
esac
