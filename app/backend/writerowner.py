"""Writer owner record: which region may write, readable by both regions.

Why: the write fence (writefence.py) stops two containers in ONE region from
both writing. It cannot stop a returning east from writing after west was
promoted, because the two regions write to different replica prefixes and never
meet. The 2026-12-17 drill lost 12 acknowledged writes that way.

The record is one small S3 object in WEST's DB bucket, so it survives the loss
of east's region::

    {"owner": "E"|"W"|"N", "version": 7, "at": "...", "bucket": ..., "prefix": ..., "region": ...}

``owner`` is the region that may write, or ``N`` (nobody: a fail-back is in
progress). ``bucket``/``prefix``/``region`` locate the data a read-only node
should follow. It is changed only with conditional puts (If-Match on the ETag it
read), by the operator tooling (``python -m writerowner set``).

Rules (checked exhaustively in deploy/design/owner_model.py):
- ``promote-west`` writes owner=W BEFORE deploying west. ``freeze-west`` writes
  N. ``release-east`` writes E. The E write is the all-clear for fail-back.
- A writer reads the record at boot BEFORE it restores anything (``gate``). If it
  is not the owner it boots as a read-only follower of the owner's data and its
  /api/health returns 503, so Route 53 keeps traffic where the owner is.
- A running writer re-reads the record before commits (cached for
  ``WRITER_CHECK_SECONDS``). Any change of the version fences it for good: it
  must restart to restore the data that was reconciled while it was fenced.
- If the record cannot be read, the writer keeps committing for a short LEASE
  (``WRITER_LEASE_SECONDS``) and then refuses. It never concludes that being
  unreadable means "I am the owner". West waits the same time (DRAIN) before it
  commits after a takeover, so a blind east has stopped by then.
- Expiry uses the wall clock, so a frozen VM or container that wakes up late
  re-reads before its next commit.
- The commit path never waits on the network. A background thread refreshes the
  record every ``WRITER_CHECK_SECONDS`` and the commit hook only reads its
  answer. (A first version read S3 inside ``before_commit``, where a route has
  usually already flushed and holds SQLite's write lock: with the network cut,
  every request queued behind that read and failed with HTTP 500 "database is
  locked" instead of a clean 503. Found by the blind-east live test.)

Fail closed: a refused write is a 503 the client can retry.
"""

from __future__ import annotations

import json
import logging
import os
import shlex
import sys
import threading
import time
from datetime import datetime, timedelta, timezone

# Not `datetime.UTC`: that needs Python 3.11, and the operator CLI
# (failover_control.sh) may run on the workstation's python3 (3.10 here).
UTC = timezone(timedelta(0))

log = logging.getLogger("writerowner")

RECORD_KEY = os.getenv("WRITER_RECORD_KEY", "writer-owner/owner.json")
CHECK_SECONDS = float(os.getenv("WRITER_CHECK_SECONDS", "1.0"))
LEASE_SECONDS = float(os.getenv("WRITER_LEASE_SECONDS", "20"))
DRAIN_SECONDS = float(os.getenv("WRITER_DRAIN_SECONDS", "25"))
REGION_IDS = {"us-east-1": "E", "us-west-2": "W"}
# Written by the entrypoint gate, read by the app at startup.
OWNER_FILE = os.getenv(
    "WRITER_OWNER_FILE",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), ".writer-owner"),
)


class OwnerFencedError(Exception):
    """This node is not (or no longer) the owner of writes; it must not commit."""


class ConflictError(Exception):
    """A conditional write lost a race."""


def my_id() -> str:
    explicit = os.getenv("WRITER_ID", "").strip().upper()
    if explicit:
        return explicit
    return REGION_IDS.get(os.getenv("AWS_REGION", "").strip(), "")


def configured() -> bool:
    return (
        bool(os.getenv("WRITER_RECORD_BUCKET", "").strip())
        and os.getenv("WRITER_OWNER", "1") != "0"
    )


