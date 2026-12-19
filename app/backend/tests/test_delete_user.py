"""Admin-only user deletion: DELETE /api/auth/users/{id}?confirm_username=...

Route-function level (no HTTP client), matching the repo convention. The rules:
only an admin; the username must be typed; never yourself or the last admin; and
never a user that any row still points at (nothing cascades, nothing is orphaned).
"""

import importlib
import sys

import pytest
from fastapi import HTTPException


@pytest.fixture
def ctx(monkeypatch):
    monkeypatch.setenv("DEPLOY_MODE", "local")
    monkeypatch.setenv("SECRET_KEY", "z" * 40)
    for mod in ("config", "database", "models", "auth", "main", "routes.users"):
        sys.modules.pop(mod, None)

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    database = importlib.import_module("database")
    models = importlib.import_module("models")
    importlib.import_module("auth")
    importlib.import_module("main")
    users = importlib.import_module("routes.users")

    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    database.Base.metadata.create_all(bind=engine)
    db = sessionmaker(autocommit=False, autoflush=False, bind=engine)()

    def mk(name, role):
        u = models.User(username=name, hashed_password="x", display_name=name, role=role)
        db.add(u)
        db.flush()
        return u

    admin = mk("admin", models.Role.admin)
    other_admin = mk("admin2", models.Role.admin)
    ro = mk("drill-ro-1", models.Role.readonly)
    child = mk("kid", models.Role.child)
    db.commit()
    return users, models, db, admin, other_admin, ro, child


def _delete(users, db, target, who, confirm=None):
    return users.delete_user(
        target.id,
        confirm_username=target.username if confirm is None else confirm,
        db=db,
        admin=who,
    )


def test_deletes_an_unreferenced_account(ctx):
    users, models, db, admin, other, ro, child = ctx
    _delete(users, db, ro, admin)
    assert db.query(models.User).filter(models.User.id == ro.id).first() is None
    # Everyone else is untouched.
    assert db.query(models.User).count() == 3


def test_wrong_or_missing_confirmation_deletes_nothing(ctx):
    users, models, db, admin, other, ro, child = ctx
    for bad in ("", "drill-ro", "DRILL-RO-1", "admin"):
        with pytest.raises(HTTPException) as err:
            users.delete_user(ro.id, confirm_username=bad, db=db, admin=admin)
        assert err.value.status_code == 400
    assert db.query(models.User).count() == 4


def test_unknown_id_is_404(ctx):
    users, models, db, admin, other, ro, child = ctx
    with pytest.raises(HTTPException) as err:
        users.delete_user(9999, confirm_username="x", db=db, admin=admin)
    assert err.value.status_code == 404


def test_cannot_delete_yourself(ctx):
    users, models, db, admin, other, ro, child = ctx
    with pytest.raises(HTTPException) as err:
        _delete(users, db, admin, admin)
    assert err.value.status_code == 409
    assert db.query(models.User).filter(models.User.id == admin.id).first() is not None


def test_cannot_delete_the_last_admin(ctx):
    users, models, db, admin, other, ro, child = ctx
    db.delete(other)
    db.commit()
    # `admin` is now the only admin; a different admin identity tries to remove it.
    ghost = models.User(
        username="ghost", hashed_password="x", display_name="g", role=models.Role.admin, id=99
    )
    with pytest.raises(HTTPException) as err:
        users.delete_user(admin.id, confirm_username="admin", db=db, admin=ghost)
    assert err.value.status_code == 409 and "last admin" in err.value.detail


def test_one_admin_may_delete_another_when_two_exist(ctx):
    users, models, db, admin, other, ro, child = ctx
    _delete(users, db, other, admin)
    assert db.query(models.User).filter(models.User.id == other.id).first() is None


def test_a_childs_linked_profile_blocks_deletion(ctx):
    users, models, db, admin, other, ro, child = ctx
    db.add(models.Profile(name="Kid", date_of_birth="2020-01-01", user_id=child.id))
    db.commit()
    with pytest.raises(HTTPException) as err:
        _delete(users, db, child, admin)
    assert err.value.status_code == 409 and "profiles.user_id" in err.value.detail
    assert db.query(models.User).filter(models.User.id == child.id).first() is not None


def test_profile_access_blocks_deletion(ctx):
    users, models, db, admin, other, ro, child = ctx
    p = models.Profile(name="Kid", date_of_birth="2020-01-01")
    db.add(p)
    db.flush()
    db.add(models.ProfileAccess(user_id=ro.id, profile_id=p.id))
    db.commit()
    with pytest.raises(HTTPException) as err:
        _delete(users, db, ro, admin)
    assert err.value.status_code == 409 and "profile_access.user_id" in err.value.detail


def test_every_table_that_points_at_users_is_checked(ctx):
    """The guard reads the foreign keys from the schema, so a new table is covered."""
    users, models, db, admin, other, ro, child = ctx
    database = sys.modules["database"]
    pointing = {
        f"{t.name}.{fk.parent.name}"
        for t in database.Base.metadata.sorted_tables
        for fk in t.foreign_keys
        if fk.column.table.name == "users"
    }
    assert {
        "profiles.user_id",
        "profile_access.user_id",
        "profile_media.owner_id",
        "contacts.owner_id",
        "message_drafts.author_id",
        "media_share_grants.created_by",
    } <= pointing
    # And a reference through ANY of them is reported, not just the two tested above.
    p = models.Profile(name="Kid", date_of_birth="2020-01-01")
    db.add(p)
    db.flush()
    db.add(models.Contact(display_name="c", kind="individual", owner_id=ro.id))
    db.commit()
    assert users._user_references(db, ro.id) == {"contacts.owner_id": 1}
    with pytest.raises(HTTPException) as err:
        _delete(users, db, ro, admin)
    assert err.value.status_code == 409 and "contacts.owner_id" in err.value.detail


def test_only_admins_can_reach_the_route(ctx):
    """The route depends on require_admin; read-only and child users are refused."""
    users, models, db, admin, other, ro, child = ctx
    auth = sys.modules["auth"]
    for who in (ro, child):
        with pytest.raises(HTTPException) as err:
            auth.require_admin(current_user=who)
        assert err.value.status_code == 403
    route = next(r for r in users.router.routes if r.path == "/api/auth/users/{user_id}")
    deps = [d.call for d in route.dependant.dependencies]
    assert auth.require_admin in deps
