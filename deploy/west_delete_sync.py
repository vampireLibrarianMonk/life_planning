#!/usr/bin/env python3
"""Make deletes final in west, one week after east (deploy/; design: failover/STRATEGY.md).

Problem (2026-12-19): east's uploads bucket replicates to west, but a delete on east is not
copied, so west keeps every file the owner deleted. The owner decided a delete must be final
everywhere, with west lagging east's own scheduled deletes by one week. Container images are
out of scope (ECR keeps its own policy).

How east deletes: a delete adds a delete marker; the old version becomes "noncurrent" and a
lifecycle rule removes it N days later (60 today). Lifecycle removals are not replicated, so
west runs its own clock. This tool sets:

  1. east uploads -> west replication: DeleteMarkerReplication Enabled, so a delete made on east
     also hides the file in west (the old version is kept, recoverable, until west's rule fires);
  2. west lifecycle (uploads and DB buckets): noncurrent expiry = east's days + 7;
  3. a one-time backfill: for files ALREADY deleted on east and still live in west, add the same
     delete marker in west.

  show        what is set now and what would change (read-only)
  apply       make changes 1 and 2 (asks you to type APPLY-WEST-DELETE-SYNC); saves the before-state
  rollback    put the saved before-state back (asks you to type ROLLBACK-WEST-DELETE-SYNC)
  backfill    dry run by default. --delete adds the markers; needs --db and DELETE-WEST-COPIES.
  check       end-to-end proof on a throwaway key: upload on east, delete on east, watch west

Never touches Object Lock, container images, or any file that east still has live. Backfill
refuses a file that any live database row still points at (give it a restored copy with --db).
Needs AWS credentials and the .arn-env variables UPLOADS_BUCKET, UPLOADS_BUCKET_WEST,
DB_REPLICA_BUCKET, DB_REPLICA_BUCKET_WEST. Runs on Python 3.10.
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

LAG_DAYS = 7
EAST, WEST = "us-east-1", "us-west-2"
CHECK_PREFIX = "west-delete-sync-check/"
BACKUP_DIR = Path(os.environ.get("LP_SYNC_BACKUP", str(Path.home() / "lp_west_delete_sync_backup")))


# ---- pure logic (unit-tested) -------------------------------------------


def west_days(east_days: int) -> int:
    """West removes a deleted file's old version one week after east does."""
    return east_days + LAG_DAYS


def noncurrent_days(rules: list[dict]) -> int:
    """The noncurrent-version expiry, in days, of the one enabled rule that has it."""
    found = {
        r["NoncurrentVersionExpiration"]["NoncurrentDays"]
        for r in rules
        if r.get("Status") == "Enabled" and "NoncurrentVersionExpiration" in r
    }
    if len(found) != 1:
        raise SystemExit(f"expected exactly one noncurrent-expiry setting, found {sorted(found)}")
    return found.pop()


def with_noncurrent_days(rules: list[dict], days: int) -> list[dict]:
    """A copy of the rules with the noncurrent expiry set; every other field untouched."""
    out = copy.deepcopy(rules)
    hit = 0
    for r in out:
        if r.get("Status") == "Enabled" and "NoncurrentVersionExpiration" in r:
            r["NoncurrentVersionExpiration"]["NoncurrentDays"] = days
            hit += 1
    if hit != 1:
        raise SystemExit(f"expected to change exactly one rule, would change {hit}")
    return out


def with_delete_marker_replication(config: dict) -> dict:
    """A copy of a replication config with delete markers replicated (rules must be whole-bucket)."""
    out = copy.deepcopy(config)
    for rule in out["Rules"]:
        flt = rule.get("Filter", {})
        if flt not in ({}, {"Prefix": ""}):
            raise SystemExit(f"rule {rule.get('ID')} has a filter {flt}; delete markers need a whole-bucket rule")
        rule["DeleteMarkerReplication"] = {"Status": "Enabled"}
    return out


