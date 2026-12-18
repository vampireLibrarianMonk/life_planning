#!/bin/sh
# Container entrypoint.
#
# Two roles, chosen by DB_ROLE (default: primary):
#
#   primary  Restore the SQLite DB from S3 (if a replica exists), then run the
#            app under `litestream replicate` so every change streams back to
#            S3. This is the previous behavior, unchanged, plus an integrity
#            check on the restored file.
#
#   standby  The read-only region. It restores the PRIMARY's replica, checks
#            it, then keeps it current with `litestream restore -f` (follow
#            mode) in the background and serves the app READ-ONLY. It never
#            runs `litestream replicate`, so it never writes into the replica
#            the primary owns. Promotion is a redeploy with DB_ROLE=primary and
#            a region-private LITESTREAM_REPLICA_PATH (see deploy/failover_control.sh).
#
# In local mode (no DB_REPLICA_BUCKET) the app runs directly, so the same image
# works on a laptop.
set -e

DB_PATH=/app/backend/life_plan.db
# Region of the replica bucket. Defaults to this region; a standby sets it to the
# primary's region because it follows the PRIMARY's bucket across regions.
LITESTREAM_REPLICA_REGION="${LITESTREAM_REPLICA_REGION:-$AWS_REGION}"
export LITESTREAM_REPLICA_REGION
ROLE="${DB_ROLE:-primary}"
FOLLOW_INTERVAL="${DB_FOLLOW_INTERVAL:-2s}"

case "$ROLE" in
  primary|standby) ;;
  *) echo "[entrypoint] FATAL: invalid DB_ROLE='$ROLE' (expected primary|standby)"; exit 64 ;;
esac

if [ -z "$DB_REPLICA_BUCKET" ]; then
  echo "[entrypoint] no DB_REPLICA_BUCKET — running app directly (local mode, role=$ROLE)"
  exec uvicorn main:app --host 0.0.0.0 --port 8000
fi

# Writer owner record (writerowner.py): before restoring ANYTHING, ask who owns
# writes. If this region is not the owner (for example east returning after west
# was promoted), boot as a read-only follower of the owner's data instead. The
# gate prints `export` lines that change DB_ROLE and the replica location; if the
# record can't be read it waits, then fails, and never guesses "I am primary".
if [ "$ROLE" = "primary" ] && [ -n "${WRITER_RECORD_BUCKET:-}" ] && [ "${WRITER_OWNER:-1}" != "0" ]; then
  GATE_OUT="$(python -m writerowner gate)" || { echo "[entrypoint] FATAL: owner gate refused to start a writer"; exit 77; }
  eval "$GATE_OUT"
  ROLE="${DB_ROLE:-primary}"
  LITESTREAM_REPLICA_REGION="${LITESTREAM_REPLICA_REGION:-$AWS_REGION}"
  export LITESTREAM_REPLICA_REGION
fi

# A restore that is incomplete or interrupted must not be served. Verify the
# file with SQLite itself and fail the container (so App Runner rolls back and
# the deploy shows as failed) instead of booting on a bad database.
verify_db() {
  python - "$DB_PATH" <<'PY'
import sqlite3, sys
try:
    con = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True)
    result = con.execute("PRAGMA integrity_check").fetchone()[0]
    con.execute('PRAGMA table_info("users")').fetchall()
except Exception as exc:  # noqa: BLE001 - any failure means "do not serve this file"
    print(f"[entrypoint] integrity check raised: {exc}")
    sys.exit(1)
if result != "ok":
    print(f"[entrypoint] integrity check failed: {result[:200]}")
    sys.exit(1)
PY
}

restore_once() {
  # -if-replica-exists: no error on the very first boot (empty bucket).
  litestream restore -if-replica-exists -integrity-check quick \
    -config /app/backend/litestream.yml "$DB_PATH"
}

echo "[entrypoint] role=$ROLE replica bucket=$DB_REPLICA_BUCKET path=${LITESTREAM_REPLICA_PATH:-life_plan.db}"

# Write fence, writers only: claim the next writer generation BEFORE restoring.
# Any older writer container still running refuses its next commit (it checks
# every WRITE_FENCE_CHECK_SECONDS), and its last accepted commits reach the
# replica within Litestream's 1 s sync. Wait for that, then restore, so the
# snapshot includes everything the old container acknowledged.
if [ "$ROLE" = "primary" ]; then
  python -m writefence || { echo "[entrypoint] FATAL: could not claim the write fence"; exit 76; }
  sleep "${WRITE_FENCE_DRAIN_SECONDS:-5}"
fi

