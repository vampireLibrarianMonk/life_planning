"""Tests for deploy/west_delete_sync.py: the decisions, with no AWS calls.

The tool makes deletes final in west one week after east. The risky parts are the rule
rewrites (they must change one number and nothing else), the backfill plan (it must never
hide a file east still has or a live row points at), and the typed confirmations.
"""

import importlib.util
import io
import json
import sqlite3
import sys
from pathlib import Path

import pytest

_TOOL = Path(__file__).resolve().parents[3] / "deploy" / "west_delete_sync.py"
SPEC = importlib.util.spec_from_file_location("west_delete_sync", _TOOL)
assert SPEC is not None and SPEC.loader is not None, f"cannot load {_TOOL}"
sync = importlib.util.module_from_spec(SPEC)
sys.modules["west_delete_sync"] = sync
SPEC.loader.exec_module(sync)

RULES = [
    {
        "ID": "expire-noncurrent-60d",
        "Status": "Enabled",
        "Filter": {},
        "NoncurrentVersionExpiration": {"NoncurrentDays": 60},
        "AbortIncompleteMultipartUpload": {"DaysAfterInitiation": 7},
    }
]
REPL = {
    "Role": "arn:aws:iam::1:role/r",
    "Rules": [
        {
            "ID": "crr",
            "Priority": 1,
            "Filter": {},
            "Status": "Enabled",
            "Destination": {"Bucket": "arn:aws:s3:::w"},
            "DeleteMarkerReplication": {"Status": "Disabled"},
        }
    ],
}


def test_west_waits_one_week_longer_than_east():
    assert sync.west_days(60) == 67
    assert sync.west_days(30) == 37


def test_lifecycle_rewrite_changes_only_the_number_and_not_the_original():
    out = sync.with_noncurrent_days(RULES, 67)
    assert out[0]["NoncurrentVersionExpiration"]["NoncurrentDays"] == 67
    expected = json.loads(json.dumps(RULES))
    expected[0]["NoncurrentVersionExpiration"]["NoncurrentDays"] = 67
    assert out == expected  # nothing else moved
    assert RULES[0]["NoncurrentVersionExpiration"]["NoncurrentDays"] == 60  # input untouched


def test_lifecycle_rewrite_refuses_when_it_cannot_tell_which_rule_to_change():
    two = RULES + [dict(RULES[0], ID="another")]
    with pytest.raises(SystemExit):
        sync.with_noncurrent_days(two, 67)
    with pytest.raises(SystemExit):
        sync.with_noncurrent_days([{"ID": "x", "Status": "Enabled", "Filter": {}}], 67)
    with pytest.raises(SystemExit):
        sync.noncurrent_days([])


def test_disabled_rules_are_ignored():
    rules = RULES + [
        dict(
            RULES[0], ID="old", Status="Disabled", NoncurrentVersionExpiration={"NoncurrentDays": 5}
        )
    ]
    assert sync.noncurrent_days(rules) == 60
    assert (
        sync.with_noncurrent_days(rules, 67)[1]["NoncurrentVersionExpiration"]["NoncurrentDays"]
        == 5
    )


def test_replication_rewrite_enables_delete_markers_and_keeps_the_rest():
    out = sync.with_delete_marker_replication(REPL)
    assert out["Rules"][0]["DeleteMarkerReplication"] == {"Status": "Enabled"}
    expected = json.loads(json.dumps(REPL))
    expected["Rules"][0]["DeleteMarkerReplication"] = {"Status": "Enabled"}
    assert out == expected
    assert REPL["Rules"][0]["DeleteMarkerReplication"]["Status"] == "Disabled"


def test_replication_rewrite_refuses_a_filtered_rule():
    bad = json.loads(json.dumps(REPL))
    bad["Rules"][0]["Filter"] = {"Prefix": "photos/"}
    with pytest.raises(SystemExit):
        sync.with_delete_marker_replication(bad)


def test_backfill_hides_only_files_east_deleted_and_nothing_references():
    east = {"a": "deleted", "b": "live", "c": "deleted", "d": "deleted"}
    west = {"a": 1, "b": 2, "c": 3, "z": 4}  # d not in west; z unknown to east
    plan = sync.plan_backfill(east, west, live_refs={"c"})
    assert plan["delete"] == ["a"]
    assert plan["blocked"] == ["c"]
    assert plan["live_on_east"] == 1 and plan["not_on_east"] == 1


def test_backfill_never_touches_a_file_east_still_has():
    plan = sync.plan_backfill({"k": "live"}, {"k": 1}, live_refs=set())
    assert plan["delete"] == [] and plan["live_on_east"] == 1


def test_backfill_never_touches_a_file_east_has_never_seen():
    plan = sync.plan_backfill({}, {"k": 1}, live_refs=set())
    assert plan["delete"] == [] and plan["not_on_east"] == 1


def _db(tmp_path):
    p = tmp_path / "r.db"
    c = sqlite3.connect(p)
    c.execute("create table profile_media (id integer, storage_key text, deleted_at text)")
    c.execute("create table event_attachments (id integer, filename text)")
    c.execute("create table profiles (id integer, avatar text, avatar_original text)")
    c.executemany(
        "insert into profile_media values (?,?,?)",
        [(1, "live.jpg", None), (2, "soft-deleted.jpg", "2026-01-01")],
    )
    c.execute("insert into event_attachments values (1,'att.pdf')")
    c.execute("insert into profiles values (1,'avatar.png',NULL)")
    c.commit()
    c.close()
    return str(p)


def test_references_find_live_rows_in_any_table_and_ignore_soft_deleted_media(tmp_path):
    db = _db(tmp_path)
    keys = ["live.jpg", "soft-deleted.jpg", "att.pdf", "avatar.png", "nobody.jpg"]
    assert sync.live_references(db, keys) == {"live.jpg", "att.pdf", "avatar.png"}


def test_references_open_the_database_read_only(tmp_path):
    db = _db(tmp_path)
    sync.live_references(db, ["live.jpg"])
    c = sqlite3.connect(db)
    assert c.execute("select count(*) from profile_media").fetchone()[0] == 2


def test_confirmation_needs_the_exact_phrase():
    assert sync.confirm("APPLY", io.StringIO("APPLY\n")) is True
    for wrong in ("apply\n", "APPLY now\n", "\n", "", "YES\n"):
        assert sync.confirm("APPLY", io.StringIO(wrong)) is False
