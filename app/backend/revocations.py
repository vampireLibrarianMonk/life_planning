"""Logout revocations that work on a read-only standby.

A standby cannot bump ``users.token_version`` (its database is read-only), so a
logout there used to clear only the cookie; a copy of the token kept working in
both regions for its whole lifetime (found in Drill B, 2026-12-18).

Here a standby logout writes ``revocations/<user_id>.json`` =
``{"revoked_through": <tv>}`` to the owner-record bucket (west's DB bucket, which
both regions can reach). Token checks refuse a token whose ``tv`` is at or below
that number. A writer applies the records to the database when it starts
(``token_version = max(current, revoked_through + 1)``), so the database stays
the source of truth.

Unlike the write guards, this check FAILS OPEN: if S3 can't be read it falls
back to the database alone. It is a logout courtesy; refusing every request
because S3 blinked would take the site down.

Off unless WRITER_RECORD_BUCKET is set (same switch as the owner record).
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time

log = logging.getLogger("revocations")

PREFIX = os.getenv("REVOCATIONS_PREFIX", "revocations/")
CACHE_SECONDS = float(os.getenv("REVOCATIONS_CACHE_SECONDS", "30"))


class Revocations:
    def __init__(self, bucket: str | None = None, region: str | None = None, client=None):
        self.bucket = (
            bucket if bucket is not None else os.getenv("WRITER_RECORD_BUCKET", "").strip()
        )
        self.region = region if region is not None else (os.getenv("WRITER_RECORD_REGION") or None)
        self._client = client
        self._cache: dict[int, tuple[float, int]] = {}
        self._lock = threading.Lock()

    @property
    def enabled(self) -> bool:
        return bool(self.bucket)

    def client(self):
        if self._client is None:
            import boto3
            from botocore.config import Config

            self._client = boto3.client(
                "s3",
                region_name=self.region,
                config=Config(connect_timeout=2, read_timeout=2, retries={"max_attempts": 1}),
            )
        return self._client

    def _key(self, user_id: int) -> str:
        return f"{PREFIX}{int(user_id)}.json"

    def _read(self, user_id: int) -> tuple[int, str | None]:
        from botocore.exceptions import ClientError

        try:
            obj = self.client().get_object(Bucket=self.bucket, Key=self._key(user_id))
        except ClientError as e:
            if e.response.get("Error", {}).get("Code") in ("NoSuchKey", "404"):
                return -1, None
            raise
        return int(json.loads(obj["Body"].read())["revoked_through"]), obj["ETag"]

    def revoke(self, user_id: int, tv: int) -> None:
        """Record that tokens with tv <= ``tv`` are revoked. Never lowers it."""
        from botocore.exceptions import ClientError

        for _ in range(10):
            cur, etag = self._read(user_id)
            if cur >= tv:
                break
            cond = {"IfMatch": etag} if etag else {"IfNoneMatch": "*"}
            try:
                self.client().put_object(
                    Bucket=self.bucket,
                    Key=self._key(user_id),
                    Body=json.dumps({"revoked_through": tv}).encode(),
                    ContentType="application/json",
                    **cond,
                )
            except ClientError as e:
                if e.response.get("Error", {}).get("Code") in (
                    "PreconditionFailed",
                    "ConditionalRequestConflict",
                ):
                    time.sleep(0.1)
                    continue
                raise
            break
        with self._lock:
            self._cache[int(user_id)] = (
                time.time(),
                max(tv, self._cache.get(int(user_id), (0, -1))[1]),
            )

    def revoked_through(self, user_id: int) -> int:
        """Highest revoked tv for the user, or -1. Fails open (-1) on errors."""
        if not self.enabled:
            return -1
        uid = int(user_id)
        now = time.time()
        with self._lock:
            hit = self._cache.get(uid)
            if hit and 0 <= now - hit[0] < CACHE_SECONDS:
                return hit[1]
        try:
            value, _ = self._read(uid)
        except Exception as e:  # noqa: BLE001 - fail open: the database check still applies
            log.warning(
                "revocations: cannot read for user %s (%s); using the database only", uid, e
            )
            return hit[1] if hit else -1
        with self._lock:
            self._cache[uid] = (now, value)
        return value

    def all(self) -> dict[int, int]:
        """Every recorded revocation (for a writer to apply at startup)."""
        out: dict[int, int] = {}
        paginator = self.client().get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=self.bucket, Prefix=PREFIX):
            for o in page.get("Contents", []):
                name = o["Key"][len(PREFIX) :]
                if name.endswith(".json") and name[:-5].isdigit():
                    out[int(name[:-5])] = self._read(int(name[:-5]))[0]
        return out


REVOCATIONS = Revocations()


def apply_to_database(session_factory) -> int:
    """Writer startup: raise token_version past every recorded revocation."""
    if not REVOCATIONS.enabled:
        return 0
    from models import User

    try:
        recs = REVOCATIONS.all()
    except Exception as e:  # noqa: BLE001
        log.warning("revocations: cannot list (%s); not applied this start", e)
        return 0
    db = session_factory()
    changed = 0
    try:
        for uid, through in recs.items():
            user = db.query(User).filter(User.id == uid).first()
            if user is not None and (user.token_version or 0) <= through:
                user.token_version = through + 1
                changed += 1
        if changed:
            db.commit()
            log.warning("revocations: applied %s standby logout(s) to the database", changed)
    finally:
        db.close()
    return changed
