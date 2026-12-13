"""Database connection and session management."""

import os
from pathlib import Path

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, sessionmaker

import dbrole

# Default to a file next to the backend; allow override via DATABASE_URL so
# tests (and local experiments) don't clobber the dev database.
DB_PATH = Path(__file__).parent / "life_plan.db"
DATABASE_URL = os.getenv("DATABASE_URL", f"sqlite:///{DB_PATH}")


def _engine_url_and_args(url: str) -> tuple[str, dict]:
    """On a standby, open the SQLite file read-only so a write cannot happen.

    The standby region follows the primary's replica (a separate process
    updates the file). If the app also wrote to it, the file would diverge from
    the replica and the follower would fail or, worse, apply changes on top of
    local ones. Two independent guards: the connection is opened with
    mode=ro, and every connection sets PRAGMA query_only=ON. Primary/local use
    is unchanged.
    """
    args: dict = {"check_same_thread": False}
    if not dbrole.is_standby():
        return url, args
    if not url.startswith("sqlite:///") or ":memory:" in url:
        raise RuntimeError("DB_ROLE=standby requires a file-backed SQLite DATABASE_URL")
    path = url[len("sqlite:///") :]
    return f"sqlite:///file:{path}?mode=ro&uri=true", args


_url, _connect_args = _engine_url_and_args(DATABASE_URL)
engine = create_engine(_url, connect_args=_connect_args)

if dbrole.is_standby():

    @event.listens_for(engine, "connect")
    def _standby_query_only(dbapi_conn, _record):  # pragma: no cover - exercised in tests
        dbapi_conn.execute("PRAGMA query_only = ON")


SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


class Base(DeclarativeBase):
    pass


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def ensure_columns():
    """Idempotent, additive SQLite migration: add any missing columns.

    SQLAlchemy's create_all() creates missing tables but never alters existing
    ones, so new nullable columns on an existing DB must be added here. Safe to
    run on every boot — each ALTER only fires if the column is absent.
    """
    from sqlalchemy import text

    # column_name -> ALTER TABLE ... ADD COLUMN clause
    wanted = {
        "email": "email VARCHAR(255)",
        "must_change_password": "must_change_password INTEGER NOT NULL DEFAULT 0",
        "setup_token_hash": "setup_token_hash VARCHAR(255)",
        "setup_token_expires": "setup_token_expires DATETIME",
        "token_version": "token_version INTEGER NOT NULL DEFAULT 0",
    }
    with engine.begin() as conn:
        existing = {row[1] for row in conn.execute(text("PRAGMA table_info(users)"))}
        for col, clause in wanted.items():
            if col not in existing:
                conn.execute(text(f"ALTER TABLE users ADD COLUMN {clause}"))

        # discernment_journal.created_by: author of each reflection. Existing
        # rows default to 'child' (treat pre-existing reflections as the child's
        # private diary) so parents cannot retroactively read them.
        dj_cols = {row[1] for row in conn.execute(text("PRAGMA table_info(discernment_journal)"))}
        if dj_cols and "created_by" not in dj_cols:
            conn.execute(
                text(
                    "ALTER TABLE discernment_journal "
                    "ADD COLUMN created_by VARCHAR(20) NOT NULL DEFAULT 'child'"
                )
            )

        # profile_contact_links.relationship_subtype: optional family/role sub-type
        # (e.g. family -> "mother"). Additive; existing links default to NULL.
        pcl_cols = {
            row[1] for row in conn.execute(text("PRAGMA table_info(profile_contact_links)"))
        }
        if pcl_cols and "relationship_subtype" not in pcl_cols:
            conn.execute(
                text(
                    "ALTER TABLE profile_contact_links ADD COLUMN relationship_subtype VARCHAR(40)"
                )
            )

        # contact_methods verification-challenge columns (additive).
        cm_cols = {row[1] for row in conn.execute(text("PRAGMA table_info(contact_methods)"))}
        if cm_cols:
            for col, clause in {
                "verify_code_hash": "verify_code_hash VARCHAR(64)",
                "verify_expires_at": "verify_expires_at DATETIME",
                "verify_attempts": "verify_attempts INTEGER NOT NULL DEFAULT 0",
            }.items():
                if col not in cm_cols:
                    conn.execute(text(f"ALTER TABLE contact_methods ADD COLUMN {clause}"))

        pm_cols = {row[1] for row in conn.execute(text("PRAGMA table_info(profile_media)"))}
        if pm_cols and "multipart_upload_id" not in pm_cols:
            conn.execute(
                text("ALTER TABLE profile_media ADD COLUMN multipart_upload_id VARCHAR(512)")
            )
        if pm_cols and "dedupe_key" not in pm_cols:
            conn.execute(text("ALTER TABLE profile_media ADD COLUMN dedupe_key VARCHAR(80)"))
        # Only freshly created media rows receive a dedupe_key. That preserves
        # historical Gallery records (which may already contain duplicates)
        # while making same-content upload reservations race-safe from now on.
        conn.execute(
            text(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_profile_media_active_dedupe_key "
                "ON profile_media(profile_id, dedupe_key) "
                "WHERE dedupe_key IS NOT NULL AND deleted_at IS NULL"
            )
        )

        mol_cols = {row[1] for row in conn.execute(text("PRAGMA table_info(media_objective_link)"))}
        if mol_cols:
            for col, clause in {
                "featured_for_print": "featured_for_print BOOLEAN NOT NULL DEFAULT 0",
                "print_order": "print_order INTEGER",
                "cover_media_id": "cover_media_id INTEGER",
            }.items():
                if col not in mol_cols:
                    conn.execute(text(f"ALTER TABLE media_objective_link ADD COLUMN {clause}"))