class Store:
    """The record in S3. ``client`` is injectable for tests."""

    def __init__(self, bucket: str, region: str | None, key: str = RECORD_KEY, client=None):
        self.bucket, self.region, self.key = bucket, region, key
        self._client = client

    def client(self):
        if self._client is None:
            import boto3
            from botocore.config import Config

            # Short timeouts: the commit path must not hang on a dead network.
            self._client = boto3.client(
                "s3",
                region_name=self.region,
                config=Config(connect_timeout=3, read_timeout=3, retries={"max_attempts": 1}),
            )
        return self._client

    def read(self) -> tuple[dict | None, str | None]:
        from botocore.exceptions import ClientError

        try:
            obj = self.client().get_object(Bucket=self.bucket, Key=self.key)
        except ClientError as e:
            if e.response.get("Error", {}).get("Code") in ("NoSuchKey", "404"):
                return None, None
            raise
        return json.loads(obj["Body"].read()), obj["ETag"]

    def write(self, record: dict, etag: str | None) -> None:
        from botocore.exceptions import ClientError

        cond = {"IfMatch": etag} if etag else {"IfNoneMatch": "*"}
        try:
            self.client().put_object(
                Bucket=self.bucket,
                Key=self.key,
                Body=json.dumps(record, sort_keys=True).encode(),
                ContentType="application/json",
                **cond,
            )
        except ClientError as e:
            if e.response.get("Error", {}).get("Code") in (
                "PreconditionFailed",
                "ConditionalRequestConflict",
            ):
                raise ConflictError from e
            raise


def _record(owner: str, version: int, bucket: str, prefix: str, region: str) -> dict:
    return {
        "owner": owner,
        "version": version,
        "at": datetime.now(UTC).isoformat(),
        "bucket": bucket,
        "prefix": prefix,
        "region": region,
        "by": os.uname().nodename,
    }


def set_owner(store: Store, owner: str, bucket: str, prefix: str, region: str) -> dict:
    """Operator step: make ``owner`` the owner. Never overwrites a newer record."""
    if owner not in ("E", "W", "N"):
        raise ValueError("owner must be E, W or N")
    for _ in range(10):
        cur, etag = store.read()
        rec = _record(owner, (cur or {}).get("version", 0) + 1, bucket, prefix, region)
        try:
            store.write(rec, etag)
        except ConflictError:
            time.sleep(0.2)
            continue
        return rec
    raise RuntimeError("could not write the owner record after 10 attempts")


def decide_boot(store: Store, me: str, bootstrap: tuple[str, str, str] | None) -> dict:
    """What should this node do at boot? Returns {"action": primary|follow|wait, ...}.

    ``bootstrap`` = (bucket, prefix, region) of this node's own data; used only to
    create the very first record, and only by the original primary.
    """
    try:
        rec, etag = store.read()
    except Exception as e:  # noqa: BLE001 - unreadable means NOT owner
        return {"action": "wait", "why": f"cannot read the owner record: {e}"}
    if rec is None:
        if me == "E" and bootstrap:
            try:
                rec = _record("E", 1, *bootstrap)
                store.write(rec, None)
            except ConflictError:
                return {"action": "wait", "why": "lost the race to create the record; retry"}
            except Exception as e:  # noqa: BLE001
                return {"action": "wait", "why": f"cannot create the owner record: {e}"}
            return {"action": "primary", "record": rec, "read_at": time.time()}
        return {"action": "wait", "why": "no owner record exists and this node may not create it"}
    if rec["owner"] == me:
        return {"action": "primary", "record": rec, "read_at": time.time()}
    return {"action": "follow", "record": rec, "read_at": time.time()}


