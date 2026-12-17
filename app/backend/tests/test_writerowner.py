# ruff: noqa: N803  (the fake mirrors boto3's CamelCase keyword arguments)
"""Writer owner record: gate, guard, lease, and the HTTP behaviour.

Uses an in-memory S3 with the same conditional-put rules as the real one
(probed on the DB bucket 2026-12-15) and a controllable clock. Each guard has a
test that fails when the guard is removed (see the mutation list in the PR).
"""

import importlib
import json
import sys
import threading
import time

import pytest
from botocore.exceptions import ClientError


class FakeS3:
    def __init__(self):
        self.objects = {}
        self.lock = threading.Lock()
        self.n = 0
        self.down = False

    def _err(self, code):
        return ClientError({"Error": {"Code": code}}, "op")

    def get_object(self, Bucket, Key):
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


class Clock:
    def __init__(self):
        self.t = 1_000_000.0

    def __call__(self):
        return self.t


@pytest.fixture()
def wo(monkeypatch):
    monkeypatch.setenv("DB_ROLE", "primary")
    sys.modules.pop("writerowner", None)
    mod = importlib.import_module("writerowner")
    clock = Clock()
    monkeypatch.setattr(mod.time, "time", clock)
    mod._clock = clock
    return mod


def store(wo, s3):
    return wo.Store("west-bucket", "us-west-2", client=s3)


BOOT = ("east-bucket", "life_plan.db", "us-east-1")


def test_first_boot_of_east_creates_version_1(wo):
    s3 = FakeS3()
    d = wo.decide_boot(store(wo, s3), "E", BOOT)
    assert d["action"] == "primary" and d["record"]["version"] == 1 and d["record"]["owner"] == "E"


def test_west_never_creates_the_record(wo):
    d = wo.decide_boot(store(wo, FakeS3()), "W", BOOT)
    assert d["action"] == "wait"


def test_returning_east_follows_when_west_owns(wo):
    s3 = FakeS3()
    st = store(wo, s3)
    wo.set_owner(st, "E", *BOOT)
    wo.set_owner(st, "W", "west-bucket", "life_plan.db-west-1", "us-west-2")
    d = wo.decide_boot(st, "E", BOOT)
    assert d["action"] == "follow"
    assert d["record"]["prefix"] == "life_plan.db-west-1" and d["record"]["bucket"] == "west-bucket"


def test_unreadable_record_never_means_primary(wo):
    s3 = FakeS3()
    st = store(wo, s3)
    wo.set_owner(st, "E", *BOOT)
    s3.down = True
    d = wo.decide_boot(st, "E", BOOT)
    assert d["action"] == "wait"  # even though the last known owner was east


def test_nobody_owner_means_east_follows_too(wo):
    s3 = FakeS3()
    st = store(wo, s3)
    wo.set_owner(st, "E", *BOOT)
    wo.set_owner(st, "N", "west-bucket", "p", "us-west-2")
    assert wo.decide_boot(st, "E", BOOT)["action"] == "follow"


def test_concurrent_set_owner_never_reuses_a_version(wo):
    s3 = FakeS3()
    st = store(wo, s3)
    wo.set_owner(st, "E", *BOOT)
    barrier = threading.Barrier(6, timeout=5)
    real = s3.put_object
    first = threading.local()

    def racing(**kw):
        if not getattr(first, "done", False):
            first.done = True
            barrier.wait()
        return real(**kw)

    s3.put_object = racing
    out = []
    ts = [
        threading.Thread(
            target=lambda: out.append(wo.set_owner(st, "W", "b", f"p{i}", "us-west-2")["version"])
        )
        for i in range(6)
    ]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert sorted(out) == list(range(2, 8))


def guard(wo, s3, me="E", version=1):
    g = wo.Guard()
    g.adopt(store(wo, s3), me, version, wo.time.time())
    return g


def test_guard_allows_the_owner(wo):
    s3 = FakeS3()
    st = store(wo, s3)
    wo.set_owner(st, "E", *BOOT)
    g = guard(wo, s3)
    g.check()


