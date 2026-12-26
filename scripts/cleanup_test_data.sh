#!/usr/bin/env bash
# cleanup_test_data.sh — delete the failover TEST objects left in the DB buckets.
#
# The write-fence and owner-record tests (2026-12-15 to 12-18) left about 1,000
# objects (~682 MiB) under three test-only prefixes. They are current versions,
# so the 60-day noncurrent lifecycle never removes them, and Object Lock
# (GOVERNANCE, 7 days) blocks deleting each one until 7 days after it was
# written: 2026-12-22 to 2026-12-25 UTC.
#
# Safe by construction:
#   - only keys under the three TEST prefixes below are considered;
#   - it refuses to run if any production path (the live replica prefix, the
#     owner record, revocations) would match;
#   - objects still under retention are skipped and reported, never forced
#     (no --bypass-governance-retention);
#   - default is a DRY RUN. Pass --delete and type DELETE-TEST-DATA to act.
#
# A delete on a versioned bucket only adds a delete marker; the data becomes a
# noncurrent version and the bucket's 60-day noncurrent lifecycle removes it.
set -euo pipefail
cd "$(dirname "$0")/.."
set -a; . ./.arn-env; set +a

TEST_PREFIXES=("life_plan.db-livetest-" "writer-fence-" "writer-owner-test/")
MODE="${1:-dry-run}"

live_prefix="$(aws apprunner describe-service --service-arn "$SERVICE_ARN" --region us-east-1 \
  --query 'Service.SourceConfiguration.ImageRepository.ImageConfiguration.RuntimeEnvironmentVariables.LITESTREAM_REPLICA_PATH' --output text)"
for p in "${TEST_PREFIXES[@]}"; do
  case "$live_prefix" in "$p"*) echo "REFUSE: the live replica path '$live_prefix' matches test prefix '$p'." >&2; exit 2 ;; esac
  case "writer-owner/owner.json revocations/" in *"$p"*) echo "REFUSE: test prefix '$p' overlaps a production key." >&2; exit 2 ;; esac
done

if [ "$MODE" = "--delete" ]; then
  read -r -p "Type EXACTLY 'DELETE-TEST-DATA' to delete expired test objects: " ans
  [ "$ans" = "DELETE-TEST-DATA" ] || { echo "aborted."; exit 1; }
fi

MODE="$MODE" LIVE="$live_prefix" python3 - "$DB_REPLICA_BUCKET" "$DB_REPLICA_BUCKET_WEST" "${TEST_PREFIXES[@]}" <<'PY'
# One process, one boto3 client per region, retention read 16 at a time, deletes in batches of 1000.
# (The first version started an AWS CLI process per object: about 10 minutes for 1,032 objects.)
import os, sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import boto3

east, west, *prefixes = sys.argv[1:]
delete = os.environ["MODE"] == "--delete"
live = os.environ["LIVE"]
now = datetime.now(timezone.utc)
done = held = failed = 0
held_until = None
for bucket, region in ((east, "us-east-1"), (west, "us-west-2")):
    s3 = boto3.client("s3", region_name=region)
    keys = []
    for pfx in prefixes:
        for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=pfx):
            keys += [o["Key"] for o in page.get("Contents", [])]
    for key in keys:
        if not any(key.startswith(p) for p in prefixes) or key.startswith(live):
            sys.exit(f"REFUSE: unexpected key {key}")

    def retain_until(key, s3=s3, bucket=bucket):
        try:
            return s3.get_object_retention(Bucket=bucket, Key=key)["Retention"]["RetainUntilDate"]
        except s3.exceptions.ClientError as e:
            if "NoSuchObjectLockConfiguration" in str(e) or "NoSuchKey" in str(e):
                return None  # no retention set on this object
            raise

    with ThreadPoolExecutor(16) as pool:
        untils = list(pool.map(retain_until, keys))
    free = []
    for key, until in zip(keys, untils):
        if until and until > now:
            held += 1
            held_until = max(held_until or until, until)
        else:
            free.append(key)
    if not delete:
        done += len(free)
        continue
    for i in range(0, len(free), 1000):
        batch = free[i : i + 1000]
        r = s3.delete_objects(Bucket=bucket, Delete={"Objects": [{"Key": k} for k in batch], "Quiet": True})
        failed += len(r.get("Errors", []))
        done += len(batch) - len(r.get("Errors", []))
verb = "deleted" if delete else "deletable now (dry run)"
print(f"{verb}: {done}   still locked: {held}" + (f" (until {held_until:%Y-%m-%d %H:%M} UTC)" if held_until else "")
      + (f"   failed: {failed}" if failed else ""))
sys.exit(1 if failed else 0)
PY
