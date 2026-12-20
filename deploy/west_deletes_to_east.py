#!/usr/bin/env python3
"""Apply west's deletes to east at fail-back (deploy/; backlog A9; design: failover/STRATEGY.md).

Problem (confirmed 2026-12-19, test U20): while west is primary, a user can delete a file that
east made. The app deletes it from west's own uploads bucket only, and west's bucket does not
replicate to east, so after fail-back the file is hidden in west but still live in east, though
the database says it is deleted. The owner's rule is that a delete is final everywhere.

`reconcile-to-east` already copies the files west CREATED. This does the matching step for the
deletes: for every key whose newest version in west's uploads bucket is a delete marker made
since west was promoted, if east still has that key live, delete it in east too.

What it never does:
  * touch a key east doesn't have, or has already deleted (nothing to do);
  * touch a key whose newest version in west is live;
  * remove a version: it adds a delete marker, so the file stays recoverable in east for east's
    own retention (60 days), the same as any other delete;
  * delete more than --max keys (default 25) in one run, which would mean something is wrong.

  --since ISO     west's promotion time (DB_PROMOTED_AT); only markers at or after it count
  --apply         make the deletes; without it, list what would happen and change nothing
  --max N         refuse if more than N keys qualify (default 25)

Needs AWS credentials and UPLOADS_BUCKET / UPLOADS_BUCKET_WEST (from .arn-env). Python 3.10.
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime, timezone

EAST, WEST = "us-east-1", "us-west-2"
DEFAULT_MAX = 25


def parse_since(text: str) -> datetime:
    """Parse DB_PROMOTED_AT ("2026-12-19T23:50:26Z" or with an offset) as an aware UTC time."""
    t = text.strip()
    if t.endswith("Z"):
        t = t[:-1] + "+00:00"
    d = datetime.fromisoformat(t)
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def west_deleted_since(markers: list[dict], since: datetime) -> set[str]:
    """Keys whose NEWEST version in west is a delete marker made at or after `since`.

    `markers` are the DeleteMarkers entries of list_object_versions (Key, LastModified,
    IsLatest). A marker that is no longer the newest version (the key was made live again)
    doesn't count.
    """
    return {m["Key"] for m in markers if m.get("IsLatest") and m["LastModified"] >= since}


def east_live(versions: list[dict], markers: list[dict]) -> set[str]:
    """Keys whose newest version in east is a live file (not hidden by a delete marker)."""
    hidden = {m["Key"] for m in markers if m.get("IsLatest")}
    return {v["Key"] for v in versions if v.get("IsLatest")} - hidden


def plan(west_markers: list[dict], east_versions: list[dict], east_markers: list[dict], since: datetime) -> list[str]:
    """The keys to delete in east: west deleted them since promotion and east still has them live."""
    return sorted(west_deleted_since(west_markers, since) & east_live(east_versions, east_markers))


def check_limit(keys: list[str], limit: int) -> None:
    if len(keys) > limit:
        raise SystemExit(
            f"{len(keys)} keys qualify, more than --max {limit}. That is more than a failover "
            "should produce; look at the list before raising the limit."
        )


def collect(s3, bucket: str) -> tuple[list[dict], list[dict]]:
    versions: list[dict] = []
    markers: list[dict] = []
    for page in s3.get_paginator("list_object_versions").paginate(Bucket=bucket):
        versions += page.get("Versions", [])
        markers += page.get("DeleteMarkers", [])
    return versions, markers


def run(s3_east, s3_west, east_bucket: str, west_bucket: str, since: datetime, apply: bool, limit: int, out=print) -> list[str]:
    """Plan, report and (with apply) delete. Returns the keys it deleted or would delete."""
    _, west_markers = collect(s3_west, west_bucket)
    east_versions, east_markers = collect(s3_east, east_bucket)
    keys = plan(west_markers, east_versions, east_markers, since)
    check_limit(keys, limit)
    out(f"deleted on west since {since.isoformat()} and still live on east: {len(keys)}")
    for k in keys:
        out(f"  {k}")
    if not apply:
        out("dry run: nothing changed.")
        return keys
    for k in keys:
        s3_east.delete_object(Bucket=east_bucket, Key=k)  # a delete marker; the version stays
    left = east_live(*collect(s3_east, east_bucket)) & set(keys)
    out(f"deleted {len(keys) - len(left)} on east; still live: {len(left)}")
    if left:
        raise SystemExit(f"{len(left)} keys are still live on east after the delete")
    return keys


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--since", required=True, help="west's promotion time (DB_PROMOTED_AT)")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--max", type=int, default=DEFAULT_MAX)
    a = ap.parse_args()
    import boto3

    east_b, west_b = os.environ.get("UPLOADS_BUCKET"), os.environ.get("UPLOADS_BUCKET_WEST")
    if not east_b or not west_b:
        sys.exit("UPLOADS_BUCKET and UPLOADS_BUCKET_WEST are not set (source .arn-env)")
    run(boto3.client("s3", region_name=EAST), boto3.client("s3", region_name=WEST), east_b, west_b,
        parse_since(a.since), a.apply, a.max)


if __name__ == "__main__":
    main()
