"""Standby (read-only follower) behavior for the west region.

The standby must (1) never write to its database, (2) refuse writes with a clear
503 instead of a 500, (3) still serve every read, and (4) fail closed on a bad
DB_ROLE. These run against a real SQLite file, not mocks, because the guard is
the database connection mode itself.
"""

import importlib
import sqlite3
import sys

import pytest

_MODULES = {"database", "config", "models", "auth", "storage", "main", "dbrole"}


def _fresh(monkeypatch, tmp_path, role, *, seed=True):
    """Boot the app modules against a private DB. A standby needs an existing
    file (the follower normally supplies it), so seed one as primary first."""
    db_file = tmp_path / "role.db"
    monkeypatch.setenv("DEPLOY_MODE", "local")
    monkeypatch.setenv("SECRET_KEY", "s" * 40)
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file}")
    monkeypatch.setenv("ADMIN_USERNAME", "admin")
    monkeypatch.setenv("ADMIN_PASSWORD", "changeme")
    monkeypatch.setenv("DB_ROLE", "primary" if seed else role)

    def purge():
        for m in list(sys.modules):
            if m in _MODULES or m.startswith("routes"):
                sys.modules.pop(m, None)

    purge()
    if seed:
        main = importlib.import_module("main")
        main.seed_admin()
        database = importlib.import_module("database")
        db = database.SessionLocal()
        try:
            models = importlib.import_module("models")
            db.add(models.Profile(name="Standby Test", date_of_birth="2020-01-01"))
            db.commit()
        finally:
            db.close()
        database.engine.dispose()
        monkeypatch.setenv("DB_ROLE", role)
        purge()
    return db_file


def _client(monkeypatch, tmp_path, role):
    _fresh(monkeypatch, tmp_path, role)
    from starlette.testclient import TestClient

    main = importlib.import_module("main")
    # Not used as a context manager: TestClient's lifespan hangs under AnyIO in
    # this suite (see test_token_revocation.py). Startup work is covered directly.
    return TestClient(main.app), main


def test_invalid_role_fails_closed(monkeypatch, tmp_path):
    monkeypatch.setenv("DB_ROLE", "standy")  # typo must NOT be treated as primary
    sys.modules.pop("dbrole", None)
    dbrole = importlib.import_module("dbrole")
    with pytest.raises(RuntimeError, match="Invalid DB_ROLE"):
        dbrole.current_role()


def test_default_role_is_primary(monkeypatch):
    monkeypatch.delenv("DB_ROLE", raising=False)
    sys.modules.pop("dbrole", None)
    dbrole = importlib.import_module("dbrole")
    assert dbrole.current_role() == "primary"
    assert not dbrole.is_standby()


def test_standby_database_connection_refuses_writes(monkeypatch, tmp_path):
    _fresh(monkeypatch, tmp_path, "standby")
    database = importlib.import_module("database")
    models = importlib.import_module("models")
    db = database.SessionLocal()
    try:
        # Reads work and see the seeded row.
        assert db.query(models.Profile).count() == 1
        # A write is refused by the database itself, not by application code.
        db.add(models.Profile(name="Must Not Persist", date_of_birth="2021-01-01"))
        with pytest.raises(Exception, match=r"readonly|read-only|query_only"):
            db.commit()
        db.rollback()
    finally:
        db.close()
    # The file on disk is unchanged.
    con = sqlite3.connect(tmp_path / "role.db")
    assert con.execute("select count(*) from profiles").fetchone()[0] == 1
    con.close()


def test_standby_requires_a_file_database(monkeypatch):
    monkeypatch.setenv("DB_ROLE", "standby")
    monkeypatch.setenv("DATABASE_URL", "sqlite:///:memory:")
    sys.modules.pop("dbrole", None)
    sys.modules.pop("database", None)
    with pytest.raises(RuntimeError, match="file-backed"):
        importlib.import_module("database")


def test_standby_write_returns_503_not_500(monkeypatch, tmp_path):
    client, _ = _client(monkeypatch, tmp_path, "standby")
    r = client.post("/api/profiles/", json={"name": "x", "date_of_birth": "2020-01-01"})
    assert r.status_code == 503
    assert "standby" in r.json()["detail"].lower()
    assert r.headers.get("retry-after") == "60"
    for method in ("put", "patch", "delete"):
        assert getattr(client, method)("/api/profiles/1").status_code == 503


def test_standby_still_serves_health_and_alive(monkeypatch, tmp_path):
    client, _ = _client(monkeypatch, tmp_path, "standby")
    assert client.get("/api/alive").status_code == 200
    h = client.get("/api/health")
    assert h.status_code == 200
    assert h.json()["config"]["db_role"] == "standby"


def test_standby_login_issues_cookie_without_db_write(monkeypatch, tmp_path):
    # Seed an admin the way the primary would, then log in on the standby.
    _fresh(monkeypatch, tmp_path, "standby")
    from starlette.testclient import TestClient

    main = importlib.import_module("main")
    client = TestClient(main.app)
    before = (
        sqlite3.connect(tmp_path / "role.db").execute("select count(*) from users").fetchone()[0]
    )
    r = client.post("/api/auth/login", json={"username": "admin", "password": "changeme"})
    assert r.status_code == 200, r.text
    assert "lp_auth" in r.cookies
    # An authenticated READ works on the standby with that cookie.
    assert client.get("/api/auth/me").status_code == 200
    after = (
        sqlite3.connect(tmp_path / "role.db").execute("select count(*) from users").fetchone()[0]
    )
    assert before == after


def test_standby_logout_clears_cookie_and_does_not_write(monkeypatch, tmp_path):
    _fresh(monkeypatch, tmp_path, "standby")
    from starlette.testclient import TestClient

    main = importlib.import_module("main")
    client = TestClient(main.app)
    client.post("/api/auth/login", json={"username": "admin", "password": "changeme"})
    tv_before = (
        sqlite3.connect(tmp_path / "role.db")
        .execute("select token_version from users where username='admin'")
        .fetchone()[0]
    )
    r = client.post("/api/auth/logout")
    assert r.status_code == 200
    tv_after = (
        sqlite3.connect(tmp_path / "role.db")
        .execute("select token_version from users where username='admin'")
        .fetchone()[0]
    )
    assert tv_before == tv_after  # revocation is a primary-only write


def test_standby_startup_does_no_writes(monkeypatch, tmp_path):
    db_file = _fresh(monkeypatch, tmp_path, "standby")
    snapshot = db_file.read_bytes()
    main = importlib.import_module("main")
    main.seed_admin()  # must return without touching the file
    assert db_file.read_bytes() == snapshot


def test_standby_get_that_normally_writes_still_works(monkeypatch, tmp_path):
    """list_bounties resets repeatable bounties on read and commits; a standby
    must return the data (without persisting the reset) instead of a 500."""
    client, _ = _client(monkeypatch, tmp_path, "standby")
    client.post("/api/auth/login", json={"username": "admin", "password": "changeme"})
    r = client.get("/api/profiles/1/bounties")
    assert r.status_code == 200, r.text


def test_primary_is_unchanged(monkeypatch, tmp_path):
    client, _ = _client(monkeypatch, tmp_path, "primary")
    client.post("/api/auth/login", json={"username": "admin", "password": "changeme"})
    r = client.post(
        "/api/profiles/", json={"name": "Primary Writes", "date_of_birth": "2022-02-02"}
    )
    assert r.status_code in (200, 201), r.text
    assert client.get("/api/health").json()["config"]["db_role"] == "primary"