def test_guard_fences_when_the_record_changes_owner(wo):
    s3 = FakeS3()
    st = store(wo, s3)
    wo.set_owner(st, "E", *BOOT)
    g = guard(wo, s3)
    g.check()
    wo.set_owner(st, "W", "b", "p", "us-west-2")
    wo._clock.t += 2
    with pytest.raises(wo.OwnerFencedError):
        g.check()
    s3.down = True  # once fenced it stays fenced, even if S3 vanishes or comes back
    with pytest.raises(wo.OwnerFencedError):
        g.check()


def test_guard_fences_on_a_new_version_even_if_owner_is_same(wo):
    """E -> N -> E (a full fail-back): the old east container must not resume;
    its database is stale relative to what was reconciled while it was away."""
    s3 = FakeS3()
    st = store(wo, s3)
    wo.set_owner(st, "E", *BOOT)
    g = guard(wo, s3)
    wo.set_owner(st, "W", "b", "p", "us-west-2")
    wo.set_owner(st, "N", "b", "p", "us-west-2")
    wo.set_owner(st, "E", "b2", "p2", "us-east-1")
    wo._clock.t += 2
    with pytest.raises(wo.OwnerFencedError):
        g.check()


def test_lease_keeps_committing_briefly_then_refuses(wo):
    s3 = FakeS3()
    st = store(wo, s3)
    wo.set_owner(st, "E", *BOOT)
    g = guard(wo, s3)
    g.check()
    s3.down = True
    wo._clock.t += 5
    g.check()  # inside the lease: still allowed
    wo._clock.t += wo.LEASE_SECONDS  # now past it
    with pytest.raises(wo.OwnerFencedError):
        g.check()


def test_lease_recovers_when_the_record_is_readable_again(wo):
    s3 = FakeS3()
    st = store(wo, s3)
    wo.set_owner(st, "E", *BOOT)
    g = guard(wo, s3)
    s3.down = True
    wo._clock.t += wo.LEASE_SECONDS - 5
    g.check()
    s3.down = False
    wo._clock.t += 2
    g.check()  # a good read renews the lease
    s3.down = True
    wo._clock.t += wo.LEASE_SECONDS - 5
    g.check()


def test_frozen_process_rechecks_before_its_next_commit(wo):
    """A paused VM wakes up with a stale cache. The wall clock moved on, so the
    check must go to S3 and find the new owner."""
    s3 = FakeS3()
    st = store(wo, s3)
    wo.set_owner(st, "E", *BOOT)
    g = guard(wo, s3)
    g.check()
    wo.set_owner(st, "W", "b", "p", "us-west-2")
    wo._clock.t += 600  # frozen for ten minutes
    with pytest.raises(wo.OwnerFencedError):
        g.check()


def test_clock_going_backwards_forces_a_reread(wo):
    s3 = FakeS3()
    st = store(wo, s3)
    wo.set_owner(st, "E", *BOOT)
    g = guard(wo, s3)
    g.check()
    wo.set_owner(st, "W", "b", "p", "us-west-2")
    wo._clock.t -= 30
    with pytest.raises(wo.OwnerFencedError):
        g.check()


def test_checks_are_cached_between_commits(wo):
    s3 = FakeS3()
    st = store(wo, s3)
    wo.set_owner(st, "E", *BOOT)
    g = guard(wo, s3)
    g.check()
    reads = []
    real = s3.get_object
    s3.get_object = lambda **kw: (reads.append(1), real(**kw))[1]
    for _ in range(50):
        g.check()
    assert len(reads) == 0  # all inside the cache window: no S3 traffic, no cost
    wo._clock.t += 2
    g.check()
    assert len(reads) == 1


