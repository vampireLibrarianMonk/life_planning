"""Write fence: an older writer container must refuse commits once a newer one
has claimed a generation. Uses an in-memory fake of S3 that enforces the same
conditional-put rules (If-None-Match / If-Match) as real S3, which a probe on
2026-12-15 confirmed for the DB bucket.
"""

# ruff: noqa: N803  (the fake mirrors boto3's CamelCase keyword arguments)
import importlib
import json
import sys
import threading

import pytest
from botocore.exceptions import ClientError


class FakeS3:
    """Thread-safe object store with S3's conditional-put semantics."""

    def __init__(self):
        self.objects: dict[tuple[str, str], tuple[bytes, str]] = {}
        self.lock = threading.Lock()
        self.n = 0
        self.fail_reads = False

    def _err(self, code):
        return ClientError({"Error": {"Code": code}}, "op")

    def get_object(self, Bucket, Key):
        if self.fail_reads:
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
        with self.lock:
            cur = self.objects.get((Bucket, Key))
            if IfNoneMatch == "*" and cur is not None:
                raise self._err("PreconditionFailed")
            if IfMatch is not None and (cur is None or cur[1] != IfMatch):
                raise self._err("PreconditionFailed")
            self.n += 1
            self.objects[(Bucket, Key)] = (Body, f'"etag-{self.n}"')
        return {"ETag": f'"etag-{self.n}"'}


def _fresh_fence(fake):
    sys.modules.pop("writefence", None)
    wf = importlib.import_module("writefence")
    f = wf._Fence()
    f._s3 = fake
    return wf, f


def test_first_claim_creates_generation_one():
    fake = FakeS3()
    wf, f = _fresh_fence(fake)
    assert f.claim("b", "life_plan.db", "us-east-1") == 1
    body, _ = fake.objects[("b", "life_plan.db/writer-generation.json")]
    assert json.loads(body)["generation"] == 1


def test_newer_claim_fences_the_older_container():
    fake = FakeS3()
    wf, old = _fresh_fence(fake)
    _, new = _fresh_fence(fake)
    old.claim("b", "p", None)
    old.check()  # still the newest: allowed
    new.claim("b", "p", None)
    assert (old.generation, new.generation) == (1, 2)
    old._checked_at = 0  # skip the cache
    with pytest.raises(wf.WriteFencedError):
        old.check()
    # Once fenced, it stays fenced without asking S3 again.
    fake.fail_reads = True
    with pytest.raises(wf.WriteFencedError):
        old.check()
    fake.fail_reads = False
    new._checked_at = 0
    new.check()  # the newest container keeps writing


def test_concurrent_claims_get_distinct_generations():
    """Worst-case race: every container reads the SAME generation, then all of
    them try to write it. Only the conditional put can keep them apart."""
    fake = FakeS3()
    wf, _ = _fresh_fence(fake)
    n = 8
    barrier = threading.Barrier(n, timeout=5)
    real_put = fake.put_object
    raced = threading.local()

    def racing_put(**kw):
        if not getattr(raced, "done", False):  # first attempt of each container
            raced.done = True
            barrier.wait()  # all n have read the same state and now write together
        return real_put(**kw)

    fake.put_object = racing_put
    fences = [wf._Fence() for _ in range(n)]
    for f in fences:
        f._s3 = fake
    threads = [threading.Thread(target=f.claim, args=("b", "p", None)) for f in fences]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    gens = sorted(f.generation for f in fences)
    assert gens == list(range(1, n + 1)), gens  # no two containers share a generation


def test_unreachable_s3_refuses_the_write():
    fake = FakeS3()
    wf, f = _fresh_fence(fake)
    f.claim("b", "p", None)
    fake.fail_reads = True
    f._checked_at = 0
    with pytest.raises(wf.WriteFencedError):
        f.check()


def test_disabled_fence_never_blocks():
    wf, f = _fresh_fence(FakeS3())
    f.check()  # not claimed (local mode / standby): no-op


def test_each_prefix_has_its_own_generation():
    fake = FakeS3()
    wf, a = _fresh_fence(fake)
    _, b = _fresh_fence(fake)
    a.claim("bkt", "life_plan.db-reconciled-1", None)
    b.claim("bkt", "life_plan.db-west-2", None)
    assert a.generation == b.generation == 1


def test_commit_is_refused_after_a_newer_writer_claims(monkeypatch, tmp_path):
    """End to end through SQLAlchemy: the before_commit hook stops the write
    and nothing reaches the database file."""
    monkeypatch.setenv("DB_ROLE", "primary")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/f.db")
    for m in ("database", "dbrole", "writefence"):
        sys.modules.pop(m, None)
    database = importlib.import_module("database")
    wf = importlib.import_module("writefence")
    from sqlalchemy import Column, Integer, MetaData, Table, text

    meta = MetaData()
    t = Table("t", meta, Column("x", Integer))
    meta.create_all(database.engine)

    fake = FakeS3()
    wf.FENCE._s3 = fake
    wf.FENCE.claim("b", "p", None)
    wf.install(database.SessionLocal)

    db = database.SessionLocal()
    db.execute(t.insert().values(x=1))
    db.commit()  # current writer: allowed

    other = wf._Fence()
    other._s3 = fake
    other.claim("b", "p", None)  # a newer container takes over
    wf.FENCE._checked_at = 0

    db.execute(t.insert().values(x=2))
    with pytest.raises(wf.WriteFencedError):
        db.commit()
    db.rollback()
    db.close()
    with database.engine.connect() as c:
        assert [r[0] for r in c.execute(text("select x from t order by x"))] == [1]


