"""Archive -> delete (with handshake) -> restore round-trip integrity.

Exercises the full backup/restore story end-to-end at the route-function level
(no HTTP client needed): populate a profile across every table incl. an
attachment + avatar blob in storage, archive it to a zip, require the archive
token to delete, confirm the DB + blobs are gone, then restore from the zip and
confirm everything (rows + blobs + original IDs) comes back.
"""

import importlib
import sys
from datetime import datetime, timedelta

import pytest
from fastapi import HTTPException

pytestmark = pytest.mark.archive


def _run(coro):
    """Run a coroutine in a test-owned loop without polluting global loop state."""
    import asyncio

    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


@pytest.fixture
def ctx(monkeypatch, tmp_path):
    monkeypatch.setenv("DEPLOY_MODE", "local")
    monkeypatch.setenv("SECRET_KEY", "z" * 40)
    for mod in (
        "config",
        "database",
        "models",
        "auth",
        "storage",
        "main",
        "routes.archive",
    ):
        sys.modules.pop(mod, None)

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    database = importlib.import_module("database")
    models = importlib.import_module("models")
    storage = importlib.import_module("storage")
    importlib.import_module("main")
    archive = importlib.import_module("routes.archive")

    # Point local storage at a temp dir so blob save/read/delete is isolated.
    monkeypatch.setattr(storage, "UPLOAD_DIR", tmp_path)
    storage.get_storage.cache_clear()
    monkeypatch.setattr(storage.LocalStorage, "__init__", lambda self: None)

    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    TestSession = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    database.Base.metadata.create_all(bind=engine)
    return archive, models, storage, TestSession()


class _Admin:
    role = None
    id = 1


def _seed(models, storage, db):
    st = storage.get_storage()
    st.save("avatar_x.png", b"AVATARBYTES", "image/png")
    profile = models.Profile(name="RoundTrip", date_of_birth="2015-01-01", avatar="avatar_x.png")
    db.add(profile)
    db.flush()
    pid = profile.id

    entry = models.PillarEntry(
        profile_id=pid, pillar=models.Pillar.heritage, title="entry", is_milestone=1
    )
    db.add(entry)
    db.flush()
    st.save("att_1.jpg", b"ATTACHMENTBYTES", "image/jpeg")
    db.add(
        models.EventAttachment(
            entry_id=entry.id, filename="att_1.jpg", original_name="a.jpg", mime_type="image/jpeg"
        )
    )
    bounty = models.Bounty(profile_id=pid, tier=models.BountyTier.bronze, title="b")
    db.add(bounty)
    db.flush()
    db.add(models.BountyLog(bounty_id=bounty.id, author="parent", content="log"))
    db.add(models.DiscernmentJournal(profile_id=pid, category="faith", title="t", reflection="r"))
    db.add(models.WishlistItem(profile_id=pid, title="bike", cost_cents=1000))
    db.commit()
    return pid


@pytest.mark.integration
def test_archive_delete_restore_roundtrip(ctx):
    archive, models, storage, db = ctx
    admin = _Admin()
    admin.role = models.Role.admin

    pid = _seed(models, storage, db)

    # ARCHIVE -> stream zip + token.
    resp = archive.archive_profile(profile_id=pid, db=db, current_user=admin)
    token = resp.headers["X-Archive-Token"]

    # Consume the StreamingResponse body (sync or async iterator of bytes/str).
    async def _drain(it):
        chunks = []
        async for c in it:
            chunks.append(c if isinstance(c, bytes) else c.encode())
        return b"".join(chunks)

    zip_bytes = _run(_drain(resp.body_iterator))
    assert zip_bytes[:2] == b"PK"  # a real zip

    # DELETE without a token must fail.
    with pytest.raises(HTTPException) as bad:
        archive.delete_profile(profile_id=pid, archive_token="garbage", db=db, current_user=admin)
    assert bad.value.status_code == 403

    # DELETE with the token removes rows AND blobs.
    archive.delete_profile(profile_id=pid, archive_token=token, db=db, current_user=admin)
    assert db.query(models.Profile).filter(models.Profile.id == pid).first() is None
    assert db.query(models.BountyLog).count() == 0
    assert storage.get_storage().read("avatar_x.png") is None
    assert storage.get_storage().read("att_1.jpg") is None

    # RESTORE from the archive recreates everything with the ORIGINAL id.
    class _UF:
        async def read(self):
            return zip_bytes

    result = _run(archive.restore_profile(file=_UF(), db=db, _=admin))
    assert result["profile_id"] == pid
    assert db.query(models.Profile).filter(models.Profile.id == pid).first() is not None
    assert db.query(models.DiscernmentJournal).filter_by(profile_id=pid).count() == 1
    assert db.query(models.WishlistItem).filter_by(profile_id=pid).count() == 1
    assert db.query(models.BountyLog).count() == 1  # grandchild restored
    # Blobs restored.
    assert storage.get_storage().read("avatar_x.png") == b"AVATARBYTES"
    assert storage.get_storage().read("att_1.jpg") == b"ATTACHMENTBYTES"

    # Restoring again (id now exists) must hard-fail.
    class _UF2:
        async def read(self):
            return zip_bytes

    with pytest.raises(HTTPException) as conflict:
        _run(archive.restore_profile(file=_UF2(), db=db, _=admin))
    assert conflict.value.status_code == 409