class Guard:
    """Runtime check, installed into the SQLAlchemy commit hook."""

    def __init__(self) -> None:
        self.enabled = False
        self.me = ""
        self.version: int | None = None
        self.store: Store | None = None
        self.fenced = False
        self.reason = ""
        self.last_ok = 0.0
        self._checked_at = 0.0
        self._lock = threading.Lock()
        self._bg: threading.Thread | None = None

    def adopt(self, store: Store, me: str, version: int, read_at: float) -> None:
        self.store, self.me, self.version = store, me, version
        self.last_ok = read_at
        self._checked_at = 0.0  # re-read on the first commit
        self.fenced, self.reason, self.enabled = False, "", True

    def _refresh(self, now: float) -> None:
        """Re-read the record. Raises OwnerFencedError if this node may not commit."""
        try:
            rec, _ = self.store.read()  # type: ignore[union-attr]
        except Exception as e:  # noqa: BLE001
            if now - self.last_ok > LEASE_SECONDS:
                self.reason = f"owner record unreadable for over {LEASE_SECONDS:g}s ({e})"
                log.error("writer owner: %s; refusing writes", self.reason)
                raise OwnerFencedError(self.reason) from e
            log.warning(
                "writer owner: cannot read the record (%s); lease has %.0fs left",
                e,
                LEASE_SECONDS - (now - self.last_ok),
            )
            return
        if rec is None or rec.get("owner") != self.me or rec.get("version") != self.version:
            self.fenced = True
            self.reason = (
                f"record is now owner={rec and rec.get('owner')} version={rec and rec.get('version')}; "
                f"this node ({self.me}) holds version {self.version}"
            )
            log.warning("writer owner: %s; refusing writes", self.reason)
            raise OwnerFencedError(self.reason)
        self.last_ok = self._checked_at = now

    def tick(self) -> None:
        """One background refresh. Never raises; records the outcome."""
        now = time.time()
        try:
            rec, _ = self.store.read()  # type: ignore[union-attr]
        except Exception as e:  # noqa: BLE001
            log.warning("writer owner: cannot read the record (%s)", e)
            return
        if rec is None or rec.get("owner") != self.me or rec.get("version") != self.version:
            self.fenced = True
            self.reason = (
                f"record is now owner={rec and rec.get('owner')} version={rec and rec.get('version')}; "
                f"this node ({self.me}) holds version {self.version}"
            )
            log.warning("writer owner: %s; refusing writes", self.reason)
            return
        self.last_ok = now

    def start_background(self) -> None:
        """Refresh the record off the request path. Without this, check() reads S3 itself."""
        if self._bg is not None:
            return

        def loop() -> None:
            while True:
                time.sleep(CHECK_SECONDS)
                if self.enabled and not self.fenced:
                    self.tick()

        self._bg = threading.Thread(target=loop, name="writer-owner", daemon=True)
        self._bg.start()

    def _cached_check(self) -> None:
        """Commit path with a background refresher: no network, no waiting."""
        now = time.time()
        age = now - self.last_ok
        # age < 0: the clock went backwards. age > lease: the refresher has not
        # heard from S3 for too long (blind, or this process was frozen).
        if age < 0 or age > LEASE_SECONDS:
            self.reason = f"owner record not confirmed for {age:.0f}s (lease {LEASE_SECONDS:g}s)"
            raise OwnerFencedError(self.reason)

    def check(self) -> None:
        if not self.enabled:
            return
        if self.fenced:
            raise OwnerFencedError(self.reason)
        if self._bg is not None:
            return self._cached_check()
        now = time.time()
        # now < _checked_at means the clock went backwards: re-read.
        if 0 <= now - self._checked_at < CHECK_SECONDS:
            return
        with self._lock:
            if self.fenced:
                raise OwnerFencedError(self.reason)
            now = time.time()
            if 0 <= now - self._checked_at < CHECK_SECONDS:
                return
            self._refresh(now)

    def healthy(self) -> bool:
        """For /api/health: False once fenced or the lease ran out."""
        if not self.enabled:
            return True
        try:
            self.check()
        except OwnerFencedError:
            return False
        return True

    def status(self) -> dict:
        return {
            "enabled": self.enabled,
            "id": self.me or None,
            "version": self.version,
            "fenced": self.fenced,
            "demoted": os.getenv("WRITER_DEMOTED", "0") == "1",
        }


OWNER = Guard()


def _store_from_env() -> Store:
    return Store(os.environ["WRITER_RECORD_BUCKET"], os.getenv("WRITER_RECORD_REGION") or None)


def start_if_writer() -> None:
    """App startup: adopt what the entrypoint gate saw (no gate, no guard)."""
    import dbrole

    if dbrole.is_standby() or not configured():
        return
    try:
        with open(OWNER_FILE) as f:
            g = json.load(f)
    except (OSError, ValueError):
        log.warning("writer owner: configured but the entrypoint gate left no file; not guarding")
        return
    OWNER.adopt(_store_from_env(), g["id"], int(g["version"]), float(g["read_at"]))
    OWNER.tick()  # first confirmation now, so the lease starts fresh
    OWNER.start_background()
    log.warning("writer owner: %s holds version %s", g["id"], g["version"])