def plan_backfill(
    east_latest: dict[str, str], west_live: dict[str, int], live_refs: set[str]
) -> dict[str, list[str] | int]:
    """Which files in west to hide.

    east_latest maps key -> "live" or "deleted" (what east's newest version is).
    A file is hidden only if east deleted it AND no live database row points at it.
    A file east still has live, or east has never seen, is never touched.
    """
    delete, blocked = [], []
    live_on_east = not_on_east = 0
    for key in sorted(west_live):
        state = east_latest.get(key)
        if state is None:
            not_on_east += 1
        elif state == "live":
            live_on_east += 1
        elif key in live_refs:
            blocked.append(key)
        else:
            delete.append(key)
    return {"delete": delete, "blocked": blocked, "live_on_east": live_on_east, "not_on_east": not_on_east}


def live_references(db_path: str, keys: list[str]) -> set[str]:
    """Which of `keys` a live row in the database still points at.

    Looks in every text column of every table. Soft-deleted gallery rows keep their
    storage_key on purpose, so they don't count.
    """
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    found: set[str] = set()
    for (table,) in con.execute("select name from sqlite_master where type='table' and name not like 'sqlite_%'"):
        cols = [r[1] for r in con.execute(f'pragma table_info("{table}")') if "CHAR" in (r[2] or "").upper() or "TEXT" in (r[2] or "").upper()]
        extra = " AND deleted_at IS NULL" if table == "profile_media" else ""
        for col in cols:
            for key in keys:
                if key in found:
                    continue
                if con.execute(f'select 1 from "{table}" where "{col}" = ?{extra} limit 1', (key,)).fetchone():
                    found.add(key)
    con.close()
    return found


def confirm(expected: str, stream=None) -> bool:
    """True only if the next line typed is exactly `expected`."""
    line = (stream or sys.stdin).readline()
    return line.strip() == expected


# ---- AWS ----------------------------------------------------------------


def env(name: str) -> str:
    v = os.environ.get(name)
    if not v:
        raise SystemExit(f"{name} is not set (source .arn-env first)")
    return v


def clients():
    import boto3

    return boto3.client("s3", region_name=EAST), boto3.client("s3", region_name=WEST)


def buckets() -> dict[str, str]:
    return {
        "east_up": env("UPLOADS_BUCKET"),
        "west_up": env("UPLOADS_BUCKET_WEST"),
        "east_db": env("DB_REPLICA_BUCKET"),
        "west_db": env("DB_REPLICA_BUCKET_WEST"),
    }


def get_lifecycle(s3, bucket: str) -> dict:
    return s3.get_bucket_lifecycle_configuration(Bucket=bucket)


def put_lifecycle(s3, bucket: str, current: dict, rules: list[dict]) -> None:
    kw = {"Bucket": bucket, "LifecycleConfiguration": {"Rules": rules}}
    if current.get("TransitionDefaultMinimumObjectSize"):
        kw["TransitionDefaultMinimumObjectSize"] = current["TransitionDefaultMinimumObjectSize"]
    s3.put_bucket_lifecycle_configuration(**kw)


def owner_record(s3_west, west_db: str) -> dict:
    return json.loads(s3_west.get_object(Bucket=west_db, Key="writer-owner/owner.json")["Body"].read())


def east_latest_state(s3_east, bucket: str) -> dict[str, str]:
    state: dict[str, str] = {}
    for page in s3_east.get_paginator("list_object_versions").paginate(Bucket=bucket):
        for v in page.get("Versions", []):
            if v["IsLatest"]:
                state[v["Key"]] = "live"
        for m in page.get("DeleteMarkers", []):
            if m["IsLatest"]:
                state[m["Key"]] = "deleted"
    return state


def live_keys(s3, bucket: str) -> dict[str, int]:
    out: dict[str, int] = {}
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket):
        for c in page.get("Contents", []):
            out[c["Key"]] = c["Size"]
    return out


# ---- commands -----------------------------------------------------------


def describe(s3e, s3w, b) -> dict:
    repl = s3e.get_bucket_replication(Bucket=b["east_up"])["ReplicationConfiguration"]
    lc = {n: get_lifecycle(s3e if n.startswith("east") else s3w, b[n]) for n in b}
    return {"replication": repl, "lifecycle": lc}


