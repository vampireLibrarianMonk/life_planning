# ruff: noqa: N803  (the fake mirrors boto3's CamelCase keyword arguments)
"""Standby logout revocation (Drill B follow-up) and SES events topic pinning
(Drill C follow-up), 2026-12-18."""

import importlib
import json
import sys
import threading

import pytest
from botocore.exceptions import ClientError


class FakeS3:
    def __init__(self):
        self.objects = {}
        self.lock = threading.Lock()
        self.n = 0
        self.down = False
        self.reads = 0

    def _err(self, code):
        return ClientError({"Error": {"Code": code}}, "op")

    def get_object(self, Bucket, Key):
        self.reads += 1
        if self.down:
            raise self._err("ServiceUnavailable")
        with self.lock:
            if (Bucket, Key) not in self.objects:
                raise self._err("NoSuchKey")
            body, etag = self.objects[(Bucket, Key)]

        class _B:
            def read(self):
                return body

        return {"Body": _B(), "ETag": etag}

    def put_object(self, Bucket, Key, Body, IfNoneMatch=None, IfMatch=None, **_):
        if self.down:
            raise self._err("ServiceUnavailable")
        with self.lock:
            cur = self.objects.get((Bucket, Key))
            if IfNoneMatch == "*" and cur is not None:
                raise self._err("PreconditionFailed")
            if IfMatch is not None and (cur is None or cur[1] != IfMatch):
                raise self._err("PreconditionFailed")
            self.n += 1
            self.objects[(Bucket, Key)] = (Body, f'"e{self.n}"')

    def get_paginator(self, _name):
        fake = self

        class P:
            def paginate(self, Bucket, Prefix):
                yield {
                    "Contents": [
                        {"Key": k}
                        for (b, k) in fake.objects
                        if b == Bucket and k.startswith(Prefix)
                    ]
                }

        return P()


@pytest.fixture()
def rv():
    sys.modules.pop("revocations", None)
    return importlib.import_module("revocations")


@pytest.fixture(autouse=True)
def _no_leak():
    """The app tests switch the module-level REVOCATIONS on; switch it off again
    so later test files (which reuse the same token versions) are unaffected."""
    yield
    mod = sys.modules.get("revocations")
    if mod is not None:
        mod.REVOCATIONS.bucket = ""
        mod.REVOCATIONS._client = None
        mod.REVOCATIONS._cache.clear()


def test_revoke_then_check(rv):
    r = rv.Revocations("b", None, client=FakeS3())
    assert r.revoked_through(7) == -1
    r.revoke(7, 3)
    assert r.revoked_through(7) == 3


def test_revoke_never_lowers(rv):
    s3 = FakeS3()
    r = rv.Revocations("b", None, client=s3)
    r.revoke(7, 5)
    r.revoke(7, 2)
    assert json.loads(s3.objects[("b", "revocations/7.json")][0])["revoked_through"] == 5


def test_other_region_sees_the_revocation_after_its_cache(rv, monkeypatch):
    s3 = FakeS3()
    standby = rv.Revocations("b", None, client=s3)
    primary = rv.Revocations("b", None, client=s3)
    assert primary.revoked_through(7) == -1  # cached "nothing"
    standby.revoke(7, 4)
    t = rv.time.time()
    monkeypatch.setattr(rv.time, "time", lambda: t + rv.CACHE_SECONDS + 1)
    assert primary.revoked_through(7) == 4


def test_check_is_cached(rv):
    s3 = FakeS3()
    r = rv.Revocations("b", None, client=s3)
    r.revoked_through(7)
    before = s3.reads
    for _ in range(50):
        r.revoked_through(7)
    assert s3.reads == before


def test_fails_open_when_s3_is_unreachable(rv):
    s3 = FakeS3()
    s3.down = True
    r = rv.Revocations("b", None, client=s3)
    assert r.revoked_through(7) == -1  # the database check still applies


def test_disabled_without_a_bucket(rv):
    r = rv.Revocations("", None, client=FakeS3())
    assert not r.enabled and r.revoked_through(1) == -1