def test_delete_requires_matching_profile_token(ctx):
    archive, models, storage, db = ctx
    admin = _Admin()
    admin.role = models.Role.admin
    pid = _seed(models, storage, db)
    # A token minted for a DIFFERENT profile must not authorize this delete.
    other_token = archive._mint_archive_token(pid + 999, admin.id)
    with pytest.raises(HTTPException) as exc:
        archive.delete_profile(profile_id=pid, archive_token=other_token, db=db, current_user=admin)
    assert exc.value.status_code == 403


def test_archive_token_bound_to_acting_user(ctx):
    archive, models, storage, db = ctx
    admin = _Admin()
    admin.role = models.Role.admin
    admin.id = 1
    pid = _seed(models, storage, db)
    # A token minted for user 1 must NOT authorize a delete by a different user.
    token = archive._mint_archive_token(pid, 1)

    other = _Admin()
    other.role = models.Role.admin
    other.id = 2
    with pytest.raises(HTTPException) as exc:
        archive.delete_profile(profile_id=pid, archive_token=token, db=db, current_user=other)
    assert exc.value.status_code == 403


def _make_archive_zip(archive, profile_id, upload_entries):
    """Build a minimal valid archive .zip with the given uploads/ entries
    (list of (name, bytes)) for restore-hardening tests."""
    import io
    import json
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("manifest.json", json.dumps({"archive_version": archive.ARCHIVE_VERSION}))
        zf.writestr(
            "profile/profile.json",
            json.dumps({"id": profile_id, "name": "X", "date_of_birth": "2020-01-01"}),
        )
        for name, data in upload_entries:
            zf.writestr(name, data)
    return buf.getvalue()


def test_restore_rejects_path_escape_upload_key(ctx):
    archive, models, storage, db = ctx
    admin = _Admin()
    admin.role = models.Role.admin
    zip_bytes = _make_archive_zip(archive, 4242, [("uploads/../evil.png", b"X")])

    class _UF:
        async def read(self):
            return zip_bytes

    with pytest.raises(HTTPException) as exc:
        _run(archive.restore_profile(file=_UF(), db=db, _=admin))
    assert exc.value.status_code == 400


def test_restore_refuses_to_overwrite_existing_blob(ctx):
    archive, models, storage, db = ctx
    admin = _Admin()
    admin.role = models.Role.admin
    # Pre-existing blob that a malicious archive tries to clobber.
    storage.get_storage().save("victim.png", b"ORIGINAL", "image/png")
    zip_bytes = _make_archive_zip(archive, 4243, [("uploads/victim.png", b"HACKED")])

    class _UF:
        async def read(self):
            return zip_bytes

    with pytest.raises(HTTPException) as exc:
        _run(archive.restore_profile(file=_UF(), db=db, _=admin))
    assert exc.value.status_code == 409
    # The original blob is untouched.
    assert storage.get_storage().read("victim.png") == b"ORIGINAL"


def test_delete_profile_removes_media_contacts_and_messages(ctx):
    """Regression (2026-12-14): the full delete left gallery media, its files,
    contacts, drafts, messages and share grants behind."""
    archive, models, storage, db = ctx
    admin = _Admin()
    admin.role = models.Role.admin
    pid = _seed(models, storage, db)
    other = models.Profile(name="Keeps Shared Contact", date_of_birth="2016-01-01")
    db.add(other)
    db.flush()

    storage.get_storage().save("gallery_1.jpg", b"GALLERYBYTES", "image/jpeg")
    media = models.ProfileMedia(
        profile_id=pid,
        storage_key="gallery_1.jpg",
        original_name="g.jpg",
        mime_type="image/jpeg",
        media_type="photo",
    )
    db.add(media)
    db.flush()
    db.add(
        models.MediaShareGrant(
            profile_id=pid,
            media_id=media.id,
            token_hash="h" * 64,
            expires_at=datetime.utcnow() + timedelta(days=1),
        )
    )
    only_here = models.Contact(display_name="Only Here")
    shared = models.Contact(display_name="Shared")
    db.add_all([only_here, shared])
    db.flush()
    db.add(models.ContactMethod(contact_id=only_here.id, channel="email", address="o@example.com"))
    db.add_all(
        [
            models.ProfileContactLink(profile_id=pid, contact_id=only_here.id, roles="other"),
            models.ProfileContactLink(profile_id=pid, contact_id=shared.id, roles="other"),
            models.ProfileContactLink(profile_id=other.id, contact_id=shared.id, roles="other"),
        ]
    )
    db.add(models.MessageDraft(profile_id=pid))
    db.add(
        models.Message(
            profile_id=pid,
            recipient_contact_id=only_here.id,
            recipient_address="o@example.com",
            idempotency_key="del-prof-1",
        )
    )
    db.commit()

    resp = archive.archive_profile(profile_id=pid, db=db, current_user=admin)
    archive.delete_profile(
        profile_id=pid, archive_token=resp.headers["X-Archive-Token"], db=db, current_user=admin
    )

    def n(model, **kw):
        return db.query(model).filter_by(**kw).count()

    assert n(models.ProfileMedia, profile_id=pid) == 0
    assert storage.get_storage().read("gallery_1.jpg") is None
    assert n(models.MediaShareGrant, profile_id=pid) == 0
    assert n(models.MessageDraft, profile_id=pid) == 0
    assert n(models.Message, profile_id=pid) == 0
    assert n(models.ProfileContactLink, profile_id=pid) == 0
    assert n(models.Contact, id=only_here.id) == 0  # used only here: gone
    assert n(models.ContactMethod, contact_id=only_here.id) == 0
    assert n(models.Contact, id=shared.id) == 1  # still used by another profile
    assert n(models.ProfileContactLink, contact_id=shared.id) == 1
