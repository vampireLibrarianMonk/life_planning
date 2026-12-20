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
#   ./deploy/failover_control.sh status            # DNS, health, roles, digests, replica paths
#   ./deploy/failover_control.sh enable-owner-record # one-time: turn on the writer owner record in both regions
#   ./deploy/failover_control.sh owner             # show the owner record
#   ./deploy/failover_control.sh enable-email-events-west # one-time: SES events from us-west-2 too, long retries, topic allow list
#   ./deploy/failover_control.sh standby-west      # one-time cutover: west becomes a read-only follower of east
#   ./deploy/failover_control.sh hold-east         # east fails its health check and becomes read-only (traffic -> west)
#   ./deploy/failover_control.sh promote-west      # west becomes the writer, on a NEW private prefix
#                                                  #   (SEED_FROM_WEST_COPY=1: seed from west's own replicated copy)
#   ./deploy/failover_control.sh freeze-west       # west becomes read-only (follows its own prefix) so its data stops changing
#   ./deploy/failover_control.sh reconcile-to-east # copy west's DB (to a NEW prefix) and uploads to east; east follows it read-only
#   ./deploy/failover_control.sh release-east      # east becomes the writer and passes its health check (traffic -> east)
#   ./deploy/failover_control.sh demote-west       # west follows east again
#
# ORDER
#   Failover:  hold-east -> promote-west
#   Fail-back: freeze-west -> reconcile-to-east -> (verify) -> release-east -> demote-west
#
# WRITE FENCE (2026-12-15): every writer container claims a generation in
# <replica prefix>/writer-generation.json BEFORE restoring; an older writer
# refuses commits (503) once a newer one has claimed. That makes in-place
# restarts and deploys of a writer safe. The role-change ordering below is kept
# anyway: it also bounds the read-only window and never relies on timing.
#
# WHY EVERY STEP IS A ROLE CHANGE (learned in the 2026-12-15 drill)
# App Runner keeps the OLD container serving for ~1.5 min (and alive for several
# more) while the NEW one starts. If both are writers on the same replica, the
# new one restores a snapshot and misses the old one's later writes, and both
# write the same transaction numbers. So no step here restarts a writer into a
# writer: every restart is standby->primary or primary->standby, and a standby
# never writes. freeze-west exists so west's data is final before the copy;
# without it, writes that reach west after the copy are lost (38 were, in the drill).
#
# The site is read-only from freeze-west until release-east finishes
# (two App Runner updates plus the copy; roughly 10 to 15 minutes).
#
# Holding east uses HEALTH_FORCE_FAIL=1 (east's /api/health returns 503) plus
# DB_ROLE=standby. Route 53's east health check targets east's OWN App Runner
# hostname (changed 2026-12-15); it used to target the public domain, so once
# traffic moved to west it measured west and sent traffic back to east.
# A real outage needs no hold: start at promote-west, and run hold-east before
# east comes back.
#
# Mutating subcommands require a typed confirmation. All resource IDs come from
# .arn-env.
set -euo pipefail
cd "$(dirname "$0")/.."
set -a; . ./.arn-env; set +a

PRIMARY_HC="5a717b94-b385-4f16-9ce4-edf9ab1e49f1"
EAST_DB="${DB_REPLICA_BUCKET:?}"
WEST_DB="${DB_REPLICA_BUCKET_WEST:?}"
SITE="https://life-planning.my-deployment.com"

# shellcheck source=deploy/lib_apprunner.sh
. "$(dirname "$0")/lib_apprunner.sh"

_confirm() {
  read -r -p "Type EXACTLY '$1' to proceed: " ans
  [[ "$ans" == "$1" ]] || { echo "aborted."; exit 1; }
}

# Owner record (app/backend/writerowner.py), kept in west's DB bucket so it
# survives the loss of east's region. Written BEFORE the role change it announces.
# Needs python3 with boto3 (the operator's own).
owner_cmd() { WRITER_RECORD_BUCKET="$WEST_DB" WRITER_RECORD_REGION=us-west-2 AWS_REGION=us-east-1 \
  python3 "$(dirname "$0")/../app/backend/writerowner.py" "$@"; }