def test_fenced_request_returns_503(monkeypatch, tmp_path):
    monkeypatch.setenv("DEPLOY_MODE", "local")
    monkeypatch.setenv("SECRET_KEY", "f" * 40)
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/app.db")
    monkeypatch.setenv("ADMIN_USERNAME", "admin")
    monkeypatch.setenv("ADMIN_PASSWORD", "changeme")
    monkeypatch.delenv("DB_ROLE", raising=False)
    monkeypatch.delenv("DB_REPLICA_BUCKET", raising=False)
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
        } or m.startswith("routes"):
            sys.modules.pop(m, None)
    main = importlib.import_module("main")
    main.seed_admin()
    wf = importlib.import_module("writefence")
    from starlette.testclient import TestClient

    client = TestClient(main.app)
    assert (
        client.post(
            "/api/auth/login", json={"username": "admin", "password": "changeme"}
        ).status_code
        == 200
    )

    fake = FakeS3()
    wf.FENCE._s3 = fake
    wf.FENCE.claim("b", "p", None)
    newer = wf._Fence()
    newer._s3 = fake
    newer.claim("b", "p", None)
    wf.FENCE._checked_at = 0

    r = client.post(
        "/api/profiles/", json={"name": "Must Not Persist", "date_of_birth": "2020-01-01"}
    )
    assert r.status_code == 503
    assert r.headers.get("retry-after") == "5"
    assert client.get("/api/health").json()["config"]["write_fence"]["fenced"] is True
    names = [p["name"] for p in client.get("/api/profiles/").json()]
    assert "Must Not Persist" not in names
    wf.FENCE.enabled = False  # don't leak into other tests


# --- background mode (2026-12-17): the commit path never waits on S3 ---------


def _bg(wf, fake):
    f = wf._Fence()
    f._s3 = fake
    f.claim("b", "p", None)
    f._bg = object()  # background mode without a real thread
    f._ok_at = __import__("time").time()
    return f


def test_background_commit_path_does_not_read_s3():
    fake = FakeS3()
    wf, _ = _fresh_fence(fake)
    f = _bg(wf, fake)
    reads = []
    real = fake.get_object
    fake.get_object = lambda **kw: (reads.append(1), real(**kw))[1]
    for _ in range(20):
        f._checked_at = -1e9  # defeat the old 1 s cache: only background mode avoids the read
        f._ok_at = __import__("time").time()
        f.check()
    assert reads == []


def test_background_tick_fences_after_a_newer_claim():
    fake = FakeS3()
    wf, _ = _fresh_fence(fake)
    f = _bg(wf, fake)
    newer = wf._Fence()
    newer._s3 = fake
    newer.claim("b", "p", None)
    f.tick()
    with pytest.raises(wf.WriteFencedError):
        f.check()


def test_background_refuses_when_reads_keep_failing(monkeypatch):
    fake = FakeS3()
    wf, _ = _fresh_fence(fake)
    f = _bg(wf, fake)
    t0 = __import__("time").time()
    fake.fail_reads = True
    monkeypatch.setattr(wf.time, "time", lambda: t0 + wf.STALE_SECONDS + 1)
    f.tick()
    with pytest.raises(wf.WriteFencedError):
        f.check()
    fake.fail_reads = False
    f.tick()
    f.check()  # recovers: being unconfirmed is not sticky


def test_background_refresher_keeps_running(monkeypatch):
    import time as _t

    fake = FakeS3()
    wf, _ = _fresh_fence(fake)
    f = wf._Fence()
    f._s3 = fake
    f.claim("b", "p", None)
    monkeypatch.setattr(wf, "CHECK_SECONDS", 0.02)
    reads = []
    real = fake.get_object
    fake.get_object = lambda **kw: (reads.append(1), real(**kw))[1]
    f.start_background()
    _t.sleep(0.5)
    assert len(reads) >= 5
    f.check()


def test_adopting_the_entrypoint_claim_starts_the_refresher(monkeypatch, tmp_path):
    fake = FakeS3()
    wf, _ = _fresh_fence(fake)
    monkeypatch.setenv("DB_REPLICA_BUCKET", "b")
    monkeypatch.setenv("LITESTREAM_REPLICA_PATH", "p")
    monkeypatch.delenv("DB_ROLE", raising=False)
    claim = tmp_path / "gen"
    claim.write_text("1")
    monkeypatch.setattr(wf, "CLAIM_FILE", str(claim))
    wf.FENCE._s3 = fake
    other = wf._Fence()
    other._s3 = fake
    other.claim("b", "p", None)  # generation 1 exists
    started = []
    monkeypatch.setattr(wf._Fence, "start_background", lambda self: started.append(1))
    wf.start_if_writer()
    assert started == [1] and wf.FENCE._ok_at > 0
    wf.FENCE.enabled = False