def _gate() -> int:
    """python -m writerowner gate  -> prints `export ...` lines for the entrypoint."""
    me = my_id()
    if not me:
        print("[gate] cannot tell which region this is (set WRITER_ID)", file=sys.stderr)
        return 2
    store = _store_from_env()
    own = (
        os.environ["DB_REPLICA_BUCKET"],
        os.getenv("LITESTREAM_REPLICA_PATH", "").strip() or "life_plan.db",
        os.getenv("LITESTREAM_REPLICA_REGION", "").strip() or os.getenv("AWS_REGION", ""),
    )
    deadline = time.time() + float(os.getenv("WRITER_GATE_WAIT_SECONDS", "120"))
    while True:
        d = decide_boot(store, me, own)
        if d["action"] != "wait":
            break
        print(f"[gate] {d['why']}", file=sys.stderr)
        if time.time() > deadline:
            print(
                "[gate] giving up; refusing to become a writer without the record", file=sys.stderr
            )
            return 3
        time.sleep(5)
    rec = d["record"]
    if d["action"] == "follow":
        print(
            f"[gate] owner is {rec['owner']} (version {rec['version']}); this node ({me}) "
            f"boots read-only and follows s3://{rec['bucket']}/{rec['prefix']}",
            file=sys.stderr,
        )
        for k, v in {
            "DB_ROLE": "standby",
            "DB_REPLICA_BUCKET": rec["bucket"],
            "LITESTREAM_REPLICA_PATH": rec["prefix"],
            "LITESTREAM_REPLICA_REGION": rec["region"],
            "WRITER_DEMOTED": "1",
        }.items():
            print(f"export {k}={shlex.quote(str(v))}")
        return 0
    # primary: if the record is a fresh takeover, wait so a blind old owner has stopped
    age = (datetime.now(UTC) - datetime.fromisoformat(rec["at"])).total_seconds()
    if rec["version"] > 1 and 0 <= age < DRAIN_SECONDS:
        wait = DRAIN_SECONDS - age
        print(
            f"[gate] takeover {age:.0f}s ago; draining {wait:.0f}s so the old owner has stopped",
            file=sys.stderr,
        )
        time.sleep(wait)
    with open(OWNER_FILE, "w") as f:
        json.dump({"id": me, "version": rec["version"], "read_at": d["read_at"]}, f)
    print(
        f"[gate] {me} is the owner (version {rec['version']}); booting as primary", file=sys.stderr
    )
    return 0


def _watch() -> int:
    """python -m writerowner watch: block until the record names this node again."""
    me = my_id()
    store = _store_from_env()
    while True:
        try:
            rec, _ = store.read()
            if rec and rec["owner"] == me:
                print(f"[watch] owner is {me} again (version {rec['version']})", file=sys.stderr)
                return 0
        except Exception as e:  # noqa: BLE001
            print(f"[watch] cannot read the record: {e}", file=sys.stderr)
        time.sleep(float(os.getenv("WRITER_WATCH_SECONDS", "5")))


def _cli(argv: list[str]) -> int:
    import argparse

    ap = argparse.ArgumentParser(prog="writerowner")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("gate")
    sub.add_parser("watch")
    sub.add_parser("show")
    s = sub.add_parser("set")
    s.add_argument("--owner", required=True, choices=["E", "W", "N"])
    s.add_argument("--bucket", required=True)
    s.add_argument("--prefix", required=True)
    s.add_argument("--region", required=True)
    a = ap.parse_args(argv)
    if a.cmd == "gate":
        return _gate()
    if a.cmd == "watch":
        return _watch()
    store = _store_from_env()
    if a.cmd == "show":
        rec, _ = store.read()
        print(json.dumps(rec, indent=1, sort_keys=True))
        return 0
    rec = set_owner(store, a.owner, a.bucket, a.prefix, a.region)
    print(f"owner record: owner={rec['owner']} version={rec['version']} prefix={rec['prefix']}")
    return 0


def install(session_factory) -> None:
    """Check the owner record before every commit made through ``session_factory``."""
    from sqlalchemy import event

    @event.listens_for(session_factory, "before_commit")
    def _owner_before_commit(session):  # noqa: ARG001
        OWNER.check()


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING, format="[writerowner] %(message)s")
    sys.exit(_cli(sys.argv[1:]))