def test_a_burst_of_concurrent_commits_reads_s3_once(wo):
    """Many requests commit at the moment the cache expires. Only one may go to
    S3 (cost, and latency on the commit path); the rest reuse its answer."""
    s3 = FakeS3()
    st = store(wo, s3)
    wo.set_owner(st, "E", *BOOT)
    g = guard(wo, s3)
    g.check()
    wo._clock.t += 2  # cache expired
    reads = []
    real = s3.get_object
    gate = threading.Event()

    def slow(**kw):
        reads.append(1)
        gate.wait(2)  # hold the first reader inside the lock while the others queue
        return real(**kw)

    s3.get_object = slow
    ts = [threading.Thread(target=g.check) for _ in range(8)]
    [x.start() for x in ts]
    time.sleep(0.2)
    gate.set()
    [x.join() for x in ts]
    assert len(reads) == 1


def bg_guard(wo, s3):
    """A guard in background mode, driven by hand instead of by its thread."""
    g = guard(wo, s3)
    g._bg = object()  # marks background mode without starting the thread
    return g


def test_commit_path_never_touches_the_network_in_background_mode(wo):
    """The 2026-12-17 blind-east test: a read inside the commit held SQLite's
    write lock and turned a dead network into HTTP 500s."""
    s3 = FakeS3()
    st = store(wo, s3)
    wo.set_owner(st, "E", *BOOT)
    g = bg_guard(wo, s3)
    calls = []
    s3.get_object = lambda **kw: calls.append(1)
    for _ in range(100):
        g.check()
        wo._clock.t += 0.1
    assert calls == []


def test_background_tick_fences_when_the_record_changes(wo):
    s3 = FakeS3()
    st = store(wo, s3)
    wo.set_owner(st, "E", *BOOT)
    g = bg_guard(wo, s3)
    g.check()
    wo.set_owner(st, "W", "b", "p", "us-west-2")
    g.check()  # the refresher has not run yet: still allowed (bounded by CHECK_SECONDS)
    g.tick()
    with pytest.raises(wo.OwnerFencedError):
        g.check()


def test_background_lease_expires_when_ticks_stop_succeeding(wo):
    s3 = FakeS3()
    st = store(wo, s3)
    wo.set_owner(st, "E", *BOOT)
    g = bg_guard(wo, s3)
    s3.down = True
    for _ in range(int(wo.LEASE_SECONDS) - 2):
        wo._clock.t += 1
        g.tick()
        g.check()  # inside the lease
    wo._clock.t += 5
    g.tick()
    with pytest.raises(wo.OwnerFencedError):
        g.check()


def test_background_lease_recovers_when_a_tick_succeeds(wo):
    s3 = FakeS3()
    st = store(wo, s3)
    wo.set_owner(st, "E", *BOOT)
    g = bg_guard(wo, s3)
    s3.down = True
    wo._clock.t += wo.LEASE_SECONDS + 5
    with pytest.raises(wo.OwnerFencedError):
        g.check()
    s3.down = False
    g.tick()
    g.check()  # refusing for lack of confirmation is not sticky


def test_background_frozen_process_refuses_until_reconfirmed(wo):
    s3 = FakeS3()
    st = store(wo, s3)
    wo.set_owner(st, "E", *BOOT)
    g = bg_guard(wo, s3)
    wo.set_owner(st, "W", "b", "p", "us-west-2")
    wo._clock.t += 600  # the whole process was frozen
    with pytest.raises(wo.OwnerFencedError):
        g.check()  # stale beyond the lease: refused before any refresh


def test_background_clock_going_backwards_refuses_until_reconfirmed(wo):
    s3 = FakeS3()
    st = store(wo, s3)
    wo.set_owner(st, "E", *BOOT)
    g = bg_guard(wo, s3)
    wo._clock.t -= 30
    with pytest.raises(wo.OwnerFencedError):
        g.check()
    g.tick()
    g.check()


def test_start_background_runs_a_real_thread(wo, monkeypatch):
    s3 = FakeS3()
    st = store(wo, s3)
    wo.set_owner(st, "E", *BOOT)
    monkeypatch.setattr(wo, "CHECK_SECONDS", 0.05)
    monkeypatch.setattr(wo.time, "sleep", time.sleep)  # a real thread needs a real sleep
    monkeypatch.setattr(wo.time, "time", time.time)
    g = wo.Guard()
    g.adopt(st, "E", 1, time.time())
    g.start_background()
    wo.set_owner(st, "W", "b", "p", "us-west-2")
    for _ in range(100):
        if g.fenced:
            break
        time.sleep(0.05)
    assert g.fenced


