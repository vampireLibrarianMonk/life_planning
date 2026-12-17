"""Write fence: only the newest writer container may commit.

App Runner replaces a container by starting the new one, routing to it, and
keeping the old one alive for a minute or more. If both are writers, the new
one restores a snapshot and misses the old one's later writes, and both write
the same Litestream transaction numbers. The 2026-12-15 drill lost 20
acknowledged writes this way. The same window exists on every deploy.

The fence:
- At boot, a writer CLAIMS the next generation number: it reads
  ``<prefix>/writer-generation.json`` from the replica bucket and overwrites it
  with ``gen+1`` using a conditional put (``If-Match`` on the ETag it read, or
  ``If-None-Match: *`` the first time). Two containers can't claim the same
  number: one of the two conditional puts fails, and that container re-reads
  and claims again.
- Before every commit, the container compares its generation to the current one
  in S3 (cached for ``CHECK_SECONDS``). If a newer container has claimed, the
  commit is refused with :class:`WriteFencedError`, and the app answers 503.
- The check runs inside the database session's ``before_commit`` hook, so all
  writes are covered without touching each route.

The fence object lives next to the replica (same bucket, same prefix as
``LITESTREAM_REPLICA_PATH``). Each prefix has its own generation, so a
reconciled or promoted prefix starts fresh.

Fail-closed: if S3 can't be reached to check, the commit is refused. A false
503 can be retried. A write accepted by a stale container is lost.

The commit path does not wait on the network. A background thread re-reads the
generation every ``CHECK_SECONDS``; the commit hook only reads its answer and
refuses once no read has succeeded for ``WRITE_FENCE_STALE_SECONDS``. (Until
2026-12-17 the hook read S3 itself, with boto3's default retries. A route has
usually flushed by then and holds SQLite's write lock, so with the network cut
each commit waited about a minute and every other request failed with HTTP 500
"database is locked". Found by the owner-record blind-east live test.)

Local mode and standbys don't use the fence (no replica bucket, or no writes).
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from datetime import UTC, datetime

log = logging.getLogger("writefence")

CHECK_SECONDS = float(os.getenv("WRITE_FENCE_CHECK_SECONDS", "1.0"))
# Refuse commits once no generation read has succeeded for this long.
STALE_SECONDS = float(os.getenv("WRITE_FENCE_STALE_SECONDS", "5"))
FENCE_NAME = "writer-generation.json"
# Written by the entrypoint's early claim, read by the app at startup. Lives
# next to the database (writable by the app user only), not in shared /tmp.
CLAIM_FILE = os.getenv(
    "WRITE_FENCE_CLAIM_FILE",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), ".writer-generation"),
)


class WriteFencedError(Exception):
    """This container is no longer the newest writer; it must not commit."""


class _Fence:
    def __init__(self) -> None:
        self.enabled = False
        self.bucket: str | None = None
        self.key: str | None = None
        self.region: str | None = None
        self.generation: int | None = None
        self._s3 = None
        self._lock = threading.Lock()
        self._checked_at = 0.0
        self._fenced = False
        self._ok_at = 0.0  # wall clock of the last successful read (background mode)
        self._bg: threading.Thread | None = None

    def _client(self):
        if self._s3 is None:
            import boto3  # lazy: never imported in local mode
            from botocore.config import Config

            # Short timeouts, one attempt: never hang a container on a dead network.
            self._s3 = boto3.client(
                "s3",
                region_name=self.region,
                config=Config(connect_timeout=3, read_timeout=3, retries={"max_attempts": 1}),
            )
        return self._s3

    def _read(self) -> tuple[int, str | None]:
        from botocore.exceptions import ClientError

        try:
            obj = self._client().get_object(Bucket=self.bucket, Key=self.key)
        except ClientError as e:
            if e.response.get("Error", {}).get("Code") in ("NoSuchKey", "404"):
                return 0, None
            raise
        return int(json.loads(obj["Body"].read())["generation"]), obj["ETag"]

    def claim(self, bucket: str, prefix: str, region: str | None) -> int:
        """Claim the next generation. Retries on a lost race, never overwrites."""
        from botocore.exceptions import ClientError

        self.bucket, self.region = bucket, region
        self.key = f"{prefix.rstrip('/')}/{FENCE_NAME}"
        for _attempt in range(20):
            current, etag = self._read()
            body = json.dumps(
                {
                    "generation": current + 1,
                    "claimed_at": datetime.now(UTC).isoformat(),
                    "host": os.uname().nodename,
                }
            ).encode()
            cond = {"IfMatch": etag} if etag else {"IfNoneMatch": "*"}
            try:
                self._client().put_object(
                    Bucket=self.bucket,
                    Key=self.key,
                    Body=body,
                    ContentType="application/json",
                    **cond,
                )
            except ClientError as e:
                if e.response.get("Error", {}).get("Code") in (
                    "PreconditionFailed",
                    "ConditionalRequestConflict",
                ):
                    time.sleep(0.2)
                    continue  # another container claimed first; read again
                raise
            self.generation = current + 1
            self.enabled = True
            self._checked_at = time.monotonic()
            log.warning(
                "write fence: claimed generation %s at s3://%s/%s",
                self.generation,
                self.bucket,
                self.key,
            )
            return self.generation
        raise RuntimeError("write fence: could not claim a generation after 20 attempts")

    def tick(self) -> None:
        """One background read. Never raises."""
        try:
            current, _ = self._read()
        except Exception as e:  # noqa: BLE001
            log.warning("write fence: cannot read generation (%s)", e)
            return
        if current != self.generation:
            self._fenced = True
            log.warning(
                "write fence: generation %s superseded by %s; refusing writes",
                self.generation,
                current,
            )
            return
        self._ok_at = time.time()

    def start_background(self) -> None:
        if self._bg is not None:
            return

        def loop() -> None:
            while True:
                time.sleep(CHECK_SECONDS)
                if self.enabled and not self._fenced:
                    self.tick()

        self._bg = threading.Thread(target=loop, name="write-fence", daemon=True)
        self._bg.start()

    def check(self) -> None:
        """Raise WriteFencedError unless this container still holds the newest generation."""
        if not self.enabled:
            return
        if self._fenced:
            raise WriteFencedError(self.generation)
        if self._bg is not None:
            age = time.time() - self._ok_at
            if age < 0 or age > STALE_SECONDS:
                log.error("write fence: generation not confirmed for %.0fs; refusing write", age)
                raise WriteFencedError(self.generation)
            return
        now = time.monotonic()
        if now - self._checked_at < CHECK_SECONDS:
            return
        with self._lock:
            if self._fenced:
                raise WriteFencedError(self.generation)
            if time.monotonic() - self._checked_at < CHECK_SECONDS:
                return
            try:
                current, _ = self._read()
            except Exception as e:  # noqa: BLE001 - any failure: refuse the write
                log.error("write fence: cannot read generation (%s); refusing write", e)
                raise WriteFencedError(self.generation) from e
            if current != self.generation:
                self._fenced = True
                log.warning(
                    "write fence: generation %s superseded by %s; refusing writes",
                    self.generation,
                    current,
                )
                raise WriteFencedError(self.generation)
            self._checked_at = time.monotonic()

    def status(self) -> dict:
        return {"enabled": self.enabled, "generation": self.generation, "fenced": self._fenced}


FENCE = _Fence()


def _target() -> tuple[str, str, str | None] | None:
    import dbrole

    bucket = os.getenv("DB_REPLICA_BUCKET", "").strip()
    if dbrole.is_standby() or not bucket or os.getenv("WRITE_FENCE", "1") == "0":
        return None
    prefix = os.getenv("LITESTREAM_REPLICA_PATH", "").strip() or "life_plan.db"
    region = (
        os.getenv("LITESTREAM_REPLICA_REGION", "").strip()
        or os.getenv("AWS_REGION", "").strip()
        or None
    )
    return bucket, prefix, region


def claim_early() -> int | None:
    """Entrypoint step, run BEFORE the database is restored.

    Claiming first fences the old container before this one takes its
    snapshot. The entrypoint then waits (WRITE_FENCE_DRAIN_SECONDS) for the old
    container's last commits to reach the replica, then restores. Restoring
    first and claiming later (the first version) lost 16 of 34 writes in a
    real-S3 overlap test on 2026-12-15.
    """
    target = _target()
    if target is None:
        return None
    gen = FENCE.claim(*target)
    with open(CLAIM_FILE, "w") as f:
        f.write(str(gen))
    return gen


def start_if_writer() -> None:
    """App startup: adopt the entrypoint's claim, or claim now (no entrypoint)."""
    target = _target()
    if target is None:
        return
    try:
        with open(CLAIM_FILE) as f:
            gen = int(f.read().strip())
    except (OSError, ValueError):
        FENCE.claim(*target)
        return
    FENCE.bucket, FENCE.key, FENCE.region = (
        target[0],
        f"{target[1].rstrip('/')}/{FENCE_NAME}",
        target[2],
    )
    FENCE.generation = gen
    FENCE.enabled = True
    FENCE._checked_at = 0.0  # verify on the first write: a newer claim may exist
    log.warning("write fence: adopted generation %s from the entrypoint claim", gen)
    FENCE.tick()  # a newer claim may already exist; confirm before serving
    FENCE.start_background()


if __name__ == "__main__":  # python -m writefence  (entrypoint)
    logging.basicConfig(level=logging.WARNING, format="[writefence] %(message)s")
    claimed = claim_early()
    print(
        f"[entrypoint] write fence: {'claimed generation ' + str(claimed) if claimed else 'not used'}"
    )


def install(session_factory) -> None:
    """Check the fence before every commit made through ``session_factory``."""
    from sqlalchemy import event

    @event.listens_for(session_factory, "before_commit")
    def _fence_before_commit(session):  # noqa: ARG001
        FENCE.check()