def cmd_show(a):
    s3e, s3w = clients()
    b = buckets()
    d = describe(s3e, s3w, b)
    marker = {r["ID"]: r["DeleteMarkerReplication"]["Status"] for r in d["replication"]["Rules"]}
    print(f"east uploads -> west, delete markers replicated: {marker}")
    for kind in ("up", "db"):
        e, w = noncurrent_days(d["lifecycle"][f"east_{kind}"]["Rules"]), noncurrent_days(d["lifecycle"][f"west_{kind}"]["Rules"])
        print(f"{kind:>2} buckets: east removes old versions after {e} d, west after {w} d  (target for west: {west_days(e)} d)  {'ok' if w == west_days(e) else 'CHANGE'}")
    if a.cmd == "show":
        print("\nA file deleted on east at time T is removed from east at T+east days and from west one week later.")


def cmd_apply(a):
    s3e, s3w = clients()
    b = buckets()
    d = describe(s3e, s3w, b)
    BACKUP_DIR.mkdir(mode=0o700, exist_ok=True)
    plan = {}
    for kind in ("up", "db"):
        target = west_days(noncurrent_days(d["lifecycle"][f"east_{kind}"]["Rules"]))
        plan[f"west_{kind}"] = with_noncurrent_days(d["lifecycle"][f"west_{kind}"]["Rules"], target)
    new_repl = with_delete_marker_replication(d["replication"])
    cmd_show(a)
    print("\nNothing is deleted by this step. Files deleted on east from now on are hidden in west too,")
    print("and recoverable there until west's rule removes them.")
    print("Type APPLY-WEST-DELETE-SYNC to continue:")
    if not confirm("APPLY-WEST-DELETE-SYNC"):
        raise SystemExit("not confirmed; nothing changed")
    (BACKUP_DIR / "before.json").write_text(json.dumps(d, indent=1, default=str))
    os.chmod(BACKUP_DIR / "before.json", 0o600)
    s3e.put_bucket_replication(Bucket=b["east_up"], ReplicationConfiguration=new_repl)
    for name, rules in plan.items():
        put_lifecycle(s3w, b[name], d["lifecycle"][name], rules)
    print(f"saved before-state: {BACKUP_DIR / 'before.json'}")
    cmd_show(a)


def cmd_rollback(a):
    s3e, s3w = clients()
    b = buckets()
    before = json.loads((BACKUP_DIR / "before.json").read_text())
    print(f"Restore the replication rule and west's two lifecycle rules from {BACKUP_DIR / 'before.json'}.")
    print("Type ROLLBACK-WEST-DELETE-SYNC to continue:")
    if not confirm("ROLLBACK-WEST-DELETE-SYNC"):
        raise SystemExit("not confirmed; nothing changed")
    s3e.put_bucket_replication(Bucket=b["east_up"], ReplicationConfiguration=before["replication"])
    for name in ("west_up", "west_db"):
        cur = get_lifecycle(s3w, b[name])
        put_lifecycle(s3w, b[name], cur, before["lifecycle"][name]["Rules"])
    cmd_show(a)


