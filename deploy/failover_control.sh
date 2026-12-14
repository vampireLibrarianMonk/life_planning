#!/usr/bin/env bash
#
# failover_control.sh — operator-gated regional failover / fail-back.
#
# ROLES (since 2026-12-12)
# East is the primary writer. West normally runs as a read-only STANDBY
# (DB_ROLE=standby): it follows east's replica continuously and never writes
# to it. To take writes, west must be PROMOTED; it then replicates only to a
# private prefix, life_plan.db-west/, in its own bucket, so it can never
# overwrite east's history.
#
# USAGE
#   ./deploy/failover_control.sh status            # DNS, health, roles, digests, replica freshness
#   ./deploy/failover_control.sh standby-west      # one-time cutover: west becomes a read-only follower of east
#   ./deploy/failover_control.sh hold-east         # east fails its health check and stops writing (traffic -> west)
#   ./deploy/failover_control.sh promote-west      # make west the writer (only after hold-east, or east is down)
#   ./deploy/failover_control.sh reconcile-to-east # copy west's DB (to a NEW prefix) and uploads to east; east restarts on it, still held
#   ./deploy/failover_control.sh release-east      # east passes its health check again (traffic -> east)
#   ./deploy/failover_control.sh demote-west       # return west to read-only standby (only after release-east)
#
# ORDER
#   Failover:  hold-east -> promote-west
#   Fail-back: reconcile-to-east -> (verify) -> release-east -> demote-west
#
# release-east MUST come before demote-west. Demoting first leaves a read-only
# west serving all traffic until east is released (about 10 minutes in the
# 2026-12-14 drill). demote-west refuses to run while east is held.
#
# Holding east uses HEALTH_FORCE_FAIL=1 (east's /api/health returns 503, so
# Route 53 routes to west) plus DB_ROLE=standby (east stops writing). No DNS
# records are edited. A real outage needs no hold: east is already down; start
# at promote-west, and run hold-east before east comes back.
#
# Mutating subcommands require a typed confirmation. All resource IDs come from
# .arn-env.
set -euo pipefail
cd "$(dirname "$0")/.."
set -a; . ./.arn-env; set +a

PRIMARY_HC="5a717b94-b385-4f16-9ce4-edf9ab1e49f1"
EAST_DB="${DB_REPLICA_BUCKET:?}"
WEST_DB="${DB_REPLICA_BUCKET_WEST:?}"
WEST_PRIVATE_PATH="life_plan.db-west"
SITE="https://life-planning.my-deployment.com"

# shellcheck source=deploy/lib_apprunner.sh
. "$(dirname "$0")/lib_apprunner.sh"

_confirm() {
  read -r -p "Type EXACTLY '$1' to proceed: " ans
  [[ "$ans" == "$1" ]] || { echo "aborted."; exit 1; }
}

_env() {  # _env SERVICE_ARN REGION KEY  -> value, or "None"
  aws apprunner describe-service --service-arn "$1" --region "$2" \
    --query "Service.SourceConfiguration.ImageRepository.ImageConfiguration.RuntimeEnvironmentVariables.$3" --output text
}
east_env() { _env "$SERVICE_ARN" us-east-1 "$1"; }
west_env() { _env "$SERVICE_ARN_WEST" us-west-2 "$1"; }

# _set_env SERVICE_ARN REGION KEY=VALUE... : redeploy (same image) with env
# changed (empty VALUE removes the key), and wait for the result.
_set_env() {
  local svc="$1" reg="$2" cfg img; shift 2
  cfg="$(with_env "$(current_image_config "$svc" "$reg")" "$@")"
  img="$(aws apprunner describe-service --service-arn "$svc" --region "$reg" \
    --query 'Service.SourceConfiguration.ImageRepository.ImageIdentifier' --output text)"
  update_image "$svc" "$reg" "$img" "$cfg"
}
set_east_env() { _set_env "$SERVICE_ARN" us-east-1 "$@"; }
set_west_env() { _set_env "$SERVICE_ARN_WEST" us-west-2 "$@"; }

# Wait until the public domain answers "REGION ROLE" (max ~5 min).
wait_for_site() {
  local want="$1" n=0 got=""
  while [ "$n" -lt 30 ]; do
    got="$(curl -s -m 8 "$SITE/api/health" |
      python3 -c "import sys,json;d=json.load(sys.stdin)['config'];print(d['region'],d.get('db_role'))" 2>/dev/null || true)"
    if [ "$got" = "$want" ]; then echo "[site] now answering from: $got"; return 0; fi
    n=$((n + 1)); sleep 10
  done
  echo "[site] still '$got' after 5 min (wanted '$want')" >&2
  return 1
}

