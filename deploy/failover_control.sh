#!/usr/bin/env bash
#
# failover_control.sh — SAFE, operator-gated regional failover / fail-back.
#
# WHY THIS EXISTS
# ---------------
# The Route 53 record is a PRIMARY/SECONDARY failover pair with health checks on
# BOTH sides, so fail-back to east is AUTOMATIC the moment east's health check
# recovers. Combined with one-directional CRR (east->west ONLY; the west DB
# bucket has no replication back to east), that is a SILENT DATA-LOSS bug:
#
#   east dies -> traffic -> west -> family writes land ONLY in the west DB bucket
#   east recovers -> Route 53 auto-fails-back -> east restores from its OWN
#   (frozen) bucket -> every write made on west during the outage is lost.
#
# Making CRR bidirectional is NOT a safe fix: two Litestream writers replicating
# into each other's bucket corrupts the SQLite generation chain (the exact
# active/active hazard the single-writer design forbids).
#
# The correct fix is a GATED fail-back: when east comes back, DO NOT let it
# auto-promote until an operator has reconciled west's data into east. This
# script provides the safe primitives. It is READ-ONLY by default; mutating
# actions require an explicit subcommand AND a typed confirmation.
#
# ROLES (since 2026-12-12)
# West normally runs as a read-only STANDBY (DB_ROLE=standby): it follows east's
# replica continuously and never writes to it. To take writes, west must be
# PROMOTED; it then replicates only to a private prefix, life_plan.db-west/, in
# its own bucket, so it can never overwrite east's history.
#
# USAGE
#   ./deploy/failover_control.sh status            # DNS, health, roles, digests, replica freshness
#   ./deploy/failover_control.sh standby-west      # one-time cutover: west becomes a read-only follower of east
#   ./deploy/failover_control.sh promote-west      # make west the writer (east must be down or held)
#   ./deploy/failover_control.sh hold-east         # pause east auto-fail-back (prints the DNS step)
#   ./deploy/failover_control.sh reconcile-to-east # copy west's private replica into east (gated)
#   ./deploy/failover_control.sh demote-west       # return west to read-only standby
#   ./deploy/failover_control.sh release-east      # re-attach primary health check (prints the DNS step)
#
# Fail-back order after an outage:
#   hold-east -> reconcile-to-east -> restart east, verify -> release-east -> demote-west
#
# All resource IDs come from .arn-env.
set -euo pipefail
cd "$(dirname "$0")/.."
set -a; . ./.arn-env; set +a

ZID="${HOSTED_ZONE_ID:-Z0101762W5VWFT32BT2B}"
PRIMARY_HC="5a717b94-b385-4f16-9ce4-edf9ab1e49f1"
EAST_DB="${DB_REPLICA_BUCKET:?}"
WEST_DB="${DB_REPLICA_BUCKET_WEST:?}"

_confirm() {
  read -r -p "Type EXACTLY '$1' to proceed: " ans
  [[ "$ans" == "$1" ]] || { echo "aborted."; exit 1; }
}

# shellcheck source=deploy/lib_apprunner.sh
. "$(dirname "$0")/lib_apprunner.sh"

WEST_PRIVATE_PATH="life_plan.db-west"

west_env() {
  aws apprunner describe-service --service-arn "$SERVICE_ARN_WEST" --region us-west-2 \
    --query "Service.SourceConfiguration.ImageRepository.ImageConfiguration.RuntimeEnvironmentVariables.$1" --output text
}

# set_west_env KEY=VALUE... : redeploy west (same image) with env vars changed, and wait.
set_west_env() {
  local cfg img
  cfg="$(with_env "$(current_image_config "$SERVICE_ARN_WEST" us-west-2)" "$@")"
  img="$(aws apprunner describe-service --service-arn "$SERVICE_ARN_WEST" --region us-west-2 \
    --query 'Service.SourceConfiguration.ImageRepository.ImageIdentifier' --output text)"
  update_image "$SERVICE_ARN_WEST" us-west-2 "$img" "$cfg"
}