owner_set() {  # owner_set E|W|N BUCKET PREFIX REGION
  owner_cmd set --owner "$1" --bucket "$2" --prefix "$3" --region "$4"
}
owner_now() {  # prints E, W, N or NONE
  owner_cmd show 2>/dev/null | python3 -c "import sys,json;print((json.load(sys.stdin) or {}).get('owner','NONE'))" 2>/dev/null || echo NONE
}
owner_enabled() { [ "$(west_env WRITER_RECORD_BUCKET)" != "None" ]; }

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

  owner)
    owner_cmd show
    ;;

  enable-owner-record)
    # Turn on the writer owner record. West first (it is a standby, so this is
    # inert there), then east, whose boot gate creates the record (owner=E,
    # version 1, its own data location). Run only with an image that has
    # writerowner.py on both regions.
    echo "Sets WRITER_RECORD_BUCKET=$WEST_DB, WRITER_RECORD_REGION=us-west-2 and WRITER_ID on both"
    echo "services. Each redeploys once. East then creates the record at boot."
    _confirm "ENABLE-OWNER-RECORD"
    set_west_env WRITER_RECORD_BUCKET="$WEST_DB" WRITER_RECORD_REGION=us-west-2 WRITER_ID=W
    set_east_env WRITER_RECORD_BUCKET="$WEST_DB" WRITER_RECORD_REGION=us-west-2 WRITER_ID=E
    owner_cmd show
    ;;

  enable-email-events-west)
    # One-time (2026-12-18, Drill C follow-up). Mail sent from a promoted west
    # had no delivery status: only us-east-1's SES configuration set published
    # events. This creates the same topic in us-west-2, points west's
    # configuration set at it, subscribes both topics to the public endpoint with
    # the longest retry window HTTPS allows (so events that land during a
    # read-only fail-back are retried until a writer answers), and sets
    # EMAIL_EVENTS_TOPIC_ARNS on both services so only these topics are accepted.
    ACCT=$(aws sts get-caller-identity --query Account --output text)
    TOPIC_E="arn:aws:sns:us-east-1:$ACCT:life-planning-email-events"
    TOPIC_W="arn:aws:sns:us-west-2:$ACCT:life-planning-email-events"
    ENDPOINT="$SITE/api/email/events"
    echo "Creates $TOPIC_W (if missing), an SES event destination on west's configuration set,"
    echo "an HTTPS subscription to $ENDPOINT, long retry policies on both subscriptions,"
    echo "and EMAIL_EVENTS_TOPIC_ARNS on both services (each redeploys once)."
    _confirm "ENABLE-EMAIL-EVENTS-WEST"
    aws sns create-topic --region us-west-2 --name life-planning-email-events \
      --tags Key=project,Value=life-planning --query TopicArn --output text
    aws sns set-topic-attributes --region us-west-2 --topic-arn "$TOPIC_W" --attribute-name Policy \
      --attribute-value "{\"Version\":\"2012-10-17\",\"Statement\":[{\"Sid\":\"AllowSESToPublish\",\"Effect\":\"Allow\",\"Principal\":{\"Service\":\"ses.amazonaws.com\"},\"Action\":\"sns:Publish\",\"Resource\":\"$TOPIC_W\",\"Condition\":{\"StringEquals\":{\"AWS:SourceArn\":\"arn:aws:ses:us-west-2:$ACCT:configuration-set/life-planning\",\"AWS:SourceAccount\":\"$ACCT\"}}}]}"
    if ! aws sesv2 get-configuration-set-event-destinations --region us-west-2 --configuration-set-name life-planning \
         --query "EventDestinations[?Name=='sns-email-events'].Name" --output text | grep -q sns-email-events; then
      aws sesv2 create-configuration-set-event-destination --region us-west-2 --configuration-set-name life-planning \
        --event-destination-name sns-email-events \
        --event-destination "{\"Enabled\":true,\"MatchingEventTypes\":[\"BOUNCE\",\"COMPLAINT\",\"DELIVERY\",\"SEND\"],\"SnsDestination\":{\"TopicArn\":\"$TOPIC_W\"}}"
    fi
    if ! aws sns list-subscriptions-by-topic --region us-west-2 --topic-arn "$TOPIC_W" \
         --query "Subscriptions[?Endpoint=='$ENDPOINT'].SubscriptionArn" --output text | grep -q .; then
      aws sns subscribe --region us-west-2 --topic-arn "$TOPIC_W" --protocol https --notification-endpoint "$ENDPOINT" \
        --query SubscriptionArn --output text
    fi
    # Long retries: SNS retries HTTPS only on 5xx/429, for at most 3,600 s in total.
    # 3 immediate + 2 at 1 s + 10 backing off 1..60 s + 56 at 60 s ~= 3,580 s.
    POLICY='{"healthyRetryPolicy":{"minDelayTarget":1,"maxDelayTarget":60,"numRetries":71,"numNoDelayRetries":3,"numMinDelayRetries":2,"numMaxDelayRetries":56,"backoffFunction":"exponential"}}'
    for reg in us-east-1 us-west-2; do
      topic="arn:aws:sns:$reg:$ACCT:life-planning-email-events"
      for sub in $(aws sns list-subscriptions-by-topic --region "$reg" --topic-arn "$topic" \
           --query "Subscriptions[?Endpoint=='$ENDPOINT' && SubscriptionArn!='PendingConfirmation'].SubscriptionArn" --output text); do
        aws sns set-subscription-attributes --region "$reg" --subscription-arn "$sub" \
          --attribute-name DeliveryPolicy --attribute-value "$POLICY" && echo "retry policy set: $sub"
      done
    done
    set_east_env EMAIL_EVENTS_TOPIC_ARNS="$TOPIC_E,$TOPIC_W"
    set_west_env EMAIL_EVENTS_TOPIC_ARNS="$TOPIC_E,$TOPIC_W"
    echo "If west's subscription showed PendingConfirmation, it confirms itself when SNS"
    echo "reaches the endpoint; re-run this command afterwards to set its retry policy."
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
    # With the owner record, a healthy east is not a blocker for a real outage:
    # east fences itself within the lease. We still refuse while east is serving.
    if [ "$(east_env HEALTH_FORCE_FAIL)" != "1" ] && curl -s -m 8 "$SITE/api/health" | grep -q '"region":"us-east-1"'; then
      echo "east is healthy and serving. Run hold-east first (or confirm east is really down)." >&2
      exit 2
    fi
    echo "This makes us-west-2 the WRITER."
    echo "West seeds from the replica it was following, then replicates ONLY to a"
    echo "new private prefix in s3://$WEST_DB/ (never east's history)."
    _confirm "PROMOTE-WEST"
    follow_bucket="$(west_env DB_REPLICA_BUCKET)"; follow_path="$(west_env LITESTREAM_REPLICA_PATH)"
    [ "$follow_path" = "None" ] && follow_path="life_plan.db"
    # A NEW private prefix every time. Reusing one prefix across promotions
    # made the 2026-12-15 promotion find the previous drill's data there, skip
    # seeding, and start from a day-old database.
    promoted_at="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
    private="life_plan.db-west-$(date -u +%Y%m%d-%H%M%S)"
    # Where to seed from. Normally east's bucket (west was following it). If
    # east's REGION is down that read fails, so SEED_FROM_WEST_COPY=1 seeds from
    # the S3-replicated copy of east's replica in west's own bucket instead. That
    # copy lags east by the replication delay, so recent writes may be missing.
    if [ "${SEED_FROM_WEST_COPY:-0}" = "1" ]; then
      seed_url="s3://$WEST_DB/$follow_path?region=us-west-2"
      echo "Seeding from west's replicated copy: $seed_url (may lag east)."
    else
      seed_url="s3://$follow_bucket/$follow_path?region=us-east-1"
    fi
    # Owner record FIRST, then the deploy: from this moment a returning east
    # boots as a follower and a running east refuses commits. (Order matters; the
    # model in deploy/design/owner_model.py fails if it is reversed.)
    if owner_enabled; then
      owner_set W "$WEST_DB" "$private" us-west-2
    fi
    set_west_env DB_ROLE=primary DB_REPLICA_BUCKET="$WEST_DB" \
      LITESTREAM_REPLICA_REGION=us-west-2 LITESTREAM_REPLICA_PATH="$private" \
      DB_SEED_REPLICA_URL="$seed_url" \
      DB_PROMOTED_AT="$promoted_at"
    echo "West is now primary. Verify: $SITE/api/health shows us-west-2 primary."
    ;;

  freeze-west)
    # Make west read-only WITHOUT losing anything: west becomes a standby that
    # follows its OWN private prefix. The old (writer) container keeps serving
    # during App Runner's switch; its writes land in that prefix and the new
    # standby applies them. After this, west's data cannot change.
    [ "$(west_env DB_ROLE)" = "primary" ] || { echo "west is not primary; nothing to freeze." >&2; exit 2; }
    if [ "$(east_env HEALTH_FORCE_FAIL)" != "1" ] && ! { owner_enabled && [ "$(owner_now)" = "W" ]; }; then
      echo "east is neither held nor demoted by the owner record; run hold-east first." >&2; exit 2
    fi
    private="$(west_env LITESTREAM_REPLICA_PATH)"
    echo "West becomes READ-ONLY, following s3://$WEST_DB/$private/. The site is"
    echo "read-only from now until release-east finishes."
    _confirm "FREEZE-WEST"
    if owner_enabled; then
      owner_set N "$WEST_DB" "$private" us-west-2   # nobody owns writes until release-east
    fi
    set_west_env DB_ROLE=standby DB_REPLICA_BUCKET="$WEST_DB" \
      LITESTREAM_REPLICA_REGION=us-west-2 LITESTREAM_REPLICA_PATH="$private" DB_SEED_REPLICA_URL=
    echo "Next: reconcile-to-east."
    ;;

  reconcile-to-east)
    # East must start from WEST's data. Copy west's (frozen) private replica to
    # a FRESH prefix in east's bucket, plus uploads west created, and point east
    # at it as a READ-ONLY standby so it can be verified. Nothing in any
    # existing prefix is deleted or overwritten.
    # East must not be able to write during the copy: either held, or the owner
    # record says nobody owns writes (freeze-west wrote N), which makes any east
    # container a read-only follower with a failing health check.
    if [ "$(east_env HEALTH_FORCE_FAIL)" != "1" ] && ! { owner_enabled && [ "$(owner_now)" = "N" ]; }; then
      echo "east is not held and the owner record is not N; run hold-east (or freeze-west) first." >&2; exit 2
    fi
    [ "$(west_env DB_ROLE)" = "standby" ] && [ "$(west_env DB_REPLICA_BUCKET)" = "$WEST_DB" ] || {
      echo "west is not frozen (must be a standby on its own bucket). Run freeze-west first." >&2; exit 2; }
    src="$(west_env LITESTREAM_REPLICA_PATH)"
    stamp="$(date -u +%Y%m%d-%H%M%S)"
    dest="life_plan.db-reconciled-$stamp"
    echo "Copies s3://$WEST_DB/$src/ -> s3://$EAST_DB/$dest/ (plus uploads west created),"
    echo "then points east at it as a read-only standby, still held."
    _confirm "RECONCILE-TO-EAST"
    # The replaced writer container can stay alive for minutes; wait until the
    # prefix has had no new object for 60 s before copying.
    while :; do
      newest="$(aws s3api list-objects-v2 --region us-west-2 --bucket "$WEST_DB" --prefix "$src/" \
        --query 'max_by(Contents,&LastModified).LastModified' --output text)"
      age=$(( $(date -u +%s) - $(date -u -d "$newest" +%s) ))
      [ "$age" -ge 60 ] && break
      echo "  west prefix changed ${age}s ago; waiting for it to be quiet for 60s..."; sleep 15
    done
    aws s3 sync "s3://$WEST_DB/$src/" "s3://$EAST_DB/$dest/" \
      --sse aws:kms --source-region us-west-2 --region us-east-1 --only-show-errors
    # Anything that appeared during the copy? A replaced writer container can
    # stay alive for minutes and run a scheduled Litestream COMPACTION: a file in
    # level 0001+ that only repackages transactions the copy already holds. That
    # is harmless (2026-12-19 drill: a level-2 file 3 min after the last write
    # aborted a correct fail-back). New WRITES appear in level 0000, or as a
    # transaction id beyond what the copy holds; those still abort.
    late_keys="$(aws s3 sync --dryrun "s3://$WEST_DB/$src/" "s3://$EAST_DB/$dest/" \
      --source-region us-west-2 --region us-east-1 | sed -n "s#.*s3://$WEST_DB/$src/\([^ ]*\) to .*#\1#p")"
    if [ -n "$late_keys" ]; then
      max_copied="$(aws s3api list-objects-v2 --region us-east-1 --bucket "$EAST_DB" --prefix "$dest/0000/" \
        --query 'Contents[].Key' --output text | tr '\t' '\n' | sed -n 's#.*/[0-9a-f]*-\([0-9a-f]*\)\.ltx$#\1#p' | sort | tail -1)"
      if ! verdict="$(LATE="$late_keys" MAXC="$max_copied" python3 -c '