def cmd_backfill(a):
    s3e, s3w = clients()
    b = buckets()
    owner = owner_record(s3w, b["west_db"])
    if owner.get("owner") != "E":
        raise SystemExit(f"owner record is {owner.get('owner')}, not E: not during a failover")
    east_state = east_latest_state(s3e, b["east_up"])
    west = live_keys(s3w, b["west_up"])
    candidates = [k for k in west if east_state.get(k) == "deleted"]
    refs = live_references(a.db, candidates) if a.db else set()
    plan = plan_backfill(east_state, west, refs)
    mib = sum(west[k] for k in plan["delete"]) / 1048576
    print(f"west holds {len(west)} files: {plan['live_on_east']} live on east (untouched), {plan['not_on_east']} unknown to east (untouched),")
    print(f"  {len(plan['delete'])} deleted on east -> would be hidden in west ({mib:.1f} MiB), {len(plan['blocked'])} blocked by a live row")
    for k in plan["blocked"]:
        print(f"  BLOCKED (a live row points at it): {k}")
    if not a.delete:
        print("dry run: nothing changed. Re-run with --db RESTORED.db --delete to apply.")
        return
    if not a.db:
        raise SystemExit("--delete needs --db (a restored copy of east's database) to check live references")
    if plan["blocked"]:
        raise SystemExit("some files are still referenced; fix that first")
    BACKUP_DIR.mkdir(mode=0o700, exist_ok=True)
    (BACKUP_DIR / "backfill_keys.json").write_text(json.dumps(plan["delete"], indent=1))
    os.chmod(BACKUP_DIR / "backfill_keys.json", 0o600)
    print(f"key list saved: {BACKUP_DIR / 'backfill_keys.json'}\nType DELETE-WEST-COPIES to continue:")
    if not confirm("DELETE-WEST-COPIES"):
        raise SystemExit("not confirmed; nothing changed")
    for k in plan["delete"]:
        s3w.delete_object(Bucket=b["west_up"], Key=k)  # a delete marker: the version stays recoverable
    after = live_keys(s3w, b["west_up"])
    left = [k for k in plan["delete"] if k in after]
    print(f"hid {len(plan['delete']) - len(left)} files in west; still visible: {len(left)}")
    sys.exit(1 if left else 0)


def _wait(fn, seconds: int, what: str) -> bool:
    end = time.time() + seconds
    while time.time() < end:
        if fn():
            return True
        time.sleep(5)
    print(f"timed out waiting for {what}")
    return False


def cmd_check(a):
    s3e, s3w = clients()
    b = buckets()
    for bucket, s3 in ((b["east_up"], s3e), (b["west_up"], s3w)):
        try:
            s3.get_object_lock_configuration(Bucket=bucket)
            raise SystemExit(f"{bucket} has Object Lock; this check removes versions and won't run there")
        except SystemExit:
            raise
        except Exception:  # noqa: BLE001 - no lock configured is the normal case
            pass
    key = f"{CHECK_PREFIX}{int(time.time())}.txt"
    print(f"Writes and then permanently removes one tiny test key in both uploads buckets: {key}\nType RUN-CHECK to continue:")
    if not confirm("RUN-CHECK"):
        raise SystemExit("not confirmed; nothing changed")
    ok = False
    try:
        s3e.put_object(Bucket=b["east_up"], Key=key, Body=b"west-delete-sync check")
        present = _wait(lambda: key in live_keys_prefix(s3w, b["west_up"]), 180, "the copy to appear in west")
        print(f"1. uploaded on east, copy appears in west: {present}")
        s3e.delete_object(Bucket=b["east_up"], Key=key)
        hidden = _wait(lambda: key not in live_keys_prefix(s3w, b["west_up"]), 180, "the delete to reach west")
        versions = s3w.list_object_versions(Bucket=b["west_up"], Prefix=key)
        kept = [v for v in versions.get("Versions", []) if v["Key"] == key]
        print(f"2. deleted on east, hidden in west: {hidden}; old version kept in west (recoverable): {bool(kept)}")
        ok = present and hidden and bool(kept)
    finally:
        for bucket, s3 in ((b["east_up"], s3e), (b["west_up"], s3w)):
            r = s3.list_object_versions(Bucket=bucket, Prefix=CHECK_PREFIX)
            for v in r.get("Versions", []) + r.get("DeleteMarkers", []):
                s3.delete_object(Bucket=bucket, Key=v["Key"], VersionId=v["VersionId"])
        print("3. test key removed from both buckets")
    print("PASS" if ok else "FAIL")
    sys.exit(0 if ok else 1)


def live_keys_prefix(s3, bucket: str) -> dict[str, int]:
    out = {}
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=CHECK_PREFIX):
        for c in page.get("Contents", []):
            out[c["Key"]] = c["Size"]
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["show", "apply", "rollback", "backfill", "check"])
    ap.add_argument("--db", help="a restored copy of east's database (backfill)")
    ap.add_argument("--delete", action="store_true", help="backfill: actually add the delete markers")
    a = ap.parse_args()
    {"show": cmd_show, "apply": cmd_apply, "rollback": cmd_rollback, "backfill": cmd_backfill, "check": cmd_check}[a.cmd](a)


if __name__ == "__main__":
    main()