def test_the_refresher_keeps_running_and_keeps_the_lease_fresh(wo, monkeypatch):
    """If the refresher died after one pass, the lease would run out and every
    write would be refused with the record perfectly readable."""
    s3 = FakeS3()
    st = store(wo, s3)
    wo.set_owner(st, "E", *BOOT)
    monkeypatch.setattr(wo, "CHECK_SECONDS", 0.02)
    monkeypatch.setattr(wo.time, "sleep", time.sleep)
    monkeypatch.setattr(wo.time, "time", time.time)
    g = wo.Guard()
    g.adopt(st, "E", 1, time.time())
    reads = []
    real = s3.get_object
    s3.get_object = lambda **kw: (reads.append(1), real(**kw))[1]
    g.start_background()
    time.sleep(0.5)
    assert len(reads) >= 5, "the refresher stopped after its first pass"
    assert time.time() - g.last_ok < 0.2


def test_startup_starts_the_refresher_and_confirms_once(wo, monkeypatch, tmp_path):
    """start_if_writer is the only place that turns the guard on in production."""
    s3 = FakeS3()
    st = store(wo, s3)
    wo.set_owner(st, "E", *BOOT)
    f = tmp_path / "o.json"
    f.write_text(json.dumps({"id": "E", "version": 1, "read_at": wo.time.time() - 3}))
    monkeypatch.setenv("WRITER_RECORD_BUCKET", "west-bucket")
    monkeypatch.setattr(wo, "OWNER_FILE", str(f))
    monkeypatch.setattr(wo, "_store_from_env", lambda: st)
    started = []
    monkeypatch.setattr(wo.Guard, "start_background", lambda self: started.append(1))
    wo.start_if_writer()
    assert started == [1]
    assert (
        wo.OWNER.enabled and wo.OWNER.last_ok == wo.time.time()
    )  # confirmed at startup, not 3 s ago
    wo.OWNER.enabled = False


def test_disabled_guard_never_blocks(wo):
    wo.Guard().check()


def test_gate_waits_out_the_drain_after_a_takeover(wo, monkeypatch, tmp_path, capsys):
    s3 = FakeS3()
    st = store(wo, s3)
    wo.set_owner(st, "E", *BOOT)
    wo.set_owner(st, "W", "west-bucket", "life_plan.db-west-1", "us-west-2")
    monkeypatch.setenv("WRITER_RECORD_BUCKET", "west-bucket")
    monkeypatch.setenv("WRITER_ID", "W")
    monkeypatch.setenv("DB_REPLICA_BUCKET", "west-bucket")
    monkeypatch.setattr(wo, "OWNER_FILE", str(tmp_path / "o.json"))
    monkeypatch.setattr(wo, "_store_from_env", lambda: st)
    slept = []
    monkeypatch.setattr(wo.time, "sleep", lambda s: slept.append(s))
    assert wo._gate() == 0
    assert slept and 0 < slept[0] <= wo.DRAIN_SECONDS  # it drained
    assert json.load(open(tmp_path / "o.json"))["version"] == 2


def test_gate_prints_follow_settings_for_a_returning_east(wo, monkeypatch, tmp_path, capsys):
    s3 = FakeS3()
    st = store(wo, s3)
    wo.set_owner(st, "E", *BOOT)
    wo.set_owner(st, "W", "west-bucket", "life_plan.db-west-1", "us-west-2")
    monkeypatch.setenv("WRITER_RECORD_BUCKET", "west-bucket")
    monkeypatch.setenv("WRITER_ID", "E")
    monkeypatch.setenv("DB_REPLICA_BUCKET", "east-bucket")
    monkeypatch.setattr(wo, "OWNER_FILE", str(tmp_path / "o.json"))
    monkeypatch.setattr(wo, "_store_from_env", lambda: st)
    assert wo._gate() == 0
    out = capsys.readouterr().out
    assert "export DB_ROLE=standby" in out
    assert "export DB_REPLICA_BUCKET=west-bucket" in out
    assert "export LITESTREAM_REPLICA_PATH=life_plan.db-west-1" in out
    assert "export WRITER_DEMOTED=1" in out
    assert not (tmp_path / "o.json").exists()  # a follower holds no writer file