# Promoted standby, first boot: its private replica prefix is still empty, so a
# normal restore would find nothing and boot with NO data. Seed the database
# from the replica the standby was following (DB_SEED_REPLICA_URL, set by
# `failover_control.sh promote-west`), but only when the private prefix is empty.
if [ "$ROLE" = "primary" ] && [ -n "${DB_SEED_REPLICA_URL:-}" ] && [ ! -f "$DB_PATH" ]; then
  if litestream restore -if-replica-exists -config /app/backend/litestream.yml "$DB_PATH" &&
     [ -f "$DB_PATH" ]; then
    echo "[entrypoint] private replica already has data; not seeding"
  else
    echo "[entrypoint] private replica empty; seeding from $DB_SEED_REPLICA_URL"
    litestream restore -integrity-check quick -o "$DB_PATH" "$DB_SEED_REPLICA_URL" ||
      { echo "[entrypoint] FATAL: could not seed from $DB_SEED_REPLICA_URL"; exit 75; }
  fi
fi

# Retry once: a restore can race the writer's compaction. A second attempt a few
# seconds later sees a consistent set of files. Skip if the database was just
# seeded above (restore never overwrites an existing file).
if [ -f "$DB_PATH" ]; then
  echo "[entrypoint] database already present (seeded); skipping replica restore"
elif ! restore_once; then
  echo "[entrypoint] restore failed; retrying once in 5s"
  sleep 5
  restore_once || { echo "[entrypoint] FATAL: restore failed twice"; exit 70; }
fi

if [ -f "$DB_PATH" ]; then
  if ! verify_db; then
    echo "[entrypoint] restored database failed verification; retrying restore once"
    rm -f "$DB_PATH" "$DB_PATH-wal" "$DB_PATH-shm"
    sleep 5
    restore_once || { echo "[entrypoint] FATAL: restore failed on retry"; exit 70; }
    verify_db || { echo "[entrypoint] FATAL: restored database is not usable; refusing to serve it"; exit 71; }
  fi
  echo "[entrypoint] restored database verified"
elif [ "$ROLE" = "standby" ]; then
  # A standby with nothing to follow has no data to serve. Do not invent an
  # empty database (it would diverge from the primary): fail loudly.
  echo "[entrypoint] FATAL: standby found no replica to restore from"
  exit 72
fi

if [ "$ROLE" = "standby" ]; then
  echo "[entrypoint] starting follower (interval $FOLLOW_INTERVAL) and read-only app"
  # Follow mode keeps a "<db>-txid" file next to the database to know where to
  # resume. The verified restore above does not write it, so start from a clean
  # slate: one `restore -f` run restores the replica AND follows it, and writes
  # that file. Then verify again before serving.
  rm -f "$DB_PATH" "$DB_PATH-wal" "$DB_PATH-shm" "$DB_PATH-txid"
  litestream restore -f -follow-interval "$FOLLOW_INTERVAL" \
    -config /app/backend/litestream.yml "$DB_PATH" &
  FOLLOWER=$!
  # Wait for the first restore to land (file + txid marker), up to 120 s.
  n=0
  until [ -f "$DB_PATH" ] && [ -f "$DB_PATH-txid" ]; do
    kill -0 "$FOLLOWER" 2>/dev/null || { echo "[entrypoint] FATAL: follower exited before restoring"; exit 73; }
    n=$((n + 1)); [ "$n" -gt 240 ] && { echo "[entrypoint] FATAL: follower did not restore within 120s"; exit 73; }
    sleep 0.5
  done
  verify_db || { echo "[entrypoint] FATAL: followed database is not usable; refusing to serve it"; exit 71; }
  echo "[entrypoint] standby database verified; serving read-only"
  # Run uvicorn as a child (not exec) so this script can watch the follower. If
  # the follower dies the standby would silently go stale, so stop the whole
  # container (non-zero exit) and let App Runner restart it.
  uvicorn main:app --host 0.0.0.0 --port 8000 &
  APP=$!
  trap 'kill -TERM "$FOLLOWER" "$APP" 2>/dev/null; wait; exit 0' TERM INT
  while kill -0 "$FOLLOWER" 2>/dev/null && kill -0 "$APP" 2>/dev/null; do sleep 2; done
  if ! kill -0 "$FOLLOWER" 2>/dev/null; then
    echo "[entrypoint] FATAL: follower exited; stopping so the container restarts"
  else
    echo "[entrypoint] FATAL: app exited; stopping"
  fi
  kill -TERM "$FOLLOWER" "$APP" 2>/dev/null || true
  exit 74
fi

echo "[entrypoint] starting app under litestream replication"
exec litestream replicate -config /app/backend/litestream.yml \
  -exec "uvicorn main:app --host 0.0.0.0 --port 8000"
