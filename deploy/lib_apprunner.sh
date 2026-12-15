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

# writer_deploy_guard SERVICE_ARN REGION
# A deploy of a WRITER region (DB_ROLE primary/unset) replaces its container:
# App Runner keeps the old one serving for ~1.5 min while the new one starts.
# The write fence (writefence.py) makes this safe once the RUNNING image has
# it: the new container claims a newer generation and the old one refuses
# writes. The guard therefore only asks when the running image predates the
# fence (its /api/health has no write_fence block). DEPLOY_WRITER_ACK=1 skips.
writer_deploy_guard() {
  local role
  role="$(aws apprunner describe-service --service-arn "$1" --region "$2" \
    --query 'Service.SourceConfiguration.ImageRepository.ImageConfiguration.RuntimeEnvironmentVariables.DB_ROLE' --output text)"
  [ "$role" = "standby" ] && return 0
  [ "${DEPLOY_WRITER_ACK:-0}" = "1" ] && { echo "[guard] $2 is a writer; DEPLOY_WRITER_ACK=1 set."; return 0; }
  local url fenced
  url="$(aws apprunner describe-service --service-arn "$1" --region "$2" --query 'Service.ServiceUrl' --output text)"
  fenced="$(curl -s -m 8 "https://$url/api/health" 2>/dev/null | python3 -c "import sys,json;print(json.load(sys.stdin)['config']['write_fence']['enabled'])" 2>/dev/null || echo unknown)"
  if [ "$fenced" = "True" ]; then
    echo "[guard] $2 is a writer with the write fence active; the old container will refuse writes once the new one claims."
    return 0
  fi
  echo "[guard] $2 is the WRITER. During this deploy two containers write for ~1.5 min;"
  echo "        any write in that window can be lost. Deploy only when nobody is using the app."
  read -r -p "Type WRITER-DEPLOY to continue: " ans
  [ "$ans" = "WRITER-DEPLOY" ] || { echo "aborted."; return 1; }
}