def test_gate_refuses_when_the_record_stays_unreadable(wo, monkeypatch, tmp_path):
    s3 = FakeS3()
    st = store(wo, s3)
    wo.set_owner(st, "E", *BOOT)
    s3.down = True
    monkeypatch.setenv("WRITER_RECORD_BUCKET", "west-bucket")
    monkeypatch.setenv("WRITER_ID", "E")
    monkeypatch.setenv("DB_REPLICA_BUCKET", "east-bucket")
    monkeypatch.setenv("WRITER_GATE_WAIT_SECONDS", "0")
    monkeypatch.setattr(wo, "_store_from_env", lambda: st)
    monkeypatch.setattr(wo, "OWNER_FILE", str(tmp_path / "o.json"))
    # the clock is frozen in tests, so make each wait advance it
    monkeypatch.setattr(wo.time, "sleep", lambda s: setattr(wo._clock, "t", wo._clock.t + s))
    assert wo._gate() == 3
    assert not (tmp_path / "o.json").exists()


def test_http_503_and_unhealthy_when_fenced(monkeypatch, tmp_path):
    monkeypatch.setenv("DEPLOY_MODE", "local")
    monkeypatch.setenv("SECRET_KEY", "f" * 40)
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/app.db")
    monkeypatch.setenv("ADMIN_USERNAME", "admin")
    monkeypatch.setenv("ADMIN_PASSWORD", "changeme")
    monkeypatch.delenv("DB_ROLE", raising=False)
    monkeypatch.delenv("DB_REPLICA_BUCKET", raising=False)
    monkeypatch.delenv("WRITER_DEMOTED", raising=False)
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
        } or m.startswith("routes"):
            sys.modules.pop(m, None)
    main = importlib.import_module("main")
    main.seed_admin()
    wo = importlib.import_module("writerowner")
    from starlette.testclient import TestClient

    client = TestClient(main.app)
    assert (
        client.post(
            "/api/auth/login", json={"username": "admin", "password": "changeme"}
        ).status_code
        == 200
    )
    s3 = FakeS3()
    st = wo.Store("west-bucket", None, client=s3)
    wo.set_owner(st, "E", *BOOT)
    wo.OWNER.adopt(st, "E", 1, time.time())
    wo.OWNER._checked_at = 0.0
    assert client.get("/api/health").status_code == 200
    wo.set_owner(st, "W", "b", "p", "us-west-2")
    wo.OWNER._checked_at = 0.0
    r = client.post(
        "/api/profiles/", json={"name": "Must Not Persist", "date_of_birth": "2020-01-01"}
    )
    assert r.status_code == 503 and r.headers.get("retry-after") == "5"
    h = client.get("/api/health")
    assert h.status_code == 503 and h.json()["status"] == "not_owner"
    assert "Must Not Persist" not in [p["name"] for p in client.get("/api/profiles/").json()]
    wo.OWNER.enabled = False


def test_health_is_503_for_a_demoted_boot(monkeypatch, tmp_path):
    monkeypatch.setenv("DEPLOY_MODE", "local")
    monkeypatch.setenv("SECRET_KEY", "f" * 40)
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/app2.db")
    monkeypatch.setenv("ADMIN_USERNAME", "admin")
    monkeypatch.setenv("ADMIN_PASSWORD", "changeme")
    monkeypatch.setenv("WRITER_DEMOTED", "1")
    monkeypatch.setenv("DB_ROLE", "standby")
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
        } or m.startswith("routes"):
            sys.modules.pop(m, None)
    main = importlib.import_module("main")
    from starlette.testclient import TestClient

    r = TestClient(main.app).get("/api/health")
    assert r.status_code == 503 and r.json()["status"] == "not_owner"
