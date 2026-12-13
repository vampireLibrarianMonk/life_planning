# deploy/lib_apprunner.sh — shared App Runner helpers. Source, don't execute.
#
# Used by build_push.sh, promote.sh and failover_control.sh so every path that
# changes a service waits for the result and fails loudly. Until 2026-12-12 the
# deploy scripts printed the first status (OPERATION_IN_PROGRESS) and returned;
# a west rollback on 2026-11-23 then went unnoticed for 9 days.

# Print a service's current ImageConfiguration (env vars, port) as JSON.
current_image_config() {
  aws apprunner describe-service --service-arn "$1" --region "$2" \
    --query 'Service.SourceConfiguration.ImageRepository.ImageConfiguration' --output json
}

# wait_for_operation SERVICE_ARN REGION [TIMEOUT_SECONDS]
# Waits for the newest operation to finish. Returns 0 only on SUCCEEDED.
wait_for_operation() {
  local svc="$1" reg="$2" timeout="${3:-900}" waited=0 status=""
  while :; do
    status="$(aws apprunner list-operations --service-arn "$svc" --region "$reg" \
      --max-results 1 --query 'OperationSummaryList[0].Status' --output text)"
    case "$status" in
      SUCCEEDED) echo "[wait] $reg: SUCCEEDED"; return 0 ;;
      ROLLBACK_SUCCEEDED | FAILED | ROLLBACK_FAILED)
        echo "[wait] $reg: $status — the new version is NOT running. See the service log." >&2
        return 1 ;;
    esac
    if [ "$waited" -ge "$timeout" ]; then
      echo "[wait] $reg: still $status after ${timeout}s; giving up waiting" >&2
      return 1
    fi
    sleep 15; waited=$((waited + 15))
  done
}

# running_digest SERVICE_ARN REGION -> prints the image digest the service runs.
running_digest() {
  aws apprunner describe-service --service-arn "$1" --region "$2" \
    --query 'Service.SourceConfiguration.ImageRepository.ImageIdentifier' --output text |
    sed 's/.*@//'
}

# update_image SERVICE_ARN REGION IMAGE_ID IMAGE_CONFIG_JSON
# Starts an update and waits for it. Returns non-zero on any failure.
update_image() {
  local svc="$1" reg="$2" image_id="$3" cfg="$4"
  aws apprunner update-service --service-arn "$svc" --region "$reg" \
    --source-configuration "{\"ImageRepository\":{\"ImageIdentifier\":\"$image_id\",\"ImageRepositoryType\":\"ECR\",\"ImageConfiguration\":$cfg},\"AutoDeploymentsEnabled\":false}" \
    --query 'Service.Status' --output text || return 1
  wait_for_operation "$svc" "$reg"
}

# with_env IMAGE_CONFIG_JSON KEY=VALUE... -> prints the config with env vars set.
# An empty VALUE removes the key. Every other existing variable is preserved.
with_env() {
  local cfg="$1"; shift
  python3 - "$cfg" "$@" <<'PY'
import json, sys
cfg = json.loads(sys.argv[1])
env = cfg.setdefault("RuntimeEnvironmentVariables", {})
for pair in sys.argv[2:]:
    key, _, value = pair.partition("=")
    if value:
        env[key] = value
    else:
        env.pop(key, None)
print(json.dumps(cfg))
PY
}