def test_concurrent_revokes_keep_the_highest(rv):
    """Two regions log out at the same moment: both read "nothing", then both
    write. Without a conditional put the lower value can win."""
    s3 = FakeS3()
    first = threading.local()
    barrier = threading.Barrier(2, timeout=5)
    real = s3.put_object

    def racing(**kw):
        if not getattr(first, "done", False):
            first.done = True
            barrier.wait()  # both have read the same (empty) state
            if b'"revoked_through": 5' in kw["Body"]:
                import time as _t

                _t.sleep(0.05)  # the HIGHER value lands first...
            else:
                import time as _t

                _t.sleep(0.15)  # ...and the lower one later, overwriting it if unconditional
        return real(**kw)

    s3.put_object = racing
    a = rv.Revocations("b", None, client=s3)
    b = rv.Revocations("b", None, client=s3)
    ts = [
        threading.Thread(target=a.revoke, args=(9, 5)),
        threading.Thread(target=b.revoke, args=(9, 2)),
    ]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert json.loads(s3.objects[("b", "revocations/9.json")][0])["revoked_through"] == 5


# --- end to end through the app ------------------------------------------------


def _app(monkeypatch, tmp_path, standby: bool, s3):
    monkeypatch.setenv("DEPLOY_MODE", "local")
    monkeypatch.setenv("SECRET_KEY", "r" * 40)
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/a.db")
    monkeypatch.setenv("ADMIN_USERNAME", "admin")
    monkeypatch.setenv("ADMIN_PASSWORD", "changeme")
    monkeypatch.delenv("DB_ROLE", raising=False)
    monkeypatch.delenv("WRITER_RECORD_BUCKET", raising=False)
    for m in list(sys.modules):
        if m in {
            "database",
            "config",
            "models",
            "auth",
            "storage",
            "main",
            "dbrole",
            "writefence",
            "writerowner",
            "revocations",
        } or m.startswith("routes"):
            sys.modules.pop(m, None)
    main = importlib.import_module("main")
    main.seed_admin()
    rv = importlib.import_module("revocations")
    rv.REVOCATIONS.bucket = "b"
    rv.REVOCATIONS._client = s3
    from starlette.testclient import TestClient

    return main, rv, TestClient(main.app)


def test_logout_on_the_standby_revokes_a_copied_token(monkeypatch, tmp_path):
    s3 = FakeS3()
    main, rv, client = _app(monkeypatch, tmp_path, False, s3)
    assert (
        client.post(
            "/api/auth/login", json={"username": "admin", "password": "changeme"}
        ).status_code
        == 200
    )
    stolen = client.cookies.get("lp_auth")
    assert client.get("/api/auth/me").status_code == 200
    monkeypatch.setenv("DB_ROLE", "standby")  # this region is now the read-only standby
    assert client.post("/api/auth/logout").status_code == 200
    monkeypatch.delenv("DB_ROLE")
    other = type(client)(main.app)
    other.cookies.set("lp_auth", stolen)
    assert other.get("/api/auth/me").status_code == 401  # the copy no longer works


def test_writer_applies_standby_logouts_to_the_database(monkeypatch, tmp_path):
    s3 = FakeS3()
    main, rv, client = _app(monkeypatch, tmp_path, False, s3)
    from database import SessionLocal
    from models import User

    db = SessionLocal()
    admin = db.query(User).filter(User.username == "admin").first()
    uid, tv = admin.id, admin.token_version or 0
    db.close()
    rv.REVOCATIONS.revoke(uid, tv)
    assert rv.apply_to_database(SessionLocal) == 1
    db = SessionLocal()
    assert db.query(User).get(uid).token_version == tv + 1
    db.close()
    assert rv.apply_to_database(SessionLocal) == 0  # idempotent


def test_login_after_a_standby_logout_still_works(monkeypatch, tmp_path):
    """Revoking tv N must not lock the user out: after the writer applies it,
    new logins get tv N+1, which is above the revoked value."""
    s3 = FakeS3()
    main, rv, client = _app(monkeypatch, tmp_path, False, s3)
    from database import SessionLocal

    client.post("/api/auth/login", json={"username": "admin", "password": "changeme"})
    monkeypatch.setenv("DB_ROLE", "standby")
    client.post("/api/auth/logout")
    monkeypatch.delenv("DB_ROLE")
    rv.apply_to_database(SessionLocal)
    rv.REVOCATIONS._cache.clear()
    assert (
        client.post(
            "/api/auth/login", json={"username": "admin", "password": "changeme"}
        ).status_code
        == 200
    )
    assert client.get("/api/auth/me").status_code == 200