import os, re
maxc = int(os.environ["MAXC"] or "0", 16)
bad = []
for k in os.environ["LATE"].split():
    m = re.match(r"(\d{4})/([0-9a-f]+)-([0-9a-f]+)\.ltx$", k)
    if not m or m.group(1) == "0000" or int(m.group(3), 16) > maxc:
        bad.append(k)
print(" ".join(bad))
')"; then
        echo "ABORT: could not classify late objects." >&2; exit 3
      fi
      if [ -n "$verdict" ]; then
        echo "ABORT: west's prefix got new data during the copy: $verdict. Is west really frozen?" >&2; exit 3
      fi
      echo "  ignored compaction file(s) written during the copy (no new transactions): $late_keys"
    fi
    # Uploads made on west while it was primary live in west's uploads bucket,
    # which does NOT replicate back to east. Copy only objects west created
    # itself (no ReplicationStatus) since promotion; a blanket sync would
    # resurrect files deleted on east.
    east_up="$(east_env UPLOADS_BUCKET)"; west_up="$(west_env UPLOADS_BUCKET)"
    since="$(west_env DB_PROMOTED_AT)"
    if [ "$since" = "None" ] || [ -z "$since" ]; then
      echo "WARNING: west has no DB_PROMOTED_AT; NOT copying uploads. Check west's uploads bucket by hand." >&2
    else
      n=0
      while IFS=$'\t' read -r key _; do
        [ -n "$key" ] && [ "$key" != "None" ] || continue
        rs="$(aws s3api head-object --region us-west-2 --bucket "$west_up" --key "$key" --query ReplicationStatus --output text)"
        [ "$rs" = "None" ] || continue
        aws s3 cp "s3://$west_up/$key" "s3://$east_up/$key" --sse aws:kms \
          --source-region us-west-2 --region us-east-1 --only-show-errors
        n=$((n + 1))
      done < <(aws s3api list-objects-v2 --region us-west-2 --bucket "$west_up" \
        --query "Contents[?LastModified>='$since'].[Key,LastModified]" --output text)
      echo "Copied $n upload(s) created on west since $since."
      # The matching step for deletes (backlog A9): a file east made that a user deleted
      # while west was primary is hidden in west but still live in east. Delete it in east
      # too, so a delete is final everywhere. It adds delete markers (recoverable), refuses
      # more than 25 keys, and a failure here must not stop a fail-back, so it only warns.
      if ! python3 "$(dirname "$0")/west_deletes_to_east.py" --since "$since" --apply; then
        echo "WARNING: could not apply west's deletes to east. After the fail-back, run:" >&2
        echo "  python3 deploy/west_deletes_to_east.py --since '$since'   (dry run), then add --apply" >&2
      fi
    fi
    set_east_env HEALTH_FORCE_FAIL=1 DB_ROLE=standby LITESTREAM_REPLICA_REGION=us-east-1 \
      LITESTREAM_REPLICA_PATH="$dest"
    echo "East follows $dest read-only and is still held."
    echo "VERIFY east's data (restore check in PHASE2_FAILOVER.md), then release-east."
    ;;

  release-east)
    # East becomes the writer (standby -> primary: safe, the old container is
    # read-only) and passes its health check, so traffic returns to east.
    [ "$(east_env DB_ROLE)" = "standby" ] || { echo "east is not a held standby; nothing to release." >&2; exit 2; }
    if [ "$(west_env DB_ROLE)" = "primary" ] && [ "${RELEASE_WITH_WEST_PRIMARY:-0}" != "1" ]; then
      echo "west is still a WRITER. Releasing east now would make two writers." >&2
      echo "Run freeze-west and reconcile-to-east first. If west took NO writes" >&2
      echo "(aborted failover), re-run with RELEASE_WITH_WEST_PRIMARY=1 and then demote-west." >&2
      exit 2
    fi
    echo "East becomes the writer on $(east_env LITESTREAM_REPLICA_PATH) and passes its health"
    echo "check; traffic returns to east within ~2 minutes. Then run demote-west."
    _confirm "RELEASE-EAST"
    if owner_enabled; then
      east_prefix="$(east_env LITESTREAM_REPLICA_PATH)"; [ "$east_prefix" = "None" ] && east_prefix="life_plan.db"
      # Normally the record is N here (freeze-west). An ABORTED failover, where
      # west was promoted but took no writes, leaves it at W; that path is
      # allowed only together with RELEASE_WITH_WEST_PRIMARY=1, the same explicit
      # override the role check above asks for. (Found in the 2026-12-19 docs
      # review: with the record on, an aborted failover could not be undone.)
      own="$(owner_now)"
      if [ "$own" != "N" ] && ! { [ "$own" = "W" ] && [ "${RELEASE_WITH_WEST_PRIMARY:-0}" = "1" ]; }; then
        echo "owner record is $own, not N (nobody). Run freeze-west first, or for an aborted" >&2
        echo "failover in which west took NO writes, re-run with RELEASE_WITH_WEST_PRIMARY=1." >&2
        exit 2
      fi
      owner_set E "$EAST_DB" "$east_prefix" us-east-1   # the all-clear
    fi
    set_east_env HEALTH_FORCE_FAIL= DB_ROLE= LITESTREAM_REPLICA_REGION=
    wait_for_site "us-east-1 primary"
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