cmd="${1:-status}"
case "$cmd" in
  status)
    echo "=== live region (custom domain /api/health) ==="
    curl -s -m10 https://life-planning.my-deployment.com/api/health \
      | python3 -c "import sys,json;print('  region:',json.load(sys.stdin)['config']['region'])" || true
    echo "=== primary health check status ==="
    aws route53 get-health-check-status --health-check-id "$PRIMARY_HC" \
      --query "HealthCheckObservations[].StatusReport.Status" --output text 2>/dev/null | head -1 || true
    echo "=== roles and images ==="
    echo "  east: role=primary digest=$(running_digest "$SERVICE_ARN" us-east-1 | cut -c1-19)"
    echo "  west: role=$(west_env DB_ROLE | sed 's/^None$/primary (DB_ROLE unset!)/') replica=$(west_env DB_REPLICA_BUCKET)/$(west_env LITESTREAM_REPLICA_PATH | sed 's/^None$/life_plan.db/') digest=$(running_digest "$SERVICE_ARN_WEST" us-west-2 | cut -c1-19)"
    echo "=== east DB bucket last-modified vs west (newest Litestream object) ==="
    aws s3 ls "s3://$EAST_DB/life_plan.db/" --recursive 2>/dev/null | sort | tail -1 | awk '{print "  east:",$1,$2}' || echo "  (east: none)"
    aws s3 ls "s3://$WEST_DB/life_plan.db/" --recursive 2>/dev/null | sort | tail -1 | awk '{print "  west:",$1,$2}' || echo "  (west: none)"
    ;;

  hold-east)
    # Prevent auto-fail-back: disassociate the primary health check so Route 53
    # keeps serving SECONDARY (west) until an operator explicitly releases it.
    echo "This DETACHES the primary health check so east will NOT auto-reclaim traffic."
    _confirm "HOLD-EAST"
    echo "Fetch current PRIMARY record, re-put it WITHOUT a health check id…"
    echo ">>> Manual step (printed, not executed): edit the PRIMARY record-set to drop HealthCheckId,"
    echo "    or temporarily set its Failover weight so west stays authoritative. See runbook in"
    echo "    deploy/PHASE2_FAILOVER.md §Fail-back. (Left manual on purpose — DNS is high-blast-radius.)"
    ;;

  standby-west)
    # One-time cutover from the old layout (west as a second writer into its CRR
    # bucket) to the standby layout: west follows EAST's bucket directly and
    # never writes. Safe to run while east is healthy. Reversible: set DB_ROLE
    # back to primary and DB_REPLICA_BUCKET back to the west bucket.
    echo "West becomes a read-only standby that follows s3://$EAST_DB/life_plan.db/ (us-east-1)."
    echo "West stops writing into s3://$WEST_DB/life_plan.db/ (nothing there is deleted)."
    _confirm "STANDBY-WEST"
    set_west_env DB_ROLE=standby DB_REPLICA_BUCKET="$EAST_DB" \
      LITESTREAM_REPLICA_REGION=us-east-1 LITESTREAM_REPLICA_PATH=life_plan.db DB_SEED_REPLICA_URL=
    echo "Verify: curl https://kwc6vqrvy9.us-west-2.awsapprunner.com/api/health  (expect db_role=standby)"
    ;;

  promote-west)
    # Make west the writer. Only after east is DOWN (or held with hold-east):
    # two writers is exactly the hazard this design removes.
    echo "This makes us-west-2 the WRITER. Do this only if east is down or held."
    echo "West restores the latest it has followed, then replicates ONLY to"
    echo "  s3://$WEST_DB/$WEST_PRIVATE_PATH/  (never east's history)."
    _confirm "PROMOTE-WEST"
    # Seed from the replica west was following (east's bucket, east's region),
    # so the first boot as primary starts from the latest data, not empty.
    follow_bucket="$(west_env DB_REPLICA_BUCKET)"; follow_path="$(west_env LITESTREAM_REPLICA_PATH)"
    [ "$follow_path" = "None" ] && follow_path="life_plan.db"
    set_west_env DB_ROLE=primary DB_REPLICA_BUCKET="$WEST_DB" \
      LITESTREAM_REPLICA_REGION=us-west-2 LITESTREAM_REPLICA_PATH="$WEST_PRIVATE_PATH" \
      DB_SEED_REPLICA_URL="s3://$follow_bucket/$follow_path?region=us-east-1"
    echo "West is now primary. Verify: curl https://kwc6vqrvy9.us-west-2.awsapprunner.com/api/health"
    echo "(expect db_role=primary). Then run hold-east before east comes back."
    ;;

  reconcile-to-east)
    # After an outage: east must start from WEST's data, because west took the
    # writes. Copy west's private replica into a FRESH prefix in east's bucket,
    # then point east at it. Nothing in east's existing life_plan.db/ is
    # deleted or overwritten, so this can be undone by pointing east back.
    stamp="$(date -u +%Y%m%d-%H%M%S)"
    dest="life_plan.db-reconciled-$stamp"
    echo "Copies s3://$WEST_DB/$WEST_PRIVATE_PATH/ -> s3://$EAST_DB/$dest/"
    echo "and redeploys east with LITESTREAM_REPLICA_PATH=$dest."
    echo "Do this ONLY while west is the writer and east is held (hold-east)."
    _confirm "RECONCILE-TO-EAST"
    aws s3 sync "s3://$WEST_DB/$WEST_PRIVATE_PATH/" "s3://$EAST_DB/$dest/" --sse aws:kms
    cfg="$(with_env "$(current_image_config "$SERVICE_ARN" us-east-1)" LITESTREAM_REPLICA_PATH="$dest")"
    img="$(aws apprunner describe-service --service-arn "$SERVICE_ARN" --region us-east-1 \
      --query 'Service.SourceConfiguration.ImageRepository.ImageIdentifier' --output text)"
    update_image "$SERVICE_ARN" us-east-1 "$img" "$cfg"
    echo "East now replicates to $dest. VERIFY east serves the reconciled data (sentinel"
    echo "check) BEFORE release-east. Then demote-west so west follows $dest."
    ;;

  demote-west)
    # Return west to read-only standby, following east's CURRENT replica path.
    east_path="$(aws apprunner describe-service --service-arn "$SERVICE_ARN" --region us-east-1 \
      --query 'Service.SourceConfiguration.ImageRepository.ImageConfiguration.RuntimeEnvironmentVariables.LITESTREAM_REPLICA_PATH' --output text)"
    [ "$east_path" = "None" ] && east_path="life_plan.db"
    echo "West becomes read-only and follows s3://$EAST_DB/$east_path/ (us-east-1)."
    echo "Any write made on west after reconcile-to-east is LOST. Confirm east is primary and serving."
    _confirm "DEMOTE-WEST"
    set_west_env DB_ROLE=standby DB_REPLICA_BUCKET="$EAST_DB" \
      LITESTREAM_REPLICA_REGION=us-east-1 LITESTREAM_REPLICA_PATH="$east_path" \
      DB_SEED_REPLICA_URL=
    echo "West is standby again. Verify /api/health shows db_role=standby."
    ;;

  release-east)
    echo "This re-attaches the primary health check so normal east-primary failover resumes."
    echo "Only run AFTER reconcile-to-east (or if no writes happened on west)."
    _confirm "RELEASE-EAST"
    echo ">>> Manual step (printed): re-put the PRIMARY record-set WITH HealthCheckId=$PRIMARY_HC."
    echo "    (Left manual on purpose — confirm east is serving the reconciled data first.)"
    ;;

  *)
    echo "unknown command: $cmd"; exit 2;;
esac