cmd="${1:-status}"
case "$cmd" in
  status)
    echo "=== live region (custom domain /api/health) ==="
    curl -s -m10 "$SITE/api/health" \
      | python3 -c "import sys,json;d=json.load(sys.stdin)['config'];print('  region:',d['region'],' db_role:',d.get('db_role'))" || true
    echo "=== primary health check status ==="
    aws route53 get-health-check-status --health-check-id "$PRIMARY_HC" \
      --query "HealthCheckObservations[].StatusReport.Status" --output text 2>/dev/null | head -1 || true
    echo "=== roles and images ==="
    echo "  east: DB_ROLE=$(east_env DB_ROLE) HEALTH_FORCE_FAIL=$(east_env HEALTH_FORCE_FAIL) path=$(east_env LITESTREAM_REPLICA_PATH) digest=$(running_digest "$SERVICE_ARN" us-east-1 | cut -c1-19)"
    echo "  west: DB_ROLE=$(west_env DB_ROLE) replica=$(west_env DB_REPLICA_BUCKET)/$(west_env LITESTREAM_REPLICA_PATH) digest=$(running_digest "$SERVICE_ARN_WEST" us-west-2 | cut -c1-19)"
    echo "  (DB_ROLE=None means primary; path=None means life_plan.db)"
    ;;

  standby-west)
    # One-time cutover from the old layout (west as a second writer into its CRR
    # bucket) to the standby layout: west follows EAST's bucket directly and
    # never writes. Safe while east is healthy.
    echo "West becomes a read-only standby that follows east's replica (us-east-1)."
    echo "West stops writing into s3://$WEST_DB/life_plan.db/ (nothing there is deleted)."
    _confirm "STANDBY-WEST"
    path="$(east_env LITESTREAM_REPLICA_PATH)"; [ "$path" = "None" ] && path="life_plan.db"
    set_west_env DB_ROLE=standby DB_REPLICA_BUCKET="$EAST_DB" \
      LITESTREAM_REPLICA_REGION=us-east-1 LITESTREAM_REPLICA_PATH="$path" DB_SEED_REPLICA_URL=
    echo "Verify: west /api/health shows db_role=standby."
    ;;

  hold-east)
    # Take east out of service without touching DNS: its health check fails
    # (Route 53 sends traffic to west) and it stops writing (DB_ROLE=standby,
    # following its own replica). Undo with release-east (after reconcile).
    echo "East will FAIL its health check and stop writing. Traffic moves to west,"
    echo "which is read-only until promote-west. No DNS records are changed."
    _confirm "HOLD-EAST"
    set_east_env HEALTH_FORCE_FAIL=1 DB_ROLE=standby LITESTREAM_REPLICA_REGION=us-east-1
    wait_for_site "us-west-2 $(west_env DB_ROLE | sed 's/^None$/primary/')" || true
    echo "Next: promote-west."
    ;;

  promote-west)
    # Make west the writer. Only after east is DOWN or held: two writers is
    # exactly the hazard this design removes.
    if [ "$(east_env HEALTH_FORCE_FAIL)" != "1" ] && curl -s -m 8 "$SITE/api/health" | grep -q '"region":"us-east-1"'; then
      echo "east is healthy and serving. Run hold-east first (or confirm east is really down)." >&2
      exit 2
    fi
    echo "This makes us-west-2 the WRITER."
    echo "West seeds from the replica it was following, then replicates ONLY to"
    echo "  s3://$WEST_DB/$WEST_PRIVATE_PATH/  (never east's history)."
    _confirm "PROMOTE-WEST"
    follow_bucket="$(west_env DB_REPLICA_BUCKET)"; follow_path="$(west_env LITESTREAM_REPLICA_PATH)"
    [ "$follow_path" = "None" ] && follow_path="life_plan.db"
    set_west_env DB_ROLE=primary DB_REPLICA_BUCKET="$WEST_DB" \
      LITESTREAM_REPLICA_REGION=us-west-2 LITESTREAM_REPLICA_PATH="$WEST_PRIVATE_PATH" \
      DB_SEED_REPLICA_URL="s3://$follow_bucket/$follow_path?region=us-east-1" \
      DB_PROMOTED_AT="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
    echo "West is now primary. Verify: $SITE/api/health shows us-west-2 primary."
    ;;

  reconcile-to-east)
    # East must start from WEST's data, because west took the writes. Copy
    # west's private replica into a FRESH prefix in east's bucket and restart
    # east as primary on it, STILL HELD, so it can be verified before traffic
    # returns. Nothing in east's existing prefixes is deleted or overwritten.
    [ "$(west_env DB_ROLE)" = "primary" ] || { echo "west is not primary; nothing to reconcile." >&2; exit 2; }
    [ "$(east_env HEALTH_FORCE_FAIL)" = "1" ] || { echo "east is not held; run hold-east first." >&2; exit 2; }
    stamp="$(date -u +%Y%m%d-%H%M%S)"
    dest="life_plan.db-reconciled-$stamp"
    echo "Copies s3://$WEST_DB/$WEST_PRIVATE_PATH/ -> s3://$EAST_DB/$dest/"
    echo "and restarts east as PRIMARY on it, still held (health failing)."
    _confirm "RECONCILE-TO-EAST"
    aws s3 sync "s3://$WEST_DB/$WEST_PRIVATE_PATH/" "s3://$EAST_DB/$dest/" \
      --sse aws:kms --source-region us-west-2 --region us-east-1
    # Uploads made on west while it was primary (photos, videos, attachments)
    # live in west's uploads bucket, which does NOT replicate back to east.
    # Copy ONLY objects west created itself (no ReplicationStatus) since it was
    # promoted. A blanket sync would resurrect files that were deleted on east,
    # because east's deletes are not replicated to west.
    east_up="$(east_env UPLOADS_BUCKET)"; west_up="$(west_env UPLOADS_BUCKET)"
    since="$(west_env DB_PROMOTED_AT)"
    if [ "$since" = "None" ] || [ -z "$since" ]; then
      echo "WARNING: west has no DB_PROMOTED_AT; NOT copying uploads. Check west's uploads bucket by hand." >&2
    else
      echo "Copying uploads west created since $since: s3://$west_up -> s3://$east_up"
      n=0
      while IFS=$'\t' read -r key _; do
        [ -n "$key" ] || continue
        rs="$(aws s3api head-object --region us-west-2 --bucket "$west_up" --key "$key" --query ReplicationStatus --output text)"
        [ "$rs" = "None" ] || continue   # REPLICA = came from east; skip
        aws s3 cp "s3://$west_up/$key" "s3://$east_up/$key" --sse aws:kms \
          --source-region us-west-2 --region us-east-1 --only-show-errors
        n=$((n + 1))
      done < <(aws s3api list-objects-v2 --region us-west-2 --bucket "$west_up" \
        --query "Contents[?LastModified>='$since'].[Key,LastModified]" --output text)
      echo "Copied $n upload(s) created on west."
    fi
    set_east_env HEALTH_FORCE_FAIL=1 DB_ROLE= LITESTREAM_REPLICA_REGION= LITESTREAM_REPLICA_PATH="$dest"
    # Writes that reached west after the copy are not on east. Report them.
    late="$(aws s3 sync --dryrun "s3://$WEST_DB/$WEST_PRIVATE_PATH/" "s3://$EAST_DB/$dest/" \
      --source-region us-west-2 --region us-east-1 | wc -l)"
    if [ "$late" -gt 0 ]; then
      echo "WARNING: $late object(s) reached west's replica after the copy; those writes are NOT on east." >&2
      echo "         Investigate before release-east (PHASE2_FAILOVER.md, Fail-back)." >&2
    fi
    echo "East is primary on $dest and still held."
    echo "VERIFY east has the outage writes (restore check in PHASE2_FAILOVER.md), then release-east."
    ;;

  release-east)
    # Put east back in service. Run BEFORE demote-west.
    if [ "$(east_env DB_ROLE)" = "standby" ]; then
      echo "east is still a standby. If west took writes, run reconcile-to-east first." >&2
      echo "If west took NO writes, re-run with RELEASE_WITHOUT_RECONCILE=1." >&2
      [ "${RELEASE_WITHOUT_RECONCILE:-0}" = "1" ] || exit 2
    fi
    echo "East passes its health check again and resumes as the writer."
    echo "Traffic returns to east within ~2 minutes. Then run demote-west."
    _confirm "RELEASE-EAST"
    set_east_env HEALTH_FORCE_FAIL= DB_ROLE= LITESTREAM_REPLICA_REGION=
    wait_for_site "us-east-1 None" || wait_for_site "us-east-1 primary"
    echo "Next: demote-west."
    ;;

  demote-west)
    # Return west to read-only standby, following east's CURRENT replica path.
    if [ "$(east_env HEALTH_FORCE_FAIL)" = "1" ]; then
      echo "east is still held (HEALTH_FORCE_FAIL=1). Run release-east first;" >&2
      echo "demoting now would leave a read-only region serving all traffic." >&2
      exit 2
    fi
    east_path="$(east_env LITESTREAM_REPLICA_PATH)"; [ "$east_path" = "None" ] && east_path="life_plan.db"
    echo "West becomes read-only and follows s3://$EAST_DB/$east_path/ (us-east-1)."
    echo "Any write made on west after reconcile-to-east is LOST."
    _confirm "DEMOTE-WEST"
    set_west_env DB_ROLE=standby DB_REPLICA_BUCKET="$EAST_DB" \
      LITESTREAM_REPLICA_REGION=us-east-1 LITESTREAM_REPLICA_PATH="$east_path" DB_SEED_REPLICA_URL= \
      DB_PROMOTED_AT=
    echo "West is standby again."
    ;;

  *)
    echo "unknown command: $cmd" >&2; exit 2 ;;
esac
